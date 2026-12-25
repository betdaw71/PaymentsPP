from __future__ import annotations

import os
from pathlib import Path

from django.conf import settings as django_settings
from django.http import FileResponse
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, BasePermission, SAFE_METHODS
from rest_framework.response import Response
from rest_framework import status

from basics.exchange_bot_desk import IMAGE_KEYS, DeskError, editor_state, merge_editor_update, runtime_state, seal, unseal
from basics.models import ExchangeBotSettings
from basics.permissions import HeadSupportPermission


ART_DIR = Path(__file__).resolve().parent / "exchange_bot_art"
UPLOAD_LIMIT = 2_000_000


def _record():
    row, _created = ExchangeBotSettings.objects.get_or_create(pk=1, defaults={"config": {}, "secrets": ""})
    return row


def _secret_key() -> str:
    return django_settings.SECRET_KEY or "exchange-bot"


def _open_secrets(row) -> dict:
    try:
        return unseal(row.secrets or "", _secret_key())
    except DeskError:
        return {}


def _image_urls(request) -> dict:
    urls = {}
    for key in IMAGE_KEYS:
        path = request.build_absolute_uri(f"/api/v1/base/exchange-bot/images/{key}/")
        stamp = ""
        uploaded = _uploaded_path(key)
        if uploaded is not None:
            stamp = str(int(uploaded.stat().st_mtime))
        else:
            bundled = ART_DIR / f"{key}.png"
            if bundled.is_file():
                stamp = str(int(bundled.stat().st_mtime))
        urls[key] = f"{path}?v={stamp}" if stamp else path
    return urls


def _upload_dir() -> Path:
    root = Path(django_settings.MEDIA_ROOT) / "exchange-bot"
    try:
        root.mkdir(parents=True, exist_ok=True)
        return root
    except OSError:
        fallback = Path(__file__).resolve().parent / "exchange_bot_uploads"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _uploaded_path(key: str) -> Path | None:
    folder = _upload_dir()
    for suffix in (".png", ".jpg", ".jpeg", ".webp"):
        path = folder / f"{key}{suffix}"
        if path.is_file():
            return path
    return None


def _image_file(key: str) -> Path | None:
    uploaded = _uploaded_path(key)
    if uploaded is not None:
        return uploaded
    bundled = ART_DIR / f"{key}.png"
    if bundled.is_file():
        return bundled
    return None


@api_view(["GET"])
@permission_classes([HeadSupportPermission])
def exchange_bot_stats(request):
    from basics.exchange_bot_stats import snapshot

    secrets = _open_secrets(_record())
    data = snapshot(
        token=secrets.get("titanpay_token") or secrets.get("avapay_token") or "",
        preset=request.query_params.get("preset"),
        date_from=request.query_params.get("date_from") or request.query_params.get("from"),
        date_to=request.query_params.get("date_to") or request.query_params.get("to"),
    )
    return Response(data)


@api_view(["GET", "PUT"])
@permission_classes([HeadSupportPermission])
def exchange_bot_settings(request):
    row = _record()
    secrets = _open_secrets(row)
    if request.method == "GET":
        updated = row.updated_at.isoformat() if row.updated_at else ""
        return Response(editor_state(row.config or {}, secrets, _image_urls(request), updated))
    try:
        config, secrets = merge_editor_update(row.config or {}, secrets, request.data)
    except DeskError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    row.config = config
    row.secrets = seal(secrets, _secret_key())
    row.save()
    updated = row.updated_at.isoformat() if row.updated_at else ""
    return Response(editor_state(row.config or {}, secrets, _image_urls(request), updated))


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def exchange_bot_runtime(request):
    expected = os.getenv("EXCHANGE_BOT_API_KEY", "")
    provided = request.headers.get("X-Exchange-Bot-Key", "")
    if not expected or not provided or not _same(expected, provided):
        return Response({"detail": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
    row = _record()
    try:
        secrets = unseal(row.secrets or "", _secret_key())
    except DeskError:
        return Response({"detail": "secret store unavailable"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    return Response(runtime_state(row.config or {}, secrets, _image_urls(request)))


class ExchangeImagePermission(BasePermission):
    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True
        return HeadSupportPermission().has_permission(request, view)


@api_view(["GET", "POST", "DELETE"])
@permission_classes([ExchangeImagePermission])
def exchange_bot_image(request, key: str):
    if key not in IMAGE_KEYS:
        return Response({"detail": "unknown image"}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "GET":
        path = _image_file(key)
        if path is None:
            return Response({"detail": "image missing"}, status=status.HTTP_404_NOT_FOUND)
        content_type = "image/png"
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            content_type = "image/jpeg"
        elif path.suffix.lower() == ".webp":
            content_type = "image/webp"
        return FileResponse(path.open("rb"), content_type=content_type)
    folder = _upload_dir()
    if request.method == "DELETE":
        for suffix in (".png", ".jpg", ".jpeg", ".webp"):
            path = folder / f"{key}{suffix}"
            if path.is_file():
                path.unlink()
        return Response({"url": _image_urls(request)[key]})
    upload = request.FILES.get("file")
    if upload is None:
        return Response({"detail": "file is required"}, status=status.HTTP_400_BAD_REQUEST)
    if upload.size > UPLOAD_LIMIT:
        return Response({"detail": "image is larger than 2 MB"}, status=status.HTTP_400_BAD_REQUEST)
    content_type = (upload.content_type or "").lower()
    suffix = { "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp" }.get(content_type)
    if suffix is None:
        return Response({"detail": "upload png, jpeg or webp"}, status=status.HTTP_400_BAD_REQUEST)
    for old in (".png", ".jpg", ".jpeg", ".webp"):
        path = folder / f"{key}{old}"
        if path.is_file():
            path.unlink()
    target = folder / f"{key}{suffix}"
    with target.open("wb") as handle:
        for chunk in upload.chunks():
            handle.write(chunk)
    return Response({"url": _image_urls(request)[key]})


def _same(left: str, right: str) -> bool:
    import hmac

    return hmac.compare_digest(left, right)
