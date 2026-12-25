import uuid
from decimal import Decimal

from django.db import transaction
from django.db.models import Min, Max, Sum
from rest_framework import status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAdminUser
from rest_framework.response import Response

from basics.models import Trader, Currency, TraderTeam, Balance, TrafficType, PaymentSystem, TraderTeamRates, TeamLead
from basics.models import PaymentDetails
from basics.permissions import TraderPermission, DebugPermission, SupportPermission, HeadSupportPermission
from basics.serializers import TraderShortSupportSerializer, TraderToTransferSerializer, \
    TraderFromTransferSerializer, PaymentSystemSerializer, CurrencySerializer, TrafficTypeSerializer, \
    TraderTeamRatesSerializer
from basics.serializers import TraderShortSerializer
from basics.utils import get_balances, get_range
from merchant.models import Merchant
from titanpay.settings import SBER_NAME, TBANK_NAME
from trade.models import Address


@api_view(['POST'])
@permission_classes([IsAdminUser])
def autoclose_off(request, *args, **kwargs):
    ps = PaymentSystem.objects.all()
    for p in ps:
        p.auto_close_amount = Decimal(-1)
        p.save()

    return Response(status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([IsAdminUser])
def autoclose_on(request, *args, **kwargs):
    ps = PaymentSystem.objects.all()
    for p in ps:
        p.auto_close_amount = Decimal(3000)
        p.save()

    return Response(status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_trading_team_support(request, *args, **kwargs):
    user = request.user
    if not hasattr(user, 'supportmember'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'You are not a support member'})

    from usermanagement.scope import visible_teams

    teams = visible_teams(user.supportmember)
    data = []
    for team in teams:
        fees = TraderTeamRates.objects.filter(team=team)
        team_data = {'team_id': team.id, 'team_name': team.name, 'senior_trader': [], 'traders': [], 'rate_in': team.rate_in, 'rate_out': team.rate_out, 'max_open_per_detail': team.max_open_per_detail, 'fees': TraderTeamRatesSerializer(fees, many=True).data}
        traders = Trader.objects.filter(team=team)

        for trader in traders:
            serializer = TraderShortSupportSerializer(trader)
            serializer_data = serializer.data
            if trader.is_boss:
                team_data['senior_trader'].append(serializer_data)
            else:
                team_data['traders'].append(serializer_data)
        data.append(team_data)
    return Response(status=status.HTTP_200_OK, data={'data': data})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_trading_team_trader(request, *args, **kwargs):
    user = request.user
    if not hasattr(user, 'trader'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'You are not a trader'})
    team_data = {'team_id': user.trader.team.id, 'senior_trader': [], 'traders': [], 'rate_in': user.trader.team.rate_in, 'rate_out': user.trader.team.rate_out}
    traders = Trader.objects.filter(team=user.trader.team)
    for trader in traders:
        serializer = TraderShortSerializer(trader)
        serializer_data = serializer.data
        if trader.is_boss:
            team_data['senior_trader'].append(serializer_data)
        else:
            team_data['traders'].append(serializer_data)

    return Response(status=status.HTTP_200_OK, data={'data': [team_data]})


@api_view(['GET'])
@permission_classes([TraderPermission | DebugPermission])
def get_transfer_targets(request, *args, **kwargs):
    user = request.user
    if not user.is_authenticated:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'You are not authenticated!'})

    if not hasattr(user, 'trader'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'You are not a trader'})

    if not user.trader.is_boss:
        boss = user.trader.boss
        boss_serializer = TraderToTransferSerializer(boss)
        boss_serializer_data = boss_serializer.data

        me_serializer = TraderFromTransferSerializer(user.trader)
        me_serializer_data = me_serializer.data
        return Response(status=status.HTTP_200_OK, data={"to": [boss_serializer_data], "from": [me_serializer_data]})

    traders = Trader.objects.filter(team=user.trader.team)

    serializer_from = TraderFromTransferSerializer(traders, many=True)
    serializer_from_data = serializer_from.data

    serializer_to = TraderToTransferSerializer(traders, many=True)
    serializer_to_data = serializer_to.data

    return Response(status=status.HTTP_200_OK, data={"to": serializer_to_data, "from": serializer_from_data})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def update_balances(request, *args, **kwargs):
    deposits = get_balances()
    for deposit in deposits:
        if deposit["amount"] == 0:
            continue
        address = Address.objects.get(address_public=deposit["address"])
        address.update_balance(Decimal(deposit["amount"]))

    return Response(status=status.HTTP_200_OK)


