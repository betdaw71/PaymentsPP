import os
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Balance, Language
from basics.shell_setup_fast_agent import run
from merchant.agent_fee import compute_in_order_agent_fee
from merchant.models import Agent, Merchant


class FastAgentSetupTest(TestCase):
    def setUp(self):
        Language.objects.create(name="Russian")
        user = User.objects.create_user(username="express", password="x")
        self.merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("AGENT_PASSWORD", None)
        os.environ.pop("FORCE", None)

    def test_dry_run_creates_nothing(self):
        os.environ.pop("APPLY", None)
        result = run(password="FastPass1")
        self.assertEqual(result, {})
        self.assertFalse(User.objects.filter(username="fast").exists())
        self.merchant.refresh_from_db()
        self.assertIsNone(self.merchant.agent_id)

    def test_apply_creates_agent_at_03_and_binds_express(self):
        os.environ["APPLY"] = "1"
        result = run(password="FastPass1")
        user = User.objects.get(username="fast")
        self.assertTrue(user.check_password("FastPass1"))
        agent = user.agent
        self.merchant.refresh_from_db()
        self.assertEqual(result["commission_percent"], "0.3000")
        self.assertEqual(agent.commission_percent, Decimal("0.3000"))
        self.assertEqual(self.merchant.agent_id, agent.id)
        self.assertIsNotNone(agent.balance_id)
        self.assertIsNotNone(agent.frozen_balance_id)
        order = SimpleNamespace(
            amount=Decimal("10000"),
            usd_amount=Decimal("100"),
            solution=SimpleNamespace(merchant=self.merchant, payment_system=SimpleNamespace(name="C2C")),
        )
        self.assertEqual(compute_in_order_agent_fee(order), Decimal("0.30"))

    def test_second_apply_keeps_password(self):
        os.environ["APPLY"] = "1"
        run(password="FastPass1")
        second = run(password="OtherPass99")
        user = User.objects.get(username="fast")
        self.assertTrue(user.check_password("FastPass1"))
        self.assertFalse(user.check_password("OtherPass99"))
        self.assertEqual(second["password"], "")
        self.assertEqual(Agent.objects.filter(user__username="fast").count(), 1)

    def test_refuses_rebind_without_force(self):
        other_user = User.objects.create_user(username="other_agent", password="x")
        other = Agent.objects.create(
            user=other_user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            commission_percent=Decimal("0.20"),
        )
        self.merchant.agent = other
        self.merchant.save(update_fields=["agent"])
        os.environ["APPLY"] = "1"
        with self.assertRaises(SystemExit):
            run(password="FastPass1")
        self.merchant.refresh_from_db()
        self.assertEqual(self.merchant.agent_id, other.id)
