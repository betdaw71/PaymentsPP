"""
Django shell: PiPay methods and merchants galaxycoin, gram, express.

  MTS, VTB, SberBank  -> Brazil (BRL), shop 11.2%
  TBank               -> Uzbekistan (UZS), shop 9%
  Ozon                -> TJS m2ontjs, UZS m2onuzs, Vietnam ozonsbp, shop 11.2%
  merchants           -> 14% on every method
  express             -> also wired via shell_setup_express (Ozon/TBank API codes)

The shop trader is the first cascade slot. The USDT/RUB rate is the first red
row of the Rapira book.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_pipay.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_pipay.py

Before live traffic set PIPAY_API_TOKEN, PIPAY_SECRET, PIPAY_MERCHANT_ID.
"""
from __future__ import annotations

import datetime
import os
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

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
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.models import APIKeys, RoutingCascade, RoutingCascadeSlot
from merchant.models import MerchantSolution
from payments.grx_client import fetch_rapira_usdt_rub, rapira_book_url
from payments.pipay_client import MERCHANT_MDR, TRADER_MDR, pipay_callback_url, pipay_trader_username
from trade.models import Address

PS_NAMES = tuple(TRADER_MDR)
FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
    "payment_form_url": {"regex": r"^https?://.+$", "pattern": "url"},
}


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


TRADER_USER = pipay_trader_username()
TRADER_PASSWORD = os.environ.get("PIPAY_TRADER_PASSWORD", "PipayShop_2026!")

MERCHANTS = (
    {
        "username": "galaxycoin",
        "password": os.environ.get("GALAXYCOIN_PASSWORD", "Galaxycoin_2026!"),
        "phone": "+79000000221",
    },
    {
        "username": "gram",
        "password": os.environ.get("GRAM_PASSWORD", "Gram_2026!"),
        "phone": "+79000000222",
    },
    {
        "username": "express",
        "password": os.environ.get("EXPRESS_MERCHANT_PASSWORD", "Express_Merchant_2026!"),
        "phone": "+79000000002",
        # Express contract rates (not the default 14% PiPay merchant MDR).
        "mdr_by_ps": {
            "TBank": Decimal("11.5"),
            "Ozon": Decimal("13"),
        },
    },
)


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def ensure_ps(currency: Currency, name: str) -> PaymentSystem:
    ps = PaymentSystem.objects.filter(name=name, currency=currency).first()
    defaults = {
        "usdt_exchange_rate": Decimal("100"),
        "expired_time_in": datetime.timedelta(minutes=15),
        "arbitrage_time_in": datetime.timedelta(minutes=30),
        "auto_close_amount": Decimal("-1"),
        "expired_time_out": datetime.timedelta(minutes=15),
        "confirm_time_out": datetime.timedelta(minutes=15),
        "constrain_time_out": datetime.timedelta(hours=4),
        "in_on": True,
        "out_on": False,
        "sbp_compatible": True,
        "required_fields": FIELDS,
    }
    if ps is None:
        ps = PaymentSystem.objects.create(name=name, currency=currency, **defaults)
        print(f"  + PaymentSystem {name}")
        return ps
    ps.in_on = True
    ps.required_fields = FIELDS
    ps.save(update_fields=["in_on", "required_fields"])
    print(f"  ~ PaymentSystem {name}")
    return ps