@api_view(['GET'])
@permission_classes([SupportPermission | DebugPermission])
def get_balances_stats(request, *args, **kwargs):
    user = request.user
    if not user.is_authenticated:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a trader'})

    if not hasattr(user, 'supportmember'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})
    data = {"data": []}
    total, total_frozen, total_earned = 0, 0, 0
    from usermanagement.scope import visible_teams

    teams = visible_teams(user.supportmember)

    currencies = Currency.objects.filter(trader__team__in=teams).distinct()
    for currency in currencies:
        sub_currency_data = {"currency": currency.symbol, "data": []}

        sub_teams = teams.filter(trader__currency=currency).distinct()
        currency_total, currency_total_frozen = 0, 0

        for team in sub_teams:
            team_data = {"team_name": team.name, "data": []}
            traders = Trader.objects.filter(team=team).distinct()
            team_data["data"] = [{
                "username": trader.user.username,
                "available_balance_amount": trader.balance_usdt.amount,
                "frozen_balance_amount": trader.frozen_balance_usdt.amount,
                "credit_limit": trader.credit_limit,
                "working_deposit": trader.working_deposit,
            } for trader in traders]
            team_data["total_amount"] = sum([_trader["available_balance_amount"] for _trader in team_data["data"]])
            team_data["total_frozen"] = sum([_trader["frozen_balance_amount"] for _trader in team_data["data"]])
            team_data["insurance_deposit"] = team.insurance_deposit
            currency_total += team_data["total_amount"]
            currency_total_frozen += team_data["total_frozen"]
            sub_currency_data["data"].append(team_data)

        sub_currency_data["total_amount"] = currency_total
        sub_currency_data["total_frozen"] = currency_total_frozen

        total += currency_total
        total_frozen += currency_total_frozen

        data["data"].append(sub_currency_data)

    unassigned = Trader.objects.filter(team__in=teams, currency__isnull=True).exclude(
        team__in=teams.filter(trader__currency__isnull=False)
    ).select_related(
        "user", "balance_usdt", "frozen_balance_usdt", "team"
    )
    if unassigned.exists():
        bucket = {"currency": "—", "data": []}
        by_team = {}
        for trader in unassigned:
            row = by_team.setdefault(trader.team_id, {
                "team_name": trader.team.name if trader.team_id else "",
                "data": [],
                "insurance_deposit": trader.team.insurance_deposit if trader.team_id else 0,
            })
            available = trader.balance_usdt.amount if trader.balance_usdt_id else 0
            frozen = trader.frozen_balance_usdt.amount if trader.frozen_balance_usdt_id else 0
            row["data"].append({
                "username": trader.user.username,
                "available_balance_amount": available,
                "frozen_balance_amount": frozen,
                "credit_limit": trader.credit_limit,
                "working_deposit": trader.working_deposit,
            })
            total += available
            total_frozen += frozen
        for row in by_team.values():
            row["total_amount"] = sum(item["available_balance_amount"] for item in row["data"])
            row["total_frozen"] = sum(item["frozen_balance_amount"] for item in row["data"])
            bucket["data"].append(row)
        bucket["total_amount"] = sum(item["total_amount"] for item in bucket["data"])
        bucket["total_frozen"] = sum(item["total_frozen"] for item in bucket["data"])
        data["data"].append(bucket)

    data["total_amount"] = total
    data["total_frozen"] = total_frozen

    return Response(status=status.HTTP_200_OK, data=data)


@api_view(['GET'])
@permission_classes([SupportPermission | DebugPermission])
def get_balance_filter_support(request, *args, **kwargs):
    user = request.user
    if not user.is_authenticated:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not authenticated'})

    if not hasattr(user, 'supportmember'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})

    from usermanagement.scope import visible_teams

    teams = visible_teams(user.supportmember)
    traders = Trader.objects.filter(team__in=teams)
    data = {"teams": [{"name": team.name} for team in teams], "traders": [{"name": trader.user.username} for trader in traders],
            "system": [{"name": "Blockchain", "value": 3}, {"name": "Aggregator Balance", "value": 2}]}

    from usermanagement.scope import is_partner_admin, sees_all

    if sees_all(user.supportmember) or is_partner_admin(user.supportmember):
        merchants = Merchant.objects.all() if sees_all(user.supportmember) else user.supportmember.controlled_merchants.all()
        data['merchants'] = [{"name": merchant.user.username} for merchant in merchants]

    return Response(status=status.HTTP_200_OK, data=data)


