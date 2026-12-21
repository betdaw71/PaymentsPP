from __future__ import annotations

from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from payments.integrations.melbet.crypto import verify_body
from payments.integrations.melbet.models import MelbetIntegrationConfig
from trade.utils import get_client_ip


class MelbetIntegrationAuthentication(BaseAuthentication):
    """x-api-key + x-signature (HMAC-SHA256 raw body). Does not use Token/SHA256 Merchant API."""

    keyword = "Melbet"
    key_field = "public_key"
    secret_field = "secret_key"
    active_field = "active"

    def authenticate(self, request):
        api_key = request.headers.get("x-api-key") or request.META.get("HTTP_X_API_KEY")
        signature = request.headers.get("x-signature") or request.META.get("HTTP_X_SIGNATURE")
        if not api_key:
            raise AuthenticationFailed("x-api-key required")
        if not signature:
            raise AuthenticationFailed("x-signature required")

        try:
            config = MelbetIntegrationConfig.objects.select_related("merchant__user").get(
                **{self.key_field: api_key, self.active_field: True},
            )
        except MelbetIntegrationConfig.DoesNotExist as exc:
            raise AuthenticationFailed("Invalid API key") from exc

        secret = getattr(config, self.secret_field, "") or ""
        body = b"" if request.method == "GET" else (request.body or b"")
        if not secret or not verify_body(body, signature, secret):
            raise AuthenticationFailed("Unvalid signature")

        if config.whitelist_on:
            client_ip = (get_client_ip(request) or "").strip()
            raw_allowed = config.whitelist_ips if isinstance(config.whitelist_ips, list) else []
            allowed = {str(ip).strip() for ip in raw_allowed if str(ip).strip()}
            if client_ip not in allowed:
                raise AuthenticationFailed("IP not in whitelist")

        request.melbet_config = config
        return (config.merchant.user, None)


class MelbetReportAuthentication(MelbetIntegrationAuthentication):
    """Read-only report key. The payment key is a different field and does not match."""

    key_field = "report_public_key"
    secret_field = "report_secret_key"
    active_field = "report_active"
