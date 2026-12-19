from unittest.mock import patch

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from merchant.serializers import MerchantSolutionSerializer


class ActiveSolutionPairTest(SimpleTestCase):
    def test_disabled_solution_does_not_block_a_new_card(self):
        serializer = MerchantSolutionSerializer()
        attrs = {"merchant": "m", "payment_system": "ps", "ftd": False, "status": 2}
        self.assertEqual(serializer.validate(attrs), attrs)

    @patch("merchant.serializers.MerchantSolution.objects")
    def test_second_active_card_with_the_same_ftd_is_rejected(self, objects):
        objects.filter.return_value.exists.return_value = True
        serializer = MerchantSolutionSerializer()
        with self.assertRaises(ValidationError) as caught:
            serializer.validate({
                "merchant": "m",
                "payment_system": "ps",
                "ftd": False,
                "status": 1,
            })
        self.assertIn("FTD", str(caught.exception.detail))
        objects.filter.assert_called_once_with(
            merchant="m",
            payment_system="ps",
            ftd=False,
            status=1,
        )

    @patch("merchant.serializers.MerchantSolution.objects")
    def test_the_other_ftd_flag_is_allowed(self, objects):
        objects.filter.return_value.exists.return_value = False
        serializer = MerchantSolutionSerializer()
        attrs = {"merchant": "m", "payment_system": "ps", "ftd": True}
        self.assertEqual(serializer.validate(attrs), attrs)
        objects.filter.assert_called_once_with(
            merchant="m",
            payment_system="ps",
            ftd=True,
            status=1,
        )

    @patch("merchant.serializers.MerchantSolution.objects")
    def test_the_current_row_is_not_treated_as_its_own_duplicate(self, objects):
        objects.filter.return_value.exclude.return_value.exists.return_value = False
        instance = type("Row", (), {
            "pk": "same",
            "status": 1,
            "ftd": False,
            "merchant": "m",
            "payment_system": "ps",
        })()
        serializer = MerchantSolutionSerializer(instance=instance)
        attrs = {"ftd": False}
        self.assertEqual(serializer.validate(attrs), attrs)
        objects.filter.return_value.exclude.assert_called_once_with(pk="same")
