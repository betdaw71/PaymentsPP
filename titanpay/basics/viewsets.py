import datetime

import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.decorators import action
from basics.models import Language, Currency, PaymentSystem, Trader, Balance, PaymentDetails, \
    TraderTeam, TrafficType, PaymentDetailsGroup, TeamLead, TraderTeamRates
from basics.paginators import StandardResultsSetPagination
from usermanagement.models import SupportMember
from merchant.models import Merchant
from trade.models import Transaction, TransactionType
from basics.serializers import LanguageSerializer, CurrencySerializer, PaymentSystemSerializer, TraderSerializer, \
    TraderBalanceSerializer, TransferSerializer, TraderCreateSerializer, SupportMemberSerializer, \
    SupportMemberCreateSerializer, TraderTeamSerializer, BalanceSerializer, TrafficTypeSerializer, \
    PaymentDetailsGroupCreateSerializer, PaymentDetailsGroupFullSerializer, PaymentDetailsGroupShortSerializer, \
    PaymentDetailsSberActionSerializer, PaymentDetailsGroupStatusSerializer, PaymentDetailsStatusSerializer, \
    RatesSerializer, PaymentDetailsSberAddSerializer, PaymentDetailsSberSerializer, MinMaxAmountOutSerializer, \
    TeamLeadSerializer, DepositModeSerializer
from rest_framework import viewsets, status
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from basics.permissions import ReadOnly, SupportPermission, TraderPermission, MerchantPermission, HeadSupportPermission, \
    DebugPermission, TeamLeadPermission, AgentPermission
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from decimal import Decimal
from django.db import transaction
from django.db.models import Q


class LanguageViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Language.objects.all()
    serializer_class = LanguageSerializer
    permission_classes = [ReadOnly | IsAdminUser]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get']


class CurrencyViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Currency.objects.all()
    serializer_class = CurrencySerializer
    permission_classes = [ReadOnly | IsAdminUser]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get']


class PaymentSystemViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    serializer_class = PaymentSystemSerializer
    permission_classes = [ReadOnly | IsAdminUser | IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['id', 'name', 'currency']
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get']

    def get_queryset(self):
        systems = PaymentSystem.objects.select_related("currency")
        if hasattr(self.request.user, 'trader'):
            return systems.filter(currency=self.request.user.trader.currency)

        return systems

class TrafficTypeViewset(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = TrafficType.objects.all()
    serializer_class = TrafficTypeSerializer
    permission_classes = [HeadSupportPermission | IsAdminUser | DebugPermission]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get']


class TeamLeadViewset(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = TeamLead.objects.all()
    serializer_class = TeamLeadSerializer
    permission_classes = [HeadSupportPermission]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get']


class TraderTeamViewset(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = TraderTeam.objects.all()
    serializer_class = TraderTeamSerializer
    permission_classes = [HeadSupportPermission | IsAdminUser | DebugPermission]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get', 'post']

    def get_queryset(self):
        from usermanagement.scope import is_partner_admin

        user = self.request.user
        if hasattr(user, "supportmember") and is_partner_admin(user.supportmember):
            return TraderTeam.objects.filter(pk__in=user.supportmember.controlled_teams.values("pk"))
        return TraderTeam.objects.all()

    def perform_create(self, serializer):
        from usermanagement.scope import claim_team

        team = serializer.save()
        member = getattr(self.request.user, "supportmember", None)
        if member is not None:
            claim_team(member, team)

    @action(detail=True, methods=['POST'], permission_classes=[SupportPermission | DebugPermission], url_path='set_rates')
    @transaction.atomic
    def set_rates(self, request, id=None):
        team = TraderTeam.objects.get(id=id)
        support = self.request.user.supportmember

        from usermanagement.scope import team_allowed

        if not team_allowed(support, team):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'Not your team!'})

        serializer = RatesSerializer(data=request.data)

        serializer.is_valid(raise_exception=True)

        rate_in, rate_out = serializer.validated_data['rate_in'], serializer.validated_data['rate_out']

        team.set_rates(rate_in, rate_out)

        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['POST'], permission_classes=[HeadSupportPermission | DebugPermission], url_path='set_routing')
    def set_routing(self, request, id=None):
        team = TraderTeam.objects.get(id=id)
        support = getattr(self.request.user, "supportmember", None)

        from usermanagement.scope import team_allowed

        if support is not None and not team_allowed(support, team):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'Not your team!'})
        if support is None and not self.request.user.is_superuser and not self.request.user.is_staff:
            return Response(status=status.HTTP_403_FORBIDDEN, data={'details': 'Not your team!'})

        raw = request.data.get("max_open_per_detail", None)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"max_open_per_detail": "Нужно целое число от 0 до 50"})
        if value < 0 or value > 50:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"max_open_per_detail": "Нужно целое число от 0 до 50"})

        team.max_open_per_detail = value
        team.save(update_fields=["max_open_per_detail"])
        return Response(status=status.HTTP_200_OK, data={"max_open_per_detail": team.max_open_per_detail})


class TraderViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Trader.objects.all()
    serializer_class = TraderSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    http_method_names = ['get', 'post', 'patch']
    ordering = ['id']
    PROTECTED_FIELDS = ('team', 'boss', 'is_boss', 'user', 'balance_usdt', 'frozen_balance_usdt', 'blocked', 'currency')

    def partial_update(self, request, *args, **kwargs):
        if not hasattr(request.user, 'trader'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a trader!'})

        instance = request.user.trader

        for field in request.data.keys():
            if field in self.PROTECTED_FIELDS:
                return Response({field: f"{field} cannot be changed"},
                                status=status.HTTP_400_BAD_REQUEST)
            if getattr(instance, field) and request.data.get(field) != getattr(instance, field):
                return Response({field: f"{field} can only be changed if it's empty."},
                                status=status.HTTP_400_BAD_REQUEST)

        return super(TraderViewSet, self).update(request, *args, **kwargs)

    def get_permissions(self):
        if self.action == 'create':
            permission_classes = [HeadSupportPermission | DebugPermission | TraderPermission]
        elif self.action == 'update':
            permission_classes = [TraderPermission | DebugPermission]
        else:
            permission_classes = [IsAuthenticated]

        return [permission() for permission in permission_classes]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        if not hasattr(request.user, 'supportmember'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})
        support_member: SupportMember = request.user.supportmember

        from usermanagement.scope import is_desk_admin, is_partner_admin, partner_owns_team

        if not is_desk_admin(support_member):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not head of support!'})
        if is_partner_admin(support_member):
            team = TraderTeam.objects.filter(id=request.data.get("team")).first()
            if not partner_owns_team(support_member, team):
                return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "This team is outside your pool"})
        serializer = TraderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        self.perform_create(serializer)

        from usermanagement.scope import claim_team

        claim_team(support_member, serializer.instance.team)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def get_queryset(self):
        from usermanagement.scope import is_partner_admin

        user = self.request.user
        if hasattr(user, "supportmember") and is_partner_admin(user.supportmember):
            return Trader.objects.filter(team__in=user.supportmember.controlled_teams.all())
        return Trader.objects.all()

    @action(detail=True, methods=['POST'], permission_classes=[SupportPermission | DebugPermission], url_path='block')
    @transaction.atomic
    def block(self, request, id=None):
        support_member: SupportMember = request.user.supportmember
        from usermanagement.scope import team_allowed

        trader = Trader.objects.get(id=id)
        if not team_allowed(support_member, trader.team):
            return Response(status=status.HTTP_403_FORBIDDEN,
                            data={'error': 'This trader is not under your control!'})
        trader.blocked = True
        trader.save()
        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['POST'], permission_classes=[SupportPermission | DebugPermission], url_path='unblock')
    @transaction.atomic
    def unblock(self, request, id=None):
        if not hasattr(request.user, 'supportmember'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})
        support_member: SupportMember = request.user.supportmember
        from usermanagement.scope import team_allowed

        trader = Trader.objects.get(id=id)
        if not team_allowed(support_member, trader.team):
            return Response(status=status.HTTP_403_FORBIDDEN,
                            data={'error': 'This trader is not under your control!'})
        trader.blocked = False
        trader.save()
        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['patch'], permission_classes=[HeadSupportPermission], url_path='credit')
    def set_credit(self, request, id=None):
        trader = self.get_object()
        updates = []
        if 'credit_limit' in request.data:
            trader.credit_limit = Decimal(str(request.data.get('credit_limit') or 0))
            if trader.credit_limit < 0:
                return Response({'error': 'credit_limit cannot be negative'}, status=status.HTTP_400_BAD_REQUEST)
            updates.append('credit_limit')
        if 'working_deposit' in request.data:
            trader.working_deposit = Decimal(str(request.data.get('working_deposit') or 0))
            if trader.working_deposit < 0:
                return Response({'error': 'working_deposit cannot be negative'}, status=status.HTTP_400_BAD_REQUEST)
            updates.append('working_deposit')
        if 'manual_mode' in request.data:
            raw = request.data.get('manual_mode')
            trader.manual_mode = str(raw).strip().lower() in {'1', 'true', 'yes', 'on'}
            updates.append('manual_mode')
        if not updates:
            return Response(
                {'error': 'credit_limit, working_deposit or manual_mode required'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        trader.save(update_fields=updates)
        return Response({
            'id': str(trader.id),
            'username': trader.user.username,
            'credit_limit': str(trader.credit_limit),
            'working_deposit': str(trader.working_deposit),
            'manual_mode': trader.manual_mode,
        })


class BalanceViewset(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Balance.objects.all()
    serializer_class = BalanceSerializer
    permission_classes = [IsAdminUser]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get', 'post']

    @action(detail=False, methods=['GET'], permission_classes=[SupportPermission | DebugPermission], url_path="support-merchant")
    def support_merchant(self, request):
        if not hasattr(request.user, 'supportmember'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})
        support_member: SupportMember = request.user.supportmember
        data_merchants = []

        from usermanagement.scope import is_partner_admin

        merchants = support_member.controlled_merchants.all() if is_partner_admin(support_member) else Merchant.objects.all()
        for merchant in merchants:
            available = float(merchant.balance.amount) if merchant.balance else 0.0
            rolling = float(merchant.rolling_reserve or 0)
            row = {
                "id": merchant.id,
                "username": merchant.user.username,
                "available_balance_amount": available,
                "frozen_balance_amount": merchant.frozen_balance.amount if merchant.frozen_balance else 0.0,
                "rolling_reserve": rolling,
                "rolling_net": round(rolling - available, 2),
            }
            from merchant.kzt_settlement import ensure_kgs_balances, ensure_kzt_balances, is_melbet_merchant

            if is_melbet_merchant(merchant):
                ensure_kzt_balances(merchant)
                ensure_kgs_balances(merchant)
                merchant.refresh_from_db()
                row["available_balance_kzt"] = float(merchant.balance_kzt.amount) if merchant.balance_kzt else 0.0
                row["frozen_balance_kzt"] = float(merchant.frozen_balance_kzt.amount) if merchant.frozen_balance_kzt else 0.0
                row["available_balance_kgs"] = float(merchant.balance_kgs.amount) if merchant.balance_kgs else 0.0
                row["frozen_balance_kgs"] = float(merchant.frozen_balance_kgs.amount) if merchant.frozen_balance_kgs else 0.0
            data_merchants.append(row)

        return Response(status=status.HTTP_200_OK, data=data_merchants)

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="support-agent")
    def support_agent(self, request):
        from merchant.models import Agent

        from usermanagement.scope import is_partner_admin

        agents = Agent.objects.select_related("user", "balance").prefetch_related("merchants__user")
        member = getattr(request.user, "supportmember", None)
        if is_partner_admin(member):
            agents = agents.filter(pk__in=member.controlled_agents.values("pk"))
        rows = []
        for agent in agents:
            rows.append({
                "id": agent.id,
                "username": agent.user.username,
                "commission_percent": str(agent.commission_percent),
                "debt": float(agent.balance.amount) if agent.balance else 0.0,
                "merchants": [m.user.username for m in agent.merchants.all()],
            })
        return Response(status=status.HTTP_200_OK, data=rows)

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="cash-register")
    def cash_register(self, request):
        from basics.cash_register import snapshot
        from usermanagement.scope import is_partner_admin

        member = getattr(request.user, "supportmember", None)
        if is_partner_admin(member):
            data = snapshot(
                team_ids=list(member.controlled_teams.values_list("id", flat=True)),
                merchant_ids=list(member.controlled_merchants.values_list("id", flat=True)),
                agent_ids=list(member.controlled_agents.values_list("id", flat=True)),
                teamlead_ids=list(member.controlled_teamleads.values_list("id", flat=True)),
                partner_username=request.user.username,
            )
        else:
            data = snapshot()
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="ops-dashboard")
    def ops_dashboard(self, request):
        from basics.ops_dashboard import snapshot as ops_snapshot

        params = request.query_params
        from usermanagement.scope import is_partner_admin

        member = getattr(request.user, "supportmember", None)
        scope = {}
        if is_partner_admin(member):
            from basics.models import Trader as ScopeTrader

            scope = {
                "merchant_ids": list(member.controlled_merchants.values_list("id", flat=True)),
                "trader_ids": list(
                    ScopeTrader.objects.filter(team__in=member.controlled_teams.all()).values_list("id", flat=True)
                ),
            }
        data = ops_snapshot(
            preset=params.get("preset"),
            date_from=params.get("date_from") or params.get("from"),
            date_to=params.get("date_to") or params.get("to"),
            merchant=params.get("merchant"),
            psp=params.get("psp"),
            ps=params.get("ps"),
            direction=params.get("direction"),
            **scope,
        )
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['GET', 'POST'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="payin-limits")
    def payin_limits(self, request):
        from payments.payin_limits import limits_payload, save_limits

        member = getattr(request.user, "supportmember", None)
        if not request.user.is_superuser and (member is None or not member.is_head):
            return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Head support only"})
        if request.method == "GET":
            return Response(status=status.HTTP_200_OK, data=limits_payload())
        return Response(status=status.HTTP_200_OK, data=save_limits(request.data if isinstance(request.data, dict) else {}))

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="cascade")
    def cascade(self, request):
        from payments.cascade_board import board

        from usermanagement.scope import is_partner_admin, partner_merchant_username_allowed

        merchant_username = request.query_params.get("merchant") or ""
        member = getattr(request.user, "supportmember", None)
        if not partner_merchant_username_allowed(member, merchant_username):
            return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "This merchant is outside your pool"})
        pool = {}
        if is_partner_admin(member):
            pool = {
                "merchant_ids": list(member.controlled_merchants.values_list("id", flat=True)),
                "team_ids": list(member.controlled_teams.values_list("id", flat=True)),
            }
        data = board(
            ps_id=request.query_params.get("ps") or "",
            currency=request.query_params.get("currency") or "",
            merchant_username=merchant_username,
            scope=request.query_params.get("scope") or "today",
            **pool,
        )
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="currency-map")
    def currency_map(self, request):
        from payments.currency_map import snapshot as currency_snapshot

        from usermanagement.scope import is_partner_admin

        member = getattr(request.user, "supportmember", None)
        pool = {}
        if is_partner_admin(member):
            pool = {
                "merchant_ids": list(member.controlled_merchants.values_list("id", flat=True)),
                "team_ids": list(member.controlled_teams.values_list("id", flat=True)),
            }
        data = currency_snapshot(scope=request.query_params.get("scope") or "today", **pool)
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['POST'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="cascade-save")
    def cascade_save(self, request):
        from payments.cascade_board import save_cascade

        from usermanagement.scope import is_partner_admin, partner_may_edit_shared_cascade, partner_merchant_username_allowed

        merchant_username = request.data.get("merchant") or ""
        member = getattr(request.user, "supportmember", None)
        if not partner_may_edit_shared_cascade(member, merchant_username):
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "Select one of your merchants"})
        if not partner_merchant_username_allowed(member, merchant_username):
            return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "This merchant is outside your pool"})
        items = request.data.get("items") or []
        if is_partner_admin(member):
            from basics.models import Trader as PoolTrader

            allowed_teams = {str(item) for item in member.controlled_teams.values_list("id", flat=True)}
            trader_teams = {
                str(row.id): str(row.team_id)
                for row in PoolTrader.objects.filter(id__in=[raw.get("id") for raw in items if isinstance(raw, dict)])
            }
            kept = []
            for raw in items:
                if not isinstance(raw, dict):
                    continue
                kind = str(raw.get("kind") or "").strip().lower()
                item_id = str(raw.get("id") or "")
                if kind == "team" and item_id in allowed_teams:
                    kept.append(raw)
                elif kind in {"psp", "human"} and trader_teams.get(item_id) in allowed_teams:
                    kept.append(raw)
            items = kept
        data = save_cascade(
            ps_id=request.data.get("payment_system") or request.data.get("ps") or "",
            merchant_username=merchant_username,
            items=items,
        )
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['POST'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="cascade-reset")
    def cascade_reset(self, request):
        from payments.cascade_board import reset_cascade

        from usermanagement.scope import partner_may_edit_shared_cascade, partner_merchant_username_allowed

        merchant_username = request.data.get("merchant") or ""
        member = getattr(request.user, "supportmember", None)
        if not partner_may_edit_shared_cascade(member, merchant_username):
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": "Select one of your merchants"})
        if not partner_merchant_username_allowed(member, merchant_username):
            return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "This merchant is outside your pool"})
        data = reset_cascade(
            ps_id=request.data.get("payment_system") or request.data.get("ps") or "",
            merchant_username=merchant_username,
        )
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['GET'], permission_classes=[HeadSupportPermission | DebugPermission], url_path="support-teamlead")
    def support_teamlead(self, request):
        from usermanagement.scope import is_partner_admin

        rows = []
        teamleads = TeamLead.objects.select_related("user", "balance", "frozen_balance").prefetch_related(
            "traderteam_set",
        )
        member = getattr(request.user, "supportmember", None)
        if is_partner_admin(member):
            teamleads = teamleads.filter(pk__in=member.controlled_teamleads.values("pk"))
        for teamlead in teamleads:
            teams = list(teamlead.traderteam_set.all())
            percents = [t.teamlead_percentage for t in teams if t.teamlead_percentage is not None]
            rows.append({
                "id": teamlead.id,
                "username": teamlead.user.username if teamlead.user_id else "",
                "debt": float(teamlead.balance.amount) if teamlead.balance else 0.0,
                "frozen": float(teamlead.frozen_balance.amount) if teamlead.frozen_balance else 0.0,
                "commission_percent": str(percents[0]) if len(set(percents)) == 1 else None,
                "teams": [
                    {
                        "name": team.name,
                        "percentage": str(team.teamlead_percentage),
                    }
                    for team in teams
                ],
            })
        return Response(status=status.HTTP_200_OK, data=rows)

    @action(detail=False, methods=['GET'], permission_classes=[AgentPermission | DebugPermission])
    def agent(self, request):
        if not hasattr(request.user, 'agent'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not an agent!'})
        agent = request.user.agent
        return Response(status=status.HTTP_200_OK, data={
            "amount": float(agent.balance.amount) if agent.balance else 0.0,
            "frozen_amount": float(agent.frozen_balance.amount) if agent.frozen_balance else 0.0,
            "commission_percent": str(agent.commission_percent),
            "merchants": [m.user.username for m in agent.merchants.select_related("user")],
        })

    @action(detail=False, methods=['GET'], permission_classes=[TraderPermission | DebugPermission])
    def trader(self, request):
        if not hasattr(request.user, 'trader'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a trader!'})
        trader: Trader = request.user.trader

        from trade.crypto_deposit_watch import deposit_address_for_trader

        my_balance = {
            "id": trader.id,
            "username": trader.user.username,
            "available_balance_amount": trader.balance_usdt.amount if trader.balance_usdt else 0.0,
            "available_balance_id": trader.balance_usdt.id if trader.balance_usdt_id else None,
            "frozen_balance_amount": trader.frozen_balance_usdt.amount if trader.frozen_balance_usdt else 0.0,
            "frozen_balance_id": trader.frozen_balance_usdt.id if trader.frozen_balance_usdt_id else None,
            "deposit_address": deposit_address_for_trader(trader),
            "insurance_deposit": trader.team.insurance_deposit if trader.team_id else 0,
        }

        serializer = TraderBalanceSerializer(my_balance)
        serialized_data = serializer.data

        balances = {'my_balance': serialized_data}

        subordinate_traders = Trader.objects.filter(boss=trader)
        subordinate_traders.select_related('balance_usdt', 'frozen_balance_usdt').all()
        data = []

        for sub_trader in subordinate_traders:
            data.append({
                "id": sub_trader.id,
                "username": sub_trader.user.username,
                "available_balance_amount": sub_trader.balance_usdt.amount if sub_trader.balance_usdt else 0.0,
                "available_balance_id": sub_trader.balance_usdt.id,
                "frozen_balance_amount": sub_trader.frozen_balance_usdt.amount if sub_trader.frozen_balance_usdt else 0.0,
                "frozen_balance_id": sub_trader.frozen_balance_usdt.id,
            })

        serializer = TraderBalanceSerializer(data, many=True)
        serialized_data = serializer.data
        balances["sub_balances"] = serialized_data

        return Response(status=status.HTTP_200_OK, data=balances)

    @action(detail=False, methods=['GET'], permission_classes=[MerchantPermission | DebugPermission])
    def merchant(self, request):

        if hasattr(request.user, 'merchant'):
            merchant: Merchant = request.user.merchant
            data = {
                "amount": merchant.balance.amount if merchant.balance else 0.0,
                "frozen_amount": merchant.frozen_balance.amount if merchant.frozen_balance else 0.0,
                "deposit_address": merchant.balance.address.get().address_public
            }
            from merchant.kzt_settlement import ensure_kgs_balances, ensure_kzt_balances, is_melbet_merchant

            if is_melbet_merchant(merchant):
                ensure_kzt_balances(merchant)
                ensure_kgs_balances(merchant)
                merchant.refresh_from_db()
                data["amount_kzt"] = float(merchant.balance_kzt.amount) if merchant.balance_kzt else 0.0
                data["frozen_amount_kzt"] = float(merchant.frozen_balance_kzt.amount) if merchant.frozen_balance_kzt else 0.0
                data["currency_kzt"] = "KZT"
                data["amount_kgs"] = float(merchant.balance_kgs.amount) if merchant.balance_kgs else 0.0
                data["frozen_amount_kgs"] = float(merchant.frozen_balance_kgs.amount) if merchant.frozen_balance_kgs else 0.0
                data["currency_kgs"] = "KGS"
            return Response(status=status.HTTP_200_OK, data=data)
        elif hasattr(request.user, 'submerchant'):
            merchant: Merchant = request.user.submerchant.merchant
            data = {
                "amount": merchant.balance.amount if merchant.balance else 0.0,
                "frozen_amount": merchant.frozen_balance.amount if merchant.frozen_balance else 0.0,
                "deposit_address": merchant.balance.address.get().address_public
            }
            return Response(status=status.HTTP_200_OK, data=data)
        else:
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a merchant!'})

    @action(detail=False, methods=['GET'], permission_classes=[TeamLeadPermission | DebugPermission])
    def teamlead(self, request):

        teamlead: TeamLead = request.user.teamlead
        data = {
            "amount": teamlead.balance.amount if teamlead.balance else 0.0,
        }
        return Response(status=status.HTTP_200_OK, data=data)

    @action(detail=False, methods=['POST'], permission_classes=[TraderPermission | DebugPermission])
    @transaction.atomic
    def transfer(self, request):
        if not hasattr(request.user, 'trader'):
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not a trader!'})

        trader: Trader = request.user.trader

        serializer = TransferSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        data = serializer.validated_data
        from_balance_id = data["from_balance"]
        to_balance_id = data["to_balance"]
        amount = data["amount"]

        transaction_type = TransactionType.objects.get(name="Transfer")

        if from_balance_id == to_balance_id:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'From and To are the same'})

        if not Balance.objects.filter(id=from_balance_id).exists():
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'from_balance does not exist'})

        if not Balance.objects.filter(id=to_balance_id).exists():
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'to_balance does not exist'})

        from_balance = Balance.objects.get(id=from_balance_id)
        to_balance = Balance.objects.get(id=to_balance_id)

        if from_balance.type != 0 or to_balance.type != 0:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'Wrong balance types!'})

        if from_balance.amount < amount:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'Not enough funds!'})

        if 0 >= amount:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'Amount should be more than zero!'})

        from_trader = from_balance.available.get()
        to_trader = to_balance.available.get()

        if not from_trader.team == to_trader.team == trader.team:
            return Response(status=status.HTTP_403_FORBIDDEN,
                            data={'error': 'Different teams, re-check the balances!'})

        if not trader.is_boss and from_trader != trader and to_trader != trader.boss:
            return Response(status=status.HTTP_403_FORBIDDEN,
                            data={'error': 'You can transfer only from your own balance to your boss'})

        try:
            amount = Decimal.from_float(amount)
            Transaction.create(_from=from_balance, _to=to_balance, value=amount, _transaction_type=transaction_type)
        except ValidationError as e:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={"error": e.message})

        return Response(status=status.HTTP_201_CREATED)


class SupportMemberViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = SupportMember.objects.all()
    serializer_class = SupportMemberSerializer
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get', 'post', 'patch']

    def get_permissions(self):
        if self.action == 'partial_update':
            permission_classes = [SupportPermission | HeadSupportPermission]
        else:
            permission_classes = [HeadSupportPermission | DebugPermission | SupportPermission]
        return [permission() for permission in permission_classes]

    def get_queryset(self):
        from usermanagement.scope import is_partner_admin, sees_all

        user = self.request.user
        if not hasattr(user, "supportmember"):
            return SupportMember.objects.all()
        member = user.supportmember
        if sees_all(member):
            return SupportMember.objects.all()
        if is_partner_admin(member):
            return SupportMember.objects.filter(Q(pk=member.pk) | Q(pool_owner=member))
        return SupportMember.objects.filter(pk=member.pk)

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        from usermanagement.scope import is_partner_admin, sees_all

        obj = self.get_object()
        has_access = False
        if obj.user == request.user:
            has_access = True

        actor = getattr(request.user, "supportmember", None)
        if sees_all(actor):
            has_access = True
        elif is_partner_admin(actor) and obj.pool_owner_id == actor.id:
            has_access = True
            if request.data.get("is_head") or request.data.get("is_partner_admin") or request.data.get("pool_owner"):
                return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "You cannot change this role"})
            team_ids = request.data.get("controlled_teams")
            if team_ids is not None:
                allowed = {str(item) for item in actor.controlled_teams.values_list("id", flat=True)}
                if any(str(item) not in allowed for item in team_ids):
                    return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Team is outside your pool"})
            merchant_ids = request.data.get("controlled_merchants")
            if merchant_ids is not None:
                allowed = {str(item) for item in actor.controlled_merchants.values_list("id", flat=True)}
                if any(str(item) not in allowed for item in merchant_ids):
                    return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Merchant is outside your pool"})
            agent_ids = request.data.get("controlled_agents")
            if agent_ids is not None:
                allowed = {str(item) for item in actor.controlled_agents.values_list("id", flat=True)}
                if any(str(item) not in allowed for item in agent_ids):
                    return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Agent is outside your pool"})
            teamlead_ids = request.data.get("controlled_teamleads")
            if teamlead_ids is not None:
                allowed = {str(item) for item in actor.controlled_teamleads.values_list("id", flat=True)}
                if any(str(item) not in allowed for item in teamlead_ids):
                    return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "Teamlead is outside your pool"})

        if not has_access:
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are from support!'})

        return super(SupportMemberViewSet, self).update(request, *args, **kwargs)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = SupportMemberCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        from usermanagement.scope import bind_support_to_pool, is_partner_admin

        actor = getattr(request.user, "supportmember", None)
        if is_partner_admin(actor):
            bind_support_to_pool(actor, serializer.instance)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)


