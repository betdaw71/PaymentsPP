"""Подпись депозита и разбор медиа для проверки страницы melbet_smart."""
import hashlib
import hmac
import importlib.util
from pathlib import Path

from django.test import SimpleTestCase

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_melbet_smart_page.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_melbet_smart_page", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MelbetSmartPageCheckTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.check = _load()

    def test_deposit_signature_matches_melbet_hmac(self):
        body = b'{"order_id":"page-check"}'
        secret = "test-secret"
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertEqual(self.check.sign_body(body, secret), expected)

    def test_png_and_font_magic(self):
        self.assertIsNone(self.check.media_kind("/instructions/vasl-logo.png", b"\x89PNG\r\n\x1a\nrest", "image/png"))
        self.assertEqual(self.check.media_kind("/instructions/vasl-logo.png", b"not-png", "image/png"), "файл не PNG")
        self.assertIsNone(self.check.media_kind("/fonts/inter-latin.woff2", b"wOF2rest", "font/woff2"))
        self.assertEqual(self.check.media_kind("/fonts/inter-latin.woff2", b"xxxx", "font/woff2"), "файл не WOFF2")

    def test_local_redirect_is_opened_on_the_local_page_host(self):
        url = self.check.page_url_for(
            "50228df9-2f2e-429d-9bf3-c7bbd2d53e8c",
            "https://pay.localhost/50228df9-2f2e-429d-9bf3-c7bbd2d53e8c",
            "",
        )
        self.assertEqual(url, "http://127.0.0.1:8000/50228df9-2f2e-429d-9bf3-c7bbd2d53e8c/")

    def test_phone_mask_hides_the_number(self):
        self.assertEqual(self.check.mask_phone("+992988562395"), "***2395")

    def test_local_host_skips_public_certificate_check(self):
        self.assertTrue(self.check.is_local_host("pay.localhost"))
        self.assertFalse(self.check.is_local_host("pay.avapay12332.bid"))

    def test_html_error_keeps_the_server_title(self):
        body = b"<html><title>ProgrammingError at /deposit/</title></html>"
        self.assertEqual(self.check.short_error(body), "ProgrammingError at /deposit/")
