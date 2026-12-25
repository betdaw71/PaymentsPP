"""Unit tests for PSB mobcom deeplinks extracted from 3dkassa."""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest import TestCase

from payments.psb_deeplinks import (
    PSB_MOBCOM_OPERATION_CODE,
    build_psb_checkout,
    build_psb_mobcom_deeplink_candidates,
    build_psb_mobcom_uri,
    format_tajik_phone_display,
    get_psb_mobcom_primary_deeplink,
    looks_like_psb_mobcom,
    tajik_local_phone,
    uses_psb_mobcom_page,
)


class PsbDeeplinkTests(TestCase):
    def test_phone_normalization_from_3dkassa_sample(self):
        self.assertEqual(tajik_local_phone("+992 91 851 8283"), "918518283")
        self.assertEqual(tajik_local_phone("992918518283"), "918518283")
        self.assertEqual(tajik_local_phone("918518283"), "918518283")
        self.assertEqual(
            format_tajik_phone_display("+992918518283"),
            "+992 91 851 8283",
        )

    def test_android_deeplink_matches_3daccept(self):
        url = build_psb_mobcom_uri(phone="+992918518283", amount=500)
        self.assertEqual(
            url,
            f"psbmobile://auth/operations?code={PSB_MOBCOM_OPERATION_CODE}&1=918518283&2=500",
        )

    def test_ios_cascade_schemes(self):
        candidates = build_psb_mobcom_deeplink_candidates(phone="918518283", amount="500.00")
        # psbmobile совпадает с android URL и дедупится; iOS-каскад — 4 уникальные схемы.
        schemes = [c["scheme"] for c in candidates if c["type"] == "ios"]
        self.assertEqual(
            schemes,
            [
                "com.dvoe.teaceremony",
                "com.vasin.CoffeeAddicted",
                "uz.bc.nalichnost",
                "uz.svoybyudzhet",
            ],
        )
        android = [c["url"] for c in candidates if c["type"] == "android"]
        self.assertTrue(android[0].startswith("intent://auth/operations?"))
        self.assertIn("package=logo.com.mbanking", android[0])
        self.assertTrue(android[1].startswith("psbmobile://auth/operations?"))
        primary = get_psb_mobcom_primary_deeplink(phone="918518283", amount=Decimal("500"))
        self.assertTrue(primary.startswith("intent://auth/operations?"))

    def test_checkout_payload(self):
        checkout = build_psb_checkout(
            amount=500,
            payment_details={
                "phone": "+992918518283",
                "bank": "Вавилон Мобайл",
            },
        )
        self.assertIsNotNone(checkout)
        assert checkout is not None
        self.assertEqual(checkout["operation_code"], "25835")
        self.assertEqual(checkout["phone_local"], "918518283")
        self.assertEqual(checkout["amount"], "500")
        self.assertIn("psbmobile://", checkout["android_url"])
        self.assertEqual(len(checkout["ios_urls"]), 4)
        self.assertTrue(checkout["ios_urls"][0].startswith("com.dvoe.teaceremony://"))

    def test_looks_like_mobcom_vs_vasl(self):
        self.assertTrue(
            looks_like_psb_mobcom({"phone": "+992918518283", "bank": "Вавилон Мобайл"})
        )
        self.assertFalse(
            looks_like_psb_mobcom({"phone": "+992901234567", "bank": "Vasl Bank"})
        )

    def test_uses_psb_mobcom_page(self):
        pay_in = SimpleNamespace(
            payment_system=SimpleNamespace(name="PSB"),
            order=SimpleNamespace(
                payment_details=SimpleNamespace(
                    phone="+992918518283",
                    card_number="",
                    bank_name="Babilon-M",
                    group=None,
                )
            ),
        )
        self.assertTrue(uses_psb_mobcom_page(pay_in))

        vasl = SimpleNamespace(
            payment_system=SimpleNamespace(name="PSB"),
            order=SimpleNamespace(
                payment_details=SimpleNamespace(
                    phone="+992901234567",
                    card_number="",
                    bank_name="Vasl Bank",
                    group=None,
                )
            ),
        )
        self.assertFalse(uses_psb_mobcom_page(vasl))

        no_detail = SimpleNamespace(
            payment_system=SimpleNamespace(name="PSB"),
            order=SimpleNamespace(payment_details=None),
        )
        self.assertFalse(uses_psb_mobcom_page(no_detail))
