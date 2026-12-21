"""Привязать TRC-20 кошелёк к пулу партнёр-админа Smart.

Касса партнёра показывает только включённые WatchedDepositWallet трейдеров
из его controlled_teams. Адрес должен висеть на таком трейдере.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_ensure_smart_deposit_wallet.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_ensure_smart_deposit_wallet.py

Если в пуле несколько старших трейдеров:
  docker compose exec -T -e APPLY=1 -e TRADER=<логин> app python manage.py shell \\
    < titanpay/basics/shell_ensure_smart_deposit_wallet.py

Чужой кошелёк переносится только с FORCE=1.
"""
from __future__ import annotations

import os

from django.conf import settings

from basics.models import Trader
from trade.crypto_deposit_watch import (
    attach_watched_deposit_wallet,
    deposit_address_for_trader,
    parse_wallet_map,
    poll_watched_crypto_deposits,
)
from trade.models import WatchedDepositWallet
from usermanagement.models import SupportMember

ADDR = (os.environ.get("ADDR") or "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV").strip()
PARTNER = (os.environ.get("PARTNER") or "smart").strip() or "smart"


def _flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def _partner():
    member = (
        SupportMember.objects.filter(user__username__iexact=PARTNER, is_partner_admin=True)
        .select_related("user")
        .first()
    )
    if member is None:
        raise SystemExit(f"ERROR: партнёр-админ {PARTNER} не найден")
    return member


def _pool_traders(member):
    team_ids = list(member.controlled_teams.values_list("id", flat=True))
    return list(
        Trader.objects.filter(team_id__in=team_ids)
        .select_related("user", "balance_usdt", "team")
        .order_by("user__username")
    )


def _choose_trader(traders: list) -> Trader:
    wanted = (os.environ.get("TRADER") or "").strip()
    if wanted:
        for trader in traders:
            if trader.user_id and trader.user.username.lower() == wanted.lower():
                return trader
        raise SystemExit(
            f"ERROR: трейдер {wanted} не входит в пул партнёра {PARTNER}"
        )

    bosses = [trader for trader in traders if trader.is_boss]
    candidates = bosses or traders
    if len(candidates) == 1:
        return candidates[0]
    names = ", ".join(
        trader.user.username for trader in candidates if trader.user_id
    ) or "нет"
    raise SystemExit(
        "ERROR: укажите TRADER=<логин>. Кандидаты в пуле: " + names
    )


def _print_pool(member, traders) -> None:
    teams = list(member.controlled_teams.values_list("name", flat=True))
    print(f"partner={member.user.username} teams={teams or 'нет'}")
    if not traders:
        print("traders: нет")
        return
    for trader in traders:
        username = trader.user.username if trader.user_id else "?"
        team = trader.team.name if trader.team_id else None
        print(
            f"trader {username} boss={int(bool(trader.is_boss))} team={team} "
            f"lk={deposit_address_for_trader(trader) or '-'}"
        )


def _wallet_owner(address: str):
    return (
        WatchedDepositWallet.objects.filter(address_public=address)
        .select_related("trader__user", "trader__team")
        .first()
    )


def run() -> None:
    apply = _flag("APPLY")
    force = _flag("FORCE")
    print("=" * 60)
    print(f"smart deposit wallet APPLY={int(apply)} ADDR={ADDR}")
    print("=" * 60)
    print("TEAM_CRYPTO_DEPOSIT_WALLETS =", getattr(settings, "TEAM_CRYPTO_DEPOSIT_WALLETS", ""))
    print(
        "CASH_REGISTER_INCLUDE_TRADER_WALLETS =",
        getattr(settings, "CASH_REGISTER_INCLUDE_TRADER_WALLETS", ""),
    )

    if not ADDR.startswith("T") or len(ADDR) != 34:
        raise SystemExit(f"ERROR: адрес {ADDR} не похож на TRC-20")

    member = _partner()
    traders = _pool_traders(member)
    _print_pool(member, traders)

    mapped = {address: username for address, username in parse_wallet_map()}
    if ADDR in mapped:
        print(f"env map {ADDR}:{mapped[ADDR]}")

    existing = _wallet_owner(ADDR)
    if existing is not None:
        owner = existing.trader.user.username if existing.trader_id and existing.trader.user_id else "?"
        team = existing.trader.team.name if existing.trader_id and existing.trader.team_id else None
        print(
            f"wallet now enabled={existing.enabled} trader={owner} team={team}"
        )
    else:
        print(f"wallet row missing for {ADDR}")

    if not member.controlled_teams.exists():
        raise SystemExit(
            f"ERROR: у партнёра {PARTNER} нет команд в пуле — кошелёк в кассе не появится"
        )
    if not traders:
        raise SystemExit(f"ERROR: в командах партнёра {PARTNER} нет трейдеров")

    trader = _choose_trader(traders)
    if trader.balance_usdt_id is None:
        raise SystemExit(f"ERROR: у трейдера {trader.user.username} нет USDT-баланса")
    if trader.team_id is None:
        raise SystemExit(f"ERROR: у трейдера {trader.user.username} нет команды")

    pool_ids = {row.id for row in traders}
    if existing is not None and existing.trader_id not in pool_ids and not force:
        owner = existing.trader.user.username if existing.trader.user_id else "?"
        raise SystemExit(
            f"ERROR: {ADDR} уже привязан к {owner} вне пула {PARTNER}. "
            "Повтор с FORCE=1 перенесёт кошелёк."
        )

    print(f"target trader={trader.user.username} team={trader.team.name}")

    if not apply:
        print("DRY-RUN — APPLY=1 чтобы привязать кошелёк к пулу партнёра")
        print(f"  .env: TEAM_CRYPTO_DEPOSIT_WALLETS=...,{ADDR}:{trader.user.username}")
        print("DONE")
        return

    wallet, created = attach_watched_deposit_wallet(ADDR, trader, disable_others=False)
    print(f"  {'+' if created else '~'} watched {ADDR} → {trader.user.username}")

    try:
        stats = poll_watched_crypto_deposits()
        print("poll:", stats)
    except Exception as exc:
        print(f"poll skipped: {exc}")

    from basics.cash_register import iter_cash_wallet_targets

    team_ids = list(member.controlled_teams.values_list("id", flat=True))
    visible = [address for address, _label in iter_cash_wallet_targets(trader_team_ids=team_ids)]
    print(f"lk deposit_address={deposit_address_for_trader(trader)}")
    print(f"partner cash wallets={visible}")
    if ADDR not in visible:
        raise SystemExit(
            "ERROR: кошелёк привязан, но касса партнёра его не показывает. "
            "Проверьте CASH_REGISTER_INCLUDE_TRADER_WALLETS и команду трейдера."
        )
    print(f"После рестарта app+worker оставьте в .env: {ADDR}:{trader.user.username}")
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
