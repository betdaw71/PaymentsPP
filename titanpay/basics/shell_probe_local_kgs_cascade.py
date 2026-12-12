"""Проверка выдачи локального KGS: prisma1 → payplat1 → patriot_local_kgs.

GiPay в этот каскад не входит и здесь не вызывается.

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_probe_local_kgs_cascade.py
"""
import uuid
from decimal import Decimal

from django.conf import settings

from payments import patriotpay_client as pt
from payments import payplat_client as pp
from payments import prisma_client as pri
from payments.psp_payin import requisite_payload_has_fields

AMOUNTS = (1000, 5000, 10000, 20000)
METHODS = (
    ("card", "C2CKGS", "card", "card", "TO_CARD"),
    ("phone", "PHONEKGS", "phone", "mobile", "TO_PHONE_NUMBER"),
    ("qr", "QRKGS", "qr", "lkq", "QR"),
)


def brief(data):
    if isinstance(data, dict):
        msg = data.get("message") or data.get("error") or data.get("detail") or data.get("status")
        text = str(msg if msg is not None else data)
    else:
        text = str(data)
    return " ".join(text.split())[:160]


def mark(req):
    req = req or {}
    if req.get("qr_payload") or req.get("qr_image_url") or req.get("payment_form_url"):
        return "qr"
    raw = str(req.get("card_number") or req.get("phone") or "")
    digits = "".join(c for c in raw if c.isdigit())
    return ("*" + digits[-4:]) if digits else ""


def line(flag, name, kind, amount, extra, req, err):
    print(f"{flag:4} {name:20} {kind:5} {amount:6} {str(extra):16} {mark(req):6} {err}", flush=True)


def run():
    secret = (getattr(settings, "PATRIOTPAY_KGS_SECRET_KEY", None) or "").strip()
    api_key = (getattr(settings, "PATRIOTPAY_KGS_API_KEY", None) or "").strip()
    print("cascade prisma1 → payplat1 → patriot_local_kgs", flush=True)
    print("prisma ", pri._api_base(), flush=True)
    print("payplat", pp._api_base(), "shop", pp._shop_id(), flush=True)
    print(
        "patriot",
        pt._api_base("kgs"),
        "key",
        ("…" + api_key[-4:]) if api_key else "EMPTY",
        "secret",
        "set" if secret else "EMPTY",
        flush=True,
    )
    rows = []
    for kind, ps_name, prisma_method, payplat_type, patriot_option in METHODS:
        for amount in AMOUNTS:
            token = uuid.uuid4().hex[:16]
            # Prisma
            try:
                ok, body = pri.prisma_create_sell(
                    amount=Decimal(amount),
                    order_id=f"probe-{token}r",
                    currency="KGS",
                    payment_method=prisma_method,
                )
                req = pri.prisma_map_requisite(body if isinstance(body, dict) else {})
                good = ok and requisite_payload_has_fields(req)
                if good and isinstance(body, dict):
                    provider_id = str(body.get("id") or body.get("providerId") or "")
                    if provider_id:
                        pri.prisma_cancel_order(provider_id=provider_id)
                line(
                    "OK" if good else "FAIL",
                    "prisma1",
                    kind,
                    amount,
                    prisma_method,
                    req if good else {},
                    "" if good else brief(body),
                )
                rows.append(good)
            except Exception as exc:
                line("FAIL", "prisma1", kind, amount, prisma_method, {}, brief(exc))
                rows.append(False)

            # PayPlat
            try:
                sid = f"probe-{token}p"
                ok, body = pp.payplat_create_deal(
                    amount=Decimal(amount),
                    shop_internal_id=sid,
                    requisite_type=payplat_type,
                    currency="kgs",
                    id_contragent=None if payplat_type == "lkq" else sid,
                )
                data = body if isinstance(body, dict) else {}
                status = str(data.get("status") or "")
                req = pp.payplat_map_requisite(data, prefer_qr=payplat_type == "lkq")
                unavailable = status == "amount_currently_unavailable" or pp.payplat_is_soft_rejection(data)
                good = ok and not unavailable and requisite_payload_has_fields(req)
                if good:
                    pp.payplat_cancel_deal(shop_internal_id=sid)
                err = ""
                if not good:
                    err = "нет реквизита" if unavailable else brief(body)
                line(
                    "OK" if good else "FAIL",
                    "payplat1",
                    kind,
                    amount,
                    payplat_type,
                    req if good else {},
                    err,
                )
                rows.append(good)
            except Exception as exc:
                line("FAIL", "payplat1", kind, amount, payplat_type, {}, brief(exc))
                rows.append(False)

            # Patriot local KGS
            if not secret or not api_key:
                line(
                    "FAIL",
                    "patriot_local_kgs",
                    kind,
                    amount,
                    patriot_option,
                    {},
                    "PATRIOTPAY_KGS_API_KEY / PATRIOTPAY_KGS_SECRET_KEY is empty",
                )
                rows.append(False)
                continue
            try:
                oid = f"probe-{token}t"
                ok, body = pt.patriotpay_create_invoice(
                    amount=Decimal(amount),
                    internal_id=oid,
                    currency="KGS",
                    notification_url=pt.patriotpay_callback_url(),
                    notification_token=uuid.uuid4().hex,
                    payment_option=patriot_option,
                    cabinet="kgs",
                )
                data = body if isinstance(body, dict) else {}
                req = pt.patriotpay_map_requisite(data)
                deals = data.get("deals") if isinstance(data.get("deals"), list) else []
                good = ok and bool(deals) and requisite_payload_has_fields(req)
                invoice_id = str(data.get("id") or "")
                if invoice_id:
                    pt.patriotpay_cancel_invoice(invoice_id=invoice_id, cabinet="kgs")
                err = ""
                if not good:
                    err = "нет реквизита" if ok and not deals else brief(body)
                line(
                    "OK" if good else "FAIL",
                    "patriot_local_kgs",
                    kind,
                    amount,
                    patriot_option,
                    req if good else {},
                    err,
                )
                rows.append(good)
            except Exception as exc:
                line("FAIL", "patriot_local_kgs", kind, amount, patriot_option, {}, brief(exc))
                rows.append(False)

    print("summary", sum(rows), "OK /", len(rows) - sum(rows), "FAIL", flush=True)


run()
