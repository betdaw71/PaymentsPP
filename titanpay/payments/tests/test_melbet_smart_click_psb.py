import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import RequestFactory, SimpleTestCase, TestCase

from payments.click_checkout import (
    build_click_psb_checkout,
    click_psb_checkout_for_payin,
    uses_click_psb_page,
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
    def test_live_psb_no_longer_uses_click_page(self):
        self.assertFalse(uses_click_psb_page(_pay_in()))
        self.assertFalse(uses_click_psb_page(_pay_in(username="1xbet")))
        self.assertFalse(uses_melbet_smart_click_psb(_pay_in(username="1xbet")))
        self.assertFalse(uses_click_psb_page(_pay_in(username="melbet")))
        self.assertFalse(uses_click_psb_page(_pay_in(username="shop")))
        self.assertFalse(uses_click_psb_page(_pay_in(ps="SBP")))
        self.assertFalse(uses_click_psb_page(_pay_in(username="1xbet", ps="NSPKQR")))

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
        self.assertIsNone(click_psb_checkout_for_payin(_pay_in(), details, "1500"))
        self.assertIsNone(click_psb_checkout_for_payin(_pay_in(username="1xbet"), details, "1500"))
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


class ClickPsbPaymentPageRoutingTests(TestCase):
    def setUp(self):
        from basics.models import Balance, Currency, PaymentSystem
        from merchant.models import Merchant
        from payments.models import PayIn, PayInStatus

        self.factory = RequestFactory()
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields={"phone": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        self.nspk = PaymentSystem.objects.create(
            name="NSPKQR",
            currency=self.rub,
            required_fields={"qr_payload": {}},
            usdt_exchange_rate=Decimal("90"),
        )
        self.status = PayInStatus.objects.create(name="In Progress")
        self.PayIn = PayIn
        self.Merchant = Merchant
        self.Balance = Balance

    def _merchant(self, username):
        user = User.objects.create_user(username=username, password="x")
        return self.Merchant.objects.create(
            user=user,
            balance=self.Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=self.Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def _payin(self, merchant, payment_system, order_id):
        return self.PayIn.objects.create(
            id=uuid4(),
            amount=Decimal("500"),
            currency=self.rub,
            payment_system=payment_system,
            merchant_order_id=order_id,
            callback_url="https://merchant.example/cb",
            status=self.status,
            merchant=merchant,
        )

    def _page(self, pay_in):
        from payments.payment_page import payment_page

        response = payment_page(self.factory.get(f"/{pay_in.id}/"), pay_in.id)
        return response.content.decode("utf-8")

    def _assert_psb_form(self, body):
        self.assertIn("/assets/index-DeMuMjTB.js?v=psb-same-page", body)
        self.assertNotIn("checkout = data.click_checkout;", body)
        self.assertNotIn("MELBET", body)

    def test_1xbet_psb_opens_vasl_form(self):
        pay_in = self._payin(self._merchant("1xbet"), self.psb, "1xbet-psb")
        self._assert_psb_form(self._page(pay_in))

    def test_melbet_smart_psb_opens_vasl_form(self):
        pay_in = self._payin(self._merchant("melbet_smart"), self.psb, "smart-psb")
        self._assert_psb_form(self._page(pay_in))

    def test_melbet_psb_opens_vasl_form(self):
        pay_in = self._payin(self._merchant("melbet"), self.psb, "melbet-psb")
        self._assert_psb_form(self._page(pay_in))

    def test_other_merchant_psb_keeps_form_shell(self):
        pay_in = self._payin(self._merchant("shop"), self.psb, "shop-psb")
        self._assert_psb_form(self._page(pay_in))

    def test_melbet_design_does_not_replace_psb_form(self):
        merchant = self._merchant("melbet_smart")
        merchant.payment_page_design = "melbet"
        merchant.save(update_fields=["payment_page_design"])
        pay_in = self._payin(merchant, self.psb, "smart-psb-design")
        self._assert_psb_form(self._page(pay_in))

    def test_1xbet_and_melbet_smart_psb_pages_match(self):
        smart = self._payin(self._merchant("melbet_smart"), self.psb, "smart-same")
        xbet = self._payin(self._merchant("1xbet"), self.psb, "1xbet-same")
        self.assertEqual(self._page(smart), self._page(xbet))

    def test_1xbet_psb_form_returns_vasl_deeplink(self):
        from basics.models import (
            Language,
            PaymentDetails,
            PaymentDetailsGroup,
            Trader,
            TraderTeam,
            TrafficType,
        )
        from merchant.models import MerchantSolution
        from payments.psb_payform import psb_payform_api
        from trade.models import InOrder, InOrderStatus

        merchant = self._merchant("1xbet")
        traffic = TrafficType.objects.create(name="Standard")
        language = Language.objects.create(name="Russian")
        team = TraderTeam.objects.create(name="1xbet-psb-team")
        trader = Trader.objects.create(
            user=User.objects.create_user(username="1xbet_psb_trader", password="x"),
            team=team,
            language=language,
            currency=self.rub,
            balance_usdt=self.Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=self.Balance.objects.create(type=1, amount=Decimal("0")),
        )
        group = PaymentDetailsGroup.objects.create(
            trader=trader,
            currency=self.rub,
            payment_system=self.psb,
            status=1,
            in_active=True,
            work_type="by_card",
            owner="KARIMOV BILOLIDDIN",
            bank_name="Vasl Bank",
            limit_per_period=Decimal("1000000"),
        )
        detail = PaymentDetails.objects.create(
            group=group,
            status=1,
            phone="+992901234567",
            bank_name="Vasl Bank",
            deposit_number="10000000000000000901",
        )
        solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.psb,
            traffic=traffic,
            status=1,
            ftd=False,
            mdr_in=Decimal("9"),
            mdr_out=Decimal("9"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("125000"),
        )
        order_status = InOrderStatus.objects.create(name="New")
        order = InOrder.objects.create(
            status=order_status,
            amount=Decimal("1500"),
            solution=solution,
            payment_details=detail,
            arbitrage_comment="",
            merchant_order_id="1xbet-psb-form",
            pic="",
        )
        pay_in = self._payin(merchant, self.psb, "1xbet-psb-form")
        pay_in.order = order
        pay_in.amount = Decimal("1500")
        pay_in.save(update_fields=["order", "amount"])

        show = psb_payform_api(
            self.factory.post(
                f"/api/v2/external/payments/payins/forms/{pay_in.id}",
                data=b'{"action":"show"}',
                content_type="application/json",
            ),
            pay_in.id,
        )
        shown = json.loads(show.content.decode("utf-8"))["response"]
        self.assertEqual(shown["status"], 0)
        self.assertEqual(shown["requisite"]["requisite"], "+992901234567")
        self.assertEqual(shown["requisite"]["bank"], "vasl")
        self.assertEqual(shown["actions"], ["requisites", "1click"])

        click = psb_payform_api(
            self.factory.post(
                f"/api/v2/external/payments/payins/forms/{pay_in.id}",
                data=b'{"action":"1click","click_step":1}',
                content_type="application/json",
                HTTP_HOST="api.avapay.net",
            ),
            pay_in.id,
        )
        clicked = json.loads(click.content.decode("utf-8"))["response"]
        self.assertIn("RecipientPhoneNumber=992901234567", clicked["android_url"])
        self.assertEqual(clicked["ios_url"], "bank100000000010://")
        self.assertEqual(clicked["redirect"], f"/paymentRequest/{pay_in.id}/psb-app/")
        self.assertNotIn("api.avapay.net", click.content.decode("utf-8"))

    def test_1xbet_nspk_does_not_open_psb_form(self):
        from django.http import Http404

        pay_in = self._payin(self._merchant("1xbet"), self.nspk, "1xbet-nspk")
        with self.assertRaises(Http404):
            self._page(pay_in)
