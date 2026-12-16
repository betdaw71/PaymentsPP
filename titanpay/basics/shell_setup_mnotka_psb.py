"""Трейдер mnotka + метод PSB (трансгран в таджикские банки).

Создаёт:
  - команду/трейдера mnotka, ставка 9.5%
  - кошелёк TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d
  - PaymentSystem PSB (RUB), каскад только mnotka
  - PaymentSystem Vasl Bank и Dushanbe City Bank (RUB) + группы
    (реквизиты card + phone — слоты, трейдер подставит живые)
  - группы C2C и SBP (phone) для того же трейдера
  - MerchantSolution + ExpressMethod rub-psb у мерчанта express

Не PiPay. Роутинг как у трансграна (SberRouting).

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_setup_mnotka_psb.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_setup_mnotka_psb.py

После APPLY=1 в .env:
  TEAM_CRYPTO_DEPOSIT_WALLETS=...,TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d:mnotka
  CASH_REGISTER_OWED_TO_TRADERS=...,mnotka
и перезапуск app/worker.
"""
from __future__ import annotations

import datetime
import os
import secrets
import string
import uuid
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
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
from basics.shell_merchant_solution import ensure_merchant_solution
from merchant.models import Merchant
from payments.models import RoutingCascade, RoutingCascadeSlot
from trade.models import Address, WatchedDepositWallet

APPLY = os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}

TRADER_USERNAME = os.environ.get("MNOTKA_USERNAME", "mnotka").strip() or "mnotka"
DEPOSIT_ADDRESS = (
    os.environ.get("MNOTKA_DEPOSIT_ADDRESS", "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d").strip()
    or "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"
)
TRADER_PASSWORD = os.environ.get("MNOTKA_PASSWORD", "").strip()
TEAM_NAME = os.environ.get("MNOTKA_TEAM_NAME", "mnotka").strip() or "mnotka"
TRADER_MDR = Decimal(os.environ.get("MNOTKA_MDR", "9.5") or "9.5")
# Express / MerchantSolution fee on PSB (above trader MDR).
EXPRESS_PSB_MDR = Decimal(os.environ.get("EXPRESS_PSB_MDR", "11") or "11")
EXPRESS_USERNAME = os.environ.get("EXPRESS_MERCHANT_USERNAME", "express").strip() or "express"

PSB_NAME = "PSB"
URALSIB_NAME = "Uralsib"
C2C_NAME = "C2C"
SBP_NAME = "SBP"
CLICK_SENDERS = (PSB_NAME, URALSIB_NAME)
BANKS = (
    {"bank_name": "Vasl Bank", "owner": "Vasl Bank recipient"},
    {"bank_name": "Dushanbe City Bank", "owner": "Dushanbe City recipient"},
)

PS_FIELDS = {
    "phone": {"regex": r"^.+$", "pattern": "phone"},
    "card_number": {"regex": r"^\d{13,19}$", "pattern": "card"},
    "owner": {"regex": r"^.+$", "pattern": "holder"},
    "bank": {"regex": r"^.+$", "pattern": "bank"},
}


def _password() -> str:
    if TRADER_PASSWORD:
        return TRADER_PASSWORD
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


def _digits(n: int) -> str:
    return str(uuid.uuid4().int % 10**n).zfill(n)


def _ensure_ps(currency: Currency, name: str, *, sbp_compatible: bool) -> PaymentSystem:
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
        "sbp_compatible": sbp_compatible,
        "required_fields": PS_FIELDS,
    }
    if ps is None:
        if not APPLY:
            print(f"  + PaymentSystem {name} (dry-run)")
            return PaymentSystem(name=name, currency=currency, **defaults)
        ps = PaymentSystem.objects.create(name=name, currency=currency, **defaults)
        print(f"  + PaymentSystem {name}")
        return ps
    # Do not flip shared C2C/SBP flags for the whole platform — only keep in_on.
    ps.in_on = True
    fields = ["in_on"]
    if name in CLICK_SENDERS and ps.sbp_compatible != sbp_compatible:
        ps.sbp_compatible = sbp_compatible
        fields.append("sbp_compatible")
    if not ps.required_fields:
        ps.required_fields = PS_FIELDS
        fields.append("required_fields")
    if APPLY:
        ps.save(update_fields=fields)
    print(f"  ~ PaymentSystem {name}")
    return ps


def _cleanup_orphan_groups(trader: Trader) -> None:
    """Groups with payment_system=NULL crash the trader PD list serializer."""
    orphans = PaymentDetailsGroup.objects.filter(trader=trader, payment_system__isnull=True)
    count = orphans.count()
    if not count:
        return
    if not APPLY:
        print(f"  ! orphan groups without PS: {count} (dry-run)")
        return
    orphans.update(status=2, in_active=False)
    print(f"  ~ archived {count} orphan group(s) without payment_system")


