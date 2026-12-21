from django.test import SimpleTestCase, override_settings

from payments.pipay_checkout import checkout_from_result, our_payment_url, ozon_https, ozon_links, tbank_links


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
        self.assertEqual(card["country"], "Узбекистан")

    def test_ozon_tajikistan_opens_bank_with_phone(self):
        url = ozon_https("+992919183722")
        self.assertEqual(
            url,
            "https://finance.ozon.ru/m/lk/lk-pay/foreign-by-phone"
            "?countryId=019c6fc7-e0a6-7a9b-bedb-dc64eb761e14&deeplink=true&phone=992919183722",
        )
        page = checkout_from_result(
            {
                "address": "+992919183722",
                "bankName": "Душанбе Сити",
                "recipient": "Dilorom Sidikova",
                "amount": "795.00",
                "method": "m2ontjs",
            },
            method="m2ontjs",
            amount="795",
        )
        self.assertEqual(page["geo"], "TJ")
        self.assertEqual(page["country"], "Таджикистан")
        self.assertEqual(page["kicker"], "Оплата с Ozon · Таджикистан")
        self.assertEqual(page["fields"][0]["value"], "+992 919 18 37 22")
        self.assertEqual(page["fields"][1]["value"], "SIDIKOVA")
        self.assertEqual(page["fields"][2]["value"], "DILOROM")
        self.assertEqual(page["bank_logo"], "click-dushanbe.svg")
        self.assertEqual(page["browser_url"], url)
        self.assertTrue(page["ios_url"].startswith("ozonbank://web?url="))
        self.assertIn("scheme=ozonbank;package=ru.ozon.fintech.finance", page["android_url"])
        self.assertIn("Таджикистан", page["steps"][0]["text"])
        self.assertIn("Душанбе Сити", page["steps"][2]["text"])
        self.assertTrue(page["qr_image"].startswith("data:image/png;base64,"))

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
