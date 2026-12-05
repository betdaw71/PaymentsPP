"""Почему не выдались C2CKGS / PHONEKGS (и статус ELQR/QRKGS) для мерчанта.

Смотрит последние PayIn по KGS PS + live реквизиты трейдеров.

  MERCHANT=melbet HOURS=6 \\
  docker compose exec -T -e MERCHANT -e HOURS app python manage.py shell \\
    < titanpay/basics/shell_diagnose_kgs_noreq.py

  # плюс конкретный успешный ELQR
  MERCHANT_ORDER_ID=25042409559 MERCHANT=melbet \\
  docker compose exec -T -e MERCHANT_ORDER_ID -e MERCHANT -e HOURS app \\
    python manage.py shell < titanpay/basics/shell_diagnose_kgs_noreq.py
"""
from __future__ import annotations

import os
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from basics.models import PaymentDetails, PaymentDetailsGroup, Trader, TraderTeamRates
from merchant.models import MerchantSolution
from payments.models import PayIn, PayInTraceLog
from payments.psp_payin import psp_trader_usernames
from trade.models import InOrder

MERCHANT = (os.environ.get("MERCHANT") or "melbet").strip()
HOURS = int(os.environ.get("HOURS") or "6")
MOID = (os.environ.get("MERCHANT_ORDER_ID") or os.environ.get("ORDER_ID") or "").strip()
LIMIT = int(os.environ.get("LIMIT") or "30")
PS_NAMES = ("QRKGS", "C2CKGS", "PHONEKGS")
TRADERS = [
    u.strip()
    for u in (os.environ.get("TRADERS") or "resdfe,resdfe1").split(",")
    if u.strip()
]


def _ok_detail(ps_name: str, d: PaymentDetails) -> tuple[bool, str]:
    name = ps_name.upper()
    phone = (d.phone or "").strip()
    card = (d.card_number or "").strip()
    qr = (d.qr_payload or "").strip()
    bank = (d.bank_name or "").strip()
    if d.status != 1:
        return False, f"status={d.status}"
    if name == "PHONEKGS":
        if not phone:
            return False, "no phone"
        if not bank:
            return False, "phone ok but bank_name empty"
        return True, f"phone={phone} bank={bank}"
    if name == "C2CKGS":
        if not card:
            return False, "no card"
        if not bank:
            return False, "card ok but bank_name empty"
        return True, f"card=…{card[-4:]} bank={bank}"
    if name == "QRKGS":
        if not qr and not phone:
            return False, "no qr_payload/phone"
        return True, f"qr={'yes' if qr else 'no'} phone={phone or '-'} bank={bank or '-'}"
    return bool(phone or card or qr), "ok"


print(f"=== KGS no-req diagnose merchant={MERCHANT} hours={HOURS} ===", flush=True)
since = timezone.now() - timedelta(hours=HOURS)

if MOID:
    pi = (
        PayIn.objects.filter(merchant_order_id=MOID)
        .select_related(
            "status",
            "currency",
            "payment_system",
            "merchant__user",
            "order__status",
            "order__payment_details__group__trader__user",
        )
        .first()
    )
    print(f"\n## target MOID={MOID}", flush=True)
    if not pi:
        print("  NOT FOUND", flush=True)
    else:
        od = pi.order
        trader = "-"
        if od and od.payment_details and od.payment_details.group and od.payment_details.group.trader:
            trader = getattr(od.payment_details.group.trader.user, "username", None) or "-"
        print(
            f"  pay_in={pi.id} merchant={getattr(getattr(pi.merchant,'user',None),'username',None)} "
            f"{getattr(pi.currency,'symbol',None)} {getattr(pi.payment_system,'name',None)} "
            f"amount={pi.amount} status={getattr(pi.status,'name',None)}",
            flush=True,
        )
        print(
            f"  in_order={getattr(od,'id',None)} status={getattr(getattr(od,'status',None),'name',None)} "
            f"trader={trader} created={pi.created_at}",
            flush=True,
        )

