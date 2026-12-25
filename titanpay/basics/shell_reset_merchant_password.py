"""Сброс пароля мерчанта (Melbet и др.) + диагностика 2FA.

  # dry-run
  docker compose exec -T -e USERNAME=melbet app python manage.py shell \\
    < titanpay/basics/shell_reset_merchant_password.py

  # задать пароль
  docker compose exec -T -e APPLY=1 -e USERNAME=melbet -e PASSWORD='New_Strong_Pass!' \\
    app python manage.py shell < titanpay/basics/shell_reset_merchant_password.py

  # сбросить 2FA (если коллеги без OTP)
  docker compose exec -T -e APPLY=1 -e USERNAME=melbet -e PASSWORD='...' -e CLEAR_2FA=1 \\
    app python manage.py shell < titanpay/basics/shell_reset_merchant_password.py
"""
from __future__ import annotations

import os
import secrets
import string

from django.contrib.auth.models import User
from django_otp.plugins.otp_totp.models import TOTPDevice

APPLY = os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}
USERNAME = (os.environ.get("USERNAME") or os.environ.get("MERCHANT") or "melbet").strip()
PASSWORD = (os.environ.get("PASSWORD") or "").strip()
CLEAR_2FA = os.environ.get("CLEAR_2FA", "0").strip().lower() in {"1", "true", "yes", "on"}


def _gen_password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


def run() -> None:
    user = User.objects.filter(username__iexact=USERNAME).first()
    if user is None:
        print(f"  ! user {USERNAME!r} not found")
        return
    devices = list(TOTPDevice.objects.filter(user=user).values("id", "name", "confirmed"))
    print("=" * 60)
    print(f"reset merchant password APPLY={int(APPLY)}")
    print(f"  username   : {user.username}")
    print(f"  active     : {user.is_active}")
    print(f"  usable_pw  : {user.has_usable_password()}")
    print(f"  merchant   : {hasattr(user, 'merchant')}")
    print(f"  2FA devices: {devices}")
    print("=" * 60)

    password = PASSWORD or _gen_password()
    if not APPLY:
        print(f"Dry run. Would set password={'(from PASSWORD)' if PASSWORD else '(generated)'}")
        if CLEAR_2FA:
            print(f"Would delete {len(devices)} TOTP device(s)")
        print("Re-run with APPLY=1 PASSWORD=...")
        return

    user.set_password(password)
    user.is_active = True
    user.save()
    print(f"  ~ password set for {user.username}")
    print(f"  password : {password}")
    if CLEAR_2FA:
        deleted, _ = TOTPDevice.objects.filter(user=user).delete()
        print(f"  ~ cleared 2FA devices: {deleted}")
    elif devices:
        print("  ! 2FA still ON — login needs OTP in field «2fa», or re-run with CLEAR_2FA=1")


run()
