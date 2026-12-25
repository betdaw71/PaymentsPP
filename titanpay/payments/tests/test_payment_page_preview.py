import json
import re

from django.http import Http404
from django.test import RequestFactory, SimpleTestCase

from merchant.page_settings import DESIGN_CLASSIC, preview_design_code, preview_template
from payments.payment_page import (
    payment_page_preview,
    payment_page_preview_base,
    payment_page_preview_index,
    preview_payload,
)
from payments.payment_page_assets import serve_payment_page_asset
from payments.preview_catalog import (
    PREVIEW_CODES,
    PSB_FORM_GAZPROM_PREVIEW_UUID,
    PSB_FORM_PREVIEW_UUID,
    preview_pages,
)
from payments.psb_payform import build_psb_form_preview, psb_payform_api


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
        melbet_body = melbet.content.decode("utf-8")
        self.assertIn("4400430182839016", melbet_body)
        self.assertIn("melbet-logo.svg", melbet_body)
        self.assertIn('aria-label="MELBET"', melbet_body)
        self.assertIn('"id": "kaspi"', melbet_body)
        self.assertIn("bank_actions", melbet_body)
        # RequestFactory host is testserver → relative asset paths (empty asset_base).
        self.assertIn("/payment-page-assets/melbet-logo.svg", melbet_body)
        self.assertIn("ASSET_BASE", melbet_body)

        from payments.payment_page import _page_config

        cc_req = self.factory.get("/preview/payment-page/melbet/")
        cc_req.META["HTTP_HOST"] = "avapay.cc"
        self.assertEqual(_page_config(cc_req)["asset_base"], "")
        cc_melbet = payment_page_preview(cc_req, design="melbet")
        self.assertNotIn("pay.avapay.net", cc_melbet.content.decode("utf-8"))

        pipay = self._get("pipay")
        self.assertEqual(pipay.status_code, 200)
        pipay_body = pipay.content.decode("utf-8")
        self.assertIn("preview-payload", pipay_body)
        self.assertIn("pipay_checkout", pipay_body)
        self.assertIn("click-ozon.svg", pipay_body)
        self.assertIn("PREVIEW_PAYLOAD", pipay_body)
        self.assertIn("finance.ozon.ru/m/lk/lk-pay/foreign-by-phone", pipay_body)
        self.assertIn("ozonbank://web?url=", pipay_body)
        self.assertIn("phone=998901234567", pipay_body)
        self.assertIn("flag(checkout.country)", pipay_body)
        pipay_payload = json.loads(
            re.search(
                r'<script id="preview-payload" type="application/json">(.*?)</script>',
                pipay_body,
                re.S,
            ).group(1)
        )
        self.assertEqual(pipay_payload["pipay_checkout"]["country"], "Узбекистан")

        vietnam = self._get("pipay-vnd")
        self.assertEqual(vietnam.status_code, 200)
        vietnam_body = vietnam.content.decode("utf-8")
        self.assertIn("pipay_checkout", vietnam_body)
        self.assertIn("Vietcombank", vietnam_body)
        self.assertIn("84901234567", vietnam_body)
        self.assertIn("flag(checkout.country)", vietnam_body)
        self.assertIn("#da251d", vietnam_body)
        vietnam_payload = json.loads(
            re.search(
                r'<script id="preview-payload" type="application/json">(.*?)</script>',
                vietnam_body,
                re.S,
            ).group(1)
        )
        self.assertEqual(vietnam_payload["pipay_checkout"]["country"], "Вьетнам")

        psb = self._get("psb")
        self.assertEqual(psb.status_code, 200)
        psb_body = psb.content.decode("utf-8")
        self.assertIn("992900123456", psb_body)
        self.assertNotIn("<span class=\"one\">1</span>win", psb_body)
        self.assertNotIn(">1win<", psb_body.lower())

    def test_psb_pages_drop_reference_branding(self):
        from pathlib import Path

        from payments.payment_page import _payment_page_brand

        root = Path(__file__).resolve().parents[2]
        sources = [
            root / "templates" / "payment_page" / "pay_psb_mobcom.html",
            root / "payments" / "static" / "psb_mobcom" / "demo.html",
            root / "payments" / "preview_catalog.py",
        ]
        for path in sources:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("<span class=\"one\">1</span>win", text)
            self.assertNotIn("1win — оплата", text)
            self.assertNotIn("1wpay-style", text)
        with self.settings(PAYMENT_PAGE_BRAND="1win"):
            self.assertEqual(_payment_page_brand(), "Оплата")
        with self.settings(PAYMENT_PAGE_BRAND="AvaPay"):
            self.assertEqual(_payment_page_brand(), "AvaPay")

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

    def test_public_catalog_host_hides_platform_names(self):
        request = self.factory.get("/", HTTP_HOST="expla1231.bid")
        from payments.payment_page import public_payment_catalog

        res = public_payment_catalog(request)
        self.assertEqual(res.status_code, 200)
        body = res.content.decode("utf-8")
        self.assertIn("Платёжные страницы", body)
        self.assertIn("Пополнение счёта", body)
        self.assertNotIn("AvaPay", body)
        self.assertNotIn("Melbet", body)
        self.assertNotIn("MELBET", body)
        self.assertNotIn("PiPay", body)

        preview = self.factory.get("/preview/payment-page/melbet/", HTTP_HOST="expla1231.bid")
        page = payment_page_preview(preview, design="melbet")
        html = page.content.decode("utf-8")
        self.assertIn("Оплата", html)
        self.assertNotIn("melbet-logo.svg", html)
        self.assertNotIn("MELBET", html)
        self.assertNotIn("api.avapay.net", html)
        self.assertIn('const API_BASE = "";', html)

        psb = payment_page_preview(
            self.factory.get("/preview/payment-page/psb/", HTTP_HOST="expla1231.bid"),
            design="psb",
        )
        psb_html = psb.content.decode("utf-8")
        self.assertNotIn("AvaPay", psb_html)
        self.assertIn("\\u041e\\u043f\\u043b\\u0430\\u0442\\u0430", psb_html)
        self.assertIn('const BRAND = "Оплата";', psb_html)

        click = payment_page_preview(
            self.factory.get("/preview/payment-page/click-psb/", HTTP_HOST="expla1231.bid"),
            design="click-psb",
        )
        click_html = click.content.decode("utf-8")
        self.assertNotIn("avapay.cc", click_html)
        self.assertIn("/preview/payment-page/click-psb/", click_html)

        launch = payment_page_preview(
            self.factory.get("/preview/payment-page/psb-launch/", HTTP_HOST="www.expla1231.bid"),
            design="psb-launch",
        )
        self.assertIn('href="/preview/payment-page/"', launch.content.decode("utf-8"))

        branded = payment_page_preview_index(self.factory.get("/preview/payment-page/", HTTP_HOST="avapay.cc"))
        branded_body = branded.content.decode("utf-8")
        self.assertIn("AvaPay", branded_body)
        self.assertIn("Melbet", branded_body)

        other = self.factory.get("/", HTTP_HOST="avapay.cc")
        with self.assertRaises(Http404):
            public_payment_catalog(other)

    def test_preview_index_lists_all_pages(self):
        request = self.factory.get("/preview/payment-page/")
        res = payment_page_preview_index(request)
        self.assertEqual(res.status_code, 200)
        body = res.content.decode("utf-8")
        for page in preview_pages():
            self.assertIn(page["code"], body)
            self.assertIn(page["title"], body)
            self.assertIn(page.get("badge") or page["code"], body)
        self.assertEqual(set(page["code"] for page in preview_pages()), PREVIEW_CODES)
        self.assertNotIn("PiPay", body)
        self.assertNotIn("пипей", body.lower())
        self.assertIn(">ozon</span>", body)
        self.assertIn("/preview/payment-page/pipay/", body)
        self.assertNotIn("pay.avapay.net", body)
        self.assertIn("этом же сайте", body)

    def test_psb_form_preview_opens_pay_form(self):
        res = self._get("psb-form")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(
            res["Location"],
            f"/paymentRequest/{PSB_FORM_PREVIEW_UUID}/",
        )
        self.assertNotIn("pay.avapay.net", res["Location"])

        gazprom = self._get("psb-form-gazprom")
        self.assertEqual(gazprom.status_code, 302)
        self.assertEqual(
            gazprom["Location"],
            f"/paymentRequest/{PSB_FORM_GAZPROM_PREVIEW_UUID}/",
        )
        self.assertNotIn("pay.avapay.net", gazprom["Location"])

    def test_psb_launch_and_kaspi_previews(self):
        psb_launch = self._get("psb-launch")
        self.assertEqual(psb_launch.status_code, 200)
        self.assertIn("992900123456", psb_launch.content.decode("utf-8").replace(" ", ""))
        self.assertIn("Предпросмотр", psb_launch.content.decode("utf-8"))

        kaspi = self._get("kaspi")
        self.assertEqual(kaspi.status_code, 200)
        self.assertIn("Kaspi", kaspi.content.decode("utf-8"))
        self.assertIn("Предпросмотр", kaspi.content.decode("utf-8"))

    def test_click_psb_and_uralsib_previews(self):
        psb = self._get("click-psb")
        self.assertEqual(psb.status_code, 200)
        psb_body = psb.content.decode("utf-8")
        self.assertIn("click_checkout", psb_body)
        self.assertIn("click-psb.svg", psb_body)
        self.assertIn("PREVIEW_PAYLOAD", psb_body)

        uralsib = self._get("click-uralsib")
        self.assertEqual(uralsib.status_code, 200)
        uralsib_body = uralsib.content.decode("utf-8")
        self.assertIn("click-uralsib.svg", uralsib_body)
        self.assertIn('"sender": "uralsib"', uralsib_body)
        chip = serve_payment_page_asset(
            self.factory.get("/payment-page-assets/click-uralsib.svg"),
            "click-uralsib.svg",
        )
        self.assertEqual(chip.status_code, 200)
        chip_svg = b"".join(chip.streaming_content).decode("utf-8")
        self.assertIn("#371C5B", chip_svg)
        self.assertNotIn("#E30613", chip_svg)
        self.assertNotIn("10.6 7.8h2.8L17 16.2", chip_svg)

    def test_psb_form_preview_api_returns_demo(self):
        request = self.factory.post(
            f"/api/v2/external/payments/payins/forms/{PSB_FORM_PREVIEW_UUID}",
            data=b'{"action":"show"}',
            content_type="application/json",
        )
        res = psb_payform_api(request, PSB_FORM_PREVIEW_UUID)
        self.assertEqual(res.status_code, 200)
        payload = res.content.decode("utf-8")
        self.assertIn("in:psbpay", payload)
        self.assertIn("992988562395", payload)
        self.assertIn("1click", payload)

        click = self.factory.post(
            f"/api/v2/external/payments/payins/forms/{PSB_FORM_PREVIEW_UUID}",
            data=b'{"action":"1click","click_step":1}',
            content_type="application/json",
        )
        clicked = psb_payform_api(click, PSB_FORM_PREVIEW_UUID)
        self.assertEqual(clicked.status_code, 200)
        clicked_payload = json.loads(clicked.content.decode("utf-8"))
        click_body = clicked_payload["response"]
        self.assertEqual(
            click_body["redirect"],
            f"/paymentRequest/{PSB_FORM_PREVIEW_UUID}/psb-app/",
        )
        self.assertNotIn("api.avapay.net", click_body["redirect"])
        self.assertNotIn("http://", click_body["redirect"])
        self.assertNotIn("https://", click_body["redirect"])
        self.assertIn("RecipientPhoneNumber=992988562395", click_body["android_url"])
        self.assertEqual(click_body["ios_url"], "bank100000000010://")

        from payments.psb_payform import psb_payform_app_launch

        launch = psb_payform_app_launch(
            self.factory.get(f"/paymentRequest/{PSB_FORM_PREVIEW_UUID}/psb-app/"),
            PSB_FORM_PREVIEW_UUID,
        )
        launch_body = launch.content.decode("utf-8")
        self.assertIn("RecipientPhoneNumber=992988562395", launch_body)
        self.assertIn("bank100000000010://", launch_body)
        self.assertIn("500", launch_body)

        gazprom_req = self.factory.post(
            f"/api/v2/external/payments/payins/forms/{PSB_FORM_GAZPROM_PREVIEW_UUID}",
            data=b'{"action":"show"}',
            content_type="application/json",
        )
        gazprom = psb_payform_api(gazprom_req, PSB_FORM_GAZPROM_PREVIEW_UUID)
        self.assertEqual(gazprom.status_code, 200)
        self.assertIn("in:gazprompay", gazprom.content.decode("utf-8"))

        demo = build_psb_form_preview("in:gazprompay")
        self.assertEqual(demo["state"], "in:gazprompay")
        self.assertEqual(demo["requisite"]["bank"], "vasl")

    def test_click_preview_payload_shape(self):
        psb = preview_payload("click-psb")
        self.assertEqual(psb["click_checkout"]["sender"], "psb")
        uralsib = preview_payload("click-uralsib")
        self.assertEqual(uralsib["click_checkout"]["sender"], "uralsib")

    def test_gazprom_preview_renders_checkout_and_assets(self):
        res = self._get("gazprom")
        self.assertEqual(res.status_code, 200)
        body = res.content.decode("utf-8")
        self.assertIn("Газпромбанк", body)
        self.assertIn("992381636325", body)
        self.assertIn("Kakharov Mirzo", body)
        self.assertIn("gazprom-vasl-step-5.jpg", body)
        self.assertIn("/preview/payment-page/gazprom-open/", body)
        self.assertIn('id="btn-pay" href="#" target="_blank"', body)
        self.assertIn('window.open(checkout.open_url, "gazprom-open")', body)
        self.assertIn('id="btn-paid"', body)

        launch = self._get("gazprom-open")
        self.assertEqual(launch.status_code, 200)
        launch_body = launch.content.decode("utf-8")
        self.assertIn("bank100000000001", launch_body)
        self.assertIn('id="back-pay"', launch_body)
        self.assertIn("window.opener", launch_body)
        self.assertIn("ru.gazprombank.android.mobilebank.app", launch_body)
        self.assertIn("gazprom-logo.svg", launch_body)

        logo = serve_payment_page_asset(
            self.factory.get("/payment-page-assets/gazprom-logo.svg"),
            "gazprom-logo.svg",
        )
        self.assertEqual(logo.status_code, 200)
        step = serve_payment_page_asset(
            self.factory.get("/payment-page-assets/gazprom-step-1.jpg"),
            "gazprom-step-1.jpg",
        )
        self.assertEqual(step.status_code, 200)

    def test_alfa_preview_renders_checkout_and_deeplinks(self):
        res = self._get("alfa")
        self.assertEqual(res.status_code, 200)
        body = res.content.decode("utf-8")
        self.assertIn("Оплата счёта", body)
        self.assertIn("alfa_checkout", body)
        self.assertIn("alfabank://external_phone_transfer?recipientPhoneNumber=992900123456", body)
        self.assertIn("bank100000000008://external_phone_transfer?recipientPhoneNumber=992900123456", body)
        self.assertIn("intent://alfabank/external_phone_transfer", body)
        self.assertIn("IVAN IVANOV", body)
        self.assertIn("alfa-mark.svg", body)
        self.assertEqual(res["Content-Security-Policy"], "frame-ancestors *")

        mark = serve_payment_page_asset(
            self.factory.get("/payment-page-assets/alfa-mark.svg"),
            "alfa-mark.svg",
        )
        self.assertEqual(mark.status_code, 200)

    def test_melbet_logo_asset_is_served(self):
        request = self.factory.get("/payment-page-assets/melbet-logo.svg")
        res = serve_payment_page_asset(request, "melbet-logo.svg")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "image/svg+xml")
        mark = serve_payment_page_asset(
            self.factory.get("/payment-page-assets/melbet-mark.svg"),
            "melbet-mark.svg",
        )
        self.assertEqual(mark.status_code, 200)
