"""Выпустить read-only ключ отчёта Melbet. Платёжный ключ не меняется.

На сервере, из каталога проекта:

  docker compose exec -T -e APPLY=1 -e MERCHANT=melbet app \\
    python manage.py shell < titanpay/basics/shell_issue_melbet_report_key.py

Повторный запуск печатает уже выданный ключ. Новый ключ вместо старого:

  docker compose exec -T -e APPLY=1 -e ROTATE=1 -e MERCHANT=melbet app \\
    python manage.py shell < titanpay/basics/shell_issue_melbet_report_key.py
"""
from __future__ import annotations

import os

from payments.integrations.melbet.models import MelbetIntegrationConfig

APPLY = os.environ.get("APPLY") == "1"
ROTATE = os.environ.get("ROTATE") == "1"
MERCHANT = (os.environ.get("MERCHANT") or "melbet").strip()


def run() -> None:
    config = (
        MelbetIntegrationConfig.objects.select_related("merchant__user")
        .filter(merchant__user__username=MERCHANT)
        .first()
    )
    if config is None:
        print(f"no Melbet integration for {MERCHANT}")
        return
    if not APPLY:
        if config.report_public_key and not ROTATE:
            print(f"report key already issued for {MERCHANT}. Set APPLY=1 to print it")
        else:
            print(f"dry-run: would issue a report key for {MERCHANT}. Set APPLY=1")
        return
    if config.report_public_key and not ROTATE:
        print(f"report key already issued for {MERCHANT} (set ROTATE=1 to replace)")
    else:
        public_key, secret_key = MelbetIntegrationConfig.generate_keys()
        config.report_public_key = public_key
        config.report_secret_key = secret_key
        config.report_active = True
        config.save(update_fields=["report_public_key", "report_secret_key", "report_active", "updated_at"])
        print(f"report key issued for {MERCHANT}")
    print(f"report_active={config.report_active}")
    print(f"report_public_key={config.report_public_key}")
    print(f"report_secret_key={config.report_secret_key}")
    print("whitelist_on=" + ("1" if config.whitelist_on else "0"))


run()
