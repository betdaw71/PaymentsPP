from decimal import Decimal

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.exceptions import ValidationError

from basics.models import Balance
from merchant.models import Merchant
from payments.admin_bot import handle_command, parse_command, parse_melbet_prepaid, parse_merchant_withdraw
from trade.models import Transaction, TransactionType


class AdminBotParseTest(SimpleTestCase):
    def test_set_provider(self):
        cmd = parse_command("обнови баланс провайдера payplat1 на 1234.56")
        self.assertEqual(cmd["op"], "set")
        self.assertEqual(cmd["kind"], "trader")
        self.assertEqual(cmd["username"], "payplat1")
        self.assertEqual(cmd["amount"], Decimal("1234.56"))

    def test_cash(self):
        cmd = parse_command("касса")
        self.assertEqual(cmd["op"], "cash")

    def test_expense(self):
        cmd = parse_command("расход 40 хостинг")
        self.assertEqual(cmd["op"], "expense")
        self.assertEqual(cmd["amount"], Decimal("40.00"))
        self.assertEqual(cmd["comment"], "хостинг")

    def test_lookup(self):
        cmd = parse_command("/lookup 3f2a1c0e-1111-2222-3333-444455556666")
        self.assertEqual(cmd["op"], "lookup")
        self.assertIn("3f2a1c0e", cmd["query"])

    def test_lookup_without_id(self):
        self.assertEqual(parse_command("/lookup")["op"], "lookup_help")

    def test_topup(self):
        cmd = parse_command("пополни мерча mostbet 100 сетл")
        self.assertEqual(cmd["op"], "delta")
        self.assertEqual(cmd["kind"], "merchant")
        self.assertEqual(cmd["amount"], Decimal("100.00"))

    def test_melbet_prepaid_two_line(self):
        text = "melbet 456.14+4.5%=476,666\n476.6*2000=953 200"
        cmd = parse_command(text)
        self.assertEqual(cmd["op"], "melbet_prepaid")
        self.assertEqual(cmd["username"], "melbet")
        self.assertEqual(cmd["rate"], Decimal("476.6"))
        self.assertEqual(cmd["usdt"], Decimal("2000"))
        self.assertEqual(cmd["kzt"], Decimal("953200.00"))

    def test_melbet_prepaid_mismatch_raises(self):
        with self.assertRaises(ValueError):
            parse_melbet_prepaid("melbet\n476.6*2000=1")

    def test_aggrepay_withdraw_phrase(self):
        cmd = parse_command("заявка aggrepay на вывод на 4000")
        self.assertEqual(cmd["op"], "merchant_withdraw")
        self.assertEqual(cmd["username"], "aggrepay")
        self.assertEqual(cmd["amount"], Decimal("4000.00"))

    def test_withdraw_alt_phrase(self):
        cmd = parse_merchant_withdraw("вывод aggrepay 5000")
        self.assertEqual(cmd["op"], "merchant_withdraw")
        self.assertEqual(cmd["amount"], Decimal("5000.00"))

    def test_merchant_debit_phrase(self):
        cmd = parse_command("списать мерча brabus 730 списание")
        self.assertEqual(cmd["op"], "delta")
        self.assertEqual(cmd["kind"], "merchant")
        self.assertEqual(cmd["username"], "brabus")
        self.assertEqual(cmd["amount"], Decimal("-730.00"))


class AdminBotMerchantNegativeTest(TestCase):
    def setUp(self):
        Balance.objects.get_or_create(type=3, defaults={"amount": Decimal("0")})
        TransactionType.objects.get_or_create(name="Deposit")
        TransactionType.objects.get_or_create(name="Charge")
        user = User.objects.create_user(username="brabus", password="x")
        self.balance = Balance.objects.create(type=0, amount=Decimal("100"))
        Merchant.objects.create(user=user, balance=self.balance)

    def test_merchant_debit_can_go_negative(self):
        reply = handle_command(parse_command("списать мерча brabus 730 списание"))
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.amount, Decimal("-630.00"))
        self.assertIn("-630", reply)

    def test_merchant_set_can_go_negative(self):
        reply = handle_command(parse_command("обнови баланс мерча brabus на -730"))
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.amount, Decimal("-730.00"))
        self.assertIn("-730", reply)

    def test_regular_transfer_still_blocks_merchant_overdraft(self):
        chain = Balance.objects.get(type=3)
        with self.assertRaises(ValidationError):
            Transaction.create(
                self.balance,
                chain,
                value=Decimal("730"),
                _transaction_type=TransactionType.objects.get(name="Charge"),
                _comment="should fail",
            )
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.amount, Decimal("100"))
