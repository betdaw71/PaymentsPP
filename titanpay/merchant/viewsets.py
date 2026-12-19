from decimal import Decimal, InvalidOperation

from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.decorators import action

from basics.models import PaymentSystem
from merchant.serializers import MerchantSerializer, MerchantCreateSerializer, MerchantSolutionSerializer, \
    MerchantUpdSerializer, MerchantShortSerializer
from merchant.models import Merchant, MerchantSolution
from rest_framework import viewsets, status
from rest_framework.permissions import IsAdminUser
from basics.permissions import HeadSupportPermission, DebugPermission, MerchantPermission
from rest_framework.response import Response
from django.db import transaction


class MerchantViewSet(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Merchant.objects.all()
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get', 'post', 'patch']
    NON_PROTECTED_FIELDS = ('phone', 'telegram', 'payment_page_design', 'deferred_invoice')

    def get_permissions(self):
        if self.action == 'partial_update':
            return [MerchantPermission()]
        if self.action == 'page_settings':
            return [(MerchantPermission | HeadSupportPermission)()]
        return [HeadSupportPermission()]

    def get_queryset(self):
        from usermanagement.scope import is_partner_admin

        user = self.request.user
        if hasattr(user, "supportmember") and is_partner_admin(user.supportmember):
            return Merchant.objects.filter(pk__in=user.supportmember.controlled_merchants.values("pk"))
        return Merchant.objects.all()

    def perform_create(self, serializer):
        from usermanagement.scope import claim_merchant

        merchant = serializer.save()
        member = getattr(self.request.user, "supportmember", None)
        if member is not None:
            claim_merchant(member, merchant)

    def get_serializer_class(self):
        if self.action == 'partial_update':
            return MerchantUpdSerializer
        elif self.action == 'create':
            return MerchantCreateSerializer
        elif self.action == 'list':
            return MerchantShortSerializer
        else:
            return MerchantSerializer

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        obj = self.get_object()
        if obj.user != request.user:
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not merchant!'})

        for field in request.data.keys():
            if field not in self.NON_PROTECTED_FIELDS:
                return Response({field: f"{field} cannot be changed"},
                                status=status.HTTP_400_BAD_REQUEST)

        return super(MerchantViewSet, self).update(request, *args, **kwargs)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = MerchantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    @action(detail=True, methods=['patch'], url_path='rolling-reserve')
    def set_rolling_reserve(self, request, id=None):
        merchant = self.get_object()
        raw = request.data.get('rolling_reserve')
        if raw is None:
            return Response({'error': 'rolling_reserve is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            return Response({'error': 'rolling_reserve must be a number'}, status=status.HTTP_400_BAD_REQUEST)
        if value < 0:
            return Response({'error': 'rolling_reserve cannot be negative'}, status=status.HTTP_400_BAD_REQUEST)
        merchant.rolling_reserve = value
        merchant.save(update_fields=['rolling_reserve'])
        return Response({'id': str(merchant.id), 'rolling_reserve': str(merchant.rolling_reserve)})

    @action(detail=True, methods=['patch'], url_path='page-settings')
    def page_settings(self, request, id=None):
        from merchant.page_settings import DESIGN_CODES

        merchant = self.get_object()
        user = request.user
        is_owner = hasattr(user, 'merchant') and user.merchant_id == merchant.id
        is_head = user.is_superuser or (
            hasattr(user, 'supportmember')
            and (user.supportmember.is_head or getattr(user.supportmember, 'is_partner_admin', False))
        )
        if not is_owner and not is_head:
            return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'Forbidden'})

        data = request.data or {}
        extra = set(data.keys()) - {'payment_page_design', 'deferred_invoice'}
        if extra:
            return Response({'error': 'only payment_page_design and deferred_invoice can be changed'},
                            status=status.HTTP_400_BAD_REQUEST)

        if 'payment_page_design' in data:
            raw = str(data.get('payment_page_design') or '').strip().lower()
            if raw not in ('', *DESIGN_CODES):
                return Response({'payment_page_design': 'unknown design'}, status=status.HTTP_400_BAD_REQUEST)
            merchant.payment_page_design = raw
        if 'deferred_invoice' in data:
            merchant.deferred_invoice = bool(data.get('deferred_invoice'))
        merchant.save(update_fields=['payment_page_design', 'deferred_invoice'])
        return Response({
            'id': str(merchant.id),
            'payment_page_design': merchant.payment_page_design,
            'deferred_invoice': merchant.deferred_invoice,
        })


class MerchantSolutionViewset(viewsets.ModelViewSet):
    lookup_field = 'id'
    queryset = Merchant.objects.all()
    serializer_class = MerchantSolutionSerializer
    permission_classes = [HeadSupportPermission | DebugPermission]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = '__all__'
    search_fields = "__all__"
    ordering_fields = "__all__"
    ordering = ['id']
    http_method_names = ['get', 'post', 'patch', 'delete']

    def get_queryset(self):
        user = self.request.user
        from usermanagement.scope import is_partner_admin, sees_all

        if hasattr(user, 'supportmember'):
            if sees_all(user.supportmember):
                return MerchantSolution.objects.all()
            if is_partner_admin(user.supportmember):
                return MerchantSolution.objects.filter(merchant__in=user.supportmember.controlled_merchants.all())
            return MerchantSolution.objects.none()
        elif hasattr(user, 'merchant'):
            return MerchantSolution.objects.filter(merchant=user.merchant)
        else:
            return MerchantSolution.objects.none()

    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        """Голова саппорта меняет курс решения (xe+N) и дизайн страницы метода."""
        extra = set(request.data.keys()) - {"xe_markup", "payment_page_design"}
        if extra:
            return Response(
                {"error": "only xe_markup and payment_page_design can be changed"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        instance = self.get_object()
        update_fields = []
        if "xe_markup" in request.data:
            raw = request.data.get("xe_markup", None)
            if raw in (None, "", "null"):
                instance.xe_markup = None
            else:
                try:
                    value = Decimal(str(raw))
                except (InvalidOperation, TypeError, ValueError):
                    return Response({"xe_markup": "must be a number"}, status=status.HTTP_400_BAD_REQUEST)
                if value < Decimal("0.5") or value > Decimal("2"):
                    return Response(
                        {"xe_markup": "must be between 0.5 and 2"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                instance.xe_markup = value
            update_fields.append("xe_markup")
        if "payment_page_design" in request.data:
            from merchant.page_settings import DESIGN_CODES

            raw = str(request.data.get("payment_page_design") or "").strip().lower()
            if raw not in ("", *DESIGN_CODES):
                return Response({"payment_page_design": "unknown design"}, status=status.HTTP_400_BAD_REQUEST)
            instance.payment_page_design = raw
            update_fields.append("payment_page_design")
        if update_fields:
            instance.save(update_fields=update_fields)
        return Response(MerchantSolutionSerializer(instance).data)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        from usermanagement.scope import is_partner_admin, partner_owns_merchant

        member = getattr(request.user, "supportmember", None)
        if is_partner_admin(member):
            merchant = Merchant.objects.filter(id=request.data.get("merchant")).first()
            if not partner_owns_merchant(member, merchant):
                return Response(status=status.HTTP_403_FORBIDDEN, data={"error": "This merchant is outside your pool"})
        serializer = MerchantSolutionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        self.perform_create(serializer)

        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()

        instance.status = 2
        instance.save()

        return Response(status=status.HTTP_204_NO_CONTENT)
