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
                "address": "+998920581282",
                "bankName": "Octobank",
                "recipient": "ALEKHANDR ISAMHODDJAEV",
                "amount": "5000.00",
                "method": "ozonsbp",
            },
            method="ozonsbp",
            amount="5000",
        )
        self.assertEqual(ozon["kind"], "phone")
        self.assertEqual(ozon["button"], "Открыть Ozon Банк")
        self.assertIn("phone=998920581282", ozon["browser_url"])
        self.assertNotIn("fast-payments.org", ozon["browser_url"])

        card = checkout_from_result(
            {
                "address": "9860140311629939",
                "bankName": "Garant Bank",
                "recipient": "TURSUNKULOVA DILDORAHON",
                "amount": "5000.00",
            },
            method="m2tbank",
            amount="5000",
        )
        self.assertEqual(card["kind"], "card")
        self.assertEqual(card["requisite"], "9860 1403 1162 9939")
        self.assertIn("targetCardNumber=9860140311629939", card["ios_url"])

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