def ensure_trader(language: Language, currency: Currency) -> Trader:
    from usermanagement.models import SupportMember
    from usermanagement.scope import sees_all

    user, created = User.objects.get_or_create(
        username=TRADER_USER,
        defaults={"email": f"{TRADER_USER}@psp.local", "first_name": "PiPay"},
    )
    if user.first_name in {"", "Transgran"}:
        user.first_name = "PiPay"
    user.set_password(TRADER_PASSWORD)
    user.save(update_fields=["password", "first_name"])
    print(f"  {'+' if created else '~'} user {TRADER_USER}")
    team_mdr = max(TRADER_MDR.values())
    team = TraderTeam.objects.filter(name="PiPay").first() or TraderTeam.objects.filter(name="Transgran shop").first()
    if team is None:
        team = TraderTeam.objects.create(name="PiPay", rate_in=team_mdr, rate_out=team_mdr)
        print("  + team PiPay")
    elif team.name != "PiPay":
        team.name = "PiPay"
        team.save(update_fields=["name"])
        print("  ~ team Transgran shop -> PiPay")
    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            language=language,
            currency=currency,
            is_boss=True,
            blocked=False,
            manual_mode=True,
            credit_limit=Decimal("50000"),
        )
        print(f"  + trader {TRADER_USER}")
    else:
        trader.team = team
        trader.currency = currency
        trader.is_boss = True
        trader.manual_mode = True
        trader.blocked = False
        trader.save(update_fields=["team", "currency", "is_boss", "manual_mode", "blocked"])
        print(f"  ~ trader {TRADER_USER}")
    for member in SupportMember.objects.filter(is_head=True).select_related("user"):
        if not sees_all(member):
            continue
        member.controlled_teams.add(team)
        print(f"  + team on head {member.user.username}")
    print(f"  login {TRADER_USER} password {TRADER_PASSWORD} team {team.name}")
    return trader


def ensure_group(trader: Trader, currency: Currency, ps: PaymentSystem, traffic: TrafficType) -> None:
    group = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps, currency=currency).first()
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            owner=f"PiPay {ps.name}",
            trader=trader,
            currency=currency,
            payment_system=ps,
            status=1,
            amount=Decimal("999999999"),
            in_active=True,
            out_active=False,
            min_amount_out=Decimal("100"),
            max_amount_out=Decimal("5000000"),
            work_type="by_card",
            deposit_number_on=False,
            amount_diff=0,
            deal_interval_sec=0,
            limit_per_period=Decimal("999999999"),
            current_volume=0,
            min_amount_in=0,
            auto_live=timezone.now(),
        )
        print(f"  + group {ps.name}")
    else:
        group.status = 1
        group.in_active = True
        group.owner = f"PiPay {ps.name}"
        group.save(update_fields=["status", "in_active", "owner"])
        print(f"  ~ group {ps.name}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    if not PaymentDetails.objects.filter(group=group, status=1).exists():
        PaymentDetails.objects.create(
            group=group,
            status=1,
            amount=Decimal("999999999"),
            card_number=_digits(16),
            deposit_number=_digits(20),
            bank_name=ps.name,
            sberpay_enabled=False,
            sbp_enabled=False,
        )


def ensure_first_slot(ps: PaymentSystem, trader: Trader) -> None:
    cascade, _ = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=None)
    existing = list(cascade.slots.order_by("position"))
    kept = []
    seen_traders = {trader.id}
    seen_teams = set()
    for slot in existing:
        if slot.trader_id:
            if slot.trader_id in seen_traders:
                continue
            seen_traders.add(slot.trader_id)
            kept.append((slot.trader_id, None))
        elif slot.team_id and slot.team_id not in seen_teams:
            seen_teams.add(slot.team_id)
            kept.append((None, slot.team_id))
    extra = (
        PaymentDetailsGroup.objects.filter(payment_system=ps, status=1, in_active=True)
        .exclude(trader_id__in=seen_traders)
        .values_list("trader_id", flat=True)
        .distinct()
    )
    for trader_id in extra:
        if trader_id and trader_id not in seen_traders:
            seen_traders.add(trader_id)
            kept.append((trader_id, None))
    cascade.slots.all().delete()
    RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
    for index, (trader_id, team_id) in enumerate(kept, start=1):
        RoutingCascadeSlot.objects.create(
            cascade=cascade,
            trader_id=trader_id,
            team_id=team_id,
            position=index,
        )
    print(f"  ~ cascade {ps.name}: shop first, then {len(kept)} more")


