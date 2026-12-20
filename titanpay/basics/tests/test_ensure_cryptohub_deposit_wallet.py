import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Trader, TraderTeam
from basics.shell_ensure_cryptohub_deposit_wallet import NEW_ADDR, OLD_ADDR, run
from trade.crypto_deposit_watch import parse_wallet_map
from trade.models import Address, TransactionType, WatchedDepositWallet


class EnsureCryptohubDepositWalletTests(TestCase):
    def setUp(self):
        team = TraderTeam.objects.create(name="cryptohub", insurance_deposit=Decimal("300.00"))
        user = User.objects.create_user(username="cryptohub", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("200.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
        )
        Balance.objects.create(type=3, amount=Decimal("0"))
        TransactionType.objects.get_or_create(name="Deposit")
        self.old = WatchedDepositWallet.objects.create(
            address_public=OLD_ADDR,
            trader=self.trader,
            enabled=True,
        )
        Address.objects.create(address_public=OLD_ADDR, balance=self.trader.balance_usdt)

    def tearDown(self):
        os.environ.pop("APPLY", None)

    def test_default_map_uses_new_cryptohub_wallet(self):
        rows = {addr: name for addr, name in parse_wallet_map()}
        self.assertEqual(rows.get(NEW_ADDR), "cryptohub")
        self.assertNotEqual(rows.get(OLD_ADDR), "cryptohub")

    def test_dry_run_does_not_switch_wallet(self):
        os.environ.pop("APPLY", None)
        run()
        self.old.refresh_from_db()
        self.assertTrue(self.old.enabled)
        self.assertFalse(WatchedDepositWallet.objects.filter(address_public=NEW_ADDR).exists())
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("200.00"))

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming", return_value=[])
    def test_apply_binds_new_wallet_and_disables_old(self, _fetch):
        os.environ["APPLY"] = "1"
        run()
        self.old.refresh_from_db()
        new = WatchedDepositWallet.objects.get(address_public=NEW_ADDR)
        self.assertFalse(self.old.enabled)
        self.assertTrue(new.enabled)
        self.assertEqual(new.trader_id, self.trader.id)
        self.assertTrue(
            Address.objects.filter(address_public=NEW_ADDR, balance=self.trader.balance_usdt).exists()
        )
        self.assertFalse(
            Address.objects.filter(address_public=OLD_ADDR, balance=self.trader.balance_usdt).exists()
        )
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("200.00"))
        self.trader.team.refresh_from_db()
        self.assertEqual(self.trader.team.insurance_deposit, Decimal("300.00"))
