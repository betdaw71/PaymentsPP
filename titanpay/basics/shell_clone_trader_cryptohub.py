"""Трейдер cryptohub: те же платёжные системы, что у resdfe, ставка 2%, курс xe+1.

Кошелёк пополнения TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ пишется в WatchedDepositWallet.
Карты и телефоны resdfe не копируются.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_clone_trader_cryptohub.py
  docker compose exec -T -e APPLY=1 app python manage.py shell < titanpay/basics/shell_clone_trader_cryptohub.py

На сервере в .env уберите этот адрес из CASH_REGISTER_EXTRA_WALLETS и допишите:
  PSP_XE_MARKUP_BY_TRADER=…,"cryptohub":"1.01"
  CASH_REGISTER_OWED_TO_TRADERS=resdfe,resdfe1,cryptohub
  TEAM_CRYPTO_DEPOSIT_WALLETS=…,TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ:cryptohub
Затем: docker compose up -d app
"""
from __future__ import annotations

import os
import secrets
import string
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from rest_framework.authtoken.models import Token

from basics.models import Balance, PaymentDetailsGroup, PaymentSystem, Trader, TraderTeam, TraderTeamRates
from sms.models import TraderDevice
from trade.models import Address, WatchedDepositWallet
from usermanagement.models import SupportMember
from usermanagement.scope import sees_all

SOURCE_USERNAME = "resdfe"
TARGET_USERNAME = "cryptohub"
DEPOSIT_ADDRESS = "TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ"
OLD_DEPOSIT_ADDRESS = "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"
MDR = Decimal("2")
XE_MARKUP = Decimal("1.01")


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _source() -> Trader:
    trader = (
        Trader.objects.select_related("user", "team", "team__teamlead", "team__teamlead__user", "language", "currency")
        .filter(user__username__iexact=SOURCE_USERNAME)
        .first()
    )
    if trader is None or trader.team_id is None:
        raise SystemExit(f"Trader {SOURCE_USERNAME} with a team was not found")
    return trader


def _payment_systems(src: Trader) -> list[PaymentSystem]:
    ids = set(
        TraderTeamRates.objects.filter(team=src.team).values_list("payment_system_id", flat=True)
    )
    ids |= set(
        PaymentDetailsGroup.objects.filter(trader=src)
        .exclude(payment_system__isnull=True)
        .values_list("payment_system_id", flat=True)
    )
    ids.discard(None)
    return list(PaymentSystem.objects.filter(id__in=ids).select_related("currency").order_by("name"))


def _print_plan(src: Trader, systems: list[PaymentSystem]) -> None:
    print(f"source {src.user.username} team {src.team.name}")
    print(f"target {TARGET_USERNAME} mdr {MDR}% xe+1 ({XE_MARKUP})")
    print(f"wallet {DEPOSIT_ADDRESS}")
    if not systems:
        print("  ! resdfe has no payment systems")
    for ps in systems:
        cur = ps.currency.symbol if ps.currency_id else "?"
        print(f"  method {ps.name} {cur}")


def _ensure_wallet(trader: Trader) -> None:
    from merchant.models import Merchant

    watched = WatchedDepositWallet.objects.filter(address_public=DEPOSIT_ADDRESS).select_related("trader__user").first()
    if watched is None:
        WatchedDepositWallet.objects.create(
            address_public=DEPOSIT_ADDRESS,
            trader=trader,
            enabled=True,
            watch_from=timezone.now(),
        )
        print("  + watched deposit wallet", flush=True)
    else:
        previous = watched.trader.user.username if watched.trader_id and watched.trader.user_id else ""
        watched.trader = trader
        watched.enabled = True
        watched.save(update_fields=["trader", "enabled"])
        if previous and previous != trader.user.username:
            print(f"  ~ watched deposit wallet moved from {previous}", flush=True)
        else:
            print("  ~ watched deposit wallet", flush=True)

    WatchedDepositWallet.objects.filter(trader=trader, enabled=True).exclude(
        address_public=DEPOSIT_ADDRESS
    ).update(enabled=False)
    old = WatchedDepositWallet.objects.filter(address_public=OLD_DEPOSIT_ADDRESS).first()
    if old is not None and old.enabled:
        old.enabled = False
        old.save(update_fields=["enabled"])
        print("  ~ disabled old cryptohub wallet", flush=True)

    row = Address.objects.filter(address_public=DEPOSIT_ADDRESS).first()
    if row is None:
        Address.objects.create(address_public=DEPOSIT_ADDRESS, balance=trader.balance_usdt)
        print("  + cabinet deposit address", flush=True)
        return
    if row.balance_id == trader.balance_usdt_id:
        print("  ~ cabinet deposit address", flush=True)
        return
    merchant = Merchant.objects.filter(balance_id=row.balance_id).first()
    if merchant is not None and merchant.user_id:
        raise SystemExit(f"Deposit address is on merchant {merchant.user.username}")
    row.balance = trader.balance_usdt
    row.save(update_fields=["balance"])
    print("  ~ cabinet deposit address moved onto cryptohub", flush=True)


