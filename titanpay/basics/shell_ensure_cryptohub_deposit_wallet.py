"""Привязать новый TRC-20 кошелёк cryptohub для будущих пополнений.

Новый адрес: TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ
Старый TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d больше не зачисляет cryptohub.
История $500 / страховые $300 остаётся на старом кошельке и этим скриптом не трогается.
watch_from=now: входящие до APPLY не зачисляются.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_ensure_cryptohub_deposit_wallet.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_ensure_cryptohub_deposit_wallet.py

После APPLY=1 в .env заменить cryptohub-адрес и перезапустить app+worker:
  TEAM_CRYPTO_DEPOSIT_WALLETS=...,TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ:cryptohub
  CASH_REGISTER_EXTRA_WALLETS=TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d
  CASH_REGISTER_OWED_TO_TRADERS=resdfe,resdfe1,cryptohub,mnotka
Уберите TS5…:cryptohub из TEAM_CRYPTO_DEPOSIT_WALLETS.
"""
from __future__ import annotations

import os

from django.conf import settings
from django.utils import timezone

from basics.models import Trader
from trade.crypto_deposit_watch import (
    attach_watched_deposit_wallet,
    deposit_address_for_trader,
    ensure_watched_wallets_from_settings,
    poll_watched_crypto_deposits,
)
from trade.models import Address, CryptoDepositCredit, WatchedDepositWallet

USERNAME = "cryptohub"
NEW_ADDR = "TMYS4wiNKHf8UKzXT3zxXWzDJbubbsYFxZ"
OLD_ADDR = "TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _print_wallet(label: str, address: str) -> None:
    wallet = (
        WatchedDepositWallet.objects.filter(address_public=address)
        .select_related("trader__user")
        .first()
    )
    if wallet is None:
        print(f"{label} {address}: row missing")
        return
    owner = wallet.trader.user.username if wallet.trader_id and wallet.trader.user_id else "?"
    credits = CryptoDepositCredit.objects.filter(wallet=wallet, credited=True).count()
    print(
        f"{label} {address}: enabled={wallet.enabled} trader={owner} "
        f"watch_from={wallet.watch_from} last_polled={wallet.last_polled_at} "
        f"credited={credits}"
    )


def run() -> None:
    apply = _apply()
    print("=" * 60)
    print(f"cryptohub deposit wallet APPLY={int(apply)}")
    print("=" * 60)
    print("TEAM_CRYPTO_DEPOSIT_WALLETS =", getattr(settings, "TEAM_CRYPTO_DEPOSIT_WALLETS", ""))
    print("CASH_REGISTER_EXTRA_WALLETS =", getattr(settings, "CASH_REGISTER_EXTRA_WALLETS", ""))
    print("CASH_REGISTER_OWED_TO_TRADERS =", getattr(settings, "CASH_REGISTER_OWED_TO_TRADERS", ""))

    trader = (
        Trader.objects.filter(user__username__iexact=USERNAME)
        .select_related("user", "balance_usdt", "frozen_balance_usdt", "team")
        .first()
    )
    if trader is None:
        raise SystemExit(f"ERROR: trader {USERNAME} not found")
    if trader.balance_usdt_id is None:
        raise SystemExit(f"ERROR: trader {USERNAME} has no USDT balance")

    insurance = trader.team.insurance_deposit if trader.team_id else None
    frozen = trader.frozen_balance_usdt.amount if trader.frozen_balance_usdt_id else None
    print(
        f"{USERNAME} working={trader.balance_usdt.amount} frozen={frozen} "
        f"insurance={insurance} lk={deposit_address_for_trader(trader)}"
    )
    _print_wallet("old", OLD_ADDR)
    _print_wallet("new", NEW_ADDR)

    if not apply:
        print("DRY-RUN — APPLY=1 чтобы привязать TMYS… и отключить TS5…")
        print(f"  .env: TEAM_CRYPTO_DEPOSIT_WALLETS=...,{NEW_ADDR}:{USERNAME}")
        print(f"  .env: уберите {OLD_ADDR}:{USERNAME}")
        print(f"  .env: CASH_REGISTER_EXTRA_WALLETS={OLD_ADDR}")
        print("  история TS5 не зачисляется повторно (watch_from=now)")
        print("DONE")
        return

    created_from_env = ensure_watched_wallets_from_settings()
    print(f"ensure_watched_wallets created={created_from_env}")

    wallet, created = attach_watched_deposit_wallet(NEW_ADDR, trader, disable_others=True)
    print(f"  {'+' if created else '~'} watched {NEW_ADDR} → {USERNAME}")
    if wallet.last_polled_at is None:
        wallet.watch_from = timezone.now()
        wallet.enabled = True
        wallet.save(update_fields=["watch_from", "enabled"])
        print(f"  watch_from={wallet.watch_from} (skip historical)")

    old = WatchedDepositWallet.objects.filter(address_public=OLD_ADDR).first()
    if old is not None and old.enabled:
        old.enabled = False
        old.save(update_fields=["enabled"])
        print(f"  ~ disabled old wallet {OLD_ADDR}")
    elif old is not None:
        print(f"  ~ old wallet already disabled {OLD_ADDR}")

    Address.objects.filter(address_public=OLD_ADDR, balance=trader.balance_usdt).delete()

    stats = poll_watched_crypto_deposits()
    print("poll:", stats)

    # poll() снова читает .env: если там ещё TS5, гасим его повторно.
    old = WatchedDepositWallet.objects.filter(address_public=OLD_ADDR).first()
    if old is not None and old.enabled:
        old.enabled = False
        old.save(update_fields=["enabled"])
        print(f"  ~ disabled old wallet after poll {OLD_ADDR}")
    Address.objects.filter(address_public=OLD_ADDR, balance=trader.balance_usdt).delete()
    WatchedDepositWallet.objects.filter(address_public=NEW_ADDR, trader=trader).update(enabled=True)

    trader.balance_usdt.refresh_from_db()
    print(f"{USERNAME} working now={trader.balance_usdt.amount}")
    print(f"lk deposit_address={deposit_address_for_trader(trader)}")
    _print_wallet("old", OLD_ADDR)
    _print_wallet("new", NEW_ADDR)
    print("Replace TS5…:cryptohub with TMYS…:cryptohub in .env, then restart app+worker.")
    print("DONE")


if not str(__name__).startswith("basics."):
    run()