@api_view(['GET'])
@permission_classes([TraderPermission | DebugPermission])
def get_balance_filter_trader(request, *args, **kwargs):
    user = request.user
    if not user.is_authenticated:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not authenticated'})

    if not hasattr(user, 'trader'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a trader!'})

    if not user.trader.is_boss:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a boss trader!'})

    traders = Trader.objects.filter(team=user.trader.team)

    data = {"traders": [{"name": trader.user.username} for trader in traders]}

    return Response(status=status.HTTP_200_OK, data=data)


@api_view(['GET'])
@permission_classes([SupportPermission | DebugPermission])
def get_user_filter_support(request, *args, **kwargs):
    user = request.user
    if not user.is_authenticated:
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not authenticated'})

    if not hasattr(user, 'supportmember'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})

    from usermanagement.scope import visible_teams

    teams = visible_teams(user.supportmember)
    traders = Trader.objects.filter(team__in=teams, is_boss=True)
    users = [{"name": trader.user.username} for trader in traders]

    from usermanagement.scope import is_partner_admin, sees_all

    if sees_all(user.supportmember) or is_partner_admin(user.supportmember):
        merchants = Merchant.objects.all() if sees_all(user.supportmember) else user.supportmember.controlled_merchants.all()
        users += [{"name": merch.user.username} for merch in merchants]
        if sees_all(user.supportmember):
            teamleads = TeamLead.objects.all()
            users += [{"name": teamlead.user.username} for teamlead in teamleads]
            from merchant.models import Agent

            users += [{"name": agent.user.username} for agent in Agent.objects.select_related("user")]
        else:
            users += [
                {"name": agent.user.username}
                for agent in user.supportmember.controlled_agents.select_related("user")
                if agent.user_id
            ]
            users += [
                {"name": teamlead.user.username}
                for teamlead in user.supportmember.controlled_teamleads.select_related("user")
                if teamlead.user_id
            ]

    return Response(status=status.HTTP_200_OK, data={"users": users})


@api_view(['GET'])
@permission_classes([TraderPermission | DebugPermission])
def get_pdgroup_creation_data(request, *args, **kwargs):
    from django.db.models import Q

    from trade.routing.ps_names import (
        kzt_c2c_bank_ps_names,
        kzt_c2c_merchant_ps_names,
        melbet_kgs_ps_names,
        psb_bank_ps_names,
        transgran_ps_names,
    )

    currencies = Currency.objects.all()
    # SBP-совместимые + банки-алиасы (KZT/KGS/PSB) + RUB трансгран.
    # Банки часто с sbp_compatible=False, иначе попадут в SBP-роутинг.
    bank_names = (
        kzt_c2c_bank_ps_names()
        | kzt_c2c_merchant_ps_names()
        | melbet_kgs_ps_names()
        | transgran_ps_names()
        | psb_bank_ps_names()
    )
    payment_systems = PaymentSystem.objects.filter(
        Q(sbp_compatible=True) | Q(name__in=bank_names)
    ).select_related("currency")
    # RUB-трейдер (mnotka) не должен видеть киргизские/казахские PS.
    trader = getattr(request.user, "trader", None)
    trader_currency = getattr(trader, "currency", None) if trader is not None else None
    if trader_currency is not None:
        payment_systems = payment_systems.filter(currency=trader_currency)
        currencies = currencies.filter(id=trader_currency.id)
    payment_systems = payment_systems.distinct()
    traffic_types = TrafficType.objects.all()

    data = dict()
    data["payment_systems"] = PaymentSystemSerializer(payment_systems, many=True).data
    data["currencies"] = CurrencySerializer(currencies, many=True).data
    data["traffic_types"] = TrafficTypeSerializer(traffic_types, many=True).data
    from trade.routing.transgran_requisite import group_form_schema, is_transgran_requisite_ps

    schema = group_form_schema()
    data["transgran_groups"] = {
        str(ps.id): schema
        for ps in payment_systems
        if is_transgran_requisite_ps(ps.name)
    }
    from trade.routing.vasl_sender import is_vasl_group_ps, vasl_sender_banks

    data["vasl_sender_banks"] = {
        str(ps.id): vasl_sender_banks()
        for ps in payment_systems
        if is_vasl_group_ps(ps.name)
    }

    return Response(status=status.HTTP_200_OK, data=data)


