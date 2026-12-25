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
from usermanagement.serializers import RegisterMerchantSerializer


class RegisterMerchantSerializerTests(TestCase):
    def setUp(self):
        Language.objects.create(name="English")

    def test_address_is_not_required(self):
        serializer = RegisterMerchantSerializer(data={
            "username": "merchant_no_address",
            "first_name": "Merchant",
            "password": "password11!Q",
            "password2": "password11!Q",
            "email": "merchant_no_address@mail.ru",
        })

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("address", serializer.errors)

    @patch("usermanagement.serializers.generate_address", return_value="0xgeneratedaddress")
    def test_create_merchant_without_address(self, _mock_generate_address):
        serializer = RegisterMerchantSerializer(data={
            "username": "merchant_created",
            "first_name": "Merchant",
            "password": "password11!Q",
            "password2": "password11!Q",
            "email": "merchant_created@mail.ru",
        })

        self.assertTrue(serializer.is_valid(), serializer.errors)
        user = serializer.save()

        self.assertTrue(User.objects.filter(username="merchant_created").exists())
        merchant = Merchant.objects.get(user=user)
        self.assertEqual(
            merchant.balance.address.get().address_public,
            "0xgeneratedaddress",
        )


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

    def test_head_can_save_merchants_without_teams(self):
        partner_user = User.objects.create_user(username="smart3", password="PartnerAdmin1!", email="smart3@test.com")
        partner = SupportMember.objects.create(user=partner_user, language=self.language, is_partner_admin=True)
        partner.controlled_teams.add(self.team)

        saved = self.head_client.patch(
            f"/api/v1/base/support-member/{partner.id}/",
            {"controlled_teams": [], "controlled_merchants": [str(self.mine.id)]},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        partner.refresh_from_db()
        self.assertFalse(partner.controlled_teams.exists())
        self.assertEqual(set(partner.controlled_merchants.values_list("user__username", flat=True)), {"mine"})

        studio = self.head_client.post(
            "/api/v1/base/creation-studio/pool/",
            {"admin_id": str(partner.id), "merchant_ids": [str(self.mine.id)], "team_ids": []},
            format="json",
        )
        self.assertEqual(studio.status_code, 200, studio.content)
        self.assertEqual(studio.json()["team_ids"], [])

    def test_withdrawals_list_survives_empty_teams_and_missing_user(self):
        from trade.models import WithdrawalRequest
        from trade.serializers import WithdrawalRequestSupportSerializer
        from trade.viewsets import support_withdrawal_queryset

        partner_user = User.objects.create_user(username="smart4", password="PartnerAdmin1!", email="smart4@test.com")
        partner = SupportMember.objects.create(user=partner_user, language=self.language, is_partner_admin=True)
        partner.controlled_merchants.add(self.mine)
        WithdrawalRequest.objects.create(balance=self.mine.balance, address_to="TAddr", from_user=None, amount=Decimal("1"))

        rows = support_withdrawal_queryset(partner)
        self.assertEqual(rows.count(), 1)
        payload = WithdrawalRequestSupportSerializer(rows.first()).data
        self.assertEqual(payload["from_user"], "")

        listed = self._client(partner_user).get("/api/v1/trade/withdrawal-request/")
        self.assertEqual(listed.status_code, 200, listed.content)

    def test_conversion_cascade_map_and_cash_stay_inside_the_pool(self):
        from unittest.mock import patch as mock_patch

        from basics.cash_register import iter_cash_wallet_targets, snapshot as cash_snapshot
        from basics.ops_dashboard import snapshot as ops_snapshot
        from django.test import override_settings
        from django.utils import timezone
        from merchant.models import Agent
        from payments.cascade_board import board
        from payments.currency_map import snapshot as map_snapshot
        from payments.models import PayIn

        partner_user = User.objects.create_user(username="smart5", password="PartnerAdmin1!", email="smart5@test.com")
        partner = SupportMember.objects.create(user=partner_user, language=self.language, is_partner_admin=True)
        partner.controlled_merchants.add(self.mine)
        partner.controlled_teams.add(self.team)
        self.ps.in_on = True
        self.ps.save(update_fields=["in_on"])
        mine_solution = self._solution(self.mine)
        other_solution = self._solution(self.other)
        PayIn.objects.create(
            amount=Decimal("10"),
            currency=self.currency,
            payment_system=self.ps,
            merchant_order_id="mine-order",
            callback_url="https://example.test/cb",
            merchant=self.mine,
        )
        PayIn.objects.create(
            amount=Decimal("20"),
            currency=self.currency,
            payment_system=self.ps,
            merchant_order_id="other-order",
            callback_url="https://example.test/cb",
            merchant=self.other,
        )
        status_row = InOrderStatus.objects.create(name="Created")
        InOrder.objects.create(
            status=status_row,
            solution=mine_solution,
            arbitrage_comment="",
            pic="https://example.test/a",
            amount=Decimal("10"),
        )
        InOrder.objects.create(
            status=status_row,
            solution=other_solution,
            arbitrage_comment="",
            pic="https://example.test/b",
            amount=Decimal("20"),
        )

        now = timezone.now()
        ops = ops_snapshot(now=now, merchant_ids=[self.mine.id], trader_ids=[])
        self.assertEqual(ops["conversion"]["created"], 1)
        self.assertEqual(ops["filter_options"]["merchants"], ["mine"])

        board_data = board(merchant_ids=[self.mine.id], team_ids=[self.team.id])
        self.assertEqual([row["username"] for row in board_data["merchants"]], ["mine"])

        mapped = map_snapshot(merchant_ids=[self.mine.id], team_ids=[self.team.id])
        names = [
            row["name"]
            for currency in mapped["currencies"]
            for row in currency["merchants"]
        ]
        self.assertIn("mine", names)
        self.assertNotIn("other", names)

        own_agent_user = User.objects.create_user(username="own-agent", password="AgentPass1!")
        other_agent_user = User.objects.create_user(username="other-agent", password="AgentPass1!")
        own_agent = Agent.objects.create(user=own_agent_user, language=self.language, balance=Balance.objects.create(type=0, amount=Decimal("5")))
        Agent.objects.create(user=other_agent_user, language=self.language, balance=Balance.objects.create(type=0, amount=Decimal("9")))
        partner.controlled_agents.add(own_agent)

        with mock_patch("basics.cash_register.fetch_cash_wallets_usdt", return_value=(Decimal("0"), [])):
            cash = cash_snapshot(
                team_ids=[self.team.id],
                merchant_ids=[self.mine.id],
                agent_ids=[own_agent.id],
                teamlead_ids=[],
            )
        self.assertTrue(cash["partner_cash"])
        self.assertEqual(cash["liabilities"]["agents"], [])
        self.assertEqual(cash["liabilities"]["teamleads"], [])
        self.assertEqual(cash["memo"]["platform_aggregator"], "0.00")
        self.assertEqual(
            [(row["username"], row["available"]) for row in cash["assets"]["investments"]],
            [("partner55", "1000.00"), ("partner77", "500.00")],
        )
        # Вложения вычитаются из итоговой кассы.
        self.assertEqual(cash["assets"]["investments_total"], "1500.00")

        with override_settings(CASH_REGISTER_TRC20_WALLET="TPlatformWallet", CASH_REGISTER_EXTRA_WALLETS="", CASH_REGISTER_INCLUDE_TRADER_WALLETS="0"):
            self.assertEqual(iter_cash_wallet_targets(trader_team_ids=[]), [])
            self.assertIn(("TPlatformWallet", "platform_wallet"), iter_cash_wallet_targets())

        agents = self._client(partner_user).get("/api/v1/base/balance/support-agent/")
        self.assertEqual(agents.status_code, 200, agents.content)
        self.assertEqual([row["username"] for row in agents.json()], ["own-agent"])

        teams = self._client(partner_user).get("/api/v1/base/trading-team/support/")
        self.assertEqual(teams.status_code, 200, teams.content)
        self.assertEqual([row["team_name"] for row in teams.json()["data"]], ["Mine team"])

    def test_head_sees_a_team_that_was_not_assigned_to_him(self):
        listed = self.head_client.get("/api/v1/base/trading-team/support/")
        self.assertEqual(listed.status_code, 200, listed.content)
        names = {row["team_name"] for row in listed.json()["data"]}
        self.assertEqual(names, {"Mine team", "Other team"})
        self.assertFalse(self.head.controlled_teams.exists())
        self.assertEqual({row["max_open_per_detail"] for row in listed.json()["data"]}, {4})

    def test_head_sets_team_open_order_limit(self):
        saved = self.head_client.post(
            f"/api/v1/base/trader-team/{self.team.id}/set_routing/",
            {"max_open_per_detail": 6},
            format="json",
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.team.refresh_from_db()
        self.assertEqual(self.team.max_open_per_detail, 6)

        bad = self.head_client.post(
            f"/api/v1/base/trader-team/{self.team.id}/set_routing/",
            {"max_open_per_detail": 80},
            format="json",
        )
        self.assertEqual(bad.status_code, 400, bad.content)
