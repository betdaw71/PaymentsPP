import os
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from basics.exchange_bot_desk import seal
from basics.exchange_bot_stats import snapshot
from basics.models import Balance, Currency, ExchangeBotSettings, Language, PaymentSystem, TrafficType
from merchant.models import Merchant, MerchantSolution
from payments.models import Client, PayIn, PayInStatus
from trade.models import InOrder, InOrderStatus
from usermanagement.models import SupportMember


class ExchangeBotStatsTests(TestCase):
    def setUp(self):
        os.environ.setdefault("PLATFORM_GATE", "test-gate")
        language = Language.objects.create(name="Russian")
        Language.objects.create(name="English")
        currency = Currency.objects.create(name="Ruble", symbol="RUB")
        ps = PaymentSystem.objects.create(
            name="Sber",
            currency=currency,
            required_fields={"card_number": {"regex": r"^\d+$", "pattern": "card"}},
        )
        traffic = TrafficType.objects.create(name="Gamble")
        self.user = User.objects.create_user(username="rubix", password="Merchant1!", email="rubix@test.com")
        self.merchant = Merchant.objects.create(
            user=self.user,
            language=language,
            balance=Balance.objects.create(type=0),
            frozen_balance=Balance.objects.create(type=1),
        )
        self.token = Token.objects.create(user=self.user)
        solution = MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=ps,
            traffic=traffic,
            mdr_in=Decimal("1"),
            mdr_out=Decimal("1"),
        )
        status_ok = PayInStatus.objects.create(name="Success")
        status_bad = PayInStatus.objects.create(name="Declined")
        order_status = InOrderStatus.objects.create(name="Completed")
        order = InOrder.objects.create(
            status=order_status,
            solution=solution,
            usd_amount=Decimal("12.50"),
            amount=Decimal("1000"),
            arbitrage_comment="",
            pic="https://example.test/a",
        )
        tg = Client.objects.create(merchant=self.merchant, client_id="tg-100")
        other = Client.objects.create(merchant=self.merchant, client_id="shop-1")
        PayIn.objects.create(
            amount=Decimal("1000"),
            merchant=self.merchant,
            merchant_order_id="bot-1",
            callback_url="https://example.test/cb",
            status=status_ok,
            client=tg,
            order=order,
        )
        PayIn.objects.create(
            amount=Decimal("500"),
            merchant=self.merchant,
            merchant_order_id="bot-2",
            callback_url="https://example.test/cb",
            status=status_bad,
            client=tg,
        )
        PayIn.objects.create(
            amount=Decimal("9000"),
            merchant=self.merchant,
            merchant_order_id="shop-9",
            callback_url="https://example.test/cb",
            status=status_ok,
            client=other,
        )
        self.head = User.objects.create_user(username="head", password="HeadPass1!", email="head@test.com")
        SupportMember.objects.create(user=self.head, language=language, is_head=True)
        ExchangeBotSettings.objects.update_or_create(
            pk=1,
            defaults={"config": {}, "secrets": seal({"titanpay_token": self.token.key}, settings.SECRET_KEY)},
        )

    def test_snapshot_counts_only_telegram_clients(self):
        data = snapshot(token=self.token.key, preset="today", now=timezone.now())
        self.assertTrue(data["linked"])
        self.assertEqual(data["merchant"], "rubix")
        self.assertEqual(data["kpi"]["created"], 2)
        self.assertEqual(data["kpi"]["success"], 1)
        self.assertEqual(data["kpi"]["declined"], 1)
        self.assertEqual(data["kpi"]["turnover_usd"], "12.50")
        self.assertEqual(data["kpi"]["turnover_rub"], "1000.00")
        self.assertEqual(data["kpi"]["clients"], 1)
        self.assertEqual(data["kpi"]["conversion"], "50.00")
        self.assertTrue(any(row["usd"] == "12.50" for row in data["daily"]))

    def test_cabinet_endpoint_uses_the_saved_token(self):
        client = APIClient()
        token, _created = Token.objects.get_or_create(user=self.head)
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        response = client.get("/api/v1/base/exchange-bot/stats/", {"preset": "today"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["kpi"]["success"], 1)
        self.assertNotIn(self.token.key, response.content.decode())