def _ensure_rate(team: TraderTeam, ps: PaymentSystem) -> None:
    if not APPLY or not getattr(ps, "pk", None) or not getattr(team, "pk", None):
        print(f"  ~ rate {ps.name} {TRADER_MDR}%")
        return
    rate, created = TraderTeamRates.objects.get_or_create(
        team=team,
        payment_system=ps,
        defaults={"mdr_in": TRADER_MDR, "mdr_out": TRADER_MDR},
    )
    rate.mdr_in = TRADER_MDR
    rate.mdr_out = TRADER_MDR
    rate.save(update_fields=["mdr_in", "mdr_out"])
    print(f"  {'+' if created else '~'} rate {ps.name} {TRADER_MDR}%")


def _ensure_group(
    trader: Trader,
    currency: Currency,
    ps: PaymentSystem,
    traffic: TrafficType,
    *,
    owner: str,
    work_type: str = "by_card",
) -> PaymentDetailsGroup | None:
    if not APPLY or not getattr(ps, "pk", None):
        print(f"  + group {ps.name} owner={owner} (dry-run)")
        return None
    group = PaymentDetailsGroup.objects.filter(
        trader=trader,
        payment_system=ps,
        currency=currency,
        owner=owner,
    ).first()
    fields = dict(
        owner=owner,
        status=1,
        amount=Decimal("999999999"),
        in_active=True,
        out_active=False,
        min_amount_in=Decimal("0"),
        max_amount_in=Decimal("999999999"),
        min_amount_out=Decimal("100"),
        max_amount_out=Decimal("5000000"),
        work_type=work_type,
        deposit_number_on=False,
        amount_diff=0,
        deal_interval_sec=0,
        limit_per_period=Decimal("999999999"),
        current_volume=0,
        auto_live=timezone.now(),
    )
    if group is None:
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=currency,
            payment_system=ps,
            **fields,
        )
        print(f"  + group {ps.name} / {owner}")
    else:
        for key, value in fields.items():
            setattr(group, key, value)
        group.save()
        print(f"  ~ group {ps.name} / {owner}")
    if not group.allowed_traffic.filter(pk=traffic.pk).exists():
        group.allowed_traffic.add(traffic)
    return group


def _ensure_bank_detail(group: PaymentDetailsGroup, bank_name: str, *, phone: bool) -> None:
    """Placeholder card (+ optional phone) so routing can pick the bank until live PD are added."""
    if group is None:
        kind = "phone+card" if phone else "card"
        print(f"    + detail {bank_name} {kind} (dry-run)")
        return
    existing = PaymentDetails.objects.filter(group=group, bank_name=bank_name, status=1).first()
    if existing is not None:
        print(f"    ~ detail {bank_name} id={existing.id}")
        return
    payload = {
        "status": 1,
        "amount": Decimal("999999999"),
        "card_number": _digits(16),
        "deposit_number": _digits(20),
        "bank_name": bank_name,
        "sberpay_enabled": False,
        "sbp_enabled": False,
        "phone": f"+992{_digits(9)}" if phone else None,
    }
    if not APPLY:
        print(f"    + detail {bank_name} card/phone placeholder (dry-run)")
        return
    PaymentDetails.objects.create(group=group, **payload)
    print(f"    + detail {bank_name} placeholder (replace with live requisites)")


def _ensure_psb_cascade(ps: PaymentSystem, trader: Trader) -> None:
    if not APPLY or not getattr(ps, "pk", None):
        print(f"  ~ cascade {ps.name}: only {TRADER_USERNAME} (dry-run)")
        return
    cascade, _ = RoutingCascade.objects.get_or_create(payment_system=ps, merchant=None)
    cascade.slots.all().delete()
    RoutingCascadeSlot.objects.create(cascade=cascade, trader=trader, position=0)
    print(f"  ~ cascade {ps.name}: only {trader.user.username}")


