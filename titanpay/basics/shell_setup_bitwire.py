"""Мерчант bitwire по протоколу площадки BitWire.

BitWire вызывает наши эндпоинты:
  POST /api/auth/sign-in
  POST /api/orders/deposit
  POST /api/orders/payout
  GET  /api/orders/balance
  POST /api/orders/{orderId}/cancel
  POST /api/orders/{orderId}/add-file

Методы по умолчанию: RUB C2C (карта) и SBP (телефон).
Ставка 8.5%. Другая ставка: BITWIRE_MDR.
Лимиты pay-in и pay-out: 1000–150000 RUB. Другие лимиты: BITWIRE_MIN и BITWIRE_MAX.
Выплаты включены, потому что протокол BitWire содержит payout.
Выключить выплаты: BITWIRE_PAYOUT=0.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_setup_bitwire.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_setup_bitwire.py

Пароль нового кабинета: BITWIRE_PASSWORD, иначе скрипт генерирует его и печатает один раз.
Повторный запуск не меняет пароль, apiKey и secretKey. Ставку и лимиты выставляет снова.
Email для sign-in: BITWIRE_EMAIL, иначе bitwire@merchant.local.
"""
from __future__ import annotations

import os
import secrets
import string
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework.authtoken.models import Token

from basics.models import Balance, Currency, Language, PaymentSystem, TraderTeamRates, TrafficType
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant, MerchantSolution
from payments.integrations.bitwire.models import BitwireIntegrationConfig
from payments.models import APIKeys
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("BITWIRE_USERNAME", "bitwire").strip() or "bitwire"
MERCHANT_EMAIL = os.environ.get("BITWIRE_EMAIL", f"{MERCHANT_USERNAME}@merchant.local").strip()
MDR = Decimal(os.environ.get("BITWIRE_MDR", "8.5") or "8.5")
PAYOUT_ON = os.environ.get("BITWIRE_PAYOUT", "1").strip().lower() not in {"0", "false", "no", "off"}
PS_NAMES = ("C2C", "SBP")
_MIN = Decimal(os.environ.get("BITWIRE_MIN", "1000"))
_MAX = Decimal(os.environ.get("BITWIRE_MAX", "150000"))
LIMITS = {
    "min_limit_in": _MIN,
    "max_limit_in": _MAX,
    "min_limit_out": _MIN if PAYOUT_ON else Decimal("0"),
    "max_limit_out": _MAX if PAYOUT_ON else Decimal("0"),
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _generate_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def _password() -> str:
    password = (os.environ.get("BITWIRE_PASSWORD") or "").strip() or _generate_password()
    try:
        validate_password(password)
    except ValidationError as exc:
        raise SystemExit("ERROR: пароль не проходит проверку: " + "; ".join(exc.messages))
    return password


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address and len(address) <= 42:
            return address
        if address:
            print("  ! crypto address longer than 42 chars; placeholder address")
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"bw_{username}_{uuid.uuid4().hex[:16]}"[:42]


def _ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    if ps is None:
        raise SystemExit(f"ERROR: PaymentSystem {name} RUB not found")
    updates = []
    if not ps.in_on:
        ps.in_on = True
        updates.append("in_on")
    if PAYOUT_ON and not ps.out_on:
        ps.out_on = True
        updates.append("out_on")
    if updates:
        ps.save(update_fields=updates)
    print(f"  ~ PaymentSystem {name} RUB in_on={int(ps.in_on)} out_on={int(ps.out_on)} rate={ps.usdt_exchange_rate}")
    return ps


def _print_trader_rates(systems: list[PaymentSystem]) -> None:
    print("  trader rates:")
    for ps in systems:
        rates = TraderTeamRates.objects.filter(payment_system=ps).select_related("team").order_by("team__name")
        if not rates:
            print(f"    ! {ps.name}: no trader team rate")
            continue
        for rate in rates:
            mark = " !" if rate.mdr_in is not None and rate.mdr_in > MDR else ""
            print(f"    {rate.team.name} {ps.name} in={rate.mdr_in}% out={rate.mdr_out}%{mark}")


def _print_existing() -> None:
    user = User.objects.filter(username__iexact=MERCHANT_USERNAME).select_related("merchant").first()
    if user is None:
        print(f"  user {MERCHANT_USERNAME}: нет, будет создан")
        return
    print(f"  user {user.username}: уже есть, email={user.email}")
    merchant = Merchant.objects.filter(user=user).first()
    if merchant is None:
        print("  merchant: нет, будет создан")
        return
    print(f"  merchant {merchant.id}")
    config = BitwireIntegrationConfig.objects.filter(merchant=merchant).first()
    if config is None:
        print("  bitwire keys: нет, будут созданы")
    else:
        print(f"  bitwire apiKey: {config.api_key}")
    for ps_name in PS_NAMES:
        sols = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system__name=ps_name,
            payment_system__currency__symbol="RUB",
            status=1,
        )
        if not sols:
            print(f"    {ps_name}: решения нет")
            continue
        for sol in sols:
            print(
                f"    {ps_name} ftd={int(sol.ftd)} mdr_in={sol.mdr_in}% "
                f"in {sol.min_limit_in}–{sol.max_limit_in} out {sol.min_limit_out}–{sol.max_limit_out}"
            )


