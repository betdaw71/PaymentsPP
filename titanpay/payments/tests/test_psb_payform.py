"""Форма ПСБ → Васл: реквизит, статус и инструкция по телефону."""
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from django.test import SimpleTestCase
from django.utils import timezone

from payments.psb_payform import (
    build_psb_form,
    psb_form_deeplinks,
    psb_form_status_code,
    psb_payform_html,
    psb_requisite,
    uses_psb_transgran_page,
)


def _status(name):
    return SimpleNamespace(name=name)


def _detail(*, phone="", card="", bank="Vasl Bank", owner="IVAN IVANOV", ps_name="Vasl Bank"):
    return SimpleNamespace(
        phone=phone,
        card_number=card,
        bank_name=bank,
        group=SimpleNamespace(owner=owner, payment_system=SimpleNamespace(name=ps_name)),
    )


def _payin(*, ps="PSB", pay_status="In Progress", order_status="New", detail=None, amount="2500"):
    now = timezone.now()
    return SimpleNamespace(
        id=uuid4(),
        amount=amount,
        status=_status(pay_status),
        payment_system=SimpleNamespace(name=ps, expired_time_in=timedelta(minutes=15)),
        merchant_order_id="ord-1",
        created_at=now,
        success_url="https://shop.example/ok",
        failed_url="https://shop.example/fail",
        order=SimpleNamespace(status=_status(order_status), payment_details=detail),
    )


class PsbPayformTest(SimpleTestCase):
    def test_vasl_phone_opens_tajik_instruction(self):
        detail = _detail(phone="+992901234567")
        requisite = psb_requisite(detail)
        self.assertEqual(requisite["bank"], "vasl")
        self.assertEqual(requisite["bank_country"], "Таджикистан")
        self.assertEqual(requisite["type"], 6)
        self.assertEqual(requisite["requisite"], "+992901234567")
        self.assertEqual(requisite["name"], "IVAN IVANOV")

    def test_dushanbe_phone_has_no_vasl_flag(self):
        requisite = psb_requisite(_detail(phone="+992901234567", bank="Dushanbe City Bank"))
        self.assertEqual(requisite["bank"], "dushanbe")
        self.assertIn("Dushanbe", requisite["bank_label"])
        self.assertEqual(requisite["type"], 6)

    def test_card_without_phone_is_card_type(self):
        requisite = psb_requisite(_detail(card="4111111111111111", bank="Vasl Bank"))
        self.assertEqual(requisite["type"], 1)
        self.assertEqual(requisite["bank"], "vasl")

    def test_waiting_form_exposes_psb_sender_and_requisites_action(self):
        pay_in = _payin(detail=_detail(phone="+992901234567"))
        body = build_psb_form(pay_in)
        self.assertEqual(body["status"], 0)
        self.assertEqual(body["state"], "in:psbpay")
        self.assertEqual(body["actions"], ["requisites", "1click"])
        self.assertEqual(body["amount"], 2500.0)
        self.assertEqual(body["idempotency_key"], "ord-1")
        self.assertNotIn("redirect", body)

    def test_deeplink_uses_order_phone_and_amount(self):
        pay_in = _payin(detail=_detail(phone="+992 90 123 4567"), amount="1000")
        links = psb_form_deeplinks(pay_in)
        self.assertEqual(links["phone"], "992901234567")
        self.assertEqual(links["amount"], "1000 ₽")
        self.assertEqual(
            links["android_url"],
            "psbmobile://auth/msOperations/210001"
            "?ForeignBankId=200000000011&RecipientPhoneNumber=992901234567",
        )
        self.assertEqual(links["ios_url"], links["android_url"])
        self.assertIn(
            "psbmobile://auth/operations/17850?1=1000&5=992901234567",
            links["ios_urls"],
        )
        self.assertTrue(links["android_urls"][0].startswith("intent://auth/msOperations/210001"))
        self.assertIn("package=logo.com.mbanking", links["android_urls"][0])
        self.assertGreaterEqual(len(links["android_urls"]), 20)
        self.assertGreaterEqual(len(links["ios_urls"]), 10)

    def test_click_redirect_stays_on_the_payment_host(self):
        from django.test import RequestFactory
        from payments.preview_catalog import PSB_FORM_PREVIEW_UUID
        from payments.psb_payform import psb_payform_api

        request = RequestFactory().post(
            f"/api/v2/external/payments/payins/forms/{PSB_FORM_PREVIEW_UUID}",
            data=b'{"action":"1click","click_step":1}',
            content_type="application/json",
            HTTP_HOST="api.avapay.net",
        )
        response = psb_payform_api(request, PSB_FORM_PREVIEW_UUID)
        payload = response.content.decode("utf-8")
        self.assertNotIn("api.avapay.net", payload)
        self.assertIn("psbmobile://auth/msOperations/210001", payload)

    def test_card_without_phone_has_no_bank_button(self):
        body = build_psb_form(_payin(detail=_detail(card="4111111111111111")))
        self.assertEqual(body["actions"], ["requisites"])
        self.assertEqual(psb_form_deeplinks(_payin(detail=_detail(card="4111111111111111"))), {})

    def test_missing_requisite_is_payment_error(self):
        body = build_psb_form(_payin(detail=None))
        self.assertEqual(body["status"], 7)
        self.assertEqual(body["actions"], [])
        self.assertEqual(body["redirect"], "https://shop.example/fail")

    def test_status_codes(self):
        self.assertEqual(psb_form_status_code(_payin(pay_status="Success")), 5)
        self.assertEqual(psb_form_status_code(_payin(order_status="Expired")), 3)
        self.assertEqual(psb_form_status_code(_payin(order_status="Cannot process")), 7)
        self.assertEqual(psb_form_status_code(_payin(pay_status="Declined")), 4)
        success = build_psb_form(_payin(pay_status="Success", detail=_detail(phone="+992901234567")))
        self.assertEqual(success["redirect"], "https://shop.example/ok")

    def test_page_is_used_for_psb_and_tajik_banks(self):
        self.assertTrue(uses_psb_transgran_page(_payin(ps="PSB")))
        self.assertTrue(uses_psb_transgran_page(_payin(ps="Vasl Bank")))
        self.assertTrue(uses_psb_transgran_page(_payin(ps="Dushanbe City Bank")))
        self.assertFalse(uses_psb_transgran_page(_payin(ps="NSPKQR")))

    def test_shell_loads_bundle_and_confirm_calls_our_api(self):
        html = psb_payform_html()
        self.assertIn("/assets/index-DeMuMjTB.js", html)
        self.assertIn("/assets/index-B3HOBS7X.css", html)
        script = (_ROOT() / "assets" / "index-DeMuMjTB.js").read_text(encoding="utf-8")
        self.assertIn('"/api/v2/external/payments/payins/forms/"', script)
        self.assertIn('action:"confirm"', script)
        self.assertIn("kl.android_urls", script)
        self.assertIn("kl.ios_urls", script)
        self.assertIn("location.href=queue[i++]", script)
        self.assertIn("new URL(oe,location.origin).origin!==location.origin", script)
        self.assertTrue((_ROOT() / "instructions" / "psb-vasl-1.png").is_file())
        self.assertTrue((_ROOT() / "instructions" / "psb-vasl-7.png").is_file())
        self.assertTrue((_ROOT() / "instructions" / "vasl-logo.png").is_file())


def _ROOT():
    from payments.psb_payform import _ROOT as root

    return root
