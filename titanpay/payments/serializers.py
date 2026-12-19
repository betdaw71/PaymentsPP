from rest_framework import serializers

from django.db import transaction
from django.utils import timezone

from basics.models import PaymentDetails
from payments.models import PayIn, Currency, PaymentSystem, APIKeys, PayInStatus, PayOut, PayOutStatus, Client
from rest_framework.authtoken.models import Token
from trade.models import InOrder, OutOrder, OutOrderStatus, TransactionType, Transaction
from merchant.models import MerchantSolution
from rest_framework.exceptions import ValidationError
from payments.utils2 import (
    get_client_object,
    check_pending,
    assert_payin_amount_within_solution,
    is_placeholder_client_email,
)
from payments.utils import generate_link, translate_bank
from trade.serializers import PaymentDetailsSberActionSerializer
from titanpay.settings import SBERPAY_NAME, SBP_NAME, SBERDEP_NAME, C2CTRY_NAME
from trade.routing.ps_names import card_like_ps_names


def _card_payin_ps_names():
    return card_like_ps_names()


def _pipaym_phone_as_card_usernames() -> frozenset[str]:
    from django.conf import settings

    raw = getattr(settings, "PIPAYM_PHONE_AS_CARD_MERCHANTS", "pipaym")
    if raw is None:
        raw = "pipaym"
    return frozenset(part.strip().lower() for part in str(raw).split(",") if part.strip())


def _payin_merchant_username(pay_in) -> str:
    merchant = getattr(pay_in, "merchant", None)
    user = getattr(merchant, "user", None) if merchant is not None else None
    return (getattr(user, "username", None) or "").strip().lower()


def copy_pipaym_phone_to_card(pay_in, details: dict) -> dict:
    """Только pipaym: если карты нет, кладём тот же телефон ещё и в card_number."""
    if not isinstance(details, dict):
        return details
    if _payin_merchant_username(pay_in) not in _pipaym_phone_as_card_usernames():
        return details
    phone = str(details.get("phone") or "").strip()
    card = str(details.get("card_number") or "").strip()
    if not phone or card:
        return details
    copied = dict(details)
    copied["card_number"] = phone
    return copied


def merchant_payin_payment_details(pay_in) -> dict:
    """Реквизиты для мерчанта: PSP API, иначе живой трейдер. Виртуальные карты PSP не отдаём."""
    from payments.psp_payin import payin_requires_psp_api_requisites, requisite_for_payin

    req = requisite_for_payin(pay_in)
    if req is not None:
        return copy_pipaym_phone_to_card(pay_in, req)
    order = getattr(pay_in, "order", None)
    if order is None or order.payment_details is None:
        return {}
    if payin_requires_psp_api_requisites(pay_in):
        return {}
    ps_name = pay_in.payment_system.name if pay_in.payment_system else None
    serializer_cls = get_in_ps_serializer(ps_name) if ps_name else None
    if serializer_cls is None:
        return {}
    return copy_pipaym_phone_to_card(pay_in, serializer_cls(order.payment_details).data)


def get_in_ps_serializer(payment_system_name):
    name = (payment_system_name or "").strip().upper()
    # Melbet local KGS: QR (ELQR payload), phone, card.
    if name in {"QRKGS", "QRKZTIP", "NSPKQR"}:
        return PaymentDetailsQrKgsSerializer
    if name == "OZONRUB":
        return PaymentDetailsSberPaySerializer
    if name in {"PHONEKGS", "PHONEKZT"}:
        return PaymentDetailsSberPaySerializer
    if name == "C2CKGS":
        return PaymentDetailsCardSerializer
    from trade.routing.ps_names import psb_bank_ps_names

    if name == "PSB" or name in {item.upper() for item in psb_bank_ps_names()}:
        return PaymentDetailsPsbSerializer
    if payment_system_name in _card_payin_ps_names():
        return PaymentDetailsCardSerializer
    if payment_system_name in (SBERDEP_NAME, C2CTRY_NAME):
        return PaymentDetailsSberDepSerializer
    if payment_system_name == SBERPAY_NAME:
        return PaymentDetailsSberPaySerializer
    if payment_system_name == SBP_NAME:
        return PaymentDetailsSBPSerializer
    return PaymentDetailsGenericSerializer


class CurrencySymbolSerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ['symbol']


class ClientSerializer(serializers.ModelSerializer):
    class Meta:
        model = Client
        fields = ['client_id', 'email', 'phone', 'name']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if is_placeholder_client_email(data.get("email"), data.get("client_id")):
            data["email"] = None
        return data


def resolve_currency_and_payment_system_ids(data: dict) -> dict:
    """Регистронезависимый разбор currency / payment_system из тела запроса мерчанта."""
    currency_symbol = (data.get('currency') or '').strip()
    payment_system_name = (data.get('payment_system') or '').strip()
    try:
        currency = Currency.objects.get(symbol__iexact=currency_symbol)
        payment_system = PaymentSystem.objects.filter(
            name__iexact=payment_system_name,
            currency=currency,
        ).first()
        if payment_system is None:
            raise PaymentSystem.DoesNotExist
        data = dict(data)
        data['currency'] = currency.id
        data['payment_system'] = payment_system.id
    except Currency.DoesNotExist:
        raise serializers.ValidationError({"currency": "Currency with this symbol does not exist"})
    except PaymentSystem.DoesNotExist:
        raise serializers.ValidationError({"payment_system": "Payment System with this name does not exist"})
    return data


_TRANSGRAN_PS = {"mts", "vtb", "sberbank", "tbank", "ozon"}


def take_cross_border_currency(validated_data, payment_system) -> str:
    raw = str(validated_data.pop("cross_border_currency", "") or "").strip().upper()
    if len(raw) > 8:
        raise ValidationError({"cross_border_currency": "Must be a currency code"})
    name = (getattr(payment_system, "name", None) or "").strip().lower()
    if name in _TRANSGRAN_PS and not raw:
        raise ValidationError({"cross_border_currency": "This field is required for this method"})
    if name in _TRANSGRAN_PS:
        from payments.pipay_client import pipay_method_for

        if pipay_method_for(getattr(payment_system, "name", None), raw) is None:
            raise ValidationError({"cross_border_currency": "This destination is not available for this method"})
    return raw


def _remap_payin_data(serializer, data):
    from payments.payin_remap import remap_payin_payment_system_id

    request = serializer.context.get("request") if getattr(serializer, "context", None) else None
    merchant = getattr(getattr(request, "user", None), "merchant", None) if request is not None else None
    return remap_payin_payment_system_id(data, merchant)


