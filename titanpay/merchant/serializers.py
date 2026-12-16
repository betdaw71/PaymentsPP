from rest_framework import serializers
from merchant.models import Merchant, MerchantSolution
from rest_framework.validators import UniqueValidator
from basics.models import Trader, TrafficType, PaymentSystem, Balance
from usermanagement.models import SupportMember
from django.contrib.auth.models import User


class PaymentSystemMerchantSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentSystem
        fields = ['id', 'name']


class MerchantShortSerializer(serializers.ModelSerializer):
    username = serializers.SerializerMethodField()

    class Meta:
        model = Merchant
        fields = ('id', 'username', 'rolling_reserve')
        extra_kwargs = {'rolling_reserve': {'read_only': True}}

    def get_username(self, obj):
        return obj.user.username


class MerchantSerializer(serializers.ModelSerializer):
    payment_systems = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=PaymentSystem.objects.all(),
    )
    email = serializers.SerializerMethodField()
    username = serializers.SerializerMethodField()

    class Meta:
        model = Merchant
        fields = ('id', 'balance', 'payment_systems', 'language', 'telegram', 'email', 'username', 'phone',
                  'rolling_reserve', 'agent', 'payment_page_design', 'deferred_invoice')
        extra_kwargs = {'rolling_reserve': {'read_only': True}, 'agent': {'read_only': True}}

    def get_email(self, obj):
        return obj.user.email

    def get_username(self, obj):
        return obj.user.username


class MerchantUpdSerializer(serializers.ModelSerializer):
    payment_systems = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=PaymentSystem.objects.all(),
        required=False
    )
    email = serializers.SerializerMethodField(required=False)
    username = serializers.SerializerMethodField(required=False)

    class Meta:
        model = Merchant
        fields = ('id', 'balance', 'payment_systems', 'language', 'telegram', 'email', 'username', 'phone',
                  'payment_page_design', 'deferred_invoice')

    def get_email(self, obj):
        return obj.user.email

    def get_username(self, obj):
        return obj.user.username


class MerchantCreateSerializer(serializers.ModelSerializer):
    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.all(), validators=[UniqueValidator(queryset=SupportMember.objects.all()), UniqueValidator(queryset=Trader.objects.all()), UniqueValidator(queryset=Merchant.objects.all())])
    telegram = serializers.CharField()
    phone = serializers.CharField()

    class Meta:
        model = Merchant
        fields = ('user', 'telegram', 'phone')

    def create(self, validated_data):
        balance = Balance.objects.create(type=0)
        frozen_balance = Balance.objects.create(type=1)
        trader = Merchant.objects.create(
            user=validated_data['user'],
            telegram=validated_data['telegram'],
            phone=validated_data['phone'],
            balance=balance,
            frozen_balance=frozen_balance,
        )

        return trader


class MerchantSolutionSerializer(serializers.ModelSerializer):
    class Meta:
        model = MerchantSolution
        fields = '__all__'

    def validate(self, attrs):
        # Одна активная карточка на мерчанта, систему и FTD.
        # Выключенные решения (status != 1) в эту проверку не входят.
        status_value = attrs.get("status", getattr(self.instance, "status", 1))
        if status_value != 1:
            return attrs
        merchant = attrs.get("merchant", getattr(self.instance, "merchant", None))
        payment_system = attrs.get("payment_system", getattr(self.instance, "payment_system", None))
        if merchant is None or payment_system is None:
            return attrs
        ftd = attrs.get("ftd", getattr(self.instance, "ftd", False))
        clash = MerchantSolution.objects.filter(
            merchant=merchant,
            payment_system=payment_system,
            ftd=ftd,
            status=1,
        )
        if self.instance is not None and self.instance.pk:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError({
                "error": "Уже есть активное решение с этой платёжной системой и этим FTD",
            })
        return attrs