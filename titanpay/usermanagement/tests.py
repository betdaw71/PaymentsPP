from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase

from basics.models import Language
from merchant.models import Merchant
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