def _ensure_rates(team: TraderTeam, systems: list[PaymentSystem]) -> None:
    for ps in systems:
        rate, made = TraderTeamRates.objects.get_or_create(
            team=team,
            payment_system=ps,
            defaults={"mdr_in": MDR, "mdr_out": MDR, "xe_markup": XE_MARKUP},
        )
        if not made:
            rate.mdr_in = MDR
            rate.mdr_out = MDR
            rate.xe_markup = XE_MARKUP
            rate.save(update_fields=["mdr_in", "mdr_out", "xe_markup"])
        mark = "+" if made else "~"
        cur = ps.currency.symbol if ps.currency_id else "?"
        print(f"  {mark} {ps.name} {cur} mdr {MDR}% xe {XE_MARKUP}")


def _ensure_setup_groups(trader: Trader, systems: list[PaymentSystem]) -> None:
    """Пустые группы status=setup — без них команда не видна в пуле каскадов."""
    for ps in systems:
        existing = PaymentDetailsGroup.objects.filter(trader=trader, payment_system=ps).first()
        if existing is not None:
            print(f"  ~ group {ps.name} id={existing.id} status={existing.status}")
            continue
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            payment_system=ps,
            currency=ps.currency,
            status=7,
            in_active=True,
            out_active=True,
            owner=TARGET_USERNAME,
            work_type="by_card",
        )
        cur = ps.currency.symbol if ps.currency_id else "?"
        print(f"  + group {ps.name} {cur} setup id={group.id}")


def _share_team(src_team: TraderTeam, team: TraderTeam) -> None:
    members = SupportMember.objects.filter(controlled_teams=src_team).select_related("user")
    for member in members:
        member.controlled_teams.add(team)
        print(f"  + visible to {member.user.username}")
    for member in SupportMember.objects.filter(is_head=True).select_related("user"):
        if not sees_all(member):
            continue
        member.controlled_teams.add(team)
        print(f"  + head {member.user.username}")


def run() -> None:
    src = _source()
    systems = _payment_systems(src)
    print("=" * 60)
    print(f"cryptohub APPLY={int(_apply())}")
    print("=" * 60)
    _print_plan(src, systems)
    if not _apply():
        print("Dry run. Re-run with APPLY=1.")
        return
    if not systems:
        raise SystemExit("Nothing to copy")

    password = None
    with transaction.atomic():
        team = TraderTeam.objects.filter(name=TARGET_USERNAME).first()
        if team is None:
            team = TraderTeam.objects.create(
                name=TARGET_USERNAME,
                rate_in=MDR,
                rate_out=MDR,
                teamlead=src.team.teamlead,
                teamlead_percentage=src.team.teamlead_percentage,
                insurance_deposit=Decimal("0"),
            )
            print(f"  + team {team.name}")
        else:
            team.rate_in = MDR
            team.rate_out = MDR
            team.save(update_fields=["rate_in", "rate_out"])
            print(f"  ~ team {team.name}")

        user = User.objects.filter(username__iexact=TARGET_USERNAME).first()
        if user is None:
            password = _password()
            user = User.objects.create_user(
                username=TARGET_USERNAME,
                email=f"{TARGET_USERNAME}@psp.local",
                password=password,
                first_name="Cryptohub",
                is_active=True,
            )
            print("  + user cryptohub")
        trader = Trader.objects.filter(user=user).select_related("balance_usdt").first()
        if trader is None:
            balance = Balance.objects.create(type=0, amount=Decimal("0"))
            frozen = Balance.objects.create(type=1, amount=Decimal("0"))
            trader = Trader.objects.create(
                user=user,
                language=src.language,
                telegram=TARGET_USERNAME,
                phone=src.phone,
                boss=None,
                is_boss=True,
                team=team,
                balance_usdt=balance,
                frozen_balance_usdt=frozen,
                currency=src.currency,
                blocked=False,
                super_blocked=False,
                # Ручная команда без SMS: иначе cron гасит группы по auto_live (~2 мин).
                manual_mode=True,
            )
            print("  + trader cryptohub")
        else:
            trader.team = team
            trader.is_boss = True
            trader.blocked = False
            trader.currency = src.currency
            trader.manual_mode = True
            trader.save(update_fields=["team", "is_boss", "blocked", "currency", "manual_mode"])
            print("  ~ trader cryptohub")

        sms_username = f"sms{TARGET_USERNAME}"
        if not TraderDevice.objects.filter(trader=trader).exists():
            sms_password = (password or _password()) + "sms"
            sms_user, sms_created = User.objects.get_or_create(
                username=sms_username,
                defaults={"email": f"{sms_username}@psp.local", "first_name": "Cryptohub"},
            )
            if sms_created:
                sms_user.set_password(sms_password)
                sms_user.save()
            TraderDevice.objects.create(user=sms_user, trader=trader)
            Token.objects.get_or_create(user=sms_user)
            print(f"  + sms {sms_username}")

        _ensure_rates(team, systems)
        _ensure_setup_groups(trader, systems)
        _ensure_wallet(trader)
        _share_team(src.team, team)

    print("\ncryptohub")
    print(f"  login {TARGET_USERNAME}")
    if password:
        print(f"  password {password}")
    else:
        print("  password left as it is")
    print(f"  mdr {MDR}%  xe+1 ({XE_MARKUP})")
    print(f"  deposit {DEPOSIT_ADDRESS}")
    print("  requisites are not copied")
    print(f"Keep {OLD_DEPOSIT_ADDRESS} in CASH_REGISTER_EXTRA_WALLETS; do not watch it for cryptohub.")
    print("Restart app after TEAM_CRYPTO_DEPOSIT_WALLETS is updated.")


if os.environ.get("CRYPTOHUB_IMPORT") != "1":
    run()