class PayInInvoiceCreateSerializer(serializers.ModelSerializer):
    ftd = serializers.BooleanField(required=True, write_only=True)
    amount_in_usd = serializers.BooleanField(required=False, write_only=True, default=False)
    client = ClientSerializer()
    payment_details = serializers.SerializerMethodField()

    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'success_url',
                  'failed_url', 'callback_url', 'created_at', 'updated_at', 'payment_details', 'client', 'ftd',
                  'amount_in_usd', 'cross_border_currency']
        read_only_fields = ['created_at', 'updated_at', 'status']
        extra_kwargs = {"cross_border_currency": {"required": False, "allow_blank": True}}

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_in).timestamp())
        representation['recalculated'] = instance.order.recalculated if instance.order is not None else False
        representation['redirect_url'] = generate_link(instance.id, instance.payment_system.name)
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        representation['deferred'] = bool(getattr(instance, "deferred", False) and instance.order_id is None)
        from payments.merchant_deal_quote import apply_deal_quote
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return apply_deal_quote(enrich_psp(representation, instance), instance)

    def to_internal_value(self, data):
        data = resolve_currency_and_payment_system_ids(data)
        data = _remap_payin_data(self, data)
        return super().to_internal_value(data)

    def get_payment_details(self, obj):
        return merchant_payin_payment_details(obj)

    def create(self, validated_data):
        merchant = self.context['request'].user.merchant
        payin_status = PayInStatus.objects.get(name="In Progress")

        ftd = validated_data.pop('ftd', None)

        if ftd is None:
            raise serializers.ValidationError({"ftd": "This field is required"})

        from payments.merchant_usd_amount import apply_usd_amount_flag

        apply_usd_amount_flag(validated_data, merchant)

        solution = MerchantSolution.objects.filter(merchant=merchant, payment_system=validated_data['payment_system'], ftd=ftd, status=1)

        if not solution.exists():
            raise ValidationError({"error": "This method is not active"})

        solution = solution.first()

        assert_payin_amount_within_solution(solution, validated_data['amount'])

        if InOrder.objects.filter(solution__merchant=merchant,
                                  merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        if OutOrder.objects.filter(solution__merchant=merchant,
                                   merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        if PayIn.objects.filter(merchant=merchant, merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        client, success = get_client_object(validated_data['client'], merchant)

        if not success:
            raise ValidationError({"error": "Client is blacklisted"})

        client_deposit_count = client.order_count

        pending_exits = check_pending(client, _in=True)

        if pending_exits:
            raise ValidationError({"error": "Client has a pending pay-in"})

        cross_border = take_cross_border_currency(validated_data, validated_data['payment_system'])

        if getattr(merchant, "deferred_invoice", False):
            new_status = PayInStatus.objects.get(name="New")
            pay_in = PayIn.objects.create(
                amount=validated_data['amount'],
                currency=validated_data['currency'],
                payment_system=validated_data['payment_system'],
                merchant_order_id=validated_data['merchant_order_id'],
                success_url=validated_data.get('success_url'),
                failed_url=validated_data.get('failed_url'),
                callback_url=validated_data['callback_url'],
                merchant=merchant,
                order=None,
                status=new_status,
                client=client,
                cross_border_currency=cross_border,
                deferred=True,
                deferred_ftd=ftd,
            )
            return pay_in

        in_order = InOrder.create(amount=validated_data['amount'], solution=solution, client_deposit_count=client_deposit_count, merchant_order_id=validated_data['merchant_order_id'])

        pay_in = PayIn.objects.create(amount=validated_data['amount'], currency=validated_data['currency'],
                                      payment_system=validated_data['payment_system'],
                                      merchant_order_id=validated_data['merchant_order_id'],
                                      success_url=validated_data.get('success_url'),
                                      failed_url=validated_data.get('failed_url'),
                                      callback_url=validated_data['callback_url'], merchant=merchant, order=in_order,
                                      status=payin_status, client=client, cross_border_currency=cross_border)
        from payments.payin_trace import trace_routing_result

        trace_routing_result(pay_in, in_order)
        if in_order.status.name == "Cannot process":
            from payments.psp_payin import decline_payin

            decline_payin(pay_in, send_callback=False)
            return pay_in
        from payments.psp_payin import ensure_psp_payin_requisites_or_decline, try_attach_psp_sessions

        try_attach_psp_sessions(pay_in)
        ensure_psp_payin_requisites_or_decline(pay_in)
        pay_in.refresh_from_db()
        return pay_in


def _pd_bank_for_client(instance) -> str | None:
    custom = (getattr(instance, "bank_name", None) or "").strip()
    if custom:
        return custom
    return translate_bank(instance.group.payment_system.name)


class PaymentDetailsGenericSerializer(serializers.ModelSerializer):
    """Новая PS без отдельного сериализатора: все заполненные поля реквизита."""

    class Meta:
        model = PaymentDetails
        fields = ["card_number", "phone", "deposit_number", "qr_payload", "bank_name"]

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        for key, value in list(representation.items()):
            if value in (None, ""):
                representation.pop(key, None)
        group = getattr(instance, "group", None)
        owner = getattr(group, "owner", None) if group is not None else None
        if owner:
            representation["owner"] = owner
        try:
            bank = _pd_bank_for_client(instance)
        except Exception:
            bank = None
        if bank and "bank" not in representation:
            representation["bank"] = bank
        return representation


class PaymentDetailsPsbSerializer(serializers.ModelSerializer):
    """ПСБ трансгран: телефон таджикского банка и, если есть, карта."""

    class Meta:
        model = PaymentDetails
        fields = ["card_number", "phone"]

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        if not representation.get("card_number"):
            representation.pop("card_number", None)
        if not representation.get("phone"):
            representation.pop("phone", None)
        bank = _pd_bank_for_client(instance)
        if bank:
            representation["bank"] = bank
        representation["owner"] = instance.group.owner
        return representation


class PaymentDetailsCardSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentDetails
        fields = ['card_number']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        bank = _pd_bank_for_client(instance)
        if bank:
            representation['bank'] = bank
        representation['owner'] = instance.group.owner
        return representation


class PaymentDetailsSberPaySerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentDetails
        fields = ['phone']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        bank = _pd_bank_for_client(instance)
        if bank:
            representation['bank'] = bank
        representation['owner'] = instance.group.owner
        return representation


class PaymentDetailsQrKgsSerializer(serializers.ModelSerializer):
    """Живой ELQR: фото/qr_payload → qr_image_url (+ опционально phone/bank)."""

    class Meta:
        model = PaymentDetails
        fields = ['phone']

    def to_representation(self, instance):
        from basics.qr_payload import payment_page_fields_from_qr_payload

        representation = super().to_representation(instance)
        bank = _pd_bank_for_client(instance)
        if bank:
            representation['bank'] = bank
        representation['owner'] = instance.group.owner
        representation.update(payment_page_fields_from_qr_payload(getattr(instance, "qr_payload", None)))
        if not representation.get("phone"):
            representation.pop("phone", None)
        return representation


class PaymentDetailsSBPSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentDetails
        fields = ['phone']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['bank'] = translate_bank(instance.group.payment_system.name)
        representation['owner'] = instance.group.owner
        return representation


class PaymentDetailsSberDepSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentDetails
        fields = ['deposit_number']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['bic'] = instance.group.bic
        representation['owner'] = instance.group.owner
        return representation


class PayInInvoiceRetrieveSerializer(serializers.ModelSerializer):
    payment_details = serializers.SerializerMethodField()

    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'payment_details', 'success_url', 'failed_url']

    def get_payment_details(self, obj):
        return merchant_payin_payment_details(obj)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_in).timestamp())
        representation['arbitrage'] = instance.order.status.name == "Arbitrage" if instance.order is not None else False
        representation['recalculated'] = instance.order.recalculated if instance.order is not None else False
        representation['waiting_confirmation'] = (
            instance.order.status.name in ("Money sent by user", "Arbitrage")
            if instance.order and instance.order.status
            else False
        )
        representation['order_status'] = (
            instance.order.status.name if instance.order and instance.order.status else None
        )
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return enrich_psp(representation, instance)


class PayInInvoiceNewSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['payment_details'] = merchant_payin_payment_details(instance)
        representation['expires_at'] = (instance.created_at + instance.payment_system.expired_time_in).timestamp()
        representation['recalculated'] = instance.order.recalculated if instance.order is not None else False
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        representation['deferred'] = bool(getattr(instance, "deferred", False) and instance.order_id is None)
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return enrich_psp(representation, instance)


class PayInInvoiceInProgressSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'status', 'merchant_order_id', 'payment_system', 'success_url', 'failed_url']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        representation['waiting_confirmation'] = True
        representation['order_status'] = instance.order.status.name if instance.order and instance.order.status else None
        representation['payment_details'] = merchant_payin_payment_details(instance)
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return enrich_psp(representation, instance)


class PayInInvoiceSuccessSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'status', 'merchant_order_id', 'success_url', 'payment_system']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayInInvoiceFailSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'status', 'merchant_order_id', 'failed_url']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayInPaymentCreateSerializer(serializers.ModelSerializer):
    ftd = serializers.BooleanField(required=True, write_only=True)
    amount_in_usd = serializers.BooleanField(required=False, write_only=True, default=False)
    client = ClientSerializer()
    payment_details = serializers.SerializerMethodField()

    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'success_url',
                  'failed_url', 'callback_url', 'created_at', 'updated_at', 'payment_details', 'client', 'ftd',
                  'amount_in_usd', 'cross_border_currency']
        read_only_fields = ['created_at', 'updated_at', 'status']
        extra_kwargs = {"cross_border_currency": {"required": False, "allow_blank": True}}

    def to_internal_value(self, data):
        data = resolve_currency_and_payment_system_ids(data)
        data = _remap_payin_data(self, data)
        return super().to_internal_value(data)

    def get_payment_details(self, obj):
        return merchant_payin_payment_details(obj)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_in).timestamp())
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        from payments.merchant_deal_quote import apply_deal_quote
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return apply_deal_quote(enrich_psp(representation, instance), instance)

    def create(self, validated_data):
        merchant = self.context['request'].user.merchant
        payin_status = PayInStatus.objects.get(name="New")

        ftd = validated_data.pop('ftd', None)

        if ftd is None:
            raise serializers.ValidationError({"ftd": "This field is required"})

        from payments.merchant_usd_amount import apply_usd_amount_flag

        apply_usd_amount_flag(validated_data, merchant)

        solution = MerchantSolution.objects.filter(merchant=merchant, payment_system=validated_data['payment_system'], ftd=ftd, status=1)

        if not solution.exists():
            raise ValidationError({"error": "This method is not active"})

        if InOrder.objects.filter(solution__merchant=merchant,
                                  merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        if OutOrder.objects.filter(solution__merchant=merchant,
                                   merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        solution = solution.first()

        assert_payin_amount_within_solution(solution, validated_data['amount'])

        client, success = get_client_object(validated_data['client'], merchant)

        if not success:
            raise ValidationError({"error": "Client is blacklisted"})

        client_deposit_count = client.order_count

        pending_exits = check_pending(client, _in=True)

        if pending_exits:
            raise ValidationError({"error": "Client has a pending pay-in"})

        cross_border = take_cross_border_currency(validated_data, validated_data['payment_system'])

        in_order = InOrder.create(amount=validated_data['amount'], solution=solution,
                                  client_deposit_count=client_deposit_count,
                                  merchant_order_id=validated_data['merchant_order_id'])

        pay_in = PayIn.objects.create(amount=validated_data['amount'], currency=validated_data['currency'],
                                      payment_system=validated_data['payment_system'],
                                      merchant_order_id=validated_data['merchant_order_id'],
                                      success_url=validated_data.get('success_url'),
                                      failed_url=validated_data.get('failed_url'),
                                      callback_url=validated_data['callback_url'], merchant=merchant, order=in_order,
                                      status=payin_status, client=client, cross_border_currency=cross_border)
        from payments.payin_trace import trace_routing_result

        trace_routing_result(pay_in, in_order)
        if in_order.status.name == "Cannot process":
            from payments.psp_payin import decline_payin

            decline_payin(pay_in, send_callback=False)
            return pay_in
        from payments.psp_payin import ensure_psp_payin_requisites_or_decline, try_attach_psp_sessions

        try_attach_psp_sessions(pay_in)
        ensure_psp_payin_requisites_or_decline(pay_in)
        pay_in.refresh_from_db()
        return pay_in


class PayInPaymentRetrieveSerializer(serializers.ModelSerializer):
    payment_details = serializers.SerializerMethodField()

    class Meta:
        model = PayIn
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'status', 'created_at',
                  'updated_at', 'payment_details']

    def get_payment_details(self, obj):
        return merchant_payin_payment_details(obj)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_in).timestamp())
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        from payments.psp_payin import enrich_payin_payment_details as enrich_psp

        return enrich_psp(representation, instance)


