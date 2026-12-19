"""Отложенный invoice: заявка в шопе появляется только после перехода по ссылке."""
from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from merchant.models import MerchantSolution
from payments.models import PayIn, PayInStatus
from payments.utils2 import check_pending
from trade.models import InOrder

logger = logging.getLogger(__name__)


def is_deferred_pending(pay_in: PayIn | None) -> bool:
    if pay_in is None:
        return False
    return bool(getattr(pay_in, "deferred", False)) and getattr(pay_in, "order_id", None) is None


def _decline(pay_in: PayIn) -> PayIn:
    from payments.psp_payin import decline_payin

    pay_in.deferred = False
    pay_in.save(update_fields=["deferred", "updated_at"] if hasattr(pay_in, "updated_at") else ["deferred"])
    decline_payin(pay_in, send_callback=False)
    pay_in.refresh_from_db()
    return pay_in


def materialize_deferred_payin(pay_in: PayIn) -> PayIn:
    """Создаёт InOrder и ходит в шоп. Идемпотентно под select_for_update."""
    if not is_deferred_pending(pay_in):
        return pay_in

    with transaction.atomic():
        locked = (
            PayIn.objects.select_for_update(of=("self",))
            .select_related("merchant__user", "payment_system", "currency", "client", "status")
            .get(pk=pay_in.pk)
        )
        if not is_deferred_pending(locked):
            return locked
        status_name = locked.status.name if locked.status else ""
        if status_name in ("Failed", "Declined", "Success", "Expired"):
            return locked

        merchant = locked.merchant
        if merchant is None or locked.payment_system is None:
            return _decline(locked)

        ftd = bool(locked.deferred_ftd)
        solution = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system=locked.payment_system,
            ftd=ftd,
            status=1,
        ).first()
        if solution is None:
            logger.warning("deferred payin %s: no active solution ftd=%s", locked.id, ftd)
            return _decline(locked)

        client = locked.client
        if client is not None and check_pending(client, _in=True):
            return _decline(locked)

        deposit_count = client.order_count if client is not None else 0
        in_order = InOrder.create(
            amount=float(locked.amount),
            solution=solution,
            client_deposit_count=deposit_count,
            merchant_order_id=locked.merchant_order_id,
            cross_border_currency=locked.cross_border_currency or "",
        )
        locked.order = in_order
        locked.deferred = False
        locked.status = PayInStatus.objects.get(name="In Progress")
        locked.updated_at = timezone.now()
        locked.save(update_fields=["order", "deferred", "status", "updated_at"])

        from payments.payin_trace import trace_routing_result

        trace_routing_result(locked, in_order)
        if in_order.status and in_order.status.name == "Cannot process":
            from payments.psp_payin import decline_payin

            decline_payin(locked, send_callback=False)
            locked.refresh_from_db()
            return locked

        from payments.psp_payin import ensure_psp_payin_requisites_or_decline, try_attach_psp_sessions

        try_attach_psp_sessions(locked)
        ensure_psp_payin_requisites_or_decline(locked)
        locked.refresh_from_db()
        return locked


def cancel_deferred_payin(pay_in: PayIn) -> PayIn:
    if not is_deferred_pending(pay_in):
        raise ValidationError({"details": "Order not found"})
    pay_in.deferred = False
    pay_in.updated_at = timezone.now()
    pay_in.save(update_fields=["deferred", "updated_at"])
    pay_in.change_status("Failed", send_callback=False)
    pay_in.refresh_from_db()
    return pay_in
