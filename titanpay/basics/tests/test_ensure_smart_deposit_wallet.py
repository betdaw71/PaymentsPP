import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Language, Trader, TraderTeam
from basics.shell_ensure_smart_deposit_wallet import ADDR, run
from trade.models import Address, TransactionType, WatchedDepositWallet
from usermanagement.models import SupportMember


class EnsureSmartDepositWalletTests(TestCase):
    def setUp(self):
        self.language = Language.objects.create(name="Russian")
        self.team = TraderTeam.objects.create(name="Smart desk")
        self.other_team = TraderTeam.objects.create(name="Other desk")
        self.trader = self._trader("smartboss", self.team, boss=True)
        self.outsider = self._trader("outsider", self.other_team, boss=True)
        partner_user = User.objects.create_user(username="smart", password="x")
        self.partner = SupportMember.objects.create(
            user=partner_user,
            language=self.language,
            is_partner_admin=True,
        )
        self.partner.controlled_teams.add(self.team)
        Balance.objects.create(type=3, amount=Decimal("0"))
        TransactionType.objects.get_or_create(name="Deposit")

    def tearDown(self):
        for key in ("APPLY", "TRADER", "FORCE", "PARTNER", "ADDR"):
            os.environ.pop(key, None)

    def _trader(self, username, team, *, boss):
        user = User.objects.create_user(username=username, password="x")
        return Trader.objects.create(
            user=user,
            team=team,
            language=self.language,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("10.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=boss,
        )

    def test_dry_run_does_not_attach(self):
        run()
        self.assertFalse(WatchedDepositWallet.objects.filter(address_public=ADDR).exists())

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming", return_value=[])
    def test_apply_shows_wallet_in_partner_cash(self, _fetch):
        from basics.cash_register import iter_cash_wallet_targets

        os.environ["APPLY"] = "1"
        run()
        wallet = WatchedDepositWallet.objects.get(address_public=ADDR)
        self.assertTrue(wallet.enabled)
        self.assertEqual(wallet.trader_id, self.trader.id)
        self.assertTrue(
            Address.objects.filter(address_public=ADDR, balance=self.trader.balance_usdt).exists()
        )
        visible = [
            address
            for address, _label in iter_cash_wallet_targets(trader_team_ids=[self.team.id])
        ]
        self.assertIn(ADDR, visible)
        hidden = [
            address
            for address, _label in iter_cash_wallet_targets(trader_team_ids=[self.other_team.id])
        ]
        self.assertNotIn(ADDR, hidden)

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming", return_value=[])
    def test_apply_keeps_existing_wallet_enabled(self, _fetch):
        old = WatchedDepositWallet.objects.create(
            address_public="TOldSmartWallet1111111111111111111",
            trader=self.trader,
            enabled=True,
        )
        os.environ["APPLY"] = "1"
        run()
        old.refresh_from_db()
        self.assertTrue(old.enabled)
        self.assertTrue(
            WatchedDepositWallet.objects.filter(address_public=ADDR, trader=self.trader, enabled=True).exists()
        )

    def test_refuses_wallet_owned_outside_pool(self):
        WatchedDepositWallet.objects.create(
            address_public=ADDR,
            trader=self.outsider,
            enabled=True,
        )
        os.environ["APPLY"] = "1"
        with self.assertRaises(SystemExit):
            run()
        wallet = WatchedDepositWallet.objects.get(address_public=ADDR)
        self.assertEqual(wallet.trader_id, self.outsider.id)

    def test_refuses_ambiguous_bosses_without_trader(self):
        self._trader("smartboss2", self.team, boss=True)
        os.environ["APPLY"] = "1"
        with self.assertRaises(SystemExit):
            run()
        self.assertFalse(WatchedDepositWallet.objects.filter(address_public=ADDR).exists())

    @patch("trade.crypto_deposit_watch.fetch_trc20_incoming", return_value=[])
    def test_trader_env_selects_boss(self, _fetch):
        second = self._trader("smartboss2", self.team, boss=True)
        os.environ["APPLY"] = "1"
        os.environ["TRADER"] = "smartboss2"
        run()
        wallet = WatchedDepositWallet.objects.get(address_public=ADDR)
        self.assertEqual(wallet.trader_id, second.id)
