"""Один трансгран-реквизит можно держать на нескольких банках: PSB и Uralsib."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase

from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentDetails,
    PaymentDetailsGroup,
    PaymentSystem,
    Trader,
    TraderTeam,
)


class TransgranRequisiteUniqueTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        Language.objects.create(name="Russian")
        fields = {"card_number": {}, "phone": {}}
        self.psb = PaymentSystem.objects.create(
            name="PSB",
            currency=self.rub,
            required_fields=fields,
            usdt_exchange_rate=Decimal("90"),
        )
        self.uralsib = PaymentSystem.objects.create(
            name="Uralsib",
            currency=self.rub,
            required_fields=fields,
            usdt_exchange_rate=Decimal("90"),
        )
        team = TraderTeam.objects.create(name="tg-unique-team")
        user = User.objects.create_user(username="tg_unique_trader", password="x")
        self.trader = Trader.objects.create(
            user=user,
            team=team,
            currency=self.rub,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("100000")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )

    def _group(self, payment_system, owner):
        return PaymentDetailsGroup.objects.create(
            trader=self.trader,
            currency=self.rub,
            payment_system=payment_system,
            status=1,
            in_active=True,
            work_type="by_card",
            owner=owner,
            limit_per_period=Decimal("1000000"),
        )

    def _detail(self, group, *, phone, deposit, transgran, card=None):
        return PaymentDetails.objects.create(
            group=group,
            status=1,
            phone=phone,
            card_number=card,
            deposit_number=deposit,
            transgran=transgran,
            transgran_geo="TJS" if transgran else "",
            bank_name="Vasl Bank" if transgran else None,
        )

    def test_same_phone_allowed_on_psb_and_uralsib_transgran(self):
        psb = self._group(self.psb, "PSB OWNER")
        uralsib = self._group(self.uralsib, "URALSIB OWNER")
        phone = "+992901230001"
        first = self._detail(psb, phone=phone, deposit="20000000000000000001", transgran=True)
        second = self._detail(uralsib, phone=phone, deposit="20000000000000000002", transgran=True)
        self.assertEqual(first.phone, second.phone)

    def test_same_card_allowed_on_psb_and_uralsib_transgran(self):
        psb = self._group(self.psb, "PSB OWNER")
        uralsib = self._group(self.uralsib, "URALSIB OWNER")
        card = "2200123412341234"
        self._detail(psb, phone=None, card=card, deposit="20000000000000000003", transgran=True)
        second = self._detail(uralsib, phone=None, card=card, deposit="20000000000000000004", transgran=True)
        self.assertEqual(second.card_number, card)

    def test_same_transgran_phone_rejected_inside_one_group(self):
        group = self._group(self.psb, "PSB OWNER")
        phone = "+992901230002"
        self._detail(group, phone=phone, deposit="20000000000000000005", transgran=True)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._detail(group, phone=phone, deposit="20000000000000000006", transgran=True)

    def test_regular_active_phone_stays_unique(self):
        psb = self._group(self.psb, "PSB OWNER")
        uralsib = self._group(self.uralsib, "URALSIB OWNER")
        phone = "+992901230003"
        self._detail(psb, phone=phone, deposit="20000000000000000007", transgran=False)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._detail(uralsib, phone=phone, deposit="20000000000000000008", transgran=False)
