from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import reverse

from payments.integrations.melbet.mapping import normalize_merchant_method, resolve_method_entry


class XbetNspkMethodTests(SimpleTestCase):
    def test_their_method_name_maps_to_nspk_qr(self):
        self.assertEqual(normalize_merchant_method("nspkmt"), "nspkmt")
        self.assertEqual(normalize_merchant_method("NSPKMT"), "nspkmt")
        self.assertEqual(normalize_merchant_method("ру нспк qr mt"), "nspkmt")
        config = SimpleNamespace(
            method_map={"nspkmt": {"payment_system": "NSPKQR", "currency": "RUB"}},
        )
        entry = resolve_method_entry(config, currency="RUB", method="nspkmt")
        self.assertEqual(entry["payment_system"], "NSPKQR")

    def test_psb_transgran_maps_to_psb(self):
        self.assertEqual(normalize_merchant_method("psb"), "psb")
        self.assertEqual(normalize_merchant_method("PSB"), "psb")
        self.assertEqual(normalize_merchant_method("psb_transgran"), "psb")
        self.assertEqual(normalize_merchant_method("ПСБ трансгран"), "psb")
        config = SimpleNamespace(
            method_map={
                "nspkmt": {"payment_system": "NSPKQR", "currency": "RUB"},
                "psb": {"payment_system": "PSB", "currency": "RUB"},
                "default_rub": {"payment_system": "NSPKQR", "currency": "RUB"},
            },
        )
        entry = resolve_method_entry(config, currency="RUB", method="psb_transgran")
        self.assertEqual(entry["payment_system"], "PSB")
        nspk = resolve_method_entry(config, currency="RUB", method="nspkmt")
        self.assertEqual(nspk["payment_system"], "NSPKQR")
        default = resolve_method_entry(config, currency="RUB", method=None)
        self.assertEqual(default["payment_system"], "NSPKQR")

    def test_existing_latin_methods_stay_put(self):
        self.assertEqual(normalize_merchant_method("card2card_kzt"), "card2card_kzt")

    def test_1xbet_deposit_url(self):
        self.assertEqual(reverse("onexbet:deposit"), "/api/v1/integrations/1xbet/deposit/")
        self.assertEqual(
            reverse("onexbet:status", kwargs={"transaction_id": "11111111-1111-1111-1111-111111111111"}),
            "/api/v1/integrations/1xbet/transactions/11111111-1111-1111-1111-111111111111/",
        )
