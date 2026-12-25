"""melbet_smart: IP whitelist обратной интеграции Melbet.

Адреса от мерчанта (2026-12-21):
  213.196.40.87
  213.196.39.16
  188.42.195.138
  213.183.59.129
  213.226.71.236

Пишет MelbetIntegrationConfig, не APIKeys: депозит и статус идут через
x-api-key / x-signature. Уже записанные адреса сохраняются, новые добавляются.
whitelist_on включается.

  docker compose exec -T app python manage.py shell \\
    < titanpay/basics/shell_apply_melbet_smart_whitelist.py

  docker compose exec -T -e APPLY=1 app python manage.py shell \\
    < titanpay/basics/shell_apply_melbet_smart_whitelist.py
"""
from __future__ import annotations

import ipaddress
import os

from payments.integrations.melbet.models import MelbetIntegrationConfig

MERCHANT = (os.environ.get("MERCHANT") or "melbet_smart").strip() or "melbet_smart"
DEFAULT_IPS = (
    "213.196.40.87",
    "213.196.39.16",
    "188.42.195.138",
    "213.183.59.129",
    "213.226.71.236",
)


def _apply() -> bool:
    return (os.environ.get("APPLY") or "").strip().lower() in {"1", "true", "yes", "on"}


def _parse_ips(raw: str | None) -> list[str]:
    source = DEFAULT_IPS if not raw or not raw.strip() else raw.replace(";", ",").replace("\n", ",").split(",")
    out: list[str] = []
    seen: set[str] = set()
    for part in source:
        ip = str(part).strip()
        if not ip or ip in seen:
            continue
        try:
            ipaddress.ip_address(ip)
        except ValueError as exc:
            raise SystemExit(f"ERROR: неверный IP {ip}") from exc
        seen.add(ip)
        out.append(ip)
    if not out:
        raise SystemExit("ERROR: список IP пуст")
    return out


def run() -> dict:
    apply = _apply()
    target = _parse_ips(os.environ.get("IPS"))
    print(f"APPLY={int(apply)}  merchant={MERCHANT}  ips={len(target)}")
    for ip in target:
        print(f"  + {ip}")

    config = (
        MelbetIntegrationConfig.objects.select_related("merchant__user")
        .filter(merchant__user__username__iexact=MERCHANT)
        .first()
    )
    if config is None:
        raise SystemExit(f"ERROR: нет интеграции Melbet для {MERCHANT}")

    old = [str(ip).strip() for ip in (config.whitelist_ips or []) if str(ip).strip()]
    merged = list(old)
    for ip in target:
        if ip not in merged:
            merged.append(ip)
    added = [ip for ip in target if ip not in old]
    print(
        f"  config whitelist_on={int(config.whitelist_on)} "
        f"ips={len(old)} → {len(merged)}"
    )
    if added:
        print("  add: " + ", ".join(added))
    else:
        print("  add: none")

    if not added and config.whitelist_on:
        print("  already up to date")
        print("DONE")
        return {
            "merchant": MERCHANT,
            "whitelist_on": True,
            "whitelist_ips": merged,
            "changed": False,
        }

    if not apply:
        print("Dry run. Re-run with APPLY=1.")
        print("DONE")
        return {
            "merchant": MERCHANT,
            "whitelist_on": config.whitelist_on,
            "whitelist_ips": old,
            "changed": False,
        }

    config.whitelist_ips = merged
    config.whitelist_on = True
    config.save(update_fields=["whitelist_ips", "whitelist_on", "updated_at"])
    print("  APPLIED")
    print(f"  whitelist_on=1")
    print("  whitelist_ips=" + ", ".join(merged))
    print("DONE")
    return {
        "merchant": MERCHANT,
        "whitelist_on": True,
        "whitelist_ips": merged,
        "changed": True,
    }


if not str(__name__).startswith("basics."):
    run()
