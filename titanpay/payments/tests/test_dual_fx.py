from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from payments.dual_fx import (
    expose_usd_amount,
    quote_dual_fx,
    rub_recalculation_rate,
)
from payments.merchant_deal_quote import apply_deal_quote, deal_quote_fields
from payments.psp_payin import psp_order_usd_ledger_amount


class _PS:
    def __init__(self, rate, name="C2CKZT", symbol="KZT"):
        self._rate = Decimal(str(rate))
        self.name = name
        self.currency = SimpleNamespace(symbol=symbol)

    def get_rate(self):
        return self._rate


def _trader(username):
    return SimpleNamespace(user=SimpleNamespace(username=username))


@override_settings(
    XE_KZT_MARKUP="1.05",
    XE_KZT_MARKUP_BY_PS="{}",
    PSP_XE_MARKUP_BY_TRADER=(
        '{"payplat1":"1.05","patriot1":"1.03","gipay1":"1.04","visionx1":"1.03",'
        '"layerone1":"1.02","prochub1":"1.02","nexus1":"1.04","plutus1":"1.03",'
        '"resdfe":"1.04"}'
    ),
)
class DualFxQuoteTest(SimpleTestCase):
    def test_gipay_psp_rate_is_xe_plus_4_vs_merchant_plus_5(self):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("gipay1"))
        self.assertEqual(quote.merchant_markup, Decimal("1.05"))
        self.assertEqual(quote.psp_markup, Decimal("1.04"))
        self.assertGreater(quote.merchant_rate, quote.psp_rate)
        self.assertGreater(quote.psp_usd, quote.merchant_usd)
        self.assertEqual(quote.merchant_usd, Decimal("10.00"))

    def test_resdfe_live_trader_is_xe_plus_4(self):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("resdfe"))
        self.assertEqual(quote.psp_markup, Decimal("1.04"))
        self.assertGreater(quote.merchant_rate, quote.psp_rate)
        self.assertGreater(quote.psp_usd, quote.merchant_usd)

    @override_settings(XE_KZT_MARKUP_BY_MERCHANT={"pandapay": "1.04", "aggrepay": "1.04"})
    def test_aggrepay_c2c_and_transgran_are_xe_plus_4(self):
        from basics.utils import xe_kzt_markup_for_merchant

        self.assertEqual(xe_kzt_markup_for_merchant("aggrepay", "C2C"), Decimal("1.04"))
        self.assertEqual(xe_kzt_markup_for_merchant("aggrepay", "C2CKZT"), Decimal("1.04"))
        c2c = _PS("525", name="C2C")
        merchant = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        quote = quote_dual_fx(
            amount=Decimal("5200"),
            payment_system=c2c,
            trader=_trader("astrum_local_kzt"),
            merchant=merchant,
        )
        self.assertEqual(quote.merchant_markup, Decimal("1.04"))
        self.assertEqual(quote.merchant_rate, Decimal("520.000"))

    def test_solution_xe_markup_overrides_merchant_map(self):
        ps = _PS("525", name="C2CKZT")
        merchant = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        solution = SimpleNamespace(xe_markup=Decimal("1.03"))
        quote = quote_dual_fx(
            amount=Decimal("5150"),
            payment_system=ps,
            trader=_trader("astrum_kzt"),
            merchant=merchant,
            solution=solution,
        )
        self.assertEqual(quote.merchant_markup, Decimal("1.03"))
        self.assertEqual(quote.merchant_rate, Decimal("515.000"))

    @override_settings(XE_KZT_MARKUP_BY_MERCHANT={"pandapay": "1.04"})
    def test_pandapay_merchant_xe_plus_4_rescales_from_stored_ps_rate(self):
        # PS stores xe+5 (=525); pandapay contract xe+4 → merchant_rate=520
        ps = _PS("525")
        merchant = SimpleNamespace(user=SimpleNamespace(username="pandapay"))
        quote = quote_dual_fx(
            amount=Decimal("5200"),
            payment_system=ps,
            trader=_trader("patriot1"),
            merchant=merchant,
        )
        self.assertEqual(quote.merchant_markup, Decimal("1.04"))
        self.assertEqual(quote.merchant_rate, Decimal("520.000"))
        self.assertEqual(quote.psp_markup, Decimal("1.03"))
        self.assertGreater(quote.merchant_rate, quote.psp_rate)
        self.assertEqual(quote.merchant_usd, Decimal("10.00"))

    @patch("payments.dual_fx._team_rate_xe_markup", return_value=Decimal("1.02"))
    def test_team_rate_xe_markup_overrides_provider_map(self, _mock):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("gipay1"))
        self.assertEqual(quote.psp_markup, Decimal("1.02"))
        self.assertEqual(quote.merchant_markup, Decimal("1.05"))

    @patch("basics.models.TraderTeamRates.objects")
    def test_team_rate_row_overrides_username_map(self, objects):
        objects.filter.return_value.values_list.return_value.first.return_value = Decimal("1.03")
        ps = _PS("525")
        ps.id = "ps-1"
        trader = SimpleNamespace(
            team=SimpleNamespace(id="team-1"),
            user=SimpleNamespace(username="gipay1"),
        )
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=trader)
        self.assertEqual(quote.psp_markup, Decimal("1.03"))
        objects.filter.assert_called_once_with(team_id="team-1", payment_system_id="ps-1")

    def test_patriot_is_xe_plus_3(self):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("patriot1"))
        self.assertEqual(quote.psp_markup, Decimal("1.03"))
        self.assertGreater(quote.merchant_rate, quote.psp_rate)

    def test_payplat_matches_merchant_xe_plus_5(self):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("payplat1"))
        self.assertEqual(quote.merchant_rate, quote.psp_rate)

    def test_unknown_psp_matches_merchant(self):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("expayone1"))
        self.assertEqual(quote.merchant_rate, quote.psp_rate)
        self.assertEqual(quote.merchant_usd, quote.psp_usd)

    @patch("basics.utils.get_binance_kzt_kaspi_rate", return_value=Decimal("510"))
    def test_bitzone_uses_kaspi_p2p(self, _mock):
        ps = _PS("525")
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("bitzone1"))
        self.assertEqual(quote.psp_rate, Decimal("510"))
        self.assertGreater(quote.psp_usd, quote.merchant_usd)

    def test_non_kzt_no_spread(self):
        ps = _PS("92", name="C2C", symbol="RUB")
        quote = quote_dual_fx(amount=Decimal("920"), payment_system=ps, trader=_trader("gipay1"))
        self.assertEqual(quote.merchant_rate, quote.psp_rate)

    def test_expose_psp_hides_merchant_rate(self):
        order = SimpleNamespace(usd_amount=Decimal("10.00"), psp_usd_amount=Decimal("10.12"), merchant_rate=Decimal("525"), psp_rate=Decimal("520"))
        payload = expose_usd_amount(
            {"usd_amount": 10.0, "psp_rate": 520, "merchant_rate": 525, "fx_spread_usd": 0.12},
            order,
            audience="psp",
        )
        self.assertEqual(payload["usd_amount"], 10.12)
        self.assertNotIn("merchant_rate", payload)
        self.assertNotIn("psp_rate", payload)
        self.assertNotIn("fx_spread_usd", payload)

    def test_expose_merchant_hides_psp_rate(self):
        order = SimpleNamespace(usd_amount=Decimal("10.00"), psp_usd_amount=Decimal("10.12"), psp_rate=Decimal("520"))
        payload = expose_usd_amount({"usd_amount": 10.0, "psp_rate": 520, "psp_usd_amount": 10.12}, order, audience="merchant")
        self.assertEqual(payload["usd_amount"], 10.0)
        self.assertNotIn("psp_rate", payload)
        self.assertNotIn("psp_usd_amount", payload)

    def test_ledger_uses_psp_usd(self):
        order = SimpleNamespace(usd_amount=Decimal("10.00"), psp_usd_amount=Decimal("10.12"))
        self.assertEqual(psp_order_usd_ledger_amount(order), Decimal("10.12"))

    @patch("payments.grx_client.fetch_rapira_usdt_rub", return_value=Decimal("86.80"))
    def test_rub_recalculation_uses_rapira_rate(self, _rapira):
        ps = _PS("92.50", name="C2C", symbol="RUB")
        rate = rub_recalculation_rate(ps)
        self.assertEqual(rate, Decimal("86.80"))
        quote = quote_dual_fx(amount=Decimal("8680"), payment_system=ps, rate=rate)
        self.assertEqual(quote.merchant_rate, Decimal("86.80"))
        self.assertEqual(quote.psp_rate, Decimal("86.80"))
        self.assertEqual(quote.merchant_usd, Decimal("100.00"))
        self.assertEqual(quote.psp_usd, Decimal("100.00"))

    @patch("payments.grx_client.fetch_rapira_usdt_rub", return_value=Decimal("86.80"))
    def test_kzt_recalculation_keeps_payment_system_rate(self, rapira):
        ps = _PS("525", name="C2CKZT", symbol="KZT")
        self.assertIsNone(rub_recalculation_rate(ps))
        rapira.assert_not_called()
        quote = quote_dual_fx(amount=Decimal("5250"), payment_system=ps, trader=_trader("gipay1"))
        self.assertEqual(quote.merchant_rate, Decimal("525"))

    @patch("payments.grx_client.fetch_rapira_order_book", return_value=None)
    @patch("payments.grx_client.fetch_abcex_usdt_rub", return_value=Decimal("87.30"))
    def test_rub_recalculation_uses_abcex_when_rapira_is_down(self, _abcex, _book):
        ps = _PS("92.50", name="C2C", symbol="RUB")
        with patch("urllib.request.urlopen", side_effect=OSError("rapira down")):
            rate = rub_recalculation_rate(ps)
        self.assertEqual(rate, Decimal("87.30"))
        quote = quote_dual_fx(amount=Decimal("8730"), payment_system=ps, rate=rate)
        self.assertEqual(quote.merchant_rate, Decimal("87.30"))
        self.assertEqual(quote.merchant_usd, Decimal("100.00"))

    @patch("payments.grx_client.fetch_rapira_usdt_rub", return_value=None)
    def test_rub_recalculation_keeps_stored_rate_when_rapira_and_abcex_are_down(self, _rapira):
        ps = _PS("92.50", name="SberBank", symbol="RUB")
        self.assertIsNone(rub_recalculation_rate(ps))
        quote = quote_dual_fx(amount=Decimal("9250"), payment_system=ps, rate=rub_recalculation_rate(ps))
        self.assertEqual(quote.merchant_rate, Decimal("92.50"))
        self.assertEqual(quote.merchant_usd, Decimal("100.00"))


class DualFxDealQuoteLeakTest(SimpleTestCase):
    def test_aggrepay_quote_never_includes_psp_rate(self):
        user = SimpleNamespace(username="aggrepay")
        merchant = SimpleNamespace(user=user)
        ps = _PS("525")
        order = SimpleNamespace(
            payment_details=None,
            solution=SimpleNamespace(merchant=merchant, mdr_in=Decimal("7.1"), payment_system=ps),
            amount=Decimal("5000"),
            merchant_fee=Decimal("0.75"),
            merchant_rate=Decimal("525"),
            psp_rate=Decimal("520"),
            psp_usd_amount=Decimal("9.62"),
            usd_amount=Decimal("9.52"),
        )
        pay_in = SimpleNamespace(order=order, payment_system=ps, merchant=merchant)
        fields = deal_quote_fields(pay_in)
        self.assertEqual(fields["rate"], 525.0)
        self.assertNotIn("psp_rate", fields)
        data = apply_deal_quote({"usd_amount": 9.52, **fields}, pay_in)
        self.assertNotIn("psp_rate", data)
        self.assertEqual(data["rate"], 525.0)