def run(password: str | None = None) -> dict:
    apply = _apply()
    print("=" * 60)
    print(f"bitwire  RUB C2C / SBP  mdr {MDR}%  payout={int(PAYOUT_ON)}  APPLY={int(apply)}")
    print(f"limits {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print("=" * 60)

    currency = Currency.objects.filter(symbol="RUB").first()
    if currency is None:
        raise SystemExit("ERROR: Currency RUB not found")
    missing = [
        name
        for name in PS_NAMES
        if not PaymentSystem.objects.filter(name=name, currency=currency).exists()
    ]
    if missing:
        raise SystemExit("ERROR: нет PaymentSystem " + ", ".join(missing))

    _print_existing()
    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {}

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    new_password = password or _password()
    password_set = False

    with transaction.atomic():
        systems = [_ensure_ps(currency, name) for name in PS_NAMES]
        user = User.objects.filter(username__iexact=MERCHANT_USERNAME).first()
        if user is None:
            user = User.objects.create(username=MERCHANT_USERNAME, email=MERCHANT_EMAIL, first_name="bitwire")
            user.set_password(new_password)
            user.is_active = True
            user.save()
            password_set = True
            print(f"  + User {MERCHANT_USERNAME}")
        else:
            changed = []
            if not user.is_active:
                user.is_active = True
                changed.append("is_active")
            if MERCHANT_EMAIL and user.email != MERCHANT_EMAIL:
                user.email = MERCHANT_EMAIL
                changed.append("email")
            if changed:
                user.save(update_fields=changed)
            print(f"  ~ User {user.username}")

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
            )
            Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
            print(f"  + Merchant {merchant.id}")

        for ps in systems:
            merchant.payment_systems.add(ps)
            ensure_merchant_solution(
                merchant,
                ps,
                traffic,
                overwrite_limits=True,
                overwrite_mdr=True,
                limits=LIMITS,
                mdr_in=MDR,
                mdr_out=MDR,
            )
            MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
                mdr_in=MDR,
                mdr_out=MDR,
                min_limit_in=LIMITS["min_limit_in"],
                max_limit_in=LIMITS["max_limit_in"],
                min_limit_out=LIMITS["min_limit_out"],
                max_limit_out=LIMITS["max_limit_out"],
            )

        api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first()
        if api_key is None:
            api_key = APIKeys.create(merchant=merchant)
            Token.objects.filter(user=user).delete()
            Token.objects.create(user=user)
            print("  + cabinet API key")
        else:
            Token.objects.get_or_create(user=user)

        config = BitwireIntegrationConfig.objects.filter(merchant=merchant).first()
        if config is None:
            config = BitwireIntegrationConfig.objects.create(merchant=merchant, active=True)
            print("  + BitWire apiKey and secretKey")
        elif not config.active:
            config.active = True
            config.save(update_fields=["active", "updated_at"])
            print("  ~ BitWire integration activated")
        else:
            print("  ~ BitWire keys kept")

    print("\n" + "=" * 60)
    print("ГОТОВО — bitwire")
    print("=" * 60)
    print("  baseUrl:               https://api.avapay.net")
    print("  cabinet:               https://avapay.cc/")
    print(f"  login / email:         {user.email}")
    print(f"  username:              {user.username}")
    if password_set:
        print(f"  password:              {new_password}")
    else:
        print("  password:              unchanged (merchant already existed)")
    print(f"  apiKey (X-Api-Key):    {config.api_key}")
    print(f"  secretKey:             {config.secret_key}")
    print(f"  merchant id:           {merchant.id}")
    print("  sign-in:               POST https://api.avapay.net/api/auth/sign-in")
    print("  deposit:               POST https://api.avapay.net/api/orders/deposit")
    print("  payout:                POST https://api.avapay.net/api/orders/payout")
    print("  balance:               GET  https://api.avapay.net/api/orders/balance")
    print("  operationType:         SBP | TO_CARD")
    print("  currency:              RUB")
    print(f"  MDR:                   {MDR}%")
    print(f"  limits:                {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print(f"  payout:                {'on' if PAYOUT_ON else 'off'}")
    print("  provideLinks:          true (JSON links) and multipart file are both accepted")
    _print_trader_rates(systems)
    print("DONE")
    return {
        "merchant_id": str(merchant.id),
        "email": user.email,
        "password": new_password if password_set else "",
        "api_key": config.api_key,
        "secret_key": config.secret_key,
        "mdr": str(MDR),
        "username": user.username,
        "payout": PAYOUT_ON,
    }


if not str(__name__).startswith("basics."):
    run()
