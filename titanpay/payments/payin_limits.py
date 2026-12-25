"""Лимиты времени создания pay-in. Head support меняет их в кабинете."""
from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

DEFAULT_PROVIDER_TIMEOUT_MS = 1500
DEFAULT_CASCADE_BUDGET_MS = 2000
DEFAULT_MAX_CASCADE_PROVIDERS = 2

_BUDGET: ContextVar["PayinBudget | None"] = ContextVar("payin_create_budget", default=None)
_HTTP_CAP_INSTALLED = False


@dataclass
class PayinBudget:
    provider_timeout_ms: int
    cascade_budget_ms: int
    max_cascade_providers: int
    started: float = field(default_factory=time.monotonic)
    attempts: int = 0
    stop_reason: str = ""
    traced: bool = False

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    def remaining_ms(self) -> int:
        return self.cascade_budget_ms - self.elapsed_ms()


def _clamp_int(value, default: int, *, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def limits_payload() -> dict:
    row = _limits_row()
    return {
        "provider_timeout_ms": row.provider_timeout_ms,
        "cascade_budget_ms": row.cascade_budget_ms,
        "max_cascade_providers": row.max_cascade_providers,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def save_limits(data: dict) -> dict:
    row = _limits_row()
    if "provider_timeout_ms" in data:
        row.provider_timeout_ms = _clamp_int(
            data.get("provider_timeout_ms"),
            row.provider_timeout_ms,
            low=300,
            high=15000,
        )
    if "cascade_budget_ms" in data:
        row.cascade_budget_ms = _clamp_int(
            data.get("cascade_budget_ms"),
            row.cascade_budget_ms,
            low=500,
            high=30000,
        )
    if "max_cascade_providers" in data:
        row.max_cascade_providers = _clamp_int(
            data.get("max_cascade_providers"),
            row.max_cascade_providers,
            low=1,
            high=8,
        )
    if row.cascade_budget_ms < row.provider_timeout_ms:
        row.cascade_budget_ms = row.provider_timeout_ms
    row.save()
    return limits_payload()


def _limits_row():
    from payments.models import PayinCreateLimits

    row, _created = PayinCreateLimits.objects.get_or_create(
        pk=1,
        defaults={
            "provider_timeout_ms": DEFAULT_PROVIDER_TIMEOUT_MS,
            "cascade_budget_ms": DEFAULT_CASCADE_BUDGET_MS,
            "max_cascade_providers": DEFAULT_MAX_CASCADE_PROVIDERS,
        },
    )
    return row


def current_budget() -> PayinBudget | None:
    return _BUDGET.get()


@contextmanager
def payin_create_budget():
    """Бюджет на одно создание pay-in. Повторный вход использует тот же бюджет."""
    existing = _BUDGET.get()
    if existing is not None:
        yield existing
        return
    payload = limits_payload()
    budget = PayinBudget(
        provider_timeout_ms=payload["provider_timeout_ms"],
        cascade_budget_ms=payload["cascade_budget_ms"],
        max_cascade_providers=payload["max_cascade_providers"],
    )
    token = _BUDGET.set(budget)
    try:
        yield budget
    finally:
        _BUDGET.reset(token)


def begin_provider_call() -> bool:
    """False — каскад нужно остановить: кончилось время или число провайдеров."""
    budget = _BUDGET.get()
    if budget is None:
        return True
    if budget.attempts >= budget.max_cascade_providers:
        budget.stop_reason = "provider_limit"
        return False
    if budget.remaining_ms() <= 50:
        budget.stop_reason = "time_budget"
        return False
    budget.attempts += 1
    return True


def payin_http_timeout(default):
    """Во время создания pay-in режет таймаут провайдера лимитом и остатком бюджета."""
    budget = _BUDGET.get()
    if budget is None:
        return default
    cap = min(budget.provider_timeout_ms / 1000.0, max(0.1, budget.remaining_ms() / 1000.0))
    if default is None:
        return cap
    if isinstance(default, tuple):
        capped = []
        for part in default:
            if part is None:
                capped.append(cap)
                continue
            try:
                capped.append(min(float(part), cap))
            except (TypeError, ValueError):
                capped.append(cap)
        return tuple(capped)
    try:
        base = float(default)
    except (TypeError, ValueError):
        return cap
    return min(base, cap)


def stop_reason() -> str:
    budget = _BUDGET.get()
    if budget is None:
        return ""
    return budget.stop_reason


def trace_budget_stop(pay_in) -> None:
    budget = _BUDGET.get()
    if budget is None or not budget.stop_reason or budget.traced or pay_in is None:
        return
    budget.traced = True
    from payments.payin_trace import Direction, trace_log

    if budget.stop_reason == "time_budget":
        note = "Отказ: каскад не уложился в лимит времени"
    else:
        note = "Отказ: каскад остановлен по лимиту провайдеров"
    trace_log(
        pay_in=pay_in,
        direction=Direction.ROUTING,
        body={
            "reason": budget.stop_reason,
            "elapsed_ms": budget.elapsed_ms(),
            "cascade_budget_ms": budget.cascade_budget_ms,
            "provider_timeout_ms": budget.provider_timeout_ms,
            "providers_tried": budget.attempts,
            "max_cascade_providers": budget.max_cascade_providers,
        },
        note=note,
    )


def install_http_timeout_cap() -> None:
    global _HTTP_CAP_INSTALLED
    if _HTTP_CAP_INSTALLED:
        return
    import requests

    original = requests.sessions.Session.request

    def _request(self, method, url, **kwargs):
        if _BUDGET.get() is not None:
            kwargs["timeout"] = payin_http_timeout(kwargs.get("timeout"))
        return original(self, method, url, **kwargs)

    requests.sessions.Session.request = _request
    _HTTP_CAP_INSTALLED = True


def response_seconds_by_order(order_ids) -> dict:
    """Секунды ответа мерчанту по id InOrder. Сначала сохранённое поле, иначе trace."""
    from payments.models import PayIn, PayInTraceLog

    ids = [order_id for order_id in order_ids if order_id]
    if not ids:
        return {}
    pay_ins = list(
        PayIn.objects.filter(order_id__in=ids).values(
            "id", "order_id", "merchant_id", "merchant_order_id", "merchant_response_ms"
        )
    )
    result = {}
    missing = []
    for row in pay_ins:
        stored = row.get("merchant_response_ms")
        if stored is not None:
            result[row["order_id"]] = round(stored / 1000.0, 2)
        else:
            missing.append(row)
    if not missing:
        return result

    merchant_ids = {row["merchant_id"] for row in missing if row["merchant_id"]}
    order_keys = {row["merchant_order_id"] for row in missing if row["merchant_order_id"]}
    traces = PayInTraceLog.objects.filter(
        merchant_id__in=merchant_ids,
        merchant_order_id__in=order_keys,
        direction__in=["merchant_request", "merchant_response"],
    ).values("merchant_id", "merchant_order_id", "direction", "created_at")
    by_key = {}
    for row in traces:
        by_key.setdefault((row["merchant_id"], row["merchant_order_id"]), []).append(row)
    for row in missing:
        events = by_key.get((row["merchant_id"], row["merchant_order_id"]), [])
        started = min(
            (item["created_at"] for item in events if item["direction"] == "merchant_request"),
            default=None,
        )
        finished = min(
            (
                item["created_at"]
                for item in events
                if item["direction"] == "merchant_response" and (started is None or item["created_at"] >= started)
            ),
            default=None,
        )
        if started is not None and finished is not None:
            result[row["order_id"]] = round((finished - started).total_seconds(), 2)
    return result
