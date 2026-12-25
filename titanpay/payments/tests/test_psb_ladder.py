"""Лестница открытия ПСБ для Android и iOS."""
from django.test import SimpleTestCase

from payments.psb_ladder import (
    build_psb_platform_ladders,
    psb_android_ladder,
    psb_ios_ladder,
    psb_scheme_ladder,
)


class PsbLadderTest(SimpleTestCase):
    def test_phone_ladder_matches_pipay_variants(self):
        urls = psb_scheme_ladder(phone="+992 91 821 2816", amount="1000.00")
        self.assertEqual(
            urls[0],
            "psbmobile://auth/msOperations/210001"
            "?ForeignBankId=200000000011&RecipientPhoneNumber=992918212816",
        )
        self.assertIn(
            "psbmobile://auth/msOperations/FAST_TRANSFER_TRANSBORDER_OUTCOME_TRANSFER"
            "?ForeignBankId=200000000011&RecipientPhoneNumber=992918212816",
            urls,
        )
        self.assertIn(
            "psbmobile://auth/msOperations/210001"
            "?ForeignBankId=200000000011&ReceiverPhoneNumber=992918212816",
            urls,
        )
        self.assertIn("psbmobile://auth/operations/17850?1=1000&5=992918212816", urls)
        self.assertIn("psbmobile://auth/payments?code=204", urls)
        self.assertIn("psbmobile://auth/payments/191?code=191", urls)
        self.assertIn(
            "ForeignBankId=200000000032&RecipientPhoneNumber=992918212816",
            "".join(urls),
        )

    def test_android_tries_intent_before_each_scheme(self):
        android = psb_android_ladder(phone="992918212816", amount=1000)
        ios = psb_ios_ladder(phone="992918212816", amount=1000)
        self.assertTrue(android[0].startswith("intent://auth/msOperations/210001"))
        self.assertIn("package=logo.com.mbanking", android[0])
        self.assertEqual(android[1], ios[0])
        self.assertFalse(any(item.startswith("intent://") for item in ios))
        self.assertGreater(len(android), len(ios))

    def test_card_or_short_phone_has_no_ladder(self):
        self.assertEqual(build_psb_platform_ladders(phone="4111111111111111"), {})
        self.assertEqual(psb_scheme_ladder(phone=""), [])
