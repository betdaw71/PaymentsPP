from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from payments.payment_page import preview_payload
from payments.payment_page_enrich import enrich_for_payment_page
from payments.uralsib_checkout import (
    URALSIB_DEEPLINKS,
    URALSIB_NSPK_CODE,
    URALSIB_WEB_URL,
    build_uralsib_bank_action,
    is_uralsib_payment_system,
    uralsib_deeplinks,
)

TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "payment_page"


def _uralsib_pay_in():
    return SimpleNamespace(
        id="uralsib-order",
        amount="2500",
        currency=SimpleNamespace(symbol="RUB"),
        merchant=SimpleNamespace(user=SimpleNamespace(username="shop"), payment_page_design=""),
        order=SimpleNamespace(
            status=SimpleNamespace(name="Waiting for payment"),
            solution=SimpleNamespace(payment_page_design=""),
            pic="receipt",
        ),
        status=SimpleNamespace(name="In Progress"),
        payment_system=SimpleNamespace(name="Uralsib"),
        melbet_session=None,
        pipay_session=None,
        created_at=None,
    )


class UralsibCheckoutTests(SimpleTestCase):
    def test_deeplinks_match_competitor_uralsib_cascade(self):
        self.assertTrue(is_uralsib_payment_system("Uralsib"))
        self.assertTrue(is_uralsib_payment_system("Уралсиб"))
        self.assertFalse(is_uralsib_payment_system("PSB"))
        self.assertEqual(URALSIB_NSPK_CODE, "bank100000000026")
        self.assertEqual(
            uralsib_deeplinks(),
            [
                "bank100000000026://",
                "bankuralsib://",
                "uralsib://",
                "https://lk.digital.uralsib.ru/",
                "https://online.uralsib.ru/summary?page=1",
            ],
        )
        self.assertNotIn("bank100000000007://", URALSIB_DEEPLINKS)

    def test_bank_action_includes_qr_of_uralsib_web(self):
        action = build_uralsib_bank_action(locale="ru")
        self.assertEqual(action["id"], "uralsib")
        self.assertEqual(action["urls"], list(URALSIB_DEEPLINKS))
        self.assertEqual(action["qr_payload"], URALSIB_WEB_URL)
        self.assertTrue(action["qr_image"].startswith("data:image/png;base64,"))

    def test_enrich_adds_bank_transition_and_qr_for_uralsib(self):
        data = {
            "amount": "2500.00",
            "currency": "RUB",
            "status": "In Progress",
            "payment_details": {
                "phone": "992927797233",
                "owner": "Далер Ш. Ф.",
                "bank": "Душанбе Сити",
            },
        }
        out = enrich_for_payment_page(data, _uralsib_pay_in(), locale="ru")
        action = (out.get("bank_actions") or [{}])[0]
        self.assertEqual(action.get("id"), "uralsib")
        self.assertEqual(action.get("urls"), list(URALSIB_DEEPLINKS))
        self.assertTrue(out.get("show_qr"))
        self.assertEqual(out.get("qr_payload"), URALSIB_WEB_URL)
        self.assertTrue(str(out.get("qr_image_url") or "").startswith("data:image/png;base64,"))

    def test_enrich_does_not_add_uralsib_action_for_other_banks(self):
        pay_in = _uralsib_pay_in()
        pay_in.payment_system = SimpleNamespace(name="PSB")
        data = {
            "amount": "2500.00",
            "currency": "RUB",
            "status": "In Progress",
            "payment_details": {"phone": "992900123456", "bank": "Vasl"},
        }
        out = enrich_for_payment_page(data, pay_in, locale="ru")
        ids = [item.get("id") for item in (out.get("bank_actions") or [])]
        self.assertNotIn("uralsib", ids)
        self.assertFalse(out.get("show_qr"))

    def test_click_preview_uses_competitor_links_and_qr(self):
        checkout = preview_payload("click-uralsib")["click_checkout"]
        self.assertEqual(checkout["ios_url"], "bank100000000026://")
        self.assertEqual(checkout["android_url"], "bank100000000026://")
        self.assertEqual(checkout["urls"], list(URALSIB_DEEPLINKS))
        self.assertNotIn("bank100000000007", "".join(checkout["urls"]))
        self.assertTrue(checkout["qr_image"].startswith("data:image/png;base64,"))

    def test_payment_pages_render_uralsib_qr_and_cascade(self):
        classic = (TEMPLATES / "pay.html").read_text(encoding="utf-8")
        melbet = (TEMPLATES / "pay_melbet.html").read_text(encoding="utf-8")
        click = (TEMPLATES / "pay_click.html").read_text(encoding="utf-8")
        self.assertIn("renderPayQr", classic)
        self.assertIn("openBankUrls", classic)
        self.assertIn("const cascade = Array.isArray(a.urls) && a.urls.length;", classic)
        self.assertIn("data:image", classic)
        self.assertIn("renderPayQr", melbet)
        self.assertIn('a.id || "") === "uralsib"', melbet)
        self.assertIn("if (checkout.qr_image)", click)
        self.assertNotIn("if (!mobile && checkout.qr_image)", click)
