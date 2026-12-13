import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from basics.models import Balance, Currency, Language, PaymentSystem, TraderTeam
from merchant.models import Merchant, MerchantSolution
from trade.models import InOrder, InOrderStatus
from trade.viewsets import _support_in_orders_queryset
from usermanagement.models import SupportMember
from usermanagement.scope import support_role


class PartnerAdminPoolTests(TestCase):
    def setUp(self):
        os.environ.setdefault("PLATFORM_GATE", "test-gate")
        self.language = Language.objects.create(name="Russian")
        Language.objects.create(name="English")
        self.currency = Currency.objects.create(name="Ruble", symbol="RUB")
        self.ps = PaymentSystem.objects.create(
            name="Sber",
            currency=self.currency,
            required_fields={"card_number": {"regex": r"^\d+$", "pattern": "card"}},
        )
        self.traffic = __import__("basics.models", fromlist=["TrafficType"]).TrafficType.objects.create(name="Gamble")

        self.head_user = User.objects.create_user(username="head", password="HeadPass1!", email="head@test.com", first_name="Head")
        self.head = SupportMember.objects.create(user=self.head_user, language=self.language, is_head=True)
        self.head_client = self._client(self.head_user)

        self.mine = self._merchant("mine")
        self.other = self._merchant("other")
        self.team = TraderTeam.objects.create(name="Mine team")
        self.other_team = TraderTeam.objects.create(name="Other team")

    def _client(self, user):
        token, _created = Token.objects.get_or_create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        return client

    def _merchant(self, username):
        user = User.objects.create_user(username=username, password="Merchant1!", email=f"{username}@test.com")
        return Merchant.objects.create(
            user=user,
            language=self.language,
            balance=Balance.objects.create(type=0),
            frozen_balance=Balance.objects.create(type=1),
        )

    def _solution(self, merchant):
        return MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=self.ps,
            traffic=self.traffic,
            mdr_in=Decimal("1"),
            mdr_out=Decimal("1"),
        )

    def test_head_assigns_pool_and_partner_sees_only_it(self):
        created = self.head_client.post(
            "/api/v1/base/creation-studio/admin/",
            {
                "username": "smart",
                "email": "smart@test.com",
                "first_name": "Smart",
                "password": "PartnerAdmin1!",
                "password2": "PartnerAdmin1!",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        admin_id = created.json()["id"]

        saved = self.head_client.post(
            "/api/v1/base/creation-studio/pool/",
            {"admin_id": admin_id, "merchant_ids": [str(self.mine.id)], "team_ids": [str(self.team.id)]},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()["merchant_ids"], [str(self.mine.id)])

        partner = User.objects.get(username="smart")
        self.assertEqual(support_role(partner.supportmember), 9)
        partner_client = self._client(partner)

        denied = partner_client.get("/api/v1/base/creation-studio/")
        self.assertEqual(denied.status_code, 403)

        listing = partner_client.get("/api/v1/merchant/merchant/")
        self.assertEqual(listing.status_code, 200, listing.content)
        names = {row["username"] for row in listing.json()}
        self.assertEqual(names, {"mine"})

        head_listing = self.head_client.get("/api/v1/merchant/merchant/")
        head_names = {row["username"] for row in head_listing.json()}
        self.assertIn("other", head_names)

    @patch("usermanagement.serializers.generate_address", return_value="TTestAddress")
    def test_created_merchant_and_support_join_the_pool(self, _address):
        partner_user = User.objects.create_user(username="smart", password="PartnerAdmin1!", email="smart@test.com", first_name="Smart")
        partner = SupportMember.objects.create(user=partner_user, language=self.language, is_partner_admin=True)
        partner.controlled_merchants.add(self.mine)
        partner.controlled_teams.add(self.team)
        client = self._client(partner_user)

        created = client.post(
            "/api/v1/auth/register-merchant/",
            {
                "username": "fresh",
                "first_name": "Fresh",
                "email": "fresh@test.com",
                "password": "MerchantPass1!",
                "password2": "MerchantPass1!",
                "address": "TAddress",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        self.assertTrue(partner.controlled_merchants.filter(user__username="fresh").exists())
        self.assertFalse(self.head.controlled_merchants.filter(user__username="fresh").exists())

        support = client.post(
            "/api/v1/auth/register-support/",
            {
                "username": "helper",
                "first_name": "Helper",
                "email": "helper@test.com",
                "password": "SupportPass1!",
                "password2": "SupportPass1!",
                "controlled_teams": [str(self.other_team.id)],
            },
            format="json",
        )
        self.assertEqual(support.status_code, 201, support.content)
        helper = SupportMember.objects.get(user__username="helper")
        self.assertFalse(helper.is_head)
        self.assertFalse(helper.is_partner_admin)
        self.assertEqual(helper.pool_owner_id, partner.id)
        self.assertEqual(set(helper.controlled_merchants.values_list("user__username", flat=True)), {"mine", "fresh"})
        self.assertEqual(set(helper.controlled_teams.values_list("name", flat=True)), {"Mine team"})
        self.assertFalse(helper.controlled_teams.filter(id=self.other_team.id).exists())

    def test_orders_cover_own_merchants_and_hide_the_rest(self):
        partner_user = User.objects.create_user(username="smart2", password="PartnerAdmin1!", email="smart2@test.com")
        partner = SupportMember.objects.create(user=partner_user, language=self.language, is_partner_admin=True)
        partner.controlled_merchants.add(self.mine)
        status_row = InOrderStatus.objects.create(name="Completed")
        own = InOrder.objects.create(
            status=status_row,
            solution=self._solution(self.mine),
            arbitrage_comment="",
            pic="https://example.test/a",
        )
        foreign = InOrder.objects.create(
            status=status_row,
            solution=self._solution(self.other),
            arbitrage_comment="",
            pic="https://example.test/b",
        )
        visible = set(_support_in_orders_queryset(partner).values_list("id", flat=True))
        self.assertIn(own.id, visible)
        self.assertNotIn(foreign.id, visible)

        head_visible = set(_support_in_orders_queryset(self.head).values_list("id", flat=True))
        self.assertIn(foreign.id, head_visible)
