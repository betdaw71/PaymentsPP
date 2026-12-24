"""SberObmen Ozon Vietnam: readiness, then one live H2H to PiPay.

Dry run prints merchant rate, PiPay group, margin and shop method.
APPLY=1 creates one pay-in and prints routing, shop method and requisites.
Does not change commissions, passwords or API keys.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_test_sberobmen_ozon_vnd.py
  docker compose exec -T -e APPLY=1 -e AMOUNT=5000 app python manage.py shell < titanpay/basics/shell_test_sberobmen_ozon_vnd.py
"""
from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.test import RequestFactory

from basics.models import PaymentDetailsGroup
from merchant.models import Merchant, MerchantGeoMdr, MerchantSolution
from payments.deal_margin import margin_ok_for_group
from payments.models import PayInTraceLog, PipayPayInSession
from payments.pipay_checkout import country_for_requisite, vietnam_requisite
from payments.pipay_client import pipay_method_for, pipay_trader_username
from payments.serializers import PayInPaymentCreateSerializer

MERCHANT = (os.environ.get("MERCHANT") or "SberObmen").strip() or "SberObmen"
PS_NAME = "Ozon"
GEO = "VND"


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _amount() -> str:
    return (os.environ.get("AMOUNT") or "5000").strip()


def _shop_ready() -> bool:
    token = (getattr(settings, "PIPAY_API_TOKEN", None) or "").strip()
    secret = (getattr(settings, "PIPAY_SECRET", None) or "").strip()
    merchant_id = (getattr(settings, "PIPAY_MERCHANT_ID", None) or "").strip()
    return bool(token and secret and merchant_id)


def print_readiness() -> Merchant | None:
    picked = pipay_method_for(PS_NAME, GEO)
    print("=" * 60)
    print(f"SberObmen Ozon Vietnam test APPLY={int(_apply())} amount={_amount()}")
    print(f"PiPay method: {picked[0] if picked else 'missing'} sender={picked[1] if picked else '-'}")
    print(f"PiPay credentials: {'set' if _shop_ready() else 'MISSING'}")
    print("=" * 60)

    merchant = Merchant.objects.filter(user__username__iexact=MERCHANT).select_related("user").first()
    if merchant is None:
        print(f"FAIL merchant {MERCHANT} missing")
        return None
    print(f"merchant {merchant.user.username} deferred_invoice={int(bool(merchant.deferred_invoice))}")

    solution = MerchantSolution.objects.filter(
        merchant=merchant,
        payment_system__name=PS_NAME,
        ftd=False,
        status=1,
    ).select_related("payment_system", "traffic").first()
    if solution is None:
        print("FAIL Ozon solution is not active")
        return merchant
    geo = MerchantGeoMdr.objects.filter(
        merchant=merchant,
        payment_system=solution.payment_system,
        cross_border_currency=GEO,
    ).first()
    print(
        f"Ozon solution mdr={solution.mdr_in}% "
        f"limits={solution.min_limit_in}-{solution.max_limit_in} "
        f"geo {GEO}={geo.mdr_in if geo else 'missing'}%"
    )

    trader_name = pipay_trader_username()
    group = (
        PaymentDetailsGroup.objects.filter(
            trader__user__username__iexact=trader_name,
            payment_system=solution.payment_system,
            status=1,
            in_active=True,
        )
        .select_related("trader", "trader__user", "trader__team")
        .first()
    )
    if group is None:
        print(f"FAIL PiPay group {PS_NAME} missing for trader {trader_name}")
        return merchant
    traffic_ok = bool(solution.traffic_id and group.allowed_traffic.filter(pk=solution.traffic_id).exists())
    print(
        f"PiPay group {group.id} trader={group.trader.user.username} "
        f"traffic={'ok' if traffic_ok else 'MISSING'} manual_mode={int(bool(group.trader.manual_mode))}"
    )
    margin_ok, margin_skip = margin_ok_for_group(
        group,
        amount=Decimal(_amount()),
        payment_system=solution.payment_system,
        merchant=merchant,
        cross_border_currency=GEO,
    )
    print(f"margin: {'ok' if margin_ok else margin_skip}")
    return merchant


