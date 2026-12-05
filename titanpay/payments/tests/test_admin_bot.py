from decimal import Decimal

from django.test import SimpleTestCase

from payments.admin_bot import parse_command, parse_melbet_prepaid, parse_merchant_withdraw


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
