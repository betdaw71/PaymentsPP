from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from payments import prochub_client as prh
from payments.payin_remap import local_kzt_cascade_for


def _trader(username):
    return SimpleNamespace(user=SimpleNamespace(username=username))


@override_settings(
    PROCHUB_TRADER_USERNAME="prochub1",
    PROCHUB_LOCAL_TRADER_USERNAME="prochub_local",
    PROCHUB_API_KEY="main-key",
    PROCHUB_SECRET_KEY="main-secret",
    PROCHUB_MERCHANT_ID="main-merchant",
    PROCHUB_LOCAL_API_KEY="",
    PROCHUB_LOCAL_SECRET_KEY="",
    PROCHUB_LOCAL_MERCHANT_ID="local-merchant",
)
class ProchubCabinetTests(SimpleTestCase):
    def test_both_traders_are_prochub(self):
        self.assertTrue(prh.is_prochub_trader(_trader("prochub1")))
        self.assertTrue(prh.is_prochub_trader(_trader("prochub_local")))
        self.assertFalse(prh.is_prochub_trader(_trader("patriot1")))
        self.assertFalse(prh.is_prochub_trader(_trader("patriot_local_kzt")))

    def test_cabinet_by_trader(self):
        self.assertEqual(prh._cabinet_of(_trader("prochub1")), "main")
        self.assertEqual(prh._cabinet_of(_trader("prochub_local")), "local")

    @override_settings(PROCHUB_LOCAL_TRADER_USERNAME="patriot_local_kzt")
    def test_patriot_local_is_not_a_prochub_cabinet(self):
        self.assertEqual(prh.prochub_local_trader_username(), "")
        self.assertFalse(prh.is_prochub_trader(_trader("patriot_local_kzt")))

    def test_local_falls_back_to_main_keys_but_keeps_own_merchant(self):
        self.assertEqual(prh._api_key("local"), "main-key")
        self.assertEqual(prh._secret_key("local"), "main-secret")
        self.assertEqual(prh._merchant_id("local"), "local-merchant")
        self.assertEqual(prh._merchant_id("main"), "main-merchant")

    @override_settings(PROCHUB_LOCAL_API_KEY="local-key", PROCHUB_LOCAL_SECRET_KEY="local-secret")
    def test_local_own_keys_win(self):
        self.assertEqual(prh._api_key("local"), "local-key")
        self.assertEqual(prh._secret_key("local"), "local-secret")
        self.assertEqual(prh._api_key("main"), "main-key")

    def test_signature_uses_cabinet_secret(self):
        with override_settings(PROCHUB_LOCAL_SECRET_KEY="local-secret"):
            main = prh._sign_request(method="POST", url="u", body="{}", cabinet="main")
            local = prh._sign_request(method="POST", url="u", body="{}", cabinet="local")
        self.assertNotEqual(main, local)

    @override_settings(
        PROCHUB_INVOICE_TYPE_MAP='{"C2C":"CARD","PHONEKZT":"SBP"}',
        PROCHUB_LOCAL_INVOICE_TYPE_MAP='{"PHONEKZT":"SBP_LOCAL"}',
    )
    def test_invoice_type_override_for_local(self):
        self.assertEqual(prh.prochub_invoice_type_for("PHONEKZT", "main"), "SBP")
        self.assertEqual(prh.prochub_invoice_type_for("PHONEKZT", "local"), "SBP_LOCAL")
        self.assertEqual(prh.prochub_invoice_type_for("C2C", "local"), "CARD")


class LocalCascadeTests(SimpleTestCase):
    @override_settings(
        PROCHUB_TRADER_USERNAME="prochub1",
        PROCHUB_LOCAL_TRADER_USERNAME="patriot_local_kzt",
    )
    def test_patriot_local_is_last_in_default_local_cascade(self):
        ps = SimpleNamespace(name="PHONEKZT", currency=SimpleNamespace(symbol="KZT"))
        merchant = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        cascade = local_kzt_cascade_for(merchant, ps)
        ordered = sorted(cascade, key=cascade.get)
        self.assertEqual(ordered[-3:], ["prochub1", "nexus_local_kzt", "patriot_local_kzt"])
