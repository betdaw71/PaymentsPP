"""Разбор клиентской платёжной страницы без ключей мерчанта."""
import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_client_payment_page.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_client_payment_page", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClientPaymentPageCheckTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.check = _load()

    def test_default_page_is_the_public_client_form(self):
        url = self.check.client_page_url("", "https://pay.avapay12332.bid")
        self.assertEqual(
            url,
            "https://pay.avapay12332.bid/paymentRequest/00000000-0000-4000-8000-000000000001/",
        )

    def test_uuid_opens_the_client_payment_link(self):
        url = self.check.client_page_url(
            "50228df9-2f2e-429d-9bf3-c7bbd2d53e8c",
            "https://pay.avapay12332.bid",
        )
        self.assertEqual(url, "https://pay.avapay12332.bid/50228df9-2f2e-429d-9bf3-c7bbd2d53e8c/")

    def test_png_and_font_magic(self):
        self.assertIsNone(self.check.media_kind("/instructions/vasl-logo.png", b"\x89PNG\r\n\x1a\nrest", "image/png"))
        self.assertEqual(self.check.media_kind("/instructions/vasl-logo.png", b"not-png", "image/png"), "файл не PNG")
        self.assertIsNone(self.check.media_kind("/fonts/inter-latin.woff2", b"wOF2rest", "font/woff2"))
        self.assertEqual(self.check.media_kind("/fonts/inter-latin.woff2", b"xxxx", "font/woff2"), "файл не WOFF2")

    def test_phone_mask_hides_the_number(self):
        self.assertEqual(self.check.mask_phone("+992988562395"), "***2395")

    def test_client_sees_the_vasl_bank_name(self):
        self.assertEqual(self.check.client_bank_name({"bank": "vasl"}), "Васл")
        self.assertEqual(self.check.client_bank_name({"bank": "other", "bank_label": "Humo"}), "Humo")

    def test_local_host_skips_public_certificate_check(self):
        self.assertTrue(self.check.is_local_host("pay.localhost"))
        self.assertFalse(self.check.is_local_host("pay.avapay12332.bid"))
