from __future__ import annotations

import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from payments.integrations.bitwire.models import BitwireAuthToken, BitwireIntegrationConfig
from payments.integrations.bitwire.signing import signature_matches

TOKEN_TTL = timedelta(hours=24)


class BitwireAuthError(Exception):
    def __init__(self, message: str, *, code: int = 401):
        super().__init__(message)
        self.code = code


def issue_token(email: str, password: str) -> tuple[str, str]:
    email = (email or "").strip()
    password = password or ""
    if not email or not password:
        raise BitwireAuthError("email and password are required", code=400)
    user = User.objects.filter(email__iexact=email, is_active=True).select_related("merchant").first()
    if user is None or not user.check_password(password) or not hasattr(user, "merchant"):
        raise BitwireAuthError("Invalid email or password")
    config = BitwireIntegrationConfig.objects.filter(merchant=user.merchant, active=True).first()
    if config is None:
        raise BitwireAuthError("BitWire integration is not active")
    token = secrets.token_urlsafe(32)
    expires = timezone.now() + TOKEN_TTL
    BitwireAuthToken.objects.create(config=config, token=token, expires_at=expires)
    return token, expires.strftime("%Y-%m-%dT%H:%M:%SZ")


def authenticate_request(request, *, signed_value: str) -> BitwireIntegrationConfig:
    api_key = (request.headers.get("X-Api-Key") or "").strip()
    auth = (request.headers.get("Authorization") or "").strip()
    signature = (request.headers.get("X-Signature") or "").strip()
    if not api_key:
        raise AuthenticationFailed("X-Api-Key is required")
    if not auth.lower().startswith("bearer ") or not auth.split(" ", 1)[1].strip():
        raise AuthenticationFailed("Authorization Bearer token is required")
    token_value = auth.split(" ", 1)[1].strip()
    config = (
        BitwireIntegrationConfig.objects.select_related("merchant", "merchant__user", "merchant__balance")
        .filter(api_key=api_key, active=True)
        .first()
    )
    if config is None:
        raise AuthenticationFailed("Unknown X-Api-Key")
    row = (
        BitwireAuthToken.objects.filter(config=config, token=token_value, expires_at__gt=timezone.now())
        .first()
    )
    if row is None:
        raise AuthenticationFailed("Invalid or expired token")
    if not signature_matches(config.secret_key, signed_value, signature):
        raise AuthenticationFailed("Invalid X-Signature")
    return config
