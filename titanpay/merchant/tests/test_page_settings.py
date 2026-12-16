from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from merchant.models import Merchant, PlatformConfig
from usermanagement.models import SupportMember
from basics.models import Language


class MerchantPageSettingsApiTests(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        self.merchant_user = User.objects.create_user("shop", "Shop_2026!")
        self.merchant = Merchant.objects.create(user=self.merchant_user, language=language)
        self.head_user = User.objects.create_user("head", "Head_2026!")
        SupportMember.objects.create(user=self.head_user, language=language, is_head=True)
        self.client = APIClient()
        self.head_token = Token.objects.create(user=self.head_user)
        self.merchant_token = Token.objects.create(user=self.merchant_user)

    def test_head_sets_platform_default_and_merchant_override(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.head_token.key}")
        self.client.force_authenticate(self.head_user)
        res = self.client.patch(
            "/api/v1/merchant/page-defaults/",
            {"payment_page_design": "pipay"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data["payment_page_design"], "pipay")
        self.assertEqual(PlatformConfig.load().payment_page_design, "pipay")

        res = self.client.patch(
            f"/api/v1/merchant/merchant/{self.merchant.id}/page-settings/",
            {"payment_page_design": "classic", "deferred_invoice": True},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.merchant.refresh_from_db()
        self.assertEqual(self.merchant.payment_page_design, "classic")
        self.assertTrue(self.merchant.deferred_invoice)

    def test_merchant_toggles_own_settings(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {self.merchant_token.key}")
        self.client.force_authenticate(self.merchant_user)
        res = self.client.patch(
            f"/api/v1/merchant/merchant/{self.merchant.id}/",
            {"deferred_invoice": True, "payment_page_design": "melbet"},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.merchant.refresh_from_db()
        self.assertTrue(self.merchant.deferred_invoice)
        self.assertEqual(self.merchant.payment_page_design, "melbet")
