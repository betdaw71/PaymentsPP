"""TronGrid-watched team wallet deposits → trader balance_usdt."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from basics.models import Balance, Currency, Language, Trader, TraderTeam
from trade.crypto_deposit_watch import (
    attach_watched_deposit_wallet,
    credit_incoming_for_wallet,
    deposit_address_for_trader,
    fetch_trc20_incoming,
    parse_wallet_map,
)
from trade.models import Address, CryptoDepositCredit, TransactionType, WatchedDepositWallet


class CryptoDepositWatchTest(TestCase):
    def setUp(self):
        Language.objects.create(name="Russian")
        TransactionType.objects.get_or_create(name="Deposit")
        Balance.objects.create(type=3, amount=Decimal("0"))
        self.kzt = Currency.objects.create(name="Tenge CDW", symbol="CDW")
        team = TraderTeam.objects.create(name="cdw-team")
        user = User.objects.create_user(username="resdfe", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=self.kzt,
            is_boss=True,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("10.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        self.wallet = WatchedDepositWallet.objects.create(
            address_public="TTr5G2wrtchVEF4DfMRbNZZeZppHxyyWyL",
            trader=self.trader,
            enabled=True,
            watch_from=timezone.now() - timedelta(minutes=5),
        )

    def test_parse_wallet_map(self):
        rows = parse_wallet_map("TTr5G2wrtchVEF4DfMRbNZZeZppHxyyWyL:resdfe, other:xx")
        self.assertEqual(rows[0][1], "resdfe")

    def test_deposit_address_prefers_watched(self):
        self.assertEqual(
            deposit_address_for_trader(self.trader),
            "TTr5G2wrtchVEF4DfMRbNZZeZppHxyyWyL",
        )

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming")
    def test_credits_new_transfer(self, fetch):
        ts = int((timezone.now() - timedelta(minutes=1)).timestamp() * 1000)
        fetch.return_value = [
            {
                "transaction_id": "abc123txid",
                "to": self.wallet.address_public,
                "from": "TFromSomewhere",
                "value": "1500000",
                "block_timestamp": ts,
                "token_info": {"decimals": 6},
            }
        ]
        stats = credit_incoming_for_wallet(self.wallet)
        self.assertEqual(stats["credited"], 1)
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("11.50"))
        self.assertTrue(CryptoDepositCredit.objects.filter(tx_id="abc123txid", credited=True).exists())

        # idempotent
        stats2 = credit_incoming_for_wallet(self.wallet)
        self.assertEqual(stats2["credited"], 0)
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("11.50"))

    @patch("time.sleep", return_value=None)
    @patch("requests.get")
    def test_fetch_retries_on_429(self, get, _sleep):
        ok = type("R", (), {})()
        ok.status_code = 200
        ok.headers = {}
        ok.json = lambda: {"data": [{"transaction_id": "x"}]}
        ok.raise_for_status = lambda: None

        limited = type("R", (), {})()
        limited.status_code = 429
        limited.headers = {"Retry-After": "1"}

        get.side_effect = [limited, ok]
        rows = fetch_trc20_incoming("TJtxY4nnixqBGMf1PMqFokH8HirHxH7eXC")
        self.assertEqual(len(rows), 1)
        self.assertEqual(get.call_count, 2)

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming")
    def test_skips_before_watch_from(self, fetch):
        old_ts = int((timezone.now() - timedelta(hours=2)).timestamp() * 1000)
        fetch.return_value = [
            {
                "transaction_id": "oldtx",
                "to": self.wallet.address_public,
                "from": "TFrom",
                "value": "5000000",
                "block_timestamp": old_ts,
                "token_info": {"decimals": 6},
            }
        ]
        self.wallet.watch_from = timezone.now() - timedelta(minutes=10)
        self.wallet.save(update_fields=["watch_from"])
        stats = credit_incoming_for_wallet(self.wallet)
        self.assertEqual(stats["credited"], 0)
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("10.00"))


class MnotkaDepositWalletTest(TestCase):
    ADDR = "THEAF4gYJupTEP8qe4y6bUrmesiD2qt3kL"

    def setUp(self):
        Language.objects.create(name="English")
        TransactionType.objects.get_or_create(name="Deposit")
        Balance.objects.create(type=3, amount=Decimal("0"))
        kzt = Currency.objects.create(name="Tenge MNK", symbol="MNK")
        team = TraderTeam.objects.create(name="mnotka")
        user = User.objects.create_user(username="mnotka", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=kzt,
            is_boss=True,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("5.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def test_default_map_includes_mnotka(self):
        rows = {addr: name for addr, name in parse_wallet_map()}
        self.assertEqual(rows.get(self.ADDR), "mnotka")

    def test_attach_moves_wallet_and_credits(self):
        old = WatchedDepositWallet.objects.create(
            address_public="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d",
            trader=self.trader,
            enabled=True,
        )
        wallet, created = attach_watched_deposit_wallet(self.ADDR, self.trader, disable_others=True)
        self.assertTrue(created)
        old.refresh_from_db()
        self.assertFalse(old.enabled)
        self.assertTrue(wallet.enabled)
        self.assertEqual(wallet.trader_id, self.trader.id)
        self.assertEqual(deposit_address_for_trader(self.trader), self.ADDR)
        self.assertTrue(
            Address.objects.filter(address_public=self.ADDR, balance=self.trader.balance_usdt).exists()
        )
        wallet.watch_from = timezone.now() - timedelta(minutes=5)
        wallet.save(update_fields=["watch_from"])

        ts = int((timezone.now() - timedelta(minutes=1)).timestamp() * 1000)
        with patch("trade.crypto_deposit_watch.fetch_trc20_incoming") as fetch:
            fetch.return_value = [
                {
                    "transaction_id": "mnotka-tx-1",
                    "to": self.ADDR,
                    "from": "TFrom",
                    "value": "2500000",
                    "block_timestamp": ts,
                    "token_info": {"decimals": 6},
                }
            ]
            stats = credit_incoming_for_wallet(wallet)
        self.assertEqual(stats["credited"], 1)
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("7.50"))