class PaymentDetailsGroupFilter(django_filters.FilterSet):
    class Meta:
        model = PaymentDetailsGroup
        fields = {
            'id': ['exact'],
            'status': ['in'],
            'owner': ['exact'],
            'trader__user__username': ['in'],
            'trader__team__name': ['in'],
            'currency__symbol': ['in'],
            'payment_system__name': ['in'],
        }


class PaymentDetailsGroupViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = PaymentDetailsGroupFilter
    filterset_fields = ('merchant')
    pagination_class = StandardResultsSetPagination
    http_method_names = ['get', 'post']

    def get_queryset(self):
        user = self.request.user
        if hasattr(user, 'supportmember'):

            from usermanagement.scope import visible_teams

            support = user.supportmember
            groups = PaymentDetailsGroup.objects.filter(trader__team__in=visible_teams(support)).select_related('currency', 'trader', 'payment_system')
            if self.action == 'list':
                return groups
            elif self.action == 'retrieve':
                return groups
            else:
                return PaymentDetailsGroup.objects.none()
        elif hasattr(user, 'merchant'):
            return PaymentDetailsGroup.objects.none()
        elif hasattr(user, 'trader'):
            trader = user.trader

            if trader.is_boss:
                if self.action == 'list':
                    return PaymentDetailsGroup.objects.filter(trader__team=trader.team, status__in=[0, 1, 3, 4, 5, 6, 7]).select_related(
                        'currency', 'trader', 'payment_system')
                elif self.action == 'retrieve':
                    return PaymentDetailsGroup.objects.filter(trader__team=trader.team).select_related(
                        'currency', 'trader', 'payment_system')
                else:
                    return PaymentDetailsGroup.objects.none()
            else:
                if self.action == 'list':
                    return PaymentDetailsGroup.objects.filter(trader=trader, status__in=[0, 1, 3, 4, 5, 6, 7]).select_related(
                        'currency', 'trader', 'payment_system')
                elif self.action == 'retrieve':
                    return PaymentDetailsGroup.objects.filter(trader=trader).select_related(
                        'currency', 'trader', 'payment_system')
                else:
                    return PaymentDetailsGroup.objects.none()

        else:
            return PaymentDetailsGroup.objects.none()

    def get_serializer_class(self):
        if self.action == 'create':
            return PaymentDetailsGroupCreateSerializer
        elif self.action == 'retrieve':
            return PaymentDetailsGroupFullSerializer
        elif self.action == 'list':
            return PaymentDetailsGroupShortSerializer

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def perform_create(self, serializer):
        serializer.save(trader=self.request.user.trader)

    @transaction.atomic
    @action(detail=True, methods=['POST'], permission_classes=[TraderPermission], url_path='add-details')
    def add_details(self, request, id=None):

        group = PaymentDetailsGroup.objects.get(id=id)

        if group.trader != self.request.user.trader:
            return Response(status=status.HTTP_403_FORBIDDEN)

        data = request.data
        data['group'] = str(group.id)

        # Карта / телефон / QR / депозит — одни поля на все PS, включая новые (PSB, NSPKQR, …).
        serializer = PaymentDetailsSberAddSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer_data = serializer.validated_data

        details_group = serializer_data['group']

        if details_group != group:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'Wrong payment details group'})

        detail = serializer.save()
        # Frontend expects 201 + detail payload; empty 200 made the row "vanish" in LK.
        return Response(
            PaymentDetailsSberSerializer(detail).data,
            status=status.HTTP_201_CREATED,
        )

    @transaction.atomic
    @action(detail=True, methods=['POST'], permission_classes=[TraderPermission], url_path='change-details-status')
    def change_details_status(self, request, id=None):
        serializer = PaymentDetailsStatusSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        serializer_data = serializer.validated_data

        group = PaymentDetailsGroup.objects.get(id=id)

        trader: Trader = request.user.trader

        if not (group.trader == trader or group.trader.boss == trader):
            return Response(status=status.HTTP_403_FORBIDDEN)

        details = serializer_data['details']

        if details.group != group:
            return Response(status=status.HTTP_400_BAD_REQUEST, data={'error': 'Wrong group!'})

        details.status = serializer_data['status']
        details.save()

        return Response(
            PaymentDetailsSberSerializer(details).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=['POST'], permission_classes=[TraderPermission | DebugPermission | SupportPermission], url_path='in-out')
    @transaction.atomic
    def change_in_out_status(self, request, id=None):
        serializer = PaymentDetailsGroupStatusSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        serializer_data = serializer.validated_data

        payment_detail = PaymentDetailsGroup.objects.get(id=id)

        if hasattr(request.user, 'trader'):
            trader: Trader = request.user.trader
            if not (payment_detail.trader == trader or payment_detail.trader.boss == trader):
                return Response(status=status.HTTP_403_FORBIDDEN)
        elif hasattr(request.user, 'supportmember'):
            if not request.user.supportmember:
                return Response(status=status.HTTP_403_FORBIDDEN)

        if serializer_data.get("status", None) == 1:
            payment_detail.in_active = False
            payment_detail.out_active = True
            payment_detail.save()
        elif serializer_data.get("status", None) == 0:
            payment_detail.in_active = True
            payment_detail.out_active = False
            payment_detail.save()
        elif serializer_data.get("status", None) == 2:
            payment_detail.in_active = True
            payment_detail.out_active = True
            payment_detail.save()

        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['POST'], permission_classes=[SupportPermission | TraderPermission | DebugPermission], url_path='change-status')
    @transaction.atomic
    def change_status(self, request, id=None):
        serializer = PaymentDetailsGroupStatusSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        serializer_data = serializer.validated_data

        group = PaymentDetailsGroup.objects.get(id=id)

        new_status = serializer_data.get("status", None)

        if hasattr(request.user, 'trader'):
            trader: Trader = request.user.trader
            if not (group.trader == trader or group.trader.boss == trader):
                return Response(status=status.HTTP_403_FORBIDDEN)

            if new_status not in [0, 1, 2]:
                return Response(status=status.HTTP_403_FORBIDDEN)

            group.status = new_status
            group.save()
            if new_status == 2:
                details = PaymentDetails.objects.filter(group=group)
                for detail in details:
                    detail.status = 0
                    detail.save()

        if hasattr(request.user, 'supportmember'):
            from usermanagement.scope import team_allowed

            support_member: SupportMember = request.user.supportmember
            if not team_allowed(support_member, group.trader.team):
                return Response(status=status.HTTP_403_FORBIDDEN)

            if new_status not in [0, 1, 2, 3]:
                return Response(status=status.HTTP_403_FORBIDDEN)

            group.status = new_status
            group.save()

            if new_status == 2:
                details = PaymentDetails.objects.filter(group=group)
                for detail in details:
                    detail.status = 0
                    detail.save()

        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['POST'], permission_classes=[SupportPermission | TraderPermission],  url_path='set-limits')
    @transaction.atomic
    def set_limits(self, request, id=None):
        serializer = MinMaxAmountOutSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        serializer_data = serializer.validated_data

        group = PaymentDetailsGroup.objects.get(id=id)

        group.min_amount_out = serializer_data['min_amount_out']
        group.max_amount_out = serializer_data['max_amount_out']
        group.limit_per_period = serializer_data['volume_in']
        if 'min_amount_in' in serializer_data:
            group.min_amount_in = serializer_data['min_amount_in']
        if 'max_amount_in' in serializer_data:
            group.max_amount_in = serializer_data['max_amount_in']
        if 'amount_diff' in serializer_data:
            group.amount_diff = serializer_data['amount_diff']
        if 'deal_interval_sec' in serializer_data:
            group.deal_interval_sec = serializer_data['deal_interval_sec']
        group.save()

        return Response(status=status.HTTP_200_OK)

    @action(detail=True, methods=['POST'], permission_classes=[TraderPermission], url_path='sender-banks')
    @transaction.atomic
    def sender_banks(self, request, id=None):
        from trade.routing.vasl_sender import apply_group_sender_banks, is_vasl_group_ps

        group = PaymentDetailsGroup.objects.select_related('payment_system', 'trader').get(id=id)
        trader = request.user.trader
        owner = group.trader
        if owner is None or not (owner == trader or owner.boss == trader):
            return Response(status=status.HTTP_403_FORBIDDEN)
        ps_name = group.payment_system.name if group.payment_system_id else ''
        if not is_vasl_group_ps(ps_name):
            return Response(
                status=status.HTTP_400_BAD_REQUEST,
                data={'error': 'Sender banks can be set only for Vasl Bank groups'},
            )
        if 'allowed_sender_banks' not in request.data:
            return Response(
                status=status.HTTP_400_BAD_REQUEST,
                data={'allowed_sender_banks': 'This field is required'},
            )
        attrs = {'allowed_sender_banks': request.data.get('allowed_sender_banks')}
        try:
            apply_group_sender_banks(attrs, ps_name)
        except ValueError as exc:
            return Response(
                status=status.HTTP_400_BAD_REQUEST,
                data={'allowed_sender_banks': str(exc)},
            )
        group.allowed_sender_banks = attrs['allowed_sender_banks']
        group.sender_banks_restricted = True
        group.save(update_fields=['allowed_sender_banks', 'sender_banks_restricted'])
        return Response(
            status=status.HTTP_200_OK,
            data={
                'allowed_sender_banks': group.allowed_sender_banks,
                'sender_banks_restricted': True,
            },
        )

    @action(detail=True, methods=['POST'], permission_classes=[TraderPermission], url_path='dep-mode')
    @transaction.atomic
    def dep_mode(self, request, id=None):
        serializer = DepositModeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(status=status.HTTP_400_BAD_REQUEST, data=serializer.errors)

        serializer_data = serializer.validated_data

        group = PaymentDetailsGroup.objects.get(id=id)

        group.deposit_number_on = serializer_data['on']
        group.save()

        return Response(status=status.HTTP_200_OK)