def _ensure_trader(language: Language, currency: Currency) -> tuple[Trader, str]:
    password = _password()
    user = User.objects.filter(username__iexact=TRADER_USERNAME).first()
    if user is None:
        if not APPLY:
            print(f"  + user {TRADER_USERNAME} (dry-run)")
            team = TraderTeam(name=TEAM_NAME, rate_in=TRADER_MDR, rate_out=TRADER_MDR)
            trader = Trader(user=User(username=TRADER_USERNAME), team=team, currency=currency, language=language)
            return trader, password
        user = User.objects.create_user(
            username=TRADER_USERNAME,
            email=f"{TRADER_USERNAME}@trader.local",
            password=password,
            first_name="mnotka",
            is_active=True,
        )
        print(f"  + user {TRADER_USERNAME}")
    else:
        if APPLY and TRADER_PASSWORD:
            user.set_password(password)
            user.save(update_fields=["password"])
        print(f"  ~ user {TRADER_USERNAME}")

    team = TraderTeam.objects.filter(name=TEAM_NAME).first()
    if team is None:
        if not APPLY:
            team = TraderTeam(name=TEAM_NAME, rate_in=TRADER_MDR, rate_out=TRADER_MDR)
        else:
            team = TraderTeam.objects.create(name=TEAM_NAME, rate_in=TRADER_MDR, rate_out=TRADER_MDR)
            print(f"  + team {TEAM_NAME}")
    else:
        team.rate_in = TRADER_MDR
        team.rate_out = TRADER_MDR
        if APPLY:
            team.save(update_fields=["rate_in", "rate_out"])
        print(f"  ~ team {TEAM_NAME} rate {TRADER_MDR}%")

    trader = Trader.objects.filter(user=user).first()
    if trader is None:
        if not APPLY:
            trader = Trader(user=user, team=team, currency=currency, language=language)
            return trader, password
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        trader = Trader.objects.create(
            user=user,
            language=language,
            telegram=TRADER_USERNAME,
            phone="+79000000901",
            boss=None,
            is_boss=True,
            team=team,
            balance_usdt=balance,
            frozen_balance_usdt=frozen,
            currency=currency,
            blocked=False,
            super_blocked=False,
            manual_mode=True,
            credit_limit=Decimal("50000"),
        )
        print(f"  + trader {TRADER_USERNAME}")
    else:
        trader.team = team
        trader.currency = currency
        trader.is_boss = True
        trader.manual_mode = True
        trader.blocked = False
        if APPLY:
            trader.save(update_fields=["team", "currency", "is_boss", "manual_mode", "blocked"])
        print(f"  ~ trader {TRADER_USERNAME}")

    if APPLY:
        Address.objects.update_or_create(
            address_public=DEPOSIT_ADDRESS,
            defaults={"balance": trader.balance_usdt},
        )
        WatchedDepositWallet.objects.update_or_create(
            address_public=DEPOSIT_ADDRESS,
            defaults={"trader": trader, "enabled": True},
        )
        print(f"  ~ wallet {DEPOSIT_ADDRESS}")
        from usermanagement.models import SupportMember
        from usermanagement.scope import sees_all

        for member in SupportMember.objects.filter(is_head=True).select_related("user"):
            if not sees_all(member):
                continue
            member.controlled_teams.add(team)
            print(f"  + team on head {member.user.username}")
    else:
        print(f"  ~ wallet {DEPOSIT_ADDRESS} (dry-run)")
    return trader, password


def _wire_express(ps: PaymentSystem, *, code: str) -> None:
    from payments.integrations.express.models import ExpressIntegrationConfig, ExpressMethod

    merchant = Merchant.objects.filter(user__username=EXPRESS_USERNAME).first()
    if merchant is None:
        print(f"  ! merchant {EXPRESS_USERNAME} missing — run shell_setup_express.py first")
        return
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    limits = {
        "min_limit_in": Decimal("1000"),
        "max_limit_in": Decimal("150000"),
        "min_limit_out": Decimal("1000"),
        "max_limit_out": Decimal("150000"),
    }
    if APPLY and getattr(ps, "pk", None):
        ensure_merchant_solution(
            merchant,
            ps,
            traffic,
            overwrite_limits=True,
            overwrite_mdr=True,
            limits=limits,
            mdr_in=EXPRESS_PSB_MDR,
            mdr_out=EXPRESS_PSB_MDR,
        )
        print(f"  ~ Express MerchantSolution {ps.name} {EXPRESS_PSB_MDR}%")
    else:
        print(f"  ~ Express MerchantSolution {ps.name} {EXPRESS_PSB_MDR}% (dry-run)")

    config = ExpressIntegrationConfig.objects.filter(merchant=merchant).first()
    if config is None:
        print("  ! ExpressIntegrationConfig missing — run shell_setup_express.py")
        return
    usdt_rate = Decimal("100")
    try:
        from payments.grx_client import fetch_rapira_usdt_rub

        live = fetch_rapira_usdt_rub()
        if live is not None and live > 0:
            usdt_rate = live
    except Exception:
        pass
    row = {
        "currency": "RUB",
        "kind": ExpressMethod.KIND_TRANSGRAN,
        "payment_system_name": ps.name,
        "cross_border_currency": "TJS",
        "min_amount": Decimal("1000"),
        "max_amount": Decimal("150000"),
        "total_fee": EXPRESS_PSB_MDR,
        "usdt_rate": usdt_rate,
        "receipt_required": False,
        "active": True,
    }
    if not APPLY:
        print(f"  + ExpressMethod {code} fee {EXPRESS_PSB_MDR}% (dry-run)")
        return
    method, made = ExpressMethod.objects.update_or_create(
        config=config,
        code=code,
        defaults=row,
    )
    print(f"  {'+' if made else '~'} ExpressMethod {method.code} fee {method.total_fee}%")


