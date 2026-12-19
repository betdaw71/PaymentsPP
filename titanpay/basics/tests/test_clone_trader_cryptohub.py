import os

os.environ["CRYPTOHUB_IMPORT"] = "1"

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
    TraderTeamRates,
)
from basics.shell_clone_trader_cryptohub import DEPOSIT_ADDRESS, MDR, XE_MARKUP, run
from trade.models import Address, WatchedDepositWallet


class CloneCryptohubTest(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        kzt = Currency.objects.create(name="Tenge", symbol="KZT")
        rub = Currency.objects.create(name="Ruble", symbol="RUB")
        c2c = PaymentSystem.objects.create(name="C2CKZT", currency=kzt, required_fields={})
        sbp = PaymentSystem.objects.create(name="SBP", currency=rub, required_fields={})
        team = TraderTeam.objects.create(name="resdfe", rate_in=Decimal("4"), rate_out=Decimal("4"))
        user = User.objects.create_user(username="resdfe", password="x")
        balance = Balance.objects.create(type=0, amount=Decimal("10"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        Trader.objects.create(
            user=user,
            team=team,
            language=language,
            currency=kzt,
            balance_usdt=balance,
            frozen_balance_usdt=frozen,
            is_boss=True,
        )
        TraderTeamRates.objects.create(team=team, payment_system=c2c, mdr_in=Decimal("4"), mdr_out=Decimal("4"))
        TraderTeamRates.objects.create(team=team, payment_system=sbp, mdr_in=Decimal("9"), mdr_out=Decimal("9"))

    def test_apply_copies_methods_at_two_percent_and_xe_plus_one(self):
        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ["APPLY"] = "0"
        trader = Trader.objects.select_related("team", "balance_usdt").get(user__username="cryptohub")
        self.assertTrue(trader.manual_mode)
        self.assertEqual(trader.team.rate_in, MDR)
        self.assertEqual(trader.team.rate_out, MDR)
        rates = {
            row.payment_system.name: row
            for row in TraderTeamRates.objects.filter(team=trader.team).select_related("payment_system")
        }
        self.assertEqual(set(rates), {"C2CKZT", "SBP"})
        for row in rates.values():
            self.assertEqual(row.mdr_in, Decimal("2"))
            self.assertEqual(row.mdr_out, Decimal("2"))
            self.assertEqual(row.xe_markup, XE_MARKUP)
        wallet = WatchedDepositWallet.objects.get(address_public=DEPOSIT_ADDRESS)
        self.assertEqual(wallet.trader_id, trader.id)
        self.assertTrue(wallet.enabled)
        self.assertTrue(Address.objects.filter(address_public=DEPOSIT_ADDRESS, balance=trader.balance_usdt).exists())
        groups = {
            row.payment_system.name: row
            for row in PaymentDetailsGroup.objects.filter(trader=trader).select_related("payment_system")
        }
        self.assertEqual(set(groups), {"C2CKZT", "SBP"})
        for row in groups.values():
            self.assertEqual(row.status, 7)
            self.assertTrue(row.in_active)

    def test_apply_moves_wallet_off_another_trader(self):
        other_user = User.objects.create_user(username="mnotka", password="x")
        other_balance = Balance.objects.create(type=0, amount=Decimal("0"))
        other = Trader.objects.create(
            user=other_user,
            team=TraderTeam.objects.create(name="mnotka"),
            balance_usdt=other_balance,
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
        )
        WatchedDepositWallet.objects.create(address_public=DEPOSIT_ADDRESS, trader=other, enabled=True)
        Address.objects.create(address_public=DEPOSIT_ADDRESS, balance=other_balance)
        os.environ["APPLY"] = "1"
        try:
            run()
        finally:
            os.environ["APPLY"] = "0"
        trader = Trader.objects.get(user__username="cryptohub")
        wallet = WatchedDepositWallet.objects.get(address_public=DEPOSIT_ADDRESS)
        self.assertEqual(wallet.trader_id, trader.id)
        self.assertTrue(Address.objects.filter(address_public=DEPOSIT_ADDRESS, balance=trader.balance_usdt).exists())
