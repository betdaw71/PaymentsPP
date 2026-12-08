"""Patriot local KGS: трейдер patriot_local_kgs в каскаде после Prisma, PayPlat и Gipay.

C2CKGS → TO_CARD, PHONEKGS → TO_PHONE_NUMBER, QRKGS → QR.
Хост api.patriotpay.club, свой магазин: PATRIOTPAY_KGS_API_KEY и PATRIOTPAY_KGS_SECRET_KEY.
Ключи KZT и трансграна не используются.

.env:
  PATRIOTPAY_KGS_API_KEY=...
  PATRIOTPAY_KGS_SECRET_KEY=...
  PATRIOTPAY_KGS_TRADER_USERNAME=patriot_local_kgs
  PATRIOTPAY_KGS_PAYIN_OPTION_MAP={"C2CKGS":"TO_CARD","PHONEKGS":"TO_PHONE_NUMBER","QRKGS":"QR"}

Dry-run:
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_patriot_local_kgs.py
Apply:
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_patriot_local_kgs.py
Опции: MDR=8.50  FLOAT_USDT=50000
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
from payments.patriotpay_client import patriotpay_kgs_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
USERNAME = patriotpay_kgs_trader_username()
MDR_IN = Decimal(str(os.environ.get("MDR") or "8.50"))
PSP_FLOAT = Decimal(os.environ.get("FLOAT_USDT") or "50000")
TEAM_NAME = "Patriot Local KGS"
TRAFFIC_NAME = "Standard"
PS_NAMES = ("C2CKGS", "PHONEKGS", "QRKGS")


def _card() -> str:
    raw = "4" + uuid.uuid4().hex[:15]
    return "".join(c for c in raw if c.isdigit())[:16].ljust(16, "0")


def _ensure_group(trader, ps, traffic, turn_on: bool) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=ps.currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"Patriot Local KGS {ps.name}",
            trader=trader,
            currency=ps.currency,
            payment_system=ps,
            status=1,
            amount=Decimal("9999999"),
            in_active=turn_on,
            out_active=False,
            min_amount_in=Decimal("100"),
            max_amount_in=Decimal("500000"),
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

    if PaymentDetails.objects.filter(group=group, status=1).exists():
        return
    PaymentDetails.objects.create(
        group=group,
        status=1,
        amount=Decimal("9999999"),
        card_number=_card(),
        deposit_number=str(uuid.uuid4().int % 10**20).zfill(20),
        sberpay_enabled=False,
        sbp_enabled=False,
    )
    print(f"    + stub requisite for {ps.name}")


def run() -> None:
    api_key = (getattr(settings, "PATRIOTPAY_KGS_API_KEY", None) or "").strip()
    secret = (getattr(settings, "PATRIOTPAY_KGS_SECRET_KEY", None) or "").strip()
    base = (getattr(settings, "PATRIOTPAY_KGS_API_BASE", None) or "").strip().rstrip("/")
    base = base or (getattr(settings, "PATRIOTPAY_API_BASE", None) or "https://api.patriotpay.club").rstrip("/")
    keys_ok = bool(api_key and secret)
    print(f"=== patriot local KGS {USERNAME} APPLY={int(APPLY)} keys_ok={int(keys_ok)} mdr_in={MDR_IN}% ===")
    print(f"api_key={int(bool(api_key))} secret={int(bool(secret))} base={base}")

    kgs = Currency.objects.filter(symbol="KGS").first()
    if kgs is None:
        print("! no KGS currency")
        return
    systems = list(PaymentSystem.objects.filter(name__in=PS_NAMES, currency=kgs))
    print("payment systems:", [ps.name for ps in systems])
    if not systems:
        print("! нет PaymentSystem C2CKGS/PHONEKGS/QRKGS")
        return

    user = User.objects.filter(username=USERNAME).first()
    if not APPLY:
        print(f"dry-run. user exists={int(user is not None)}. APPLY=1 создаст трейдера и группы.")
        print("Каскад KGS: prisma1 → payplat1 → gipay1 →", USERNAME)
        print("DONE")
        return

    lang = Language.objects.first() or Language.objects.create(name="Russian")
    traffic, _ = TrafficType.objects.get_or_create(name=TRAFFIC_NAME, defaults={"risk_level": 0})
    team, _ = TraderTeam.objects.get_or_create(
        name=TEAM_NAME, defaults={"rate_in": MDR_IN, "rate_out": Decimal("0")}
    )
    for ps in systems:
        rate, _ = TraderTeamRates.objects.get_or_create(
            team=team, payment_system=ps, defaults={"mdr_in": MDR_IN, "mdr_out": Decimal("0")}
        )
        if rate.mdr_in != MDR_IN:
            rate.mdr_in = MDR_IN
            rate.save(update_fields=["mdr_in"])
        print(f"  ~ rate {team.name} {ps.name} mdr_in={rate.mdr_in}")

    if user is None:
        user = User.objects.create(
            username=USERNAME, email=f"{USERNAME}@example.com", first_name="Patriot Local KGS"
        )
        password = os.environ.get("TRADER_PASSWORD") or uuid.uuid4().hex
        user.set_password(password)
        user.save()
        print(f"  + user {USERNAME} (пароль: {password})")

    trader = Trader.objects.filter(user=user).select_related("balance_usdt").first()
    if trader is None:
        bal = Balance.objects.create(type=0, amount=PSP_FLOAT)
        fr = Balance.objects.create(type=1, amount=Decimal("0"))
        trader = Trader.objects.create(
            user=user,
            language=lang,
            team=team,
            balance_usdt=bal,
            frozen_balance_usdt=fr,
            currency=kgs,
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
        _ensure_group(trader, ps, traffic, turn_on=keys_ok)
    if not keys_ok:
        print("\npay-in выключен: нет PATRIOTPAY_KGS_API_KEY / PATRIOTPAY_KGS_SECRET_KEY")
    print(f"\nКаскад local KGS: prisma1 → payplat1 → gipay1 → {USERNAME}")
    print(f"Заявки идут на {base}/api/merchant/invoices")
    print("DONE")


run()
