"""Пул партнёр-админа: кого он видит и кого забирает при создании."""

from usermanagement.models import SupportMember


def sees_all(member) -> bool:
    """Настоящий хедсаппорт. Флаг партнёра пул не расширяет."""
    if member is None:
        return False
    return bool(member.is_head) and not bool(member.is_partner_admin)


def is_partner_admin(member) -> bool:
    if member is None:
        return False
    return bool(member.is_partner_admin)


def is_desk_admin(member) -> bool:
    if member is None:
        return False
    return bool(member.is_head) or bool(member.is_partner_admin)


def support_role(member) -> int:
    if is_partner_admin(member):
        return 9
    if member.is_head:
        return 5
    return 4


def claim_merchant(member, merchant):
    if not is_partner_admin(member) or merchant is None:
        return
    member.controlled_merchants.add(merchant)
    for support in SupportMember.objects.filter(pool_owner=member):
        support.controlled_merchants.add(merchant)


def claim_team(member, team):
    if not is_partner_admin(member) or team is None:
        return
    member.controlled_teams.add(team)
    for support in SupportMember.objects.filter(pool_owner=member):
        support.controlled_teams.add(team)


def bind_support_to_pool(owner, support):
    """Обычный саппорт внутри пула. Хедом и партнёр-админом он не становится."""
    support.is_head = False
    support.is_partner_admin = False
    support.pool_owner = owner
    support.save(update_fields=["is_head", "is_partner_admin", "pool_owner"])
    support.controlled_merchants.set(owner.controlled_merchants.all())
    support.controlled_teams.set(owner.controlled_teams.all())


def sync_owned_supports(owner):
    merchants = owner.controlled_merchants.all()
    teams = owner.controlled_teams.all()
    for support in SupportMember.objects.filter(pool_owner=owner):
        support.controlled_merchants.set(merchants)
        support.controlled_teams.set(teams)


def partner_owns_merchant(member, merchant) -> bool:
    if sees_all(member):
        return True
    if not is_partner_admin(member) or merchant is None:
        return False
    return member.controlled_merchants.filter(pk=merchant.pk).exists()


def partner_owns_team(member, team) -> bool:
    if sees_all(member):
        return True
    if not is_partner_admin(member) or team is None:
        return False
    return member.controlled_teams.filter(pk=team.pk).exists()


def partner_merchant_username_allowed(member, username: str) -> bool:
    """Пустое имя — общий каскад. Чужой мерчант партнёру недоступен."""
    if not is_partner_admin(member):
        return True
    name = (username or "").strip()
    if not name:
        return True
    return member.controlled_merchants.filter(user__username=name).exists()
