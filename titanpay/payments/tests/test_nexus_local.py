from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from payments import nexus_client as nx
from payments.payin_remap import local_kzt_cascade_for


def _trader(username):
    return SimpleNamespace(user=SimpleNamespace(username=username))


@override_settings(
    NEXUS_TRADER_USERNAME="nexus1",
    NEXUS_LOCAL_TRADER_USERNAME="nexus_local_kzt",
    NEXUS_API_TOKEN="transgran-token",
    NEXUS_LOCAL_API_TOKEN="",
    NEXUS_LOCAL_PAYMENT_METHOD_MAP='{"C2C":"card","PHONEKZT":"phone"}',
    NEXUS_PAYMENT_BANK="Halyk",
    NEXUS_LOCAL_PAYMENT_BANK="",
)
class NexusLocalCabinetTests(SimpleTestCase):
    def test_both_usernames_are_nexus(self):
        self.assertTrue(nx.is_nexus_trader(_trader("nexus1")))
        self.assertTrue(nx.is_nexus_trader(_trader("nexus_local_kzt")))
        self.assertEqual(nx._cabinet_of(_trader("nexus_local_kzt")), "local")
        self.assertEqual(nx._cabinet_of(_trader("nexus1")), "main")

    def test_local_token_does_not_reuse_the_transgran_token(self):
        self.assertEqual(nx._api_token("main"), "transgran-token")
        self.assertEqual(nx._api_token("local"), "")

    def test_local_card_and_phone_methods(self):
        self.assertEqual(nx.nexus_payment_method_for("C2C", "local"), "card")
        self.assertEqual(nx.nexus_payment_method_for("PHONEKZT", "local"), "phone")

    def test_local_does_not_send_the_transgran_bank(self):
        self.assertEqual(nx._payment_bank("main"), "Halyk")
        self.assertEqual(nx._payment_bank("local"), "")

    @override_settings(NEXUS_CALLBACK_SECRET="main-secret", NEXUS_LOCAL_CALLBACK_SECRET="local-secret")
    def test_callback_accepts_the_local_signing_key(self):
        import hashlib
        import hmac
        from unittest.mock import patch

        raw = b"{}"
        callback_id = "42"
        timestamp = "1800000000"
        prefix = f"{callback_id}.{timestamp}.".encode("utf-8")
        digest = hmac.new(b"local-secret", prefix + raw, hashlib.sha256).hexdigest()
        headers = {
            "X-Callback-Id": callback_id,
            "X-Callback-Timestamp": timestamp,
            "X-Callback-Signature": f"v1={digest}",
        }
        with patch("payments.nexus_client.time.time", return_value=1800000000):
            self.assertTrue(nx.verify_nexus_callback(raw_body=raw, headers=headers))


class NexusLocalCascadeTests(SimpleTestCase):
    def test_nexus_local_sits_before_patriot(self):
        ps = SimpleNamespace(name="C2C", currency=SimpleNamespace(symbol="KZT"))
        merchant = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        cascade = local_kzt_cascade_for(merchant, ps)
        ordered = sorted(cascade, key=cascade.get)
        self.assertLess(ordered.index("nexus_local_kzt"), ordered.index("patriot_local_kzt"))
        self.assertEqual(ordered[-1], "patriot_local_kzt")
