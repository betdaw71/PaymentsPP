from pathlib import Path

from django.test import SimpleTestCase, override_settings

from payments.pipay_checkout import (
    checkout_from_result,
    our_payment_url,
    ozon_https,
    ozon_links,
    tbank_links,
    vietnam_requisite,
)


class PipayCheckoutTests(SimpleTestCase):
    def test_ozon_phone_link_matches_their_page(self):
        url = ozon_https("+998920581282")
        self.assertEqual(
            url,
            "https://finance.ozon.ru/m/lk/lk-pay/foreign-by-phone"
            "?countryId=019c6fc7-e0a6-7aa7-a594-23914b807607&deeplink=true&phone=998920581282",
        )
        links = ozon_links(url)
        self.assertTrue(links["ios_url"].startswith("ozonbank://web?url="))
        self.assertIn("scheme=ozonbank;package=ru.ozon.fintech.finance", links["android_url"])

    def test_tbank_card_link(self):
        links = tbank_links("9860140311629939", "5000")
        self.assertEqual(
            links["ios_url"],
            "tbank://Main/Pay/C2C?amount=5000&targetCardNumber=9860140311629939",
        )
        self.assertIn("package=com.idamob.tinkoff.android", links["android_url"])
        self.assertTrue(any(url.startswith("bank100000000004://Main/") for url in links["ios_urls"]))

    def test_tbank_phone_link_uses_vasl_member(self):
        links = tbank_links("+992900123456", "1500.50", "НБКО Васл")
        self.assertIn("PayByMobileNumber?numberPhone=%2B992900123456", links["ios_url"])
        self.assertIn("amount=1500.50", links["ios_url"])
        self.assertIn("bankMemberId=10094", links["ios_url"])

    def test_checkout_uses_provider_requisites(self):
        ozon = checkout_from_result(
            {
                "address": "+998924779358",
                "bankName": "Octobank",
                "recipient": "ABDIRRAKHIMBEY ISKANDAROV",
                "amount": "5000.00",
                "method": "ozonsbp",
            },
            method="ozonsbp",
            amount="5000",
        )
        self.assertEqual(ozon["kicker"], "Оплата с Ozon в 1 клик")
        self.assertEqual(ozon["amount_label"], "5 000 ₽")
        self.assertEqual(ozon["fields"][0]["value"], "+998 92 477 93 58")
        self.assertEqual(ozon["fields"][1]["value"], "ISKANDAROV")
        self.assertEqual(ozon["fields"][2]["value"], "ABDIRRAKHIMBEY")
        self.assertEqual(ozon["bank_logo"], "click-octobank.svg")
        self.assertTrue(ozon["qr_image"].startswith("data:image/png;base64,"))
        self.assertIn("phone=998924779358", ozon["browser_url"])
        self.assertNotIn("fast-payments.org", ozon["browser_url"])

        card = checkout_from_result(
            {
                "address": "9860146686070716",
                "bankName": "Garant Bank",
                "recipient": "ABDUGANIEVA HAVOJON",
                "amount": "5000.00",
            },
            method="m2tbank",
            amount="5000",
        )
        self.assertEqual(card["kicker"], "Оплата с Т‑Банка в 1 клик")
        self.assertEqual(card["fields"][0]["value"], "9860 1466 8607 0716")
        self.assertEqual(card["fields"][1]["label"], "Имя получателя")
        self.assertEqual(card["fields"][1]["value"], "HAVOJON")
        self.assertEqual(card["fields"][2]["value"], "ABDUGANIEVA")
        self.assertIn("targetCardNumber=9860146686070716", card["ios_url"])
        self.assertTrue(card["ios_url"].startswith("tbank://Main/Pay/C2C?"))
        self.assertIn("package=com.idamob.tinkoff.android", card["android_url"])
        self.assertIn("package=ru.tinkoff.mb.payments", "".join(card["android_urls"]))

        ozon_card = checkout_from_result(
            {
                "address": "9860146686070716",
                "bankName": "Uzcard",
                "recipient": "ABDUGANIEVA HAVOJON",
                "amount": "5000.00",
            },
            method="m2onuzs",
            amount="5000",
        )
        self.assertEqual(ozon_card["kicker"], "Оплата с Ozon в 1 клик")
        self.assertIn("/foreign-by-card?", ozon_card["browser_url"])
        self.assertIn("cardNumber=9860146686070716", ozon_card["browser_url"])
        self.assertNotIn("tbank://", ozon_card["ios_url"])

        vietnam = checkout_from_result(
            {"address": "9704123456789012", "bankName": "Vietcombank", "amount": "1500"},
            method="ozonsbp",
            amount="1500",
        )
        self.assertEqual(
            vietnam["browser_url"],
            "https://finance.ozon.ru/m/lk/payments/internal-transfers",
        )
        vietnam_phone = checkout_from_result(
            {"address": "0901234567", "bankName": "Local Bank", "amount": "1500"},
            method="m2ovnd",
            amount="1500",
            cross_border_currency="VND",
        )
        self.assertEqual(vietnam_phone["country"], "Вьетнам")
        self.assertEqual(vietnam_phone["kicker"], "Оплата с Ozon в 1 клик")
        vietnam_card = checkout_from_result(
            {"address": "9704123456789012", "bankName": "Vietcombank", "amount": "1500"},
            method="m2ovnd",
            amount="1500",
            cross_border_currency="VND",
        )
        self.assertEqual(vietnam_card["kicker"], "Оплата с Ozon в 1 клик")
        self.assertEqual(vietnam_card["country"], "Вьетнам")
        self.assertTrue(vietnam_requisite("0901234567", "Local Bank"))
        self.assertTrue(vietnam_requisite("+84901234567", "Vietcombank"))
        self.assertFalse(vietnam_requisite("+992938814485", "Душанбе Сити Банк"))
        tajik_on_vnd = checkout_from_result(
            {"address": "+992938814485", "bankName": "Душанбе Сити Банк", "amount": "5000"},
            method="m2ovnd",
            amount="5000",
            cross_border_currency="VND",
        )
        self.assertEqual(tajik_on_vnd["country"], "Таджикистан")
        self.assertIn("phone=84901234567", vietnam_phone["browser_url"])
        self.assertNotIn("countryId=019c6fc7-e0a6-7a9b-bedb-dc64eb761e14", vietnam_phone["browser_url"])
        self.assertEqual(vietnam_phone["steps"][2]["title"], "Вьетнам")
        self.assertEqual(vietnam_phone["steps"][2]["image"], "")
        self.assertIn("click-ozon-03.png", ozon_card["steps"][2]["image"])

    def test_payment_page_flag_follows_checkout_country(self):
        template = Path(__file__).resolve().parents[2] / "templates" / "payment_page" / "pay_pipay.html"
        body = template.read_text(encoding="utf-8")
        self.assertIn("function flag(country)", body)
        self.assertIn("flag(checkout.country)", body)
        self.assertIn('name === "Вьетнам"', body)
        self.assertIn("#da251d", body)
        self.assertNotIn("country.innerHTML = flag();", body)

    @override_settings(PAYMENT_PAGE_URL="avapay.net")
    def test_merchant_link_is_our_domain(self):
        class PS:
            name = "TBank"

        class Pay:
            id = "11111111-1111-1111-1111-111111111111"
            payment_system = PS()

        self.assertEqual(
            our_payment_url(Pay()),
            "https://pay.avapay.net/11111111-1111-1111-1111-111111111111",
        )
