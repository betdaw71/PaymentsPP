from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

from basics.models import Balance, Currency, Language, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from merchant.page_settings import DESIGN_MELBET, DESIGN_PIPAY, default_design, payment_page_template, set_default_design
from payments.deferred_payin import is_deferred_pending, materialize_deferred_payin
from payments.models import PayIn, PayInStatus
from payments.serializers import PayInInvoiceCreateSerializer
from trade.models import InOrder, InOrderStatus


class PaymentPageDesignTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("design-m", "x")
        self.merchant = Merchant.objects.create(user=self.user)

    def test_platform_default_then_merchant_override(self):
        self.assertEqual(default_design(), "auto")
        set_default_design(DESIGN_MELBET)
        self.assertEqual(default_design(), DESIGN_MELBET)
        pay_in = SimpleNamespace(merchant=self.merchant, pipay_session=None, payment_system=None)
        self.assertEqual(payment_page_template(pay_in), "payment_page/pay_melbet.html")
        self.merchant.payment_page_design = DESIGN_PIPAY
        self.assertEqual(payment_page_template(pay_in), "payment_page/pay_pipay.html")

    def test_method_design_beats_merchant(self):
        language = Language.objects.create(name="English")
        currency = Currency.objects.create(symbol="RUB", name="Ruble")
        ozon = PaymentSystem.objects.create(name="Ozon", currency=currency, required_fields={})
        tbank = PaymentSystem.objects.create(name="TBank", currency=currency, required_fields={})
        traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        self.merchant.payment_page_design = DESIGN_MELBET
        self.merchant.save(update_fields=["payment_page_design"])
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=ozon,
            traffic=traffic,
            payment_page_design=DESIGN_PIPAY,
            status=1,
        )
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=tbank,
            traffic=traffic,
            payment_page_design="",
            status=1,
        )
        ozon_payin = SimpleNamespace(
            merchant=self.merchant,
            payment_system=ozon,
            pipay_session=None,
            order=None,
            deferred_ftd=False,
        )
        tbank_payin = SimpleNamespace(
            merchant=self.merchant,
            payment_system=tbank,
            pipay_session=None,
            order=None,
            deferred_ftd=False,
        )
        self.assertEqual(payment_page_template(ozon_payin), "payment_page/pay_pipay.html")
        self.assertEqual(payment_page_template(tbank_payin), "payment_page/pay_melbet.html")

    def test_query_tpl_wins(self):
        self.merchant.payment_page_design = DESIGN_MELBET
        pay_in = SimpleNamespace(merchant=self.merchant, pipay_session=None, payment_system=None)
        self.assertEqual(
            payment_page_template(pay_in, "classic"),
            "payment_page/pay.html",
        )


class DeferredInvoiceCreateTests(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        currency = Currency.objects.create(symbol="RUB", name="Ruble")
        ps = PaymentSystem.objects.create(name="Ozon", currency=currency, required_fields={})
        traffic = TrafficType.objects.create(name="Standard", risk_level=0)
        user = User.objects.create_user("SberObmen", "x")
        bal = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        self.merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=bal,
            frozen_balance=frozen,
            deferred_invoice=True,
        )
        self.ps = ps
        MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=ps,
            traffic=traffic,
            mdr_in=Decimal("10"),
            mdr_out=Decimal("10"),
            min_limit_in=Decimal("100"),
            max_limit_in=Decimal("150000"),
            status=1,
            ftd=False,
        )
        for name in ("New", "In Progress", "Success", "Failed", "Declined"):
            PayInStatus.objects.get_or_create(name=name)
        InOrderStatus.objects.get_or_create(name="New")
        InOrderStatus.objects.get_or_create(name="Cannot process")
        self.user = user

    def _create(self, order_id="so-1"):
        factory = RequestFactory()
        request = factory.post("/api/v1/payments/in/invoice/")
        request.user = self.user
        serializer = PayInInvoiceCreateSerializer(
            data={
                "currency": "RUB",
                "amount": "5000",
                "payment_system": "Ozon",
                "ftd": False,
                "merchant_order_id": order_id,
                "callback_url": "https://example.com/cb",
                "cross_border_currency": "VND",
                "client": {"client_id": "c1"},
            },
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def test_create_does_not_open_shop_order(self):
        pay_in = self._create()
        self.assertTrue(pay_in.deferred)
        self.assertIsNone(pay_in.order_id)
        self.assertEqual(pay_in.status.name, "New")
        self.assertEqual(InOrder.objects.count(), 0)
        self.assertTrue(is_deferred_pending(pay_in))
        body = PayInInvoiceCreateSerializer(pay_in).data
        self.assertTrue(body["deferred"])
        self.assertTrue(body["redirect_url"].endswith(str(pay_in.id)))
        self.assertEqual(body.get("payment_details") or {}, {})

    def test_obtain_materializes_once(self):
        pay_in = self._create("so-2")
        status_new = InOrderStatus.objects.get(name="New")

        def fake_create(**kwargs):
            return InOrder.objects.create(
                amount=pay_in.amount,
                usd_amount=Decimal("1"),
                solution=MerchantSolution.objects.get(merchant=self.merchant, ftd=False),
                status=status_new,
                merchant_order_id=pay_in.merchant_order_id,
                arbitrage_comment="",
                pic="",
            )

        with patch("payments.deferred_payin.InOrder.create", side_effect=fake_create), patch(
            "payments.psp_payin.try_attach_psp_sessions"
        ), patch("payments.psp_payin.ensure_psp_payin_requisites_or_decline"):
            first = materialize_deferred_payin(pay_in)
            second = materialize_deferred_payin(first)

        self.assertEqual(InOrder.objects.count(), 1)
        self.assertEqual(first.id, second.id)
        first.refresh_from_db()
        self.assertFalse(first.deferred)
        self.assertIsNotNone(first.order_id)
        self.assertEqual(first.status.name, "In Progress")
