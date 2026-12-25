from types import SimpleNamespace

from django.test import SimpleTestCase

from payments.integrations.bitwire.callbacks import bitwire_status_for_payin
from payments.integrations.bitwire.services import _issuer_code


class BitwireMappingTest(SimpleTestCase):
    def test_issuer_aliases(self):
        self.assertEqual(_issuer_code("Сбербанк", "SBP"), "sberbank")
        self.assertEqual(_issuer_code("Тинькофф", "C2C"), "tinkoff")
        self.assertEqual(_issuer_code("Vasl Bank", "SBP"), "Vasl Bank")

    def test_success_maps_to_completed(self):
        pay_in = SimpleNamespace(order=SimpleNamespace(status=SimpleNamespace(name="Completed")))
        self.assertEqual(bitwire_status_for_payin(pay_in, "Success"), "COMPLETED")

    def test_expired_order_maps_to_expired(self):
        pay_in = SimpleNamespace(order=SimpleNamespace(status=SimpleNamespace(name="Expired")))
        self.assertEqual(bitwire_status_for_payin(pay_in, "Failed"), "EXPIRED")

    def test_arbitrage_maps_to_dispute(self):
        pay_in = SimpleNamespace(order=SimpleNamespace(status=SimpleNamespace(name="Arbitrage")))
        self.assertEqual(bitwire_status_for_payin(pay_in, "In Progress"), "DISPUTE")

    def test_open_order_has_no_callback_status(self):
        pay_in = SimpleNamespace(order=SimpleNamespace(status=SimpleNamespace(name="New")))
        self.assertIsNone(bitwire_status_for_payin(pay_in, "In Progress"))