def run() -> None:
    print("=" * 60)
    print(f"mnotka / PSB setup APPLY={int(APPLY)}")
    print(f"trader={TRADER_USERNAME} mdr={TRADER_MDR}% wallet={DEPOSIT_ADDRESS}")
    print(f"banks={[b['bank_name'] for b in BANKS]} + C2C + SBP(phone)")
    print(f"cascade {PSB_NAME}/{URALSIB_NAME}: only {TRADER_USERNAME}")
    print("=" * 60)
    language, _ = Language.objects.get_or_create(name="English")
    traffic, _ = TrafficType.objects.get_or_create(name="Standard", defaults={"risk_level": 0})
    currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})

    with transaction.atomic():
        trader, password = _ensure_trader(language, currency)
        if getattr(trader, "pk", None):
            _cleanup_orphan_groups(trader)
        # PSB + Tajik bank PS (Vasl / Dushanbe) as separate PaymentSystems so they
        # appear in the trader create dropdown. sbp_compatible=False — out of SBP.
        psb = _ensure_ps(currency, PSB_NAME, sbp_compatible=False)
        uralsib = _ensure_ps(currency, URALSIB_NAME, sbp_compatible=False)
        c2c = _ensure_ps(currency, C2C_NAME, sbp_compatible=False)
        sbp = _ensure_ps(currency, SBP_NAME, sbp_compatible=True)
        bank_ps_list = [
            _ensure_ps(currency, bank["bank_name"], sbp_compatible=False)
            for bank in BANKS
        ]

        for ps in (psb, uralsib, c2c, sbp, *bank_ps_list):
            if getattr(trader, "team", None) is not None:
                _ensure_rate(trader.team, ps)

        # One group per Tajik bank PS — card + phone slots (routing expands PSB → these).
        for bank, bank_ps in zip(BANKS, bank_ps_list):
            group = _ensure_group(
                trader,
                currency,
                bank_ps,
                traffic,
                owner=bank["owner"],
                work_type="by_card",
            )
            _ensure_bank_detail(group, bank["bank_name"], phone=True)

        # Local C2C (card) and SBP (phone) groups for the same trader.
        c2c_group = _ensure_group(
            trader,
            currency,
            c2c,
            traffic,
            owner=f"{TRADER_USERNAME} C2C",
            work_type="by_card",
        )
        if c2c_group is not None and APPLY and not PaymentDetails.objects.filter(group=c2c_group, status=1).exists():
            PaymentDetails.objects.create(
                group=c2c_group,
                status=1,
                amount=Decimal("999999999"),
                card_number=_digits(16),
                deposit_number=_digits(20),
                bank_name="C2C",
                sberpay_enabled=False,
                sbp_enabled=False,
            )
            print("    + C2C placeholder detail")
        elif not APPLY:
            print("    + C2C placeholder detail (dry-run)")

        sbp_group = _ensure_group(
            trader,
            currency,
            sbp,
            traffic,
            owner=f"{TRADER_USERNAME} SBP",
            work_type="by_card",
        )
        if sbp_group is not None and APPLY and not PaymentDetails.objects.filter(group=sbp_group, status=1).exists():
            PaymentDetails.objects.create(
                group=sbp_group,
                status=1,
                amount=Decimal("999999999"),
                phone=f"+79{_digits(9)}",
                deposit_number=_digits(20),
                bank_name="SBP",
                sberpay_enabled=False,
                sbp_enabled=True,
                card_number=None,
            )
            print("    + SBP phone placeholder detail")
        elif not APPLY:
            print("    + SBP phone placeholder detail (dry-run)")

        _ensure_psb_cascade(psb, trader)
        _ensure_psb_cascade(uralsib, trader)
        _wire_express(psb, code="rub-psb")
        _wire_express(uralsib, code="rub-uralsib")

    print("\nDone." if APPLY else "\nDry run. Re-run with APPLY=1.")
    if APPLY:
        print(f"  login     : {TRADER_USERNAME}")
        print(f"  password  : {password}")
        print(f"  wallet    : {DEPOSIT_ADDRESS}")
        print("  .env add  :")
        print(f"    TEAM_CRYPTO_DEPOSIT_WALLETS=...,{DEPOSIT_ADDRESS}:{TRADER_USERNAME}")
        print(f"    CASH_REGISTER_OWED_TO_TRADERS=...,{TRADER_USERNAME}")
        print("  Express   : payment_settings=rub-psb → PSB / TJS")
        print("  Express   : payment_settings=rub-uralsib → Uralsib / TJS")
        print(f"  Express MDR PSB/Uralsib {EXPRESS_PSB_MDR}%, trader MDR {TRADER_MDR}%")
        print("  Replace placeholder cards/phones with live Vasl / Dushanbe requisites.")


run()
