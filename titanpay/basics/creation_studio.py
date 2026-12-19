"""Раздел Creation Studio: хедсаппорт заводит партнёр-админов и их пул."""

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from basics.models import Language, TeamLead, TraderTeam
from basics.permissions import HeadSupportPermission
from merchant.models import Agent, Merchant
from usermanagement.models import SupportMember
from usermanagement.scope import is_partner_admin, sees_all, sync_owned_supports


def _head(request):
    member = getattr(request.user, "supportmember", None)
    if sees_all(member):
        return member
    return None


def _admin_row(member: SupportMember) -> dict:
    return {
        "id": str(member.id),
        "username": member.user.username,
        "email": member.user.email,
        "first_name": member.user.first_name,
        "telegram": member.telegram,
        "phone": member.phone,
        "merchant_ids": [str(item) for item in member.controlled_merchants.values_list("id", flat=True)],
        "team_ids": [str(item) for item in member.controlled_teams.values_list("id", flat=True)],
        "agent_ids": [str(item) for item in member.controlled_agents.values_list("id", flat=True)],
        "teamlead_ids": [str(item) for item in member.controlled_teamleads.values_list("id", flat=True)],
    }


@api_view(["GET"])
@permission_classes([HeadSupportPermission])
def creation_studio(request):
    if _head(request) is None:
        return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Only head of support can open this studio"})
    admins = SupportMember.objects.filter(is_partner_admin=True, is_head=False).select_related("user")
    return Response(
        {
            "admins": [_admin_row(item) for item in admins],
            "merchants": [
                {"id": str(item.id), "username": item.user.username}
                for item in Merchant.objects.select_related("user").order_by("user__username")
            ],
            "teams": [
                {"id": str(item.id), "name": item.name}
                for item in TraderTeam.objects.order_by("name")
            ],
            "agents": [
                {"id": str(item.id), "username": item.user.username}
                for item in Agent.objects.select_related("user").order_by("user__username")
                if item.user_id
            ],
            "teamleads": [
                {"id": str(item.id), "username": item.user.username}
                for item in TeamLead.objects.select_related("user").order_by("user__username")
                if item.user_id
            ],
        }
    )


@api_view(["POST"])
@permission_classes([HeadSupportPermission])
@transaction.atomic
def creation_studio_admin(request):
    if _head(request) is None:
        return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Only head of support can create a partner admin"})
    username = (request.data.get("username") or "").strip()
    email = (request.data.get("email") or "").strip()
    first_name = (request.data.get("first_name") or "").strip()
    password = request.data.get("password") or ""
    password2 = request.data.get("password2") or ""
    if not username or not email or not first_name:
        return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "username, email and first_name are required"})
    if password != password2:
        return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "Passwords do not match"})
    if User.objects.filter(username=username).exists():
        return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "Username already exists"})
    try:
        validate_password(password)
    except DjangoValidationError as exc:
        return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": " ".join(exc.messages)})

    language = Language.objects.filter(name="Russian").first() or Language.objects.first()
    user = User.objects.create(username=username, email=email, first_name=first_name)
    user.set_password(password)
    user.save(update_fields=["password"])
    member = SupportMember.objects.create(
        user=user,
        language=language,
        telegram=(request.data.get("telegram") or "") or None,
        phone=(request.data.get("phone") or "") or None,
        is_head=False,
        is_partner_admin=True,
    )
    return Response(_admin_row(member), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([HeadSupportPermission])
@transaction.atomic
def creation_studio_pool(request):
    if _head(request) is None:
        return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Only head of support can assign a pool"})
    member = SupportMember.objects.filter(id=request.data.get("admin_id"), is_partner_admin=True).first()
    if member is None or not is_partner_admin(member):
        return Response(status=status.HTTP_404_NOT_FOUND, data={"error": "Partner admin not found"})
    merchant_ids = request.data.get("merchant_ids") or []
    team_ids = request.data.get("team_ids") or []
    agent_ids = request.data.get("agent_ids") or []
    teamlead_ids = request.data.get("teamlead_ids") or []
    merchants = Merchant.objects.filter(id__in=merchant_ids)
    teams = TraderTeam.objects.filter(id__in=team_ids)
    agents = Agent.objects.filter(id__in=agent_ids)
    teamleads = TeamLead.objects.filter(id__in=teamlead_ids)
    if (
        merchants.count() != len(set(map(str, merchant_ids)))
        or teams.count() != len(set(map(str, team_ids)))
        or agents.count() != len(set(map(str, agent_ids)))
        or teamleads.count() != len(set(map(str, teamlead_ids)))
    ):
        return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "Unknown merchant, team, agent or teamlead"})
    member.controlled_merchants.set(merchants)
    member.controlled_teams.set(teams)
    member.controlled_agents.set(agents)
    member.controlled_teamleads.set(teamleads)
    sync_owned_supports(member)
    member.refresh_from_db()
    return Response(_admin_row(member))