_SBER_LIKE_PD_FIELDS = {
    "phone": {"type": "text", "unique": True, "cash": False},
    "card_number": {"type": "number", "unique": False, "cash": False},
    "deposit_number": {"type": "number", "unique": False, "cash": True},
    "sberpay_enabled": {"type": "bool", "unique": True, "cash": False},
    "sbp_enabled": {"type": "bool", "unique": True, "cash": False},
}
_CARD_PD_FIELDS = {
    "card_number": {"type": "number", "unique": False, "cash": False},
}
_KGS_BANK_OPTIONS = [
    "MBank",
    "Optima Bank",
    "Bakai Bank",
    "O!Bank",
    "Demir Bank",
    "KICB",
    "Kompanion",
    "Companion",
    "DoscredoBank",
    "Keremet Bank",
    "Other",
]
_KGS_BANK_FIELD = {
    "type": "select",
    "unique": False,
    "cash": False,
    "options": list(_KGS_BANK_OPTIONS),
}
_TJS_BANK_OPTIONS = [
    "Vasl Bank",
    "Dushanbe City Bank",
]
_TJS_BANK_FIELD = {
    "type": "select",
    "unique": False,
    "cash": False,
    "options": list(_TJS_BANK_OPTIONS),
}
_PSB_LIKE_PD_FIELDS = {
    "card_number": dict(_CARD_PD_FIELDS["card_number"]),
    "phone": {"type": "text", "unique": True, "cash": False},
}


def _pd_fields_for_payment_system(ps: PaymentSystem) -> dict:
    from trade.routing.ps_names import psb_bank_ps_names

    if ps.name in (SBER_NAME, TBANK_NAME):
        return dict(_SBER_LIKE_PD_FIELDS)
    name = (ps.name or "").upper()
    # Melbet local KGS: карта / телефон / ELQR.
    if name == "C2CKGS":
        return {
            "card_number": dict(_CARD_PD_FIELDS["card_number"]),
            "bank_name": dict(_KGS_BANK_FIELD),
        }
    if name in {"PHONEKGS", "PHONEKZT"}:
        return {
            "phone": {"type": "text", "unique": True, "cash": False},
            "bank_name": dict(_KGS_BANK_FIELD),
        }
    if name == "NSPKQR":
        return {
            "qr_payload": {"type": "text", "unique": False, "cash": False},
        }
    if name == "QRKGS":
        # ELQR: фото QR (+ опционально телефон / банк).
        return {
            "qr_payload": {"type": "image", "unique": False, "cash": False},
            "phone": {"type": "text", "unique": True, "cash": False},
            "bank_name": dict(_KGS_BANK_FIELD),
        }
    # PSB / Uralsib / Gazprombank / Ozon: карта и телефон. Трансгран задаётся на группе.
    from trade.routing.transgran_requisite import is_transgran_requisite_ps, requisite_form_fields

    if is_transgran_requisite_ps(ps.name):
        return requisite_form_fields()
    if ps.name in psb_bank_ps_names():
        return dict(_PSB_LIKE_PD_FIELDS)
    req = ps.required_fields if isinstance(ps.required_fields, dict) else {}
    fields = {}
    if "card_number" in req:
        fields["card_number"] = dict(_CARD_PD_FIELDS["card_number"])
    if "phone" in req:
        fields["phone"] = {"type": "text", "unique": True, "cash": False}
    if "qr_payload" in req:
        fields["qr_payload"] = {"type": "image", "unique": False, "cash": False}
    if "bank_name" in req:
        fields["bank_name"] = dict(_KGS_BANK_FIELD)
    elif "bank" in req and name == "PSB":
        fields["bank_name"] = dict(_TJS_BANK_FIELD)
    if "deposit_number" in req:
        fields["deposit_number"] = {"type": "number", "unique": False, "cash": True}
    return fields or dict(_CARD_PD_FIELDS)


@api_view(['GET'])
@permission_classes([TraderPermission | DebugPermission])
def get_pd_creation_data(request, *args, **kwargs):
    """Схема полей карты/телефона по id PaymentSystem — кабинет трейдера Add Payment Detail."""
    data = {str(ps.id): _pd_fields_for_payment_system(ps) for ps in PaymentSystem.objects.all()}
    return Response(status=status.HTTP_200_OK, data=data)


