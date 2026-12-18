from django.http import Http404
from django.test import RequestFactory, SimpleTestCase

from merchant.page_settings import DESIGN_CLASSIC, preview_design_code, preview_template
from payments.payment_page import payment_page_preview, payment_page_preview_base, preview_payload


class PaymentPagePreviewTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _get(self, design):
        request = self.factory.get(f"/preview/payment-page/{design}/")
        return payment_page_preview(request, design=design)

    def test_preview_design_auto_falls_back_to_classic(self):
        self.assertEqual(preview_design_code("auto"), DESIGN_CLASSIC)
        self.assertEqual(preview_design_code(""), DESIGN_CLASSIC)
        self.assertEqual(preview_template("melbet"), "payment_page/pay_melbet.html")

    def test_classic_preview_embeds_sample_payload(self):
        res = self._get("classic")
        self.assertEqual(res.status_code, 200)
        body = res.content.decode("utf-8")
        self.assertIn("preview-payload", body)
        self.assertIn("4400430182839016", body)
        self.assertIn("PREVIEW_PAYLOAD", body)
        self.assertEqual(res["Content-Security-Policy"], "frame-ancestors *")
        self.assertNotIn("X-Frame-Options", res)

    def test_melbet_and_pipay_and_psb_previews(self):
        melbet = self._get("melbet")
        self.assertEqual(melbet.status_code, 200)
        self.assertIn("4400430182839016", melbet.content.decode("utf-8"))

        pipay = self._get("pipay")
        self.assertEqual(pipay.status_code, 200)
        pipay_body = pipay.content.decode("utf-8")
        self.assertIn("preview-payload", pipay_body)
        self.assertIn("pipay_checkout", pipay_body)
        self.assertIn("click-ozon.svg", pipay_body)
        self.assertIn("PREVIEW_PAYLOAD", pipay_body)

        psb = self._get("psb")
        self.assertEqual(psb.status_code, 200)
        self.assertIn("992900123456", psb.content.decode("utf-8"))

    def test_auto_preview_uses_classic_sample(self):
        res = self._get("auto")
        self.assertEqual(res.status_code, 200)
        self.assertIn("4400430182839016", res.content.decode("utf-8"))

    def test_unknown_design_is_404(self):
        with self.assertRaises(Http404):
            self._get("not-a-theme")

    def test_preview_base_is_avapay_cc(self):
        req = self.factory.get("/api/v1/merchants/")
        req.META["HTTP_HOST"] = "api.avapay.net"
        self.assertEqual(
            payment_page_preview_base(req),
            "https://avapay.cc/preview/payment-page",
        )
