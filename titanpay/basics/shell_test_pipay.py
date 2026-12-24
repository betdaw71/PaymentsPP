"""
Full shop test: commissions, Rapira red top, and one pay-in per corridor.

Prints the book URL and the price, then (APPLY=1) creates a pay-in on galaxycoin
for each route and prints the payment page the shop returned.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_test_pipay.py
  docker compose exec -T -e APPLY=1 -e AMOUNT=3000 app python manage.py shell < titanpay/basics/shell_test_pipay.py

Corridors:
  MTS, VTB, SberBank + BRL
  TBank + UZS
  Ozon + TJS (m2ontjs)
  Ozon + UZS (m2onuzs)
  Ozon + VND (m2onvnd)

Needs PIPAY_API_TOKEN, PIPAY_SECRET, PIPAY_MERCHANT_ID and a prior
shell_setup_pipay.py APPLY=1 (this script also refreshes commissions).
"""
from __future__ import annotations

import json
import os
import uuid
from decimal import Decimal

from django.db import transaction
from django.test import RequestFactory
from django.utils import timezone

from basics.models import PaymentSystem, TraderTeamRates
from merchant.models import Merchant, MerchantSolution
from payments.grx_client import fetch_rapira_usdt_rub, rapira_book_url
from payments.pipay_client import GEO_METHOD, MERCHANT_MDR, TRADER_MDR, bank_slug, pipay_method_for
from payments.serializers import PayInPaymentCreateSerializer

CASES = (
    ("MTS", "BRL"),
    ("VTB", "BRL"),
    ("SberBank", "BRL"),
    ("TBank", "UZS"),
    ("Ozon", "TJS"),
    ("Ozon", "UZS"),
    ("Ozon", "VND"),
)
MERCHANT_NAMES = ("galaxycoin", "gram")


def _apply() -> bool:
    return os.environ.get("APPLY", "0").strip().lower() in {"1", "true", "yes", "on"}


def _amount() -> str:
    return (os.environ.get("AMOUNT") or "3000").strip()


def print_rate() -> None:
    rate = fetch_rapira_usdt_rub()
    print(f"rate url:  POST {rapira_book_url()}")
    print("rate body: symbol=USDT/RUB")
    print("rate row:  ask.items[0].price  (first red SELL price)")
    print(f"rate now:  {rate}")


def refresh_commissions() -> None:
    from payments.pipay_client import pipay_trader_username

    for name, mdr in TRADER_MDR.items():
        rows = TraderTeamRates.objects.filter(
            team__trader__user__username=pipay_trader_username(),
            payment_system__name=name,
            payment_system__currency__symbol="RUB",
        )
        updated = rows.update(mdr_in=mdr, mdr_out=mdr, xe_markup=None)
        print(f"  shop {name} {mdr}% rows={updated}")
    rate = fetch_rapira_usdt_rub()
    if rate is not None:
        PaymentSystem.objects.filter(name__in=list(TRADER_MDR), currency__symbol="RUB").update(
            usdt_exchange_rate=rate
        )
        print(f"  ps rate {rate}")
    merchants = Merchant.objects.filter(user__username__in=MERCHANT_NAMES)
    solutions = MerchantSolution.objects.filter(merchant__in=merchants, status=1)
    count = solutions.update(mdr_in=MERCHANT_MDR, mdr_out=MERCHANT_MDR)
    print(f"  merchants {', '.join(MERCHANT_NAMES)} {MERCHANT_MDR}% solutions={count}")


def create_case(merchant_name: str, ps_name: str, geo: str) -> None:
    merchant = Merchant.objects.filter(user__username=merchant_name).select_related("user").first()
    if merchant is None:
        print(f"  SKIP {ps_name} {geo}: merchant {merchant_name} is missing. Run shell_setup_pipay.py APPLY=1")
        return
    picked = pipay_method_for(ps_name, geo)
    print(f"  -- {merchant_name} {ps_name} {geo} method={picked}")
    payload = {
        "amount": _amount(),
        "currency": "RUB",
        "payment_system": ps_name,
        "cross_border_currency": geo,
        "merchant_order_id": f"pipay-test-{ps_name}-{geo}-{uuid.uuid4().hex[:10]}",
        "callback_url": "https://webhook.invalid/pipay-test",
        "success_url": "https://avapay.net",
        "failed_url": "https://avapay.net",
        "ftd": False,
        "client": {"client_id": f"pipay-test-{merchant_name}"},
    }
    request = RequestFactory().post("/api/v1/payments/in/h2h/")
    request.user = merchant.user
    serializer = PayInPaymentCreateSerializer(data=payload, context={"request": request})
    if not serializer.is_valid():
        print(f"     invalid: {serializer.errors}")
        return
    try:
        with transaction.atomic():
            pay_in = serializer.save()
    except Exception as exc:
        print(f"     create failed: {exc}")
        return
    details = serializer.data.get("payment_details") or {}
    page = details.get("payment_form_url") or ""
    session = getattr(pay_in, "pipay_session", None)
    raw = session.create_response if session is not None else {}
    provider_url = ""
    if isinstance(raw, dict):
        result = raw.get("result") if isinstance(raw.get("result"), dict) else {}
        provider_url = str(raw.get("url") or result.get("url") or "")
        if not (page or provider_url):
            print(f"     shop body: {json.dumps(raw, ensure_ascii=False)[:800]}")
    status_name = pay_in.status.name if pay_in.status_id else ""
    print(f"     pay_in {pay_in.id} status={status_name}")
    print(f"     page: {page or provider_url or '(no page)'}")
    if details:
        print(f"     phone={details.get('phone') or ''} card={details.get('card_number') or ''} bank={details.get('bank') or ''} owner={details.get('owner') or ''}")


def run() -> None:
    print("=" * 60)
    print(f"Shop test APPLY={int(_apply())} at {timezone.now().isoformat()}")
    print_rate()
    print("routes:")
    for ps_name, geo in CASES:
        bank = bank_slug(ps_name)
        print(f"  {ps_name:10} {geo:4} -> {GEO_METHOD.get((bank, geo))} sender={bank} shop={TRADER_MDR[ps_name]}% merchant={MERCHANT_MDR}%")
    print("=" * 60)
    if not _apply():
        print("Dry run. Re-run with APPLY=1 to create the pay-ins.")
        return
    refresh_commissions()
    merchant_name = (os.environ.get("MERCHANT") or "galaxycoin").strip()
    for ps_name, geo in CASES:
        create_case(merchant_name, ps_name, geo)
    print("Done.")


run()