print("\n## merchant solutions KGS", flush=True)
sols = (
    MerchantSolution.objects.filter(
        merchant__user__username__iexact=MERCHANT,
        payment_system__name__in=PS_NAMES,
    )
    .select_related("payment_system", "traffic")
    .order_by("payment_system__name", "ftd")
)
for s in sols:
    print(
        f"  {s.payment_system.name} ftd={s.ftd} status={s.status} "
        f"min_in={s.min_limit_in} max_in={s.max_limit_in} "
        f"mdr_in={s.mdr_in} traffic={getattr(s.traffic,'name',None)}",
        flush=True,
    )
if not sols:
    print("  (none)", flush=True)

print(f"\n## last {LIMIT} PayIn KGS for {MERCHANT} since {since.isoformat()}", flush=True)
rows = list(
    PayIn.objects.filter(
        merchant__user__username__iexact=MERCHANT,
        currency__symbol="KGS",
        created_at__gte=since,
    )
    .select_related(
        "status",
        "payment_system",
        "order__status",
        "order__payment_details__group__trader__user",
    )
    .order_by("-created_at")[:LIMIT]
)
for pi in rows:
    od = pi.order
    trader = "-"
    if od and od.payment_details and od.payment_details.group and od.payment_details.group.trader:
        trader = getattr(od.payment_details.group.trader.user, "username", None) or "-"
    print(
        f"  {pi.created_at} moid={pi.merchant_order_id} ps={getattr(pi.payment_system,'name',None)} "
        f"amt={pi.amount} payin={getattr(pi.status,'name',None)} "
        f"order={getattr(getattr(od,'status',None),'name',None)} trader={trader}",
        flush=True,
    )
    # short traces for no-req cases
    st = getattr(pi.status, "name", None)
    ost = getattr(getattr(od, "status", None), "name", None) if od else None
    if st in {"Failed", "Declined"} or ost in {"Cannot process", "Expired"} or od is None or trader == "-":
        logs = list(
            PayInTraceLog.objects.filter(
                Q(pay_in=pi) | Q(merchant_order_id=pi.merchant_order_id)
            )
            .order_by("-created_at")
            .values_list("created_at", "direction", "status_code", "note")[:6]
        )
        for created_at, direction, code, note in reversed(logs):
            print(f"    trace {created_at} {direction} code={code} note={(note or '')[:140]!r}", flush=True)

print("\n## live trader requisites", flush=True)
psp = psp_trader_usernames()
for uname in TRADERS:
    trader = (
        Trader.objects.select_related("user", "team", "balance_usdt")
        .filter(user__username__iexact=uname)
        .first()
    )
    if trader is None:
        print(f"\n! {uname}: NOT FOUND", flush=True)
        continue
    bal = trader.balance_usdt.amount if trader.balance_usdt_id else None
    print(
        f"\n## {uname} team={trader.team.name if trader.team_id else None} "
        f"manual={trader.manual_mode} blocked={trader.blocked} usdt={bal} "
        f"psp={uname in psp}",
        flush=True,
    )
    for ps_name in PS_NAMES:
        rates = None
        if trader.team_id:
            rates = TraderTeamRates.objects.filter(
                team=trader.team, payment_system__name=ps_name
            ).first()
        groups = list(
            PaymentDetailsGroup.objects.filter(
                trader=trader, payment_system__name=ps_name
            ).select_related("payment_system")
        )
        print(
            f"  {ps_name}: rates={'yes' if rates else 'NO'} "
            f"groups={len(groups)} "
            f"rate_in={getattr(rates,'rate_in',None)} rate_out={getattr(rates,'rate_out',None)}",
            flush=True,
        )
        if not groups:
            print("    ! нет группы", flush=True)
            continue
        for g in groups:
            details = list(PaymentDetails.objects.filter(group=g).order_by("-id")[:8])
            print(f"    group={g.id} status={g.status} details={len(details)}", flush=True)
            ok_n = 0
            for d in details:
                ok, msg = _ok_detail(ps_name, d)
                ok_n += int(ok)
                print(f"      detail={d.id} ok={ok} {msg}", flush=True)
            if ok_n == 0:
                print(f"    ! нет валидных реквизитов для {ps_name}", flush=True)

print("\nDONE", flush=True)
