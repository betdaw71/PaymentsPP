"""Тестовый мерчант с теми же local KZT настройками, что pandapay_kz_local.

C2C + PHONEKZT, mdr 8.5%, min_in=10 (тест Astrum 10–100), xe+5.
Локальный каскад astrum_local→prochub включается по PS (C2C/PHONEKZT),
отдельный whitelist не нужен.

  docker compose exec -T -e APPLY=1 \\
    -e TEST_MERCHANT_USERNAME=pandapay_kz_local_test \\
    app python manage.py shell \\
    < titanpay/basics/shell_create_local_kzt_test_merchant.py

Env:
  TEST_MERCHANT_USERNAME (default pandapay_kz_local_test)
  TEST_MERCHANT_PASSWORD
  TEST_MERCHANT_MDR_IN (default 8.5)
  TEST_MERCHANT_MIN_IN (default 10)
  TEST_MERCHANT_MAX_IN (default 1000000)
  APPLY=1 to create; without APPLY — dry print only if user exists
"""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from basics.utils import xe_kzt_markup_for_merchant
from merchant.models import Merchant, MerchantSolution
from payments.models import APIKeys
from trade.models import Address

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}
MERCHANT_USERNAME = (
    os.environ.get("TEST_MERCHANT_USERNAME") or "pandapay_kz_local_test"
).strip()
PASSWORD = os.environ.get("TEST_MERCHANT_PASSWORD") or "PandaLocalTest_2026!"
MDR_IN = Decimal(os.environ.get("TEST_MERCHANT_MDR_IN") or "8.5")
MDR_OUT = Decimal(os.environ.get("TEST_MERCHANT_MDR_OUT") or "8.5")
MIN_IN = Decimal(os.environ.get("TEST_MERCHANT_MIN_IN") or "10")
MAX_IN = Decimal(os.environ.get("TEST_MERCHANT_MAX_IN") or "1000000")
TRAFFIC_NAME = "Standard"
PS_NAMES = [
    (getattr(settings, "C2C_NAME", None) or "C2C").strip() or "C2C",
    (getattr(settings, "PHONE_KZT_PS_NAME", None) or "PHONEKZT").strip() or "PHONEKZT",
]
LIMITS = {
    "min_limit_in": MIN_IN,
    "max_limit_in": MAX_IN,
    "min_limit_out": MIN_IN,
    "max_limit_out": MAX_IN,
}


def _deposit_address() -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return ("0x" + uuid.uuid4().hex + uuid.uuid4().hex)[:42]


def _print_state(merchant: Merchant) -> None:
    sols = (
        MerchantSolution.objects.filter(merchant=merchant, payment_system__name__in=PS_NAMES)
        .select_related("payment_system")
        .order_by("payment_system__name", "ftd")
    )
    for sol in sols:
        print(
            f"  sol ps={sol.payment_system.name:10} ftd={sol.ftd} status={sol.status} "
            f"mdr_in={sol.mdr_in} lim={sol.min_limit_in}-{sol.max_limit_in}"
        )


@transaction.atomic
def run() -> dict | None:
    print("=" * 60)
    print(f"local KZT test merchant {MERCHANT_USERNAME!r} APPLY={int(APPLY)}")
    print(f"  ps={PS_NAMES} mdr_in={MDR_IN} limits_in={MIN_IN}-{MAX_IN}")
    print("=" * 60)

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(
        name=TRAFFIC_NAME, defaults={"risk_level": 0}
    )
    currency = Currency.objects.filter(symbol="KZT").first()
    if currency is None:
        raise SystemExit("Currency KZT not found")

    systems: list[PaymentSystem] = []
    for name in PS_NAMES:
        ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
        if ps is None:
            ps = PaymentSystem.objects.filter(name=name).first()
        if ps is None:
            print(f"! PaymentSystem {name!r} not found — skip")
            continue
        systems.append(ps)
        print(
            f"  ~ PS {ps.name} currency={getattr(ps.currency, 'symbol', None)} "
            f"rate={ps.usdt_exchange_rate}"
        )
    if not systems:
        raise SystemExit("No payment systems found")

    existing = Merchant.objects.filter(user__username=MERCHANT_USERNAME).select_related("user").first()
    if not APPLY:
        if existing:
            print("DRY-RUN — merchant exists:")
            _print_state(existing)
        else:
            print("DRY-RUN — merchant missing. Re-run with APPLY=1 to create.")
        return None

    email = f"{MERCHANT_USERNAME}@merchant.local"
    user, user_created = User.objects.get_or_create(
        username=MERCHANT_USERNAME,
        defaults={"email": email, "first_name": "Local KZT Test"},
    )
    user.set_password(PASSWORD)
    user.email = email
    user.save()
    print(f"  {'+' if user_created else '~'} User {MERCHANT_USERNAME}")

    if hasattr(user, "merchant"):
        merchant = user.merchant
        print(f"  ~ Merchant {merchant.id}")
    else:
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
            telegram=f"@{MERCHANT_USERNAME}",
            phone="+77000000099",
        )
        Address.objects.create(balance=balance, address_public=_deposit_address())
        print(f"  + Merchant {merchant.id}")

    for ps in systems:
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=LIMITS,
            mdr_in=MDR_IN,
            mdr_out=MDR_OUT,
        )

    api_key = APIKeys.create(merchant=merchant)
    Token.objects.filter(user=user).delete()
    token = Token.objects.create(user=user)

    markup_c2c = xe_kzt_markup_for_merchant(MERCHANT_USERNAME, systems[0].name)
    result = {
        "merchant_id": str(merchant.id),
        "username": MERCHANT_USERNAME,
        "password": PASSWORD,
        "api_token": token.key,
        "private_key": str(api_key.private_key),
        "payment_systems": [ps.name for ps in systems],
        "mdr_in": str(MDR_IN),
        "min_limit_in": str(MIN_IN),
        "max_limit_in": str(MAX_IN),
        "xe_markup": str(markup_c2c),
    }

    print("\n" + "=" * 60)
    print("ГОТОВО — local KZT test merchant")
    print("=" * 60)
    print(f"  Merchant ID:  {result['merchant_id']}")
    print(f"  Логин:        {result['username']}")
    print(f"  Пароль:       {result['password']}")
    print(f"  API Token:    {result['api_token']}")
    print(f"  Private key:  {result['private_key']}")
    print(f"  Pay-in MDR:   {MDR_IN}%")
    print(f"  PS:           {', '.join(result['payment_systems'])}")
    print(f"  Limits in:    {MIN_IN} – {MAX_IN} KZT")
    print(f"  XE markup:    {markup_c2c} (ожидаем 1.05 = xe+5)")
    _print_state(merchant)
    print("\nH2H: POST https://api.avapay.net/api/v1/payments/in/h2h/")
    print("  currency=KZT  payment_system=C2C|PHONEKZT  amount=10..100  ftd=false")
    print(
        f"\nДиагностика: python manage.py diagnose_routing {MERCHANT_USERNAME} "
        f"--ps C2C --amount 50 --ftd false"
    )
    return result


run()
