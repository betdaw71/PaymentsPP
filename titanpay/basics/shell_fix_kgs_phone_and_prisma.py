"""
PHONEKGS: sber routing требует phone на PaymentDetails → иначе no_free_card.
Prisma: проверить is_prisma_trader / PRISMA_TRADER_USERNAME (no_handler при mismatch).

  docker compose exec -T app python manage.py shell < titanpay/basics/shell_fix_kgs_phone_and_prisma.py
"""
from __future__ import annotations

from django.conf import settings

from payments.models import PaymentDetails
from payments.prisma_client import is_prisma_trader, prisma_trader_username
from payments.psp_payin import (
    _psp_provider_for_trader,
    is_psp_trader,
    preferred_payin_psp_usernames,
    psp_trader_usernames,
)
from trade.models import TraderGroup

PHONES = {
    "PHONEKGS": "+996700000001",
    "PHONEKZT": "+77000000001",
}
PLACEHOLDER_CARD = "0000000000000000"
TRADERS = ("payplat1", "prisma1")


def _dump_prisma():
    env_u = getattr(settings, "PRISMA_TRADER_USERNAME", None)
    print("=== prisma wiring ===")
    print(f"  settings.PRISMA_TRADER_USERNAME={env_u!r}")
    print(f"  prisma_trader_username()={prisma_trader_username()!r}")
    print(f"  psp_trader_usernames has prisma1={('prisma1' in {x.lower() for x in psp_trader_usernames()})}")
    print(f"  preferred={preferred_payin_psp_usernames()}")
    for uname in TRADERS:
        from django.contrib.auth import get_user_model

        User = get_user_model()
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
        group__payment_system__name__in=list(PHONES.keys()),
    ).select_related("group__trader__user", "group__payment_system")
    n = 0
    for d in qs:
        ps = d.group.payment_system.name
        phone_need = PHONES.get(ps)
        before = {
            "phone": d.phone,
            "card": d.card_number,
            "status": d.status,
            "trader": d.group.trader.user.username,
            "ps": ps,
            "group": str(d.group_id),
        }
        changed = []
        if phone_need and (not d.phone or not str(d.phone).strip()):
            d.phone = phone_need
            changed.append("phone")
        if not d.card_number or not str(d.card_number).strip():
            d.card_number = PLACEHOLDER_CARD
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
    """Если у группы PHONEKGS нет ни одной детали — создать stub."""
    print("=== ensure PHONEKGS groups have ≥1 detail ===")
    groups = TraderGroup.objects.filter(
        trader__user__username__in=TRADERS,
        payment_system__name="PHONEKGS",
    ).select_related("trader__user", "payment_system")
    for g in groups:
        cnt = PaymentDetails.objects.filter(group=g).count()
        if cnt:
            print(f"  {g.trader.user.username} group={g.id} details={cnt}")
            continue
        d = PaymentDetails.objects.create(
            group=g,
            card_number=PLACEHOLDER_CARD,
            phone=PHONES["PHONEKGS"],
            status=1,
            fio="PSP PHONEKGS",
            bank_name="MBank",
        )
        print(f"  CREATED detail {d.id} for {g.trader.user.username} group={g.id}")


_dump_prisma()
_fix_phone_details()
_ensure_phone_groups_have_detail()
print("DONE")
