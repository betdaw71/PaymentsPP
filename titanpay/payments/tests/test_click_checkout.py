from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

from django.test import RequestFactory, SimpleTestCase, override_settings

from payments.click_checkout import (
    checkout_from_details,
    click_sender_for_payin,
    psb_account_deeplink,
    psb_account_payload,
    psb_gost_qr,
    psb_phone_deeplink,
    uralsib_deeplink_candidates,
    uses_click_page,
)


def _pay(*, ps="PSB", method=""):
    session = SimpleNamespace(melbet_method=method) if method else None
    pay_in = SimpleNamespace(
        payment_system=SimpleNamespace(name=ps),
        melbet_session=session,
    )
    return pay_in


class ClickCheckoutTests(SimpleTestCase):
    def test_psb_phone_deeplink_matches_1wpay(self):
        android = psb_phone_deeplink("+992483186811", ios=False)
        ios = psb_phone_deeplink("+992483186811", ios=True)
        self.assertEqual(
            android,
            "psbmobile://auth/msOperations/210001"
            "?ForeignBankId=200000000011&RecipientPhoneNumber=992483186811",
        )
        self.assertTrue(ios.startswith("bank100000000010://auth/msOperations/210001"))
        self.assertIn("RecipientPhoneNumber=992483186811", ios)

    def test_psb_account_event_json_and_gost_qr(self):
        payload = psb_account_payload("40817810000000012345", "YULIYA LASKUTINA", "2000")
        self.assertIn('"TransferDirection":1', payload)
        self.assertIn('"TransferKind":3', payload)
        self.assertIn('"PaymentReceiverType":1', payload)
        self.assertIn('"ReceiverName":"YULIYA LASKUTINA"', payload)
        self.assertIn('"ReceiverAccountNumber":"40817810000000012345"', payload)
        self.assertIn('"Sum":2000', payload)
        self.assertIn('"PaymentDesc":"Перевод денежных средств"', payload)
        link = psb_account_deeplink("40817810000000012345", "YULIYA LASKUTINA", "2000")
        self.assertTrue(link.startswith("psbmobile://auth/msOperations/512001?EventParametersJson="))
        decoded = unquote(link.split("EventParametersJson=", 1)[1])
        self.assertEqual(decoded, payload)
        self.assertEqual(
            psb_gost_qr("40817810000000012345", "YULIYA LASKUTINA", "2000"),
            "ST00012|Purpose=Перевод денежных средств|Name=YULIYA LASKUTINA"
            "|PersonalAcc=40817810000000012345|Sum=200000",
        )

    def test_uralsib_sequential_schemes(self):
        ios = uralsib_deeplink_candidates(ios=True, card="4111111111111111", amount="2000")
        android = uralsib_deeplink_candidates(ios=False, card="4111111111111111", amount="2000")
        blob = "\n".join(ios + android)
        self.assertTrue(any(u.startswith("bank100000000007://") for u in ios))
        self.assertTrue(any(u.startswith("uralsibonline://") for u in ios))
        self.assertIn("package=ru.bankuralsib.mb.android", blob)
        self.assertIn("4111111111111111", blob)
        self.assertIn("2000", blob)

    def test_sender_and_backup_click_flag(self):
        self.assertEqual(click_sender_for_payin(_pay(ps="PSB")), "psb")
        self.assertEqual(click_sender_for_payin(_pay(ps="Dushanbe City Bank")), "psb")
        self.assertEqual(click_sender_for_payin(_pay(ps="Uralsib")), "uralsib")
        self.assertEqual(click_sender_for_payin(_pay(ps="C2C", method="uralsib")), "uralsib")
        self.assertFalse(uses_click_page(_pay(ps="PSB")))
        self.assertTrue(uses_click_page(_pay(ps="Uralsib")))
        request = RequestFactory().get("/x/?payment_method=click&default_lang=ru")
        self.assertTrue(uses_click_page(_pay(ps="PSB"), request))

    @override_settings(CLICK_PAYMENT_PAGE_ENABLED=True)
    def test_env_flips_psb_to_click_backup(self):
        self.assertTrue(uses_click_page(_pay(ps="PSB")))

    @override_settings(PAYMENT_PAGE_URL="avapay.net")
    def test_checkout_payload(self):
        psb = checkout_from_details(
            sender="psb",
            phone="+992483186811",
            owner="YULIYA LASKUTINA",
            bank="Dushanbe City Bank",
            amount="2000",
            payment_url="https://pay.avapay.net/cf8a3e7f-568e-4f22-9921-d33c60b85fc3",
        )
        self.assertEqual(psb["kicker"], "Оплата с ПСБ")
        self.assertEqual(psb["paid"], "Я оплатил")
        self.assertIn("psbmobile://auth/msOperations/210001", psb["urls"][0])
        self.assertIn("200000000011", psb["android_url"])
        self.assertTrue(psb["qr_image"].startswith("data:image/png;base64,"))
        self.assertEqual(psb["fields"][0]["copy"], "992483186811")

        ural = checkout_from_details(
            sender="uralsib",
            card="4111111111111111",
            owner="IVAN IVANOV",
            bank="Vasl Bank",
            amount="2000",
            payment_url="https://pay.avapay.net/u",
        )
        self.assertEqual(ural["kicker"], "Оплата с Уралсиб")
        self.assertIn("bank100000000007", ural["ios_url"])
        self.assertTrue(ural["android_url"].startswith("intent://"))
        self.assertIn("package=ru.bankuralsib.mb.android", ural["android_url"])
        self.assertTrue(any("uralsibonline://" in url for url in ural["urls"]))

    def test_backup_template_is_1wpay_click(self):
        html = (Path(__file__).resolve().parents[2] / "templates/payment_page/pay_click.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("Я оплатил", html)
        self.assertIn("click_checkout", html)
        self.assertIn("queue[i++]", html)
        self.assertIn("/api/v2/external/payments/payins/forms/", html)
        self.assertIn("Gilroy", html)
