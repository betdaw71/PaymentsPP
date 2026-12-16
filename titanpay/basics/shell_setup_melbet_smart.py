"""Кабинет melbet_smart: типовая интеграция, методы psb / uralsib, валюта RUB.

Депозит открывает платёжную форму ПСБ → Таджикистан (или click-страницу
Уралсиб). Реквизит берётся из каскада PSB/Uralsib (трейдер mnotka, Vasl / Dushanbe).

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_melbet_smart.py

Ставка по умолчанию 11% — как у канала rub-psb. Другая ставка:
  docker compose exec -T -e MELBET_SMART_MDR=9.5 app python manage.py shell < titanpay/basics/shell_setup_melbet_smart.py
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.integrations.melbet.models import MelbetIntegrationConfig
from trade.models import Address

MERCHANT_USERNAME = os.environ.get("MELBET_SMART_USERNAME", "melbet_smart")
DEFAULT_PASSWORD = os.environ.get("MELBET_SMART_PASSWORD", "MelbetSmart_2026!")
PS_NAME = "PSB"
URALSIB_NAME = "Uralsib"
MDR = Decimal(os.environ.get("MELBET_SMART_MDR", "11") or "11")
METHOD_MAP = {
    "psb": {"payment_system": PS_NAME, "currency": "RUB"},
    "psb_rub": {"payment_system": PS_NAME, "currency": "RUB"},
    "uralsib": {"payment_system": URALSIB_NAME, "currency": "RUB"},
    "uralsib_rub": {"payment_system": URALSIB_NAME, "currency": "RUB"},
    "default_rub": {"payment_system": PS_NAME, "currency": "RUB"},
}
LIMITS = {
    "min_limit_in": Decimal(os.environ.get("MELBET_SMART_MIN_IN", "1000")),
    "max_limit_in": Decimal(os.environ.get("MELBET_SMART_MAX_IN", "150000")),
    "min_limit_out": Decimal(os.environ.get("MELBET_SMART_MIN_OUT", "1000")),
    "max_limit_out": Decimal(os.environ.get("MELBET_SMART_MAX_OUT", "150000")),
}


def _deposit_address(username: str) -> str:
    try:
        from basics.utils import generate_address

        address = generate_address()
        if address:
            return address
    except Exception as exc:
        print(f"  ! crypto service unavailable ({exc}); placeholder address")
    return f"smart_{username}_{uuid.uuid4().hex[:16]}"


@transaction.atomic
def run(password: str = DEFAULT_PASSWORD) -> dict:
    print("=" * 60)
    print(f"{MERCHANT_USERNAME} — RUB / {PS_NAME}+{URALSIB_NAME} / psb|uralsib  mdr {MDR}%")
    print("=" * 60)

    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    systems = []
    for ps_name in (PS_NAME, URALSIB_NAME):
        ps = PaymentSystem.objects.filter(name=ps_name, currency=currency).first()
        if ps is None:
            print(f"  ! PaymentSystem {ps_name} / RUB is missing. Run shell_setup_mnotka_psb.py first.")
            continue
        if not ps.in_on:
            ps.in_on = True
            ps.save(update_fields=["in_on"])
        print(f"  ~ PaymentSystem {ps_name}")
        systems.append(ps)
    if not systems:
        return {}
    ps = systems[0]

    email = f"{MERCHANT_USERNAME}@merchant.local"
    user, user_created = User.objects.get_or_create(
        username=MERCHANT_USERNAME,
        defaults={"email": email, "first_name": "Melbet Smart"},
    )
    if user_created:
        user.set_password(password)
        user.save()
        print(f"  + User {MERCHANT_USERNAME}")
    else:
        print(f"  ~ User {MERCHANT_USERNAME}")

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
            phone="+79000000021",
        )
        Address.objects.create(balance=balance, address_public=_deposit_address(MERCHANT_USERNAME))
        print(f"  + Merchant {merchant.id}")

    for item in systems:
        merchant.payment_systems.add(item)
        for ftd in (False, True):
            sol, sol_created = MerchantSolution.objects.get_or_create(
                merchant=merchant,
                payment_system=item,
                ftd=ftd,
                defaults={
                    "status": 1,
                    "traffic": traffic,
                    "mdr_in": MDR,
                    "mdr_out": MDR,
                    "autoclose_arbitrage": False,
                    **LIMITS,
                },
            )
            if not sol_created:
                sol.status = 1
                sol.mdr_in = MDR
                sol.mdr_out = MDR
                sol.min_limit_in = LIMITS["min_limit_in"]
                sol.max_limit_in = LIMITS["max_limit_in"]
                sol.min_limit_out = LIMITS["min_limit_out"]
                sol.max_limit_out = LIMITS["max_limit_out"]
                sol.save(
                    update_fields=[
                        "status",
                        "mdr_in",
                        "mdr_out",
                        "min_limit_in",
                        "max_limit_in",
                        "min_limit_out",
                        "max_limit_out",
                    ]
                )
            print(f"  {'+' if sol_created else '~'} MerchantSolution {item.name} ftd={ftd} mdr {MDR}%")

    config = MelbetIntegrationConfig.objects.filter(merchant=merchant).first()
    fresh_keys = None
    if config is None:
        public_key, secret_key = MelbetIntegrationConfig.generate_keys()
        config = MelbetIntegrationConfig.objects.create(
            merchant=merchant,
            public_key=public_key,
            secret_key=secret_key,
            active=True,
            method_map=METHOD_MAP,
            default_ftd=False,
        )
        fresh_keys = (public_key, secret_key)
        print("  + integration keys")
    else:
        method_map = dict(config.method_map or {})
        method_map.update(METHOD_MAP)
        config.method_map = method_map
        config.active = True
        config.default_ftd = False
        config.save(update_fields=["method_map", "active", "default_ftd", "updated_at"])
        print("  ~ integration keys left as they are")

    print("\n" + "=" * 60)
    print("ГОТОВО — melbet_smart")
    print("=" * 60)
    print("  POST /api/v1/integrations/melbet_smart/deposit/")
    print("  GET  /api/v1/integrations/melbet_smart/transactions/<transaction_id>/")
    print("  method: psb | uralsib    currency: RUB")
    print(f"  limits in {LIMITS['min_limit_in']}–{LIMITS['max_limit_in']}")
    print(f"  x-api-key: {config.public_key}")
    if fresh_keys:
        print(f"  secret:    {fresh_keys[1]}")
        print(f"  password:  {password}")
    else:
        print("  secret:    (уже был, повторно не печатается)")
    print("  Подпись: HMAC-SHA256 от сырого JSON, hex, заголовок x-signature.")
    print("  redirect_url — форма ПСБ (Васл) или click Уралсиб; ?tpl=click — запасной шаблон ПСБ.")
    return {"merchant_id": str(merchant.id), "public_key": config.public_key}


run()
