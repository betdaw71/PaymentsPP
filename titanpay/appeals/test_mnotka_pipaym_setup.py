from django.contrib.auth.models import User
from django.test import TestCase

from appeals.models import AppealCounterparty, AppealCounterpartyRole
from appeals.services import chat_role_for_telegram, init_telegram_chat
from basics.models import Trader
from merchant.models import Merchant


def _load_setup():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "basics" / "shell_setup_mnotka_pipaym_appeal.py"
    spec = importlib.util.spec_from_file_location("shell_setup_mnotka_pipaym_appeal", path)
    module = importlib.util.module_from_spec(spec)
    # Script calls run() on import; skip that so the test controls setup.
    source = path.read_text(encoding="utf-8")
    source = source.rsplit("\nrun()\n", 1)[0] + "\n"
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


class MnotkaPipaymAppealSetupTest(TestCase):
    def setUp(self):
        merchant_user = User.objects.create_user(username="pipaym", password="x")
        self.merchant = Merchant.objects.create(user=merchant_user)
        trader_user = User.objects.create_user(username="mnotka", password="x")
        self.trader = Trader.objects.create(user=trader_user)
        self.setup = _load_setup()

    def test_creates_merchant_and_live_trader_counterparties(self):
        merchant_cp = self.setup.ensure_merchant_counterparty()
        trader_cp = self.setup.ensure_trader_counterparty()

        self.assertIsNotNone(merchant_cp)
        self.assertEqual(merchant_cp.role, AppealCounterpartyRole.MERCHANT)
        self.assertEqual(merchant_cp.merchant_id, self.merchant.id)
        self.assertEqual(merchant_cp.name, "PiPayM")

        self.assertIsNotNone(trader_cp)
        self.assertEqual(trader_cp.role, AppealCounterpartyRole.PROVIDER)
        self.assertEqual(trader_cp.trader_username, "mnotka")
        self.assertEqual(trader_cp.psp_provider, "")

        again_merchant = self.setup.ensure_merchant_counterparty()
        again_trader = self.setup.ensure_trader_counterparty()
        self.assertEqual(again_merchant.id, merchant_cp.id)
        self.assertEqual(again_trader.id, trader_cp.id)
        self.assertEqual(AppealCounterparty.objects.filter(merchant=self.merchant).count(), 1)
        self.assertEqual(
            AppealCounterparty.objects.filter(trader_username="mnotka").count(),
            1,
        )

    def test_init_binds_support_groups_and_routes_mnotka(self):
        from appeals.services import _provider_chat

        merchant_cp = self.setup.ensure_merchant_counterparty()
        trader_cp = self.setup.ensure_trader_counterparty()

        ok, message = init_telegram_chat(
            counterparty_id=str(merchant_cp.id),
            chat_id=-100111,
            title="pipaym support",
        )
        self.assertTrue(ok, message)
        ok, message = init_telegram_chat(
            counterparty_id=str(trader_cp.id),
            chat_id=-100222,
            title="mnotka support",
        )
        self.assertTrue(ok, message)

        self.assertEqual(chat_role_for_telegram(-100111), "merchant")
        self.assertEqual(chat_role_for_telegram(-100222), "provider")

        provider_chat = _provider_chat(psp_provider="", trader_username="mnotka")
        self.assertIsNotNone(provider_chat)
        self.assertEqual(provider_chat.telegram_chat_id, -100222)
        self.assertEqual(provider_chat.counterparty_id, trader_cp.id)