class APIKeysCreateSerializer(serializers.ModelSerializer):
    token = serializers.SerializerMethodField()

    class Meta:
        model = APIKeys
        fields = ['id', 'token', 'private_key', 'created_at', 'whitelist_ips', 'whitelist_on']

    def get_token(self, obj):
        Token.objects.filter(user=obj.merchant.user).delete()
        token = Token.objects.create(user=obj.merchant.user)
        return token.key

    def create(self, validated_data):
        merchant = self.context['request'].user.merchant
        return APIKeys.create(merchant=merchant)


class APIKeysListSerializer(serializers.ModelSerializer):
    token = serializers.SerializerMethodField()

    class Meta:
        model = APIKeys
        fields = ['id', 'token', 'created_at', 'whitelist_ips', 'whitelist_on']

    def get_token(self, obj):
        token = Token.objects.get(user=obj.merchant.user)
        return token.key


class WhitelistSerializer(serializers.Serializer):
    whitelist_on = serializers.BooleanField(default=False)
    whitelist = serializers.JSONField(default=list())


class PayOutInvoiceCreateSerializer(serializers.ModelSerializer):
    ftd = serializers.BooleanField(required=True)
    client = serializers.SerializerMethodField()

    class Meta:
        model = PayOut
        fields = ['id', 'status', 'currency', 'amount', 'payment_system', 'merchant_order_id', 'success_url',
                  'failed_url', 'callback_url', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at', 'status']

    def to_representation(self, instance):
        representation = super().to_representation(instance)

        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['status'] = instance.status.name if instance.status is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['redirect_url'] = generate_link(instance.id, _in=False)
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation

    def to_internal_value(self, data):
        data = resolve_currency_and_payment_system_ids(data)
        request = self.context.get("request")
        merchant = getattr(getattr(request, "user", None), "merchant", None) if request is not None else None
        from payments.payout_remap import remap_payout_payment_system_id

        data = remap_payout_payment_system_id(data, merchant)
        return super().to_internal_value(data)

    def create(self, validated_data):
        merchant = self.context['request'].user.merchant
        payout_status = PayOutStatus.objects.get(name="New")

        ftd = validated_data.pop('ftd', None)

        if ftd is None:
            raise serializers.ValidationError({"error": "FTD field is required"})

        solution = MerchantSolution.objects.filter(merchant=merchant, payment_system=validated_data['payment_system'],
                                                   ftd=ftd, status=1)

        if not solution.exists():
            raise ValidationError({"error": "This method is not active"})

        client, success = get_client_object(validated_data['client'], merchant)

        if not success:
            raise ValidationError({"error": "Client is blacklisted"})

        pending_exits = check_pending(client, _in=False)

        if pending_exits:
            raise ValidationError({"error": "Client has a pending pay-out"})

        pay_out = PayOut.objects.create(amount=validated_data['amount'], currency=validated_data['currency'],
                                        payment_system=validated_data['payment_system'],
                                        merchant_order_id=validated_data['merchant_order_id'],
                                        success_url=validated_data['success_url'],
                                        failed_url=validated_data['failed_url'],
                                        callback_url=validated_data['callback_url'], merchant=merchant,
                                        status=payout_status)
        return pay_out


class PayOutInvoiceRetrieveSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'order_id', 'status', 'created_at', 'updated_at',
                  'merchant_order_id']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['status'] = instance.status.name if instance.status is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        # representation['expires_at'] = (instance.created_at + instance.payment_system.expired_time_out).timestamp()
        return representation


class PayOutInvoiceNewSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['required_fields'] = instance.payment_system.required_fields
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_out).timestamp())
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayOutInvoiceInProgressSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'details']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayOutInvoiceSuccessSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'success_url']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayOutInvoiceFailSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'failed_url']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['status'] = instance.status.name
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PayOutPaymentCreateSerializer(serializers.ModelSerializer):
    ftd = serializers.BooleanField(required=True, write_only=True)
    client = ClientSerializer(required=True)

    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'success_url',
                  'failed_url', 'callback_url', 'created_at', 'updated_at', 'details', 'ftd', 'client']
        read_only_fields = ['created_at', 'updated_at', 'status']

    def to_internal_value(self, data):
        data = resolve_currency_and_payment_system_ids(data)

        if data.get('details') is None:
            raise serializers.ValidationError({"details": "This field is required"})

        request = self.context.get("request")
        merchant = getattr(getattr(request, "user", None), "merchant", None) if request is not None else None
        from payments.payout_remap import remap_payout_payment_system_id

        data = remap_payout_payment_system_id(data, merchant)

        return super().to_internal_value(data)

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['status'] = instance.status.name if instance.status is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['expires_at'] = int((instance.created_at + instance.payment_system.expired_time_out).timestamp())
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation

    def create(self, validated_data):
        merchant = self.context['request'].user.merchant
        payout_status = PayOutStatus.objects.get(name="New")

        ftd = validated_data.pop('ftd', None)

        if ftd is None:
            raise serializers.ValidationError({"error": "FTD field is required"})

        solution = MerchantSolution.objects.filter(merchant=merchant, payment_system=validated_data['payment_system'],
                                                   ftd=ftd, status=1)

        if not solution.exists():
            raise ValidationError({"error": "This method is not active"})

        if InOrder.objects.filter(solution__merchant=merchant, merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        if OutOrder.objects.filter(solution__merchant=merchant, merchant_order_id=validated_data.get('merchant_order_id')).exists():
            raise ValidationError({"error": "Order with such merchant_order_id already exists "})

        solution = solution.first()

        if not solution.min_limit_out <= validated_data['amount'] <= solution.max_limit_out:
            raise ValidationError({"error": "Amount out of limits!"})

        client, success = get_client_object(validated_data['client'], merchant)

        if not success:
            raise ValidationError({"error": "Client is blacklisted"})

        pending_exits = check_pending(client, _in=False)

        if pending_exits:
            raise ValidationError({"error": "Client has a pending pay-out"})
        try:
            out_order = OutOrder.create(amount=validated_data['amount'],
                                        merchant_order_id=validated_data['merchant_order_id'],
                                        details=validated_data['details'], solution=solution)
        except ValidationError as e:
            raise ValidationError(e)
        pay_out = PayOut.objects.create(amount=validated_data['amount'], currency=validated_data['currency'],
                                        payment_system=validated_data['payment_system'],
                                        merchant_order_id=validated_data['merchant_order_id'],
                                        success_url=validated_data.get('success_url'),
                                        failed_url=validated_data.get('failed_url'),
                                        callback_url=validated_data['callback_url'], merchant=merchant, order=out_order,
                                        status=payout_status, details=validated_data['details'], client=client)
        if out_order.status.name == "Cannot process":
            pay_out.declined()
            return pay_out

        from payments.astrum_client import try_create_astrum_payout
        from payments.playments_client import try_create_playments_payout
        from payments.payplat_client import try_create_payplat_payout
        from trade.utils import get_client_ip

        request = self.context.get("request")
        client_ip = get_client_ip(request) if request is not None else None

        def _fail_psp_create(reason: str):
            with transaction.atomic():
                od = OutOrder.objects.select_for_update().get(pk=out_order.pk)
                if od.status and od.status.name == "New":
                    od.unfreeze(reason)
                    od.decrease_current_volume()
                    od.status = OutOrderStatus.objects.get(name="Cannot process")
                    od.updated_date = timezone.now()
                    od.save(update_fields=["status", "updated_date"])
            pay_out.declined()
            return pay_out

        playments_ok = try_create_playments_payout(pay_out, client_ip=client_ip)
        if playments_ok is False:
            return _fail_psp_create("Playments withdrawal create failed")

        payplat_ok = try_create_payplat_payout(pay_out, client_ip=client_ip)
        if payplat_ok is False:
            return _fail_psp_create("PayPlat payout create failed")

        astrum_ok = try_create_astrum_payout(pay_out, client_ip=client_ip)
        if astrum_ok is False:
            return _fail_psp_create("Astrum payout create failed")

        pay_out.in_progress()
        return pay_out


class PayOutPaymentRetrieveSerializer(serializers.ModelSerializer):
    class Meta:
        model = PayOut
        fields = ['id', 'currency', 'amount', 'payment_system', 'status', 'merchant_order_id', 'status', 'created_at', 'updated_at']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['currency'] = instance.currency.symbol if instance.currency is not None else None
        representation['payment_system'] = instance.payment_system.name if instance.payment_system is not None else None
        representation['status'] = instance.status.name if instance.status is not None else None
        representation['recalculated'] = instance.order.recalculated
        representation['usd_amount'] = float(instance.order.usd_amount) if instance.order is not None else None
        return representation


class PaymentSystemMerchantSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentSystem
        fields = ['name', 'currency', 'required_fields']

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation['currency'] = instance.currency.symbol
        return representation