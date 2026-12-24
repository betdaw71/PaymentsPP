from merchant.models import Merchant, MerchantSolution
from basics.models import PaymentDetails, PaymentSystem, Trader, PaymentDetailsGroup, TrafficType, TraderTeamRates
from trade.routing.base import route
from rest_framework.exceptions import ValidationError
from django.db.models import F, ExpressionWrapper, DecimalField
import random
import re
from decimal import Decimal


def payin_team_rate(team, order_payment_system, group_payment_system=None):
    """Ставка pay-in команды.

    Заявка PSB / Uralsib / Gazprombank выдаёт реквизит Vasl или Dushanbe City.
    Если у команды есть ставка этого банка, берём её. Иначе — ставку метода заявки.
    """
    from trade.routing.ps_names import psb_bank_ps_names

    group_name = getattr(group_payment_system, "name", None)
    if group_payment_system is not None and group_name in psb_bank_ps_names():
        bank_rate = TraderTeamRates.objects.filter(
            team=team,
            payment_system=group_payment_system,
        ).first()
        if bank_rate is not None:
            return bank_rate
    return TraderTeamRates.objects.get(team=team, payment_system=order_payment_system)


def payin_team_rate_or_none(team, order_payment_system, group_payment_system=None):
    try:
        return payin_team_rate(team, order_payment_system, group_payment_system)
    except TraderTeamRates.DoesNotExist:
        return None


def calculate_fees(amount, solution: MerchantSolution, trader: Trader, direction='in'):
    try:
        team_rate_obj = TraderTeamRates.objects.get(
            team=trader.team,
            payment_system=solution.payment_system,
        )
    except TraderTeamRates.DoesNotExist:
        raise ValidationError("Team rates not configured for this payment system")

    if direction == 'in':
        team_rate = team_rate_obj.mdr_in / Decimal(100)
        merchant_rate = solution.mdr_in / Decimal(100)

        for_trader = amount * team_rate
        for_merchant = amount - amount * merchant_rate

        for_platform = amount * (merchant_rate - team_rate)

    else:
        team_rate = team_rate_obj.mdr_out / Decimal(100)
        merchant_rate = solution.mdr_out / Decimal(100)

        for_trader = amount + amount * team_rate
        for_merchant = amount + amount * merchant_rate

        for_platform = amount * (merchant_rate - team_rate)

    if for_platform < 0:
        raise ValidationError("Fees are too low")

    return for_merchant, for_trader, for_platform


def choose_trader_in(amount: Decimal, payment_system: PaymentSystem, traffic_type: TrafficType, active_orders, client_deposit_count, merchant=None, cross_border_currency=""):
    router = route(payment_system)

    usd_amount = amount / payment_system.get_rate()

    chosen_detail = router.choose_detail_in(
        amount, usd_amount, payment_system, traffic_type, active_orders, client_deposit_count, merchant=merchant,
        cross_border_currency=cross_border_currency,
    )

    if chosen_detail is None:
        return None, usd_amount, payment_system, False

    group_ps = getattr(getattr(chosen_detail, "group", None), "payment_system", None)
    group_rate = group_ps.get_rate() if group_ps else None
    if group_rate:
        usd_amount = amount / group_rate

    return chosen_detail, usd_amount, payment_system, True


def choose_trader_out(amount: Decimal, payment_system: PaymentSystem, traffic_type: TrafficType, excluded=None, merchant=None):
    router = route(payment_system)

    chosen_detail = router.choose_detail_out(amount, payment_system, traffic_type, excluded, merchant=merchant)

    usd_amount = amount / payment_system.get_rate()

    if chosen_detail is None:
        return None, usd_amount, False
    else:
        return chosen_detail, usd_amount, True


def check_details(payment_system: PaymentSystem, details):
    required_fields = payment_system.required_fields
    required_keys = set(required_fields.keys())
    missing_keys = required_keys - set(details.keys())

    if missing_keys:
        raise ValidationError({
            'details': f"Missing required fields for {payment_system.name}: {', '.join(missing_keys)}."
        })

    for key in required_keys:
        pattern = re.compile(required_fields.get(key).get('regex'))

        string_to_check = details.get(key)

        result = pattern.match(string_to_check)

        if not result:
            raise ValidationError({
                'details': f"Value {string_to_check} provided in field {key} does not match pattern {required_fields.get(key).get('pattern')}"
            })
    return True


def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0].strip()
    else:
        ip = (request.META.get('REMOTE_ADDR') or '').strip()
    return ip