_QR_IMAGE_TYPES = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
}
_QR_IMAGE_MAX_BYTES = 8 * 1024 * 1024


@api_view(["POST"])
@permission_classes([TraderPermission])
@parser_classes([MultiPartParser, FormParser])
def upload_pd_qr_image(request, *args, **kwargs):
    """Загрузка фото QR для QRKGS: файл → URL в media/S3, кладётся в qr_payload."""
    trader = getattr(request.user, "trader", None)
    if trader is None:
        return Response({"detail": "Not a trader"}, status=status.HTTP_403_FORBIDDEN)

    uploaded = request.FILES.get("file")
    if uploaded is None:
        return Response({"file": ["No file uploaded"]}, status=status.HTTP_400_BAD_REQUEST)

    content_type = (uploaded.content_type or "").lower().strip()
    ext = _QR_IMAGE_TYPES.get(content_type)
    if ext is None:
        name = (uploaded.name or "").lower()
        if name.endswith(".jpg") or name.endswith(".jpeg"):
            ext = "jpg"
        elif name.endswith(".png"):
            ext = "png"
        elif name.endswith(".webp"):
            ext = "webp"
        elif name.endswith(".gif"):
            ext = "gif"
        else:
            return Response(
                {"file": ["Only image files are allowed (jpg/png/webp/gif)"]},
                status=status.HTTP_400_BAD_REQUEST,
            )

    size = getattr(uploaded, "size", None)
    if size is not None and size > _QR_IMAGE_MAX_BYTES:
        return Response({"file": ["Image too large (max 8MB)"]}, status=status.HTTP_400_BAD_REQUEST)

    from payments.utils import upload_receipt_storage

    object_name = f"pd_qr/{trader.id}/{uuid.uuid4().hex}.{ext}"
    try:
        url = upload_receipt_storage(uploaded, object_name)
    except Exception:
        return Response({"file": ["Upload failed"]}, status=status.HTTP_502_BAD_GATEWAY)

    return Response({"url": url, "qr_payload": url}, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_filters_payment_details(request, *args, **kwargs):
    user = request.user
    data = {}
    traffic_types = TrafficType.objects.all()
    data["traffic_type"] = [{"name": traffic.name} for traffic in traffic_types]

    if hasattr(user, 'trader'):
        trader_currency = getattr(user.trader, "currency", None)
        payment_systems = (
            PaymentSystem.objects.filter(currency=trader_currency).distinct()
            if trader_currency is not None
            else PaymentSystem.objects.none()
        )
        data["status"] = [{"name": "Inactive", "value": 0}, {"name": "Active", "value": 1}, {"name": "Blocked by support", "value": 3}, {"name": "Arb Blocked", "value": 4}, {"name": "Auto Blocked", "value": 5}, {"name": "Blocked", "value": 6}, {"name": "Setup", "value": 7}]
        data["payment_system"] = [{"name": ps.name, "value": ps.name} for ps in payment_systems]

        if user.trader.is_boss:
            traders = Trader.objects.filter(team=user.trader.team).distinct()
            data["traders"] = [{"name": trader.user.username} for trader in traders]

    if hasattr(user, 'supportmember'):
        from usermanagement.scope import visible_teams

        support_member = user.supportmember
        teams = visible_teams(support_member)

        data["status"] = [{"name": "Inactive", "value": 0}, {"name": "Active", "value": 1}, {"name": "Archived", "value": 2}, {"name": "Blocked by support", "value": 3}, {"name": "Arb Blocked", "value": 4}, {"name": "Auto Blocked", "value": 5}, {"name": "Blocked", "value": 6}, {"name": "Setup", "value": 7}]
        teams = visible_teams(user.supportmember)
        data["teams"] = [{"name": team.name} for team in teams]
        data["traffic_type"] = [{"name": traffic.name} for traffic in traffic_types]
        traders = Trader.objects.filter(team__in=teams)
        data["traders"] = [{"name": trader.user.username} for trader in traders]

        currencies = Currency.objects.filter(trader__in=traders).distinct()
        data["currencies"] = [{"name": currency.symbol} for currency in currencies]

        payment_systems = PaymentSystem.objects.filter(currency__in=currencies).distinct()
        data["payment_system"] = [{"name": ps.name} for ps in payment_systems]

    return Response(status=status.HTTP_200_OK, data=data)