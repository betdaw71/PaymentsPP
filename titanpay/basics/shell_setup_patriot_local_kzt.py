"""Patriot local KZT через PatriotPay API: трейдер patriot_local_kzt, C2C → TO_CARD, PHONEKZT → TO_PHONE_NUMBER.

Хост api.patriotpay.club, отдельный магазин: PATRIOTPAY_LOCAL_API_KEY и PATRIOTPAY_LOCAL_SECRET_KEY.
Трансгран patriot1 остаётся на своих PATRIOTPAY_API_KEY / PATRIOTPAY_SECRET_KEY. В Prochub этот трейдер не ходит.

.env:
  PATRIOTPAY_LOCAL_API_KEY=...        # X-Identity локального магазина
  PATRIOTPAY_LOCAL_SECRET_KEY=...     # secret из настроек того же магазина
  PATRIOTPAY_LOCAL_TRADER_USERNAME=patriot_local_kzt
  PATRIOTPAY_LOCAL_PAYIN_OPTION_MAP={"C2C":"TO_CARD","PHONEKZT":"TO_PHONE_NUMBER"}
  PSP_XE_MARKUP_BY_TRADER: добавить "patriot_local_kzt":"1.05" (если переменная задана в .env)
  PROCHUB_LOCAL_TRADER_USERNAME не должен быть patriot_local_kzt

Dry-run (без записи, считает маржу по текущим local-мерчантам):
  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_patriot_local_kzt.py

Apply:
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_patriot_local_kzt.py
Опции: MDR=8.50  FLOAT_USDT=50000  MERCHANT_USERNAMES=aggrepay,pandapay_kz_local  AMOUNT=11000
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
from merchant.models import Merchant
from payments.patriotpay_client import patriotpay_local_trader_username

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
USERNAME = patriotpay_local_trader_username()
MDR_IN = Decimal(str(os.environ.get("MDR") or "8.50"))
PSP_FLOAT = Decimal(os.environ.get("FLOAT_USDT") or "50000")
AMOUNT = Decimal(os.environ.get("AMOUNT") or "11000")
TEAM_NAME = "Patriot Local KZT"
TRAFFIC_NAME = "Standard"
CARD_PS = (getattr(settings, "C2C_NAME", None) or "C2C").strip() or "C2C"
PHONE_PS = (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip() or "PHONEKZT"


def _merchants() -> list[str]:
    raw = os.environ.get("MERCHANT_USERNAMES", "aggrepay,pandapay_kz_local")
    return [p.strip() for p in raw.split(",") if p.strip()]


def _card() -> str:
    raw = "4" + uuid.uuid4().hex[:15]
    return "".join(c for c in raw if c.isdigit())[:16].ljust(16, "0")


def _phone() -> str:
    return "+7" + str(uuid.uuid4().int % 10**10).zfill(10)


def _ensure_group(trader, ps, traffic, turn_on: bool) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=ps.currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"Patriot Local KZT {ps.name}",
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


def _margin_report(systems: list[PaymentSystem], trader: Trader | None) -> None:
    """Маржа площадки на AMOUNT KZT по текущим local-мерчантам и ставке MDR_IN."""
    from payments.deal_margin import deal_margin_min_pct, quote_deal_margin

    print(f"\n--- маржа на {AMOUNT} KZT, ставка Patriot {MDR_IN}% (мин. {deal_margin_min_pct()}%) ---")
    if trader is None:
        print("  трейдер ещё не создан — отчёт по марже появится после APPLY=1")
        return
    for ps in systems:
        for uname in _merchants():
            merchant = Merchant.objects.filter(user__username=uname).first()
            if merchant is None:
                continue
            quote = quote_deal_margin(amount=AMOUNT, payment_system=ps, trader=trader, merchant=merchant)
            if quote is None:
                print(f"  {uname:24s} {ps.name:9s} — нет MerchantSolution/ставки")
                continue
            flag = "OK " if quote.ok else "СТОП"
            print(
                f"  {flag} {uname:24s} {ps.name:9s} merchant {quote.merchant_mdr}% / patriot {quote.trader_mdr}% "
                f"pnl={quote.platform_pnl} USDT ({quote.platform_pct}%)"
            )


def run() -> None:
    api_key = (getattr(settings, "PATRIOTPAY_LOCAL_API_KEY", None) or "").strip()
    secret = (getattr(settings, "PATRIOTPAY_LOCAL_SECRET_KEY", None) or "").strip()
    base = (getattr(settings, "PATRIOTPAY_LOCAL_API_BASE", None) or "").strip().rstrip("/")
    base = base or (getattr(settings, "PATRIOTPAY_API_BASE", None) or "https://api.patriotpay.club").rstrip("/")
    keys_ok = bool(api_key and secret)
    print(f"=== patriot local KZT {USERNAME} APPLY={int(APPLY)} keys_ok={int(keys_ok)} mdr_in={MDR_IN}% ===")
    print(f"api_key={int(bool(api_key))} secret={int(bool(secret))} base={base}")
    print(f"PSP_XE_MARKUP_BY_TRADER={getattr(settings, 'PSP_XE_MARKUP_BY_TRADER', '')}")

    kzt = Currency.objects.filter(symbol="KZT").first()
    if kzt is None:
        print("! no KZT currency")
        return
    systems = list(PaymentSystem.objects.filter(name__in=[CARD_PS, PHONE_PS], currency=kzt))
    print("payment systems:", [ps.name for ps in systems])
    if not systems:
        print("! нет PaymentSystem C2C/PHONEKZT KZT")
        return

    user = User.objects.filter(username=USERNAME).first()
    trader = Trader.objects.filter(user=user).select_related("team").first() if user else None

    if not APPLY:
        print(f"dry-run. user exists={int(user is not None)}. APPLY=1 создаст трейдера, ставку, группы.")
        _margin_report(systems, trader)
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
            username=USERNAME, email=f"{USERNAME}@example.com", first_name="Patriot Local KZT"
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
        _ensure_group(trader, ps, traffic, turn_on=keys_ok)

    trader = Trader.objects.select_related("team").get(pk=trader.pk)
    _margin_report(systems, trader)
    if not keys_ok:
        print("\npay-in выключен: нет PATRIOTPAY_LOCAL_API_KEY / PATRIOTPAY_LOCAL_SECRET_KEY")
    print(
        "\nКаскад local KZT: astrum_local_kzt → prochub1 → nexus_local_kzt → "
        f"{USERNAME}. Заявки идут на {base}/api/merchant/invoices"
    )
    print("DONE")


run()
