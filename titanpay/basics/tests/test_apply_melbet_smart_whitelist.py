import os
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from basics.models import Balance, Language
from basics.shell_apply_melbet_smart_whitelist import DEFAULT_IPS, run
from merchant.models import Merchant
from payments.integrations.melbet.auth import MelbetIntegrationAuthentication
from payments.integrations.melbet.crypto import sign_body
from payments.integrations.melbet.models import MelbetIntegrationConfig


class MelbetSmartWhitelistTest(TestCase):
    def setUp(self):
        language = Language.objects.create(name="English")
        user = User.objects.create_user(username="melbet_smart", password="SmartPass1")
        balance = Balance.objects.create(type=0, amount=Decimal("0"))
        frozen = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant = Merchant.objects.create(
            user=user,
            language=language,
            balance=balance,
            frozen_balance=frozen,
        )
        public_key, secret_key = MelbetIntegrationConfig.generate_keys()
        self.secret = secret_key
        self.config = MelbetIntegrationConfig.objects.create(
            merchant=merchant,
            public_key=public_key,
            secret_key=secret_key,
            active=True,
            whitelist_on=False,
            whitelist_ips=["198.51.100.10"],
        )

    def tearDown(self):
        os.environ.pop("APPLY", None)
        os.environ.pop("IPS", None)
        os.environ.pop("MERCHANT", None)

    def test_dry_run_does_not_enable_whitelist(self):
        os.environ.pop("APPLY", None)
        result = run()
        self.config.refresh_from_db()
        self.assertFalse(result["changed"])
        self.assertFalse(self.config.whitelist_on)
        self.assertEqual(self.config.whitelist_ips, ["198.51.100.10"])

    def test_apply_adds_merchant_ips_and_keeps_existing(self):
        os.environ["APPLY"] = "1"
        result = run()
        self.config.refresh_from_db()
        self.assertTrue(result["changed"])
        self.assertTrue(self.config.whitelist_on)
        self.assertEqual(self.config.whitelist_ips[0], "198.51.100.10")
        for ip in DEFAULT_IPS:
            self.assertIn(ip, self.config.whitelist_ips)

        again = run()
        self.assertFalse(again["changed"])
        self.config.refresh_from_db()
        self.assertEqual(len(self.config.whitelist_ips), 1 + len(DEFAULT_IPS))

    def _auth(self, ip: str, forwarded: str | None = None):
        request = APIRequestFactory().get("/api/v1/integrations/melbet_smart/transactions/")
        request.META["HTTP_X_API_KEY"] = self.config.public_key
        request.META["HTTP_X_SIGNATURE"] = sign_body(b"", self.secret)
        request.META["REMOTE_ADDR"] = ip
        if forwarded is not None:
            request.META["HTTP_X_FORWARDED_FOR"] = forwarded
        return MelbetIntegrationAuthentication().authenticate(request)

    def test_whitelist_allows_merchant_ip_and_rejects_others(self):
        os.environ["APPLY"] = "1"
        run()
        user, _auth = self._auth("203.0.113.9", forwarded="213.196.40.87, 10.0.0.1")
        self.assertEqual(user.username, "melbet_smart")
        with self.assertRaises(AuthenticationFailed):
            self._auth("203.0.113.9")
