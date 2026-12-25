from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from payments.grx_client import (
    _pick,
    grx_map_requisite,
    grx_payment_method,
    grx_payment_methods,
    grx_webhook_ip_allowed,
    grx_webhook_outcome,
    parse_abcex_red_top,
    parse_rapira_red_top,
    parse_rapira_usdt_rub,
    fetch_rapira_usdt_rub,
    reset_usdt_rub_rate_cache,
    totp_code,
)


class GrxMappingTests(SimpleTestCase):
    def test_card_pan(self):
        req = grx_map_requisite(
            {"status": "opened", "pan": "2200123412341234", "seller_name": "Ivan", "support_banks": ["Ozon"]}
        )
        self.assertEqual(req["card_number"], "2200123412341234")
        self.assertEqual(req["owner"], "Ivan")
        self.assertEqual(req["bank"], "Ozon")

    def test_phone_pan(self):
        req = grx_map_requisite({"pan": "+79991234567", "seller_name": "Petr"})
        self.assertEqual(req["phone"], "+79991234567")

    def test_ozon_h2h_drops_link(self):
        req = grx_map_requisite(
            {
                "pan": "998420000001",
                "qr_link": "https://link-route.ru?bank=ozon_international&to=998420000001&targetBank=Octobank",
                "seller_name": "Holder",
            },
            include_links=False,
        )
        self.assertEqual(req["phone"], "+998420000001")
        self.assertEqual(req["owner"], "Holder")
        self.assertEqual(req["bank"], "Octobank")
        self.assertNotIn("payment_form_url", req)
        self.assertNotIn("qr_payload", req)

    def test_kaspi_url_pan_is_qr(self):
        url = "https://qr.kaspi.kz/13186175143342395281731707661574358417922"
        req = grx_map_requisite({"pan": url, "seller_name": "Company"})
        self.assertEqual(req["qr_payload"], url)
        self.assertNotIn("card_number", req)
        self.assertEqual(req["bank"], "Kaspi")

    def test_qr_link(self):
        req = grx_map_requisite({"qr_link": "https://pay.example/qr", "qr_data": "000201", "seller_name": "IP"})
        self.assertEqual(req["qr_payload"], "000201")
        self.assertEqual(req["payment_form_url"], "https://pay.example/qr")

    def test_closed_is_success_paid_is_pending(self):
        self.assertEqual(grx_webhook_outcome({"status": "closed"}), "success")
        self.assertIsNone(grx_webhook_outcome({"status": "paid"}))
        self.assertIsNone(grx_webhook_outcome({"status": "opened"}))
        self.assertEqual(grx_webhook_outcome({"status": "cancelled timeout"}), "fail")
        self.assertIsNone(grx_webhook_outcome({"type": "correction", "status": "closed"}))

    def test_webhook_ip(self):
        self.assertTrue(grx_webhook_ip_allowed("157.180.127.109"))
        self.assertFalse(grx_webhook_ip_allowed("1.2.3.4"))

    @override_settings(GRX_WEBHOOK_IP_CHECK="0")
    def test_webhook_ip_can_be_disabled(self):
        self.assertTrue(grx_webhook_ip_allowed("1.2.3.4"))

    def test_rapira_ask(self):
        rate = parse_rapira_usdt_rub(
            {"data": [{"symbol": "USDT/RUB", "askPrice": "92.150", "bidPrice": "91.900", "close": "92.000"}]}
        )
        self.assertEqual(rate, Decimal("92.150"))

    def test_rapira_red_top_is_first_sell(self):
        rate = parse_rapira_red_top(
            {
                "ask": {
                    "direction": "SELL",
                    "lowestPrice": 99999.12,
                    "highestPrice": 87.46,
                    "items": [{"price": 87.46, "amount": 10}, {"price": 87.50, "amount": 2}],
                },
                "bid": {"direction": "BUY", "items": [{"price": 87.45, "amount": 3}]},
            }
        )
        self.assertEqual(rate, Decimal("87.46"))

    def test_abcex_red_top_is_first_ask(self):
        rate = parse_abcex_red_top(
            {
                "ask": [
                    {"qty": "42892.3688", "price": "87.3"},
                    {"qty": "7424.1565", "price": "87.33"},
                ],
                "bid": [{"qty": "1", "price": "87.29"}],
            }
        )
        self.assertEqual(rate, Decimal("87.30"))

    def test_abcex_red_top_accepts_tuple_rows(self):
        rate = parse_abcex_red_top({"asks": [["81.02", "1000"], ["85", "117"]]})
        self.assertEqual(rate, Decimal("81.02"))

    @patch("payments.grx_client.fetch_rapira_order_book", return_value=None)
    @patch("payments.grx_client.rapira_rates_url", return_value="https://rapira.test/rates")
    @patch("payments.grx_client.fetch_abcex_usdt_rub", return_value=Decimal("87.30"))
    def test_rapira_falls_back_to_abcex(self, _abcex, _url, _book):
        import urllib.request
        from unittest.mock import patch as _patch

        reset_usdt_rub_rate_cache()
        with _patch.object(urllib.request, "urlopen", side_effect=OSError("rapira down")):
            rate = fetch_rapira_usdt_rub()
        self.assertEqual(rate, Decimal("87.30"))
        reset_usdt_rub_rate_cache()

    @patch("payments.grx_client.fetch_rapira_order_book", return_value=None)
    @patch("payments.grx_client.rapira_rates_url", return_value="https://rapira.test/rates")
    @patch("payments.grx_client.fetch_abcex_usdt_rub", return_value=Decimal("87.30"))
    def test_rapira_outage_is_fetched_once(self, abcex, _url, book):
        import urllib.request
        from unittest.mock import patch as _patch

        reset_usdt_rub_rate_cache()
        with _patch.object(urllib.request, "urlopen", side_effect=OSError("rapira down")):
            first = fetch_rapira_usdt_rub()
            second = fetch_rapira_usdt_rub()
        self.assertEqual(first, Decimal("87.30"))
        self.assertEqual(second, Decimal("87.30"))
        self.assertEqual(book.call_count, 1)
        self.assertEqual(abcex.call_count, 1)
        reset_usdt_rub_rate_cache()

    def test_totp_stable(self):
        code = totp_code("JBSWY3DPEHPK3PXP", now=1_700_000_000)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
        self.assertEqual(code, totp_code("JBSWY3DPEHPK3PXP", now=1_700_000_000))

    @override_settings(GRX_OZON_PAYMENT_METHOD="SBP_Ozon_Trans", GRX_KZT_QR_PAYMENT_METHOD="QR_KZT,QR_KZT_1,QR_KZT_2")
    def test_methods_from_settings(self):
        self.assertEqual(grx_payment_method("ozon"), "SBP_Ozon_Trans")
        self.assertEqual(grx_payment_methods("kzt_qr"), ["QR_KZT", "QR_KZT_1", "QR_KZT_2"])

    def test_refresh_token_preferred_over_long_token(self):
        body = {"token_access": "long", "refresh_token": "short", "sign_key": "sig", "sing_key": "typo"}
        self.assertEqual(_pick(body, "refresh_token", "token_access"), "short")
        self.assertEqual(_pick(body, "sign_key", "sing_key"), "sig")
