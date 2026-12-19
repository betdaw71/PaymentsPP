"""Nexus local KZT: трейдер nexus_local_kzt, C2C → card, PHONEKZT → phone.

Кабинет Avapay на https://az26juuc.xyz. Колбек уже
https://api.avapay.net/api/v1/webhooks/psp/nexus/
Ставка 8%, курс xe+5 пишется в TraderTeamRates.xe_markup.

Токен API в кабинете пустой, пока не включена 2FA. Пароль входа токеном не является.
.env:
  NEXUS_LOCAL_TRADER_USERNAME=nexus_local_kzt
  NEXUS_LOCAL_API_TOKEN=...          # «Показать API-токен» после 2FA
  NEXUS_LOCAL_CALLBACK_SECRET=...    # ключ подписи, если он отличается от NEXUS_CALLBACK_SECRET

Dry-run:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_nexus_local_kzt.py
Apply:
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_nexus_local_kzt.py
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.utils import timezone

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
    TrafficType,
)
from payments import nexus_client as nx

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
USERNAME = nx.nexus_local_trader_username()
MDR_IN = Decimal(str(os.environ.get("MDR") or "8"))
XE = Decimal(str(os.environ.get("XE") or "1.05"))
PSP_FLOAT = Decimal(os.environ.get("FLOAT_USDT") or "50000")
TEAM_NAME = "Nexus Local KZT"
TRAFFIC_NAME = "Standard"
CARD_PS = (getattr(settings, "C2C_NAME", None) or "C2C").strip() or "C2C"
PHONE_PS = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip() or "PHONEKZT"


def _card() -> str:
    raw = "4" + uuid.uuid4().hex[:15]
    return "".join(c for c in raw if c.isdigit())[:16].ljust(16, "0")


def _phone() -> str:
    return "+7" + str(uuid.uuid4().int % 10**10).zfill(10)


def _ensure_group(trader, ps, traffic, turn_on: bool) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=ps.currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"Nexus Local KZT {ps.name}",
            trader=trader,
            currency=ps.currency,
            payment_system=ps,
            status=1,
            amount=Decimal("9999999"),
            in_active=turn_on,
            out_active=False,
            min_amount_in=Decimal("1000"),
            max_amount_in=Decimal("1000000"),
            work_type="by_card",
            deposit_number_on=False,
            auto_live=timezone.now(),
            limit_per_period=Decimal("50000000"),
        )
        group.allowed_traffic.add(traffic)
        print(f"  + group {ps.name} {group.id} in_active={turn_on}")
    else:
        group.status = 1
        group.in_active = turn_on
        group.out_active = False
        group.auto_live = timezone.now()
        group.save()
        if not group.allowed_traffic.filter(pk=traffic.pk).exists():
            group.allowed_traffic.add(traffic)
        print(f"  ~ group {ps.name} {group.id} in_active={turn_on}")

    if ps.name == PHONE_PS:
        stub = {"phone": _phone()}
        exists = PaymentDetails.objects.filter(group=group, status=1, phone__isnull=False).exists()
    else:
        stub = {"card_number": _card()}
        exists = PaymentDetails.objects.filter(
            group=group, status=1, card_number__isnull=False, sberpay_enabled=False, sbp_enabled=False
        ).exists()
    if not exists:
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("9999999"),
            deposit_number=str(uuid.uuid4().int % 10**20).zfill(20),
            sberpay_enabled=False,
            sbp_enabled=False,
            **stub,
        )
        print(f"    + stub requisite for {ps.name}")


def run() -> None:
    token_ok = bool(nx._api_token("local"))
    print(f"=== nexus local KZT {USERNAME} APPLY={int(APPLY)} token={int(token_ok)} mdr_in={MDR_IN}% xe={XE} ===")
    print(f"card={nx.nexus_payment_method_for(CARD_PS, 'local')} phone={nx.nexus_payment_method_for(PHONE_PS, 'local')}")
    print(f"base={nx._api_base('local')}")
    kzt = Currency.objects.filter(symbol="KZT").first()
    if kzt is None:
        print("! no KZT currency")
        return
    systems = list(PaymentSystem.objects.filter(name__in=[CARD_PS, PHONE_PS], currency=kzt))
    print("payment systems:", [ps.name for ps in systems])
    if not systems:
        print("! нет PaymentSystem C2C/PHONEKZT KZT")
        return
    if not APPLY:
        print("dry-run. APPLY=1 создаст трейдера, ставку 8% xe+5 и группы.")
        print("DONE")
        return

    lang = Language.objects.first() or Language.objects.create(name="Russian")
    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})
    team, _ = TraderTeam.objects.get_or_create(
        name=TEAM_NAME, defaults={"rate_in": MDR_IN, "rate_out": Decimal("0")}
    )
    for ps in systems:
        rate, _ = TraderTeamRates.objects.get_or_create(
            team=team,
            payment_system=ps,
            defaults={"mdr_in": MDR_IN, "mdr_out": Decimal("0"), "xe_markup": XE},
        )
        rate.mdr_in = MDR_IN
        rate.xe_markup = XE
        rate.save(update_fields=["mdr_in", "xe_markup"])
        print(f"  ~ rate {team.name} {ps.name} mdr_in={rate.mdr_in} xe={rate.xe_markup}")

    user = User.objects.filter(username=USERNAME).first()
    if user is None:
        user = User.objects.create(username=USERNAME, email=f"{USERNAME}@example.com", first_name="Nexus Local KZT")
        password = os.environ.get("TRADER_PASSWORD") or uuid.uuid4().hex
        user.set_password(password)
        user.save()
        print(f"  + user {USERNAME} (пароль: {password})")

    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        trader = Trader.objects.create(
            user=user,
            language=lang,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=PSP_FLOAT),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            currency=kzt,
            is_boss=True,
            blocked=False,
            credit_limit=PSP_FLOAT,
        )
        print(f"  + trader {trader.id}")
    else:
        changed = []
        if trader.team_id != team.id:
            trader.team = team
            changed.append("team")
        if trader.blocked:
            trader.blocked = False
            changed.append("blocked")
        if changed:
            trader.save(update_fields=changed)
        print(f"  ~ trader {trader.id}")

    for ps in systems:
        _ensure_group(trader, ps, traffic, turn_on=token_ok)
    if not token_ok:
        print("группы выключены: задайте NEXUS_LOCAL_API_TOKEN и запустите ещё раз с APPLY=1")
    print("Каскад local KZT: astrum_local_kzt → prochub1 → nexus_local_kzt → patriot_local_kzt")
    print("DONE")


run()
