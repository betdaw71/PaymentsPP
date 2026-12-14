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


def visible_teams(member):
    """Хед видит все команды. Остальные — только назначенные."""
    from basics.models import TraderTeam

    if sees_all(member):
        return TraderTeam.objects.all()
    if member is None:
        return TraderTeam.objects.none()
    return member.controlled_teams.all()


def team_allowed(member, team) -> bool:
    if sees_all(member):
        return team is not None
    if member is None or team is None:
        return False
    return member.controlled_teams.filter(pk=team.pk).exists()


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
    support.controlled_agents.set(owner.controlled_agents.all())
    support.controlled_teamleads.set(owner.controlled_teamleads.all())


def sync_owned_supports(owner):
    merchants = owner.controlled_merchants.all()
    teams = owner.controlled_teams.all()
    agents = owner.controlled_agents.all()
    teamleads = owner.controlled_teamleads.all()
    for support in SupportMember.objects.filter(pool_owner=owner):
        support.controlled_merchants.set(merchants)
        support.controlled_teams.set(teams)
        support.controlled_agents.set(agents)
        support.controlled_teamleads.set(teamleads)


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
    """Чужой мерчант партнёру недоступен. Пустое имя — доска без выбранного мерчанта, её сужает пул."""
    if not is_partner_admin(member):
        return True
    name = (username or "").strip()
    if not name:
        return True
    return member.controlled_merchants.filter(user__username=name).exists()


def partner_may_edit_shared_cascade(member, username: str) -> bool:
    """Общий каскад без мерчанта пишет правила всей площадки. Партнёр его не меняет."""
    if not is_partner_admin(member):
        return True
    return bool((username or "").strip())