def create_payin(merchant: Merchant) -> None:
    payload = {
        "amount": _amount(),
        "currency": "RUB",
        "payment_system": PS_NAME,
        "cross_border_currency": GEO,
        "merchant_order_id": f"sberobmen-vnd-live-{uuid.uuid4().hex[:10]}",
        "callback_url": "https://webhook.invalid/sberobmen-vnd",
        "success_url": "https://avapay.net",
        "failed_url": "https://avapay.net",
        "ftd": False,
        "client": {"client_id": f"sberobmen-vnd-live-{uuid.uuid4().hex[:8]}"},
    }
    request = RequestFactory().post("/api/v1/payments/in/h2h/")
    request.user = merchant.user
    serializer = PayInPaymentCreateSerializer(data=payload, context={"request": request})
    if not serializer.is_valid():
        print(f"FAIL invalid: {serializer.errors}")
        return
    # Live H2H wraps create in transaction.atomic(). The shell call needs the same,
    # because InOrder.freeze uses select_for_update.
    try:
        with transaction.atomic():
            pay_in = serializer.save()
    except Exception as exc:
        print(f"FAIL create: {exc}")
        print("RESULT FAIL")
        return
    pay_in.refresh_from_db()
    details = serializer.data.get("payment_details") or {}
    order = pay_in.order
    trader = ""
    if order is not None and order.payment_details_id:
        trader = order.payment_details.group.trader.user.username
    session = PipayPayInSession.objects.filter(pay_in=pay_in).first()
    print("-" * 60)
    print(f"pay_in {pay_in.id}")
    print(f"status {pay_in.status.name if pay_in.status_id else ''}")
    print(f"order {order.status.name if order is not None and order.status_id else ''}")
    print(f"trader {trader or '(none)'}")
    print(f"geo {pay_in.cross_border_currency}")
    if session is None:
        print("PiPay session: missing")
    else:
        print(f"PiPay method {session.method_code or '(empty)'} provider={session.provider_payment_id or '(empty)'}")
        raw = session.create_response if isinstance(session.create_response, dict) else {}
        if not details:
            print(f"shop body: {json.dumps(raw, ensure_ascii=False)[:800]}")
    requisite = details.get("phone") or details.get("card_number") or ""
    requisite_country = (
        "VN"
        if vietnam_requisite(requisite, details.get("bank") or "")
        else country_for_requisite(requisite, details.get("bank") or "")
    )
    print(
        "requisites "
        f"phone={details.get('phone') or ''} "
        f"card={details.get('card_number') or ''} "
        f"bank={details.get('bank') or ''} "
        f"owner={details.get('owner') or ''}"
    )
    print(f"requisite country {requisite_country or '(unknown)'}")
    print(f"page {details.get('payment_form_url') or '(no page)'}")
    trace = (
        PayInTraceLog.objects.filter(pay_in=pay_in, note="routing decision")
        .order_by("-created_at")
        .first()
    )
    if trace is not None and isinstance(trace.body, dict):
        print(f"routing chosen={((trace.body.get('chosen') or {}) or {}).get('trader')}")
        print(f"routing skipped={trace.body.get('skipped')}")
    ok = (
        pay_in.status.name not in {"Declined", "Failed"}
        and trader == pipay_trader_username()
        and session is not None
        and session.method_code == "m2onvnd"
        and bool(details.get("phone") or details.get("card_number"))
        and requisite_country == "VN"
    )
    if requisite and requisite_country != "VN":
        print("RESULT FAIL requisites are not Vietnam")
    print("RESULT OK" if ok else "RESULT FAIL")


def run() -> None:
    merchant = print_readiness()
    if not _apply():
        print("Dry run. Re-run with APPLY=1 to create the live H2H.")
        return
    if merchant is None:
        print("RESULT FAIL")
        return
    create_payin(merchant)


run()