def ensure_merchant(spec: dict, language: Language, traffic: TrafficType, systems: list[PaymentSystem]) -> None:
    user, created = User.objects.get_or_create(
        username=spec["username"],
        defaults={"email": f"{spec['username']}@merchant.local", "first_name": spec["username"]},
    )
    user.set_password(spec["password"])
    user.save(update_fields=["password"])
    print(f"  {'+' if created else '~'} merchant user {spec['username']}")
    if hasattr(user, "merchant"):
        merchant = user.merchant
    else:
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
            telegram=f"@{spec['username']}",
            phone=spec["phone"],
        )
        Address.objects.create(balance=balance, address_public=f"{spec['username']}_{uuid.uuid4().hex[:16]}")
    limits = {
        "min_limit_in": Decimal("100"),
        "max_limit_in": Decimal("300000"),
        "min_limit_out": Decimal("100"),
        "max_limit_out": Decimal("300000"),
    }
    mdr_by_ps = {str(k): Decimal(str(v)) for k, v in (spec.get("mdr_by_ps") or {}).items()}
    default_mdr = Decimal(str(spec.get("mdr", MERCHANT_MDR)))
    for ps in systems:
        merchant.payment_systems.add(ps)
        rate = mdr_by_ps.get(ps.name, default_mdr)
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=limits,
            mdr_in=rate,
            mdr_out=rate,
        )
    if not mdr_by_ps:
        MerchantSolution.objects.filter(merchant=merchant, status=1).update(
            mdr_in=default_mdr,
            mdr_out=default_mdr,
        )
    else:
        for ps in systems:
            rate = mdr_by_ps.get(ps.name, default_mdr)
            MerchantSolution.objects.filter(merchant=merchant, payment_system=ps, status=1).update(
                mdr_in=rate,
                mdr_out=rate,
            )
    api_key = merchant.api_keys.filter(active=True).order_by("-created_at").first() if hasattr(merchant, "api_keys") else None
    if api_key is None:
        api_key = APIKeys.create(merchant=merchant)
        Token.objects.filter(user=user).delete()
        token = Token.objects.create(user=user)
    else:
        token, _ = Token.objects.get_or_create(user=user)
    print(f"  --- {spec['username']} ---")
    print(f"  login:       {spec['username']}")
    print(f"  password:    {spec['password']}")
    print(f"  API token:   {token.key}")
    print(f"  private key: {api_key.private_key}")
    print(f"  methods:     {', '.join(ps.name for ps in systems)}")
    if mdr_by_ps:
        print(f"  mdr:         { {name: str(rate) for name, rate in mdr_by_ps.items()} } (else {default_mdr}%)")
    else:
        print(f"  mdr:         {default_mdr}%")


def run() -> None:
    print("=" * 60)
    print(f"PiPay setup APPLY={int(_apply())}")
    print(f"methods {', '.join(PS_NAMES)}")
    print(f"shop mdr { {name: str(value) for name, value in TRADER_MDR.items()} }")
    print(f"merchant mdr {MERCHANT_MDR}% on every method")
    print(f"rate book {rapira_book_url()} symbol=USDT/RUB ask.items[0] (fallback ABCEX USDTRUB ask[0])")
    print(f"callback {pipay_callback_url()}")
    print("=" * 60)
    if not _apply():
        for spec in MERCHANTS:
            print(f"  merchant {spec['username']}")
        print("Dry run. Re-run with APPLY=1.")
        return
    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
    with transaction.atomic():
        trader = ensure_trader(language, currency)
        systems = []
        for name in PS_NAMES:
            ps = ensure_ps(currency, name)
            systems.append(ps)
            shop_mdr = TRADER_MDR[name]
            rate, _ = TraderTeamRates.objects.get_or_create(
                team=trader.team,
                payment_system=ps,
                defaults={"mdr_in": shop_mdr, "mdr_out": shop_mdr},
            )
            rate.mdr_in = shop_mdr
            rate.mdr_out = shop_mdr
            rate.xe_markup = None
            rate.save(update_fields=["mdr_in", "mdr_out", "xe_markup"])
            rapira = fetch_rapira_usdt_rub()
            if rapira is not None:
                ps.update_rate(rapira)
                print(f"  ~ {name} shop {shop_mdr}% rate {rapira}")
            else:
                print(f"  ~ {name} shop {shop_mdr}% rate unchanged")
            ensure_group(trader, currency, ps, traffic)
            ensure_first_slot(ps, trader)
        for spec in MERCHANTS:
            ensure_merchant(spec, language, traffic, systems)
    print("Done.")
    print("Set PIPAY_API_TOKEN, PIPAY_SECRET and PIPAY_MERCHANT_ID, then rebuild app.")
    print("Geos: MTS/VTB/SberBank BRL, TBank UZS, Ozon TJS/UZS/VND.")


run()
