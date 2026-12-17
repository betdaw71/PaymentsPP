"""Привязать TRC-20 кошелёк mnotka и один раз прогнать watcher.

Адрес: THEAF4gYJupTEP8qe4y6bUrmesiD2qt3kL
Как у resdfe: входящий USDT через TronGrid → Deposit на balance_usdt.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_ensure_mnotka_deposit_wallet.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_ensure_mnotka_deposit_wallet.py

После APPLY=1 в .env (и rebuild/restart app+worker):
  TEAM_CRYPTO_DEPOSIT_WALLETS=...,THEAF4gYJupTEP8qe4y6bUrmesiD2qt3kL:mnotka
  CASH_REGISTER_OWED_TO_TRADERS=resdfe,resdfe1,cryptohub,mnotka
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
from trade.models import CryptoDepositCredit, WatchedDepositWallet

APPLY = (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes"}
USERNAME = (os.environ.get("TRADER") or "mnotka").strip() or "mnotka"
ADDR = (os.environ.get("ADDR") or "THEAF4gYJupTEP8qe4y6bUrmesiD2qt3kL").strip()

print("TEAM_CRYPTO_DEPOSIT_WALLETS =", getattr(settings, "TEAM_CRYPTO_DEPOSIT_WALLETS", ""))
print("CASH_REGISTER_OWED_TO_TRADERS =", getattr(settings, "CASH_REGISTER_OWED_TO_TRADERS", ""))
created_from_env = ensure_watched_wallets_from_settings()
print(f"ensure_watched_wallets created={created_from_env}")

trader = (
    Trader.objects.filter(user__username__iexact=USERNAME)
    .select_related("user", "balance_usdt", "team")
    .first()
)
if trader is None:
    raise SystemExit(f"ERROR: trader {USERNAME} not found")
if trader.balance_usdt_id is None:
    raise SystemExit(f"ERROR: trader {USERNAME} has no USDT balance")

print(
    f"{USERNAME} balance={trader.balance_usdt.amount} "
    f"team={trader.team.name if trader.team_id else None} "
    f"deposit_address={deposit_address_for_trader(trader)}"
)

if APPLY:
    wallet, created = attach_watched_deposit_wallet(ADDR, trader, disable_others=True)
    print(f"  {'+' if created else '~'} watched {ADDR} → {USERNAME}")
    if wallet.last_polled_at is None:
        wallet.watch_from = timezone.now()
        wallet.save(update_fields=["watch_from"])
        print(f"  watch_from={wallet.watch_from} (skip historical)")
    stats = poll_watched_crypto_deposits()
    print("poll:", stats)
    trader.balance_usdt.refresh_from_db()
    print(f"{USERNAME} balance now={trader.balance_usdt.amount}")
    print(f"lk deposit_address={deposit_address_for_trader(trader)}")
else:
    wallet = (
        WatchedDepositWallet.objects.filter(address_public=ADDR)
        .select_related("trader__user")
        .first()
    )
    if wallet:
        print(
            f"wallet enabled={wallet.enabled} watch_from={wallet.watch_from} "
            f"last_polled={wallet.last_polled_at} trader={wallet.trader.user.username}"
        )
        print(f"credits logged: {CryptoDepositCredit.objects.filter(wallet=wallet).count()}")
    else:
        print(f"wallet row missing — APPLY=1 to attach {ADDR} → {USERNAME}")
    print("DRY-RUN — APPLY=1 чтобы привязать кошелёк и poll новых входящих")
    print(f"  .env: TEAM_CRYPTO_DEPOSIT_WALLETS=...,{ADDR}:{USERNAME}")
    print("  .env: CASH_REGISTER_OWED_TO_TRADERS=resdfe,resdfe1,cryptohub,mnotka")

print("DONE")
