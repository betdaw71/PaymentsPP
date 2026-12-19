"""
PHONEKGS: sber routing требует phone на PaymentDetails → иначе no_free_card.
Prisma: проверить is_prisma_trader / PRISMA_TRADER_USERNAME (no_handler при mismatch).

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_fix_kgs_phone_and_prisma.py
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model

from basics.models import PaymentDetails, PaymentDetailsGroup
from payments.prisma_client import is_prisma_trader, prisma_trader_username
from payments.psp_payin import (
    _psp_provider_for_trader,
    is_psp_trader,
    preferred_payin_psp_usernames,
    psp_trader_usernames,
)

# уникальные stub-телефоны (unique_active_phone)
PHONES = {
    ("payplat1", "PHONEKGS"): "+996700000001",
    ("prisma1", "PHONEKGS"): "+996700000002",
    ("payplat1", "PHONEKZT"): "+77000000001",
    ("prisma1", "PHONEKZT"): "+77000000002",
}
PS_PHONE = ("PHONEKGS", "PHONEKZT")
TRADERS = ("payplat1", "prisma1")


def _stub_card() -> str:
    digits = "4" + uuid.uuid4().hex
    return "".join(c for c in digits if c.isdigit())[:16].ljust(16, "0")


def _stub_deposit() -> str:
    return str(uuid.uuid4().int % 10**20).zfill(20)


def _dump_prisma():
    env_u = getattr(settings, "PRISMA_TRADER_USERNAME", None)
    print("=== prisma wiring ===")
    print(f"  settings.PRISMA_TRADER_USERNAME={env_u!r}")
    print(f"  prisma_trader_username()={prisma_trader_username()!r}")
    print(f"  psp_trader_usernames has prisma1={('prisma1' in {x.lower() for x in psp_trader_usernames()})}")
    print(f"  preferred={preferred_payin_psp_usernames()}")
    User = get_user_model()
    for uname in TRADERS:
        u = User.objects.filter(username=uname).select_related("trader").first()
        if not u or not hasattr(u, "trader"):
            print(f"  {uname}: NO USER/TRADER")
            continue
        t = u.trader
        name, attach = _psp_provider_for_trader(t)
        print(
            f"  {uname}: is_psp={is_psp_trader(t)} is_prisma={is_prisma_trader(t)} "
            f"provider={name!r} attach={attach is not None}"
        )


def _fix_phone_details():
    print("=== PHONE* virtual details (set placeholder phone if empty) ===")
    qs = PaymentDetails.objects.filter(
        group__trader__user__username__in=TRADERS,
        group__payment_system__name__in=list(PS_PHONE),
    ).select_related("group__trader__user", "group__payment_system")
    n = 0
    for d in qs:
        ps = d.group.payment_system.name
        trader = d.group.trader.user.username
        phone_need = PHONES.get((trader, ps))
        before = {
            "phone": d.phone,
            "card": d.card_number,
            "status": d.status,
            "trader": trader,
            "ps": ps,
            "group": str(d.group_id),
        }
        changed = []
        if phone_need and (not d.phone or not str(d.phone).strip()):
            d.phone = phone_need
            changed.append("phone")
        if not d.card_number or not str(d.card_number).strip():
            d.card_number = _stub_card()
            changed.append("card")
        if d.status != 1:
            d.status = 1
            changed.append("status=1")
        if changed:
            d.save(update_fields=["phone", "card_number", "status"])
            n += 1
            print(f"  FIXED {before} → phone={d.phone!r} card={d.card_number!r} status={d.status} ({changed})")
        else:
            print(f"  ok {before}")
    print(f"  updated={n}")


def _ensure_phone_groups_have_detail():
    """Если у группы PHONEKGS нет активной детали — создать stub."""
    print("=== ensure PHONEKGS groups have ≥1 active detail ===")
    groups = PaymentDetailsGroup.objects.filter(
        trader__user__username__in=TRADERS,
        payment_system__name="PHONEKGS",
    ).select_related("trader__user", "payment_system")
    for g in groups:
        trader = g.trader.user.username
        active = PaymentDetails.objects.filter(group=g, status=1).count()
        if active:
            print(f"  {trader} group={g.id} active_details={active}")
            continue
        phone = PHONES.get((trader, "PHONEKGS"), "+996700000099")
        d = PaymentDetails.objects.create(
            group=g,
            status=1,
            amount=Decimal("999999"),
            card_number=_stub_card(),
            phone=phone,
            deposit_number=_stub_deposit(),
            bank_name="MBank",
            sberpay_enabled=False,
            sbp_enabled=False,
        )
        print(f"  CREATED detail {d.id} for {trader} group={g.id} phone={phone}")


_dump_prisma()
_fix_phone_details()
_ensure_phone_groups_have_detail()
print("DONE")
