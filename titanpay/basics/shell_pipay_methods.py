"""Read-only PiPay method catalog for this shop merchant.

Prints method codes. Does not create a payment.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_pipay_methods.py
"""
from __future__ import annotations

from payments.pipay_client import pipay_list_methods, pipay_method_for


def _rows(data: dict) -> list:
    raw = data.get("data") if isinstance(data, dict) else None
    if isinstance(raw, list):
        return raw
    if isinstance(data.get("result"), list):
        return data["result"]
    return []


def run() -> None:
    ok, data = pipay_list_methods("RUB")
    print(f"methods ok={ok}")
    rows = _rows(data if isinstance(data, dict) else {})
    if not rows:
        print(data)
    codes = []
    for row in rows:
        if isinstance(row, dict):
            code = str(row.get("type") or row.get("method") or row.get("code") or "").strip()
            currency = str(row.get("currency") or "").strip()
            print(f"  {code or row} {currency}".rstrip())
            if code:
                codes.append(code.lower())
        else:
            print(f"  {row}")
    wanted = pipay_method_for("Ozon", "VND")
    print(f"ozon vnd mapping={(wanted or ('', ''))[0]}")
    if wanted and wanted[0].lower() in codes:
        print("RESULT OK")
    elif codes:
        print("RESULT FAIL mapped Vietnam method is absent from the shop catalog")
    else:
        print("RESULT FAIL")


run()
