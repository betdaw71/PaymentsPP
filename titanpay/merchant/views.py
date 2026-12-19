from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.decorators import api_view, permission_classes
from rest_framework import status
from rest_framework.response import Response
from basics.models import Trader, Currency, TraderTeam, Balance, TrafficType, PaymentSystem
from basics.permissions import TraderPermission, DebugPermission, SupportPermission, HeadSupportPermission
from basics.serializers import PaymentSystemSerializer, TrafficTypeSerializer
from merchant.models import MerchantSolution, Merchant
from merchant.serializers import MerchantSolutionSerializer


@api_view(['GET'])
@permission_classes([HeadSupportPermission | DebugPermission])
def get_solutions(request, *args, **kwargs):
    user = request.user

    if not hasattr(user, 'supportmember'):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not from support!'})

    from usermanagement.scope import is_partner_admin, sees_all

    if not sees_all(user.supportmember) and not is_partner_admin(user.supportmember):
        return Response(status=status.HTTP_403_FORBIDDEN, data={'error': 'You are not head of support!'})
    data = []
    merchants = Merchant.objects.all() if sees_all(user.supportmember) else user.supportmember.controlled_merchants.all()
    for merchant in merchants:
        fee_objs = MerchantSolution.objects.filter(merchant=merchant, status=1)
        fees = MerchantSolutionSerializer(fee_objs, many=True)
        merchant_data = {
            'merchant_id': merchant.id,
            'username': merchant.user.username,
            'fees': fees.data,
            'payment_page_design': merchant.payment_page_design or '',
            'deferred_invoice': bool(merchant.deferred_invoice),
        }
        data.append(merchant_data)

    return Response(status=status.HTTP_200_OK, data=data)


@api_view(['GET'])
@permission_classes([HeadSupportPermission | DebugPermission])
def get_solution_creation_data(request, *args, **kwargs):
    payment_systems = PaymentSystem.objects.all()
    traffic_types = TrafficType.objects.all()

    data = dict()
    data["payment_systems"] = PaymentSystemSerializer(data=payment_systems, many=True).data
    data["traffic_types"] = TrafficTypeSerializer(data=traffic_types, many=True).data
    return Response(status=status.HTTP_200_OK, data=data)


@api_view(['GET', 'PATCH'])
@permission_classes([HeadSupportPermission | DebugPermission])
def page_defaults(request, *args, **kwargs):
    from merchant.page_settings import DESIGN_CODES, default_design, design_choices, set_default_design

    if request.method == 'PATCH':
        raw = str((request.data or {}).get('payment_page_design') or '').strip().lower()
        if raw not in DESIGN_CODES:
            return Response({'payment_page_design': 'unknown design'}, status=status.HTTP_400_BAD_REQUEST)
        chosen = set_default_design(raw)
    else:
        chosen = default_design()
    from payments.payment_page import payment_page_preview_base
    from payments.preview_catalog import preview_pages

    return Response({
        'payment_page_design': chosen,
        'designs': design_choices(include_inherit=False),
        'preview_base': payment_page_preview_base(request),
        'preview_pages': preview_pages(),
        'preview_index': f"{payment_page_preview_base(request)}/",
    })

