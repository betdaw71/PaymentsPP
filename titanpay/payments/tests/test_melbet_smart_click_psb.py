from pathlib import Path
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase

from payments.click_checkout import (
    build_click_psb_checkout,
    click_psb_checkout_for_payin,
    uses_melbet_smart_click_psb,
)
from payments.payment_page_assets import serve_payment_page_asset

TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "payment_page"
CHIP = Path(__file__).resolve().parents[1] / "static" / "payment_page" / "click-psb.svg"


def _pay_in(*, username="melbet_smart", ps="PSB"):
    return SimpleNamespace(
        id="smart-order",
        amount="1500",
        currency=SimpleNamespace(symbol="RUB"),
        merchant=SimpleNamespace(user=SimpleNamespace(username=username), payment_page_design=""),
        order=SimpleNamespace(
            status=SimpleNamespace(name="Waiting for payment"),
            solution=SimpleNamespace(payment_page_design=""),
            pic="",
        ),
        status=SimpleNamespace(name="In Progress"),
        payment_system=SimpleNamespace(name=ps),
        melbet_session=None,
        pipay_session=None,
        created_at=None,
    )


class MelbetSmartClickPsbTests(SimpleTestCase):
    def test_only_melbet_smart_psb_uses_click_page(self):
        self.assertTrue(uses_melbet_smart_click_psb(_pay_in()))
        self.assertFalse(uses_melbet_smart_click_psb(_pay_in(username="melbet")))
        self.assertFalse(uses_melbet_smart_click_psb(_pay_in(username="shop")))
        self.assertFalse(uses_melbet_smart_click_psb(_pay_in(ps="SBP")))

    def test_checkout_uses_live_requisites_and_psb_deeplink(self):
        checkout = build_click_psb_checkout(
            phone="992901234567",
            owner="Ivan Ivanov",
            bank="НБКО Васл",
            amount="1500",
        )
        self.assertEqual(checkout["chip"], "click-psb.svg")
        self.assertEqual(checkout["button"], "Оплатить в ПСБ")
        self.assertEqual(checkout["fields"][0]["value"], "+992 90 123 4567")
        self.assertEqual(checkout["fields"][1]["value"], "Ivanov")
        self.assertEqual(checkout["fields"][2]["value"], "Ivan")
        self.assertIn("RecipientPhoneNumber=992901234567", checkout["android_url"])
        self.assertEqual(checkout["amount_label"], "1500 ₽")

    def test_obtain_payload_includes_click_checkout(self):
        details = {
            "phone": "992901234567",
            "owner": "Ivan Ivanov",
            "bank": "НБКО Васл",
        }
        checkout = click_psb_checkout_for_payin(_pay_in(), details, "1500")
        self.assertEqual(checkout["chip"], "click-psb.svg")
        self.assertEqual(checkout["fields"][0]["copy"], "992901234567")
        self.assertIsNone(click_psb_checkout_for_payin(_pay_in(username="shop"), details, "1500"))
        source = Path(__file__).resolve().parents[1] / "payment_page_enrich.py"
        self.assertIn("click_psb_checkout_for_payin", source.read_text(encoding="utf-8"))

    def test_button_chip_is_official_psb_mark(self):
        svg = CHIP.read_text(encoding="utf-8")
        self.assertIn("#FF6200", svg)
        self.assertIn("#5456E7", svg)
        self.assertNotIn("M6 8.2h5.4", svg)
        template = (TEMPLATES / "pay_click.html").read_text(encoding="utf-8")
        self.assertIn('chip.alt = checkout.sender === "psb" ? "ПСБ" : "";', template)
        self.assertIn("pay.appendChild(open);", template)
        self.assertNotIn("if (mobile) {\n        const open", template)

        response = serve_payment_page_asset(
            RequestFactory().get("/payment-page-assets/click-psb.svg"),
            "click-psb.svg",
        )
        self.assertEqual(response.status_code, 200)
        body = b"".join(response.streaming_content).decode("utf-8")
        self.assertIn("#FF6200", body)
        self.assertIn("#5456E7", body)
