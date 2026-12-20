import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from basics.models import Balance, Trader, TraderTeam
from basics.shell_fix_cryptohub_incorrect_deposits import KEEP_AMOUNT, KEEP_TX, OLD_ADDR, run
from trade.models import CryptoDepositCredit, TransactionType, WatchedDepositWallet


class FixCryptohubIncorrectDepositsTests(TestCase):
    def setUp(self):
        TransactionType.objects.get_or_create(name="Charge")
        TransactionType.objects.get_or_create(name="Deposit")
        self.chain = Balance.objects.create(type=3, amount=Decimal("0"))
        team = TraderTeam.objects.create(name="cryptohub", insurance_deposit=Decimal("300.00"))
        user = User.objects.create_user(username="cryptohub", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("1850.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
            is_boss=True,
        )
        self.wallet = WatchedDepositWallet.objects.create(
            address_public=OLD_ADDR,
            trader=self.trader,
            enabled=False,
        )
        CryptoDepositCredit.objects.create(
            wallet=self.wallet,
            tx_id=KEEP_TX,
            amount=KEEP_AMOUNT,
            credited=True,
            note="credited",
            block_at=timezone.now(),
        )
        CryptoDepositCredit.objects.create(
            wallet=self.wallet,
            tx_id="bad-tx-1650",
            amount=Decimal("1650.00"),
            credited=True,
            note="credited",
            block_at=timezone.now(),
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)

    def test_dry_run_keeps_balances(self):
        os.environ.pop("APPLY", None)
        run()
        self.trader.balance_usdt.refresh_from_db()
        self.trader.team.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("1850.00"))
        self.assertEqual(self.trader.team.insurance_deposit, Decimal("300.00"))
        self.assertTrue(CryptoDepositCredit.objects.get(tx_id="bad-tx-1650").credited)

    def test_apply_reverses_only_incorrect_credit(self):
        os.environ["APPLY"] = "1"
        run()
        self.trader.balance_usdt.refresh_from_db()
        self.trader.team.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("200.00"))
        self.assertEqual(self.trader.team.insurance_deposit, Decimal("300.00"))
        keep = CryptoDepositCredit.objects.get(tx_id=KEEP_TX)
        bad = CryptoDepositCredit.objects.get(tx_id="bad-tx-1650")
        self.assertTrue(keep.credited)
        self.assertFalse(bad.credited)
        self.assertEqual(bad.note, "reversed incorrect")

    def test_apply_refuses_when_working_too_low(self):
        self.trader.balance_usdt.amount = Decimal("100.00")
        self.trader.balance_usdt.save(update_fields=["amount"])
        os.environ["APPLY"] = "1"
        with self.assertRaises(SystemExit):
            run()
        self.trader.balance_usdt.refresh_from_db()
        self.assertEqual(self.trader.balance_usdt.amount, Decimal("100.00"))
        self.assertTrue(CryptoDepositCredit.objects.get(tx_id="bad-tx-1650").credited)
