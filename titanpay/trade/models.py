import uuid
import logging
from basics.models import Language, Currency, PaymentSystem, Balance, TrafficType, Trader, PaymentDetails, \
    PaymentDetailsGroup
from django.contrib.auth.models import User
from sms.models import SMS
from merchant.models import Merchant, MerchantSolution
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Sum
from rest_framework.exceptions import ValidationError
from trade.utils import choose_trader_in, choose_trader_out, check_details, calculate_fees, payin_team_rate, payin_team_rate_or_none
from django.utils import timezone
from decimal import Decimal
from titanpay.settings import SYSTEM_INTERVAL_VALUE, ARBITRAGE_LIMIT

# Саппорт открыл перерасчёт уже успешной заявки. Отмена возвращает успех, а не Cancelled.
POST_SUCCESS_RECALC_COMMENT = "Recalc after success"


def arbitrage_block_payment_group(order) -> None:
    """Опционально блокирует группу реквизитов (status=4) при арбитраже — см. ARBITRAGE_BLOCK_PAYMENT_GROUP."""
    from django.conf import settings

    if not getattr(settings, "ARBITRAGE_BLOCK_PAYMENT_GROUP", False):
        return
    if order is None or order.payment_details is None:
        return
    group = order.payment_details.group
    group.status = 4
    group.save(update_fields=["status"])


class TransactionType(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    name = models.CharField(max_length=64, unique=True)

    def __str__(self):
        return self.name


class InOrderStatus(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    name = models.CharField(max_length=64, default="New", unique=True)

    def __str__(self):
        return self.name


class OutOrderStatus(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    name = models.CharField(max_length=64, default="New")

    def __str__(self):
        return self.name


class InOrder(models.Model):
    REJECTION_CHOICES = [
        ("no-pay", "No payment"),
        ("inc-check", "Incorrect check"),
        ("wr-req", "Wrong reqs"),
        ("wr-dir", "Wrong SBP direction"),
    ]
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    status = models.ForeignKey(to=InOrderStatus, on_delete=models.SET_NULL, null=True)

    completion_date = models.DateTimeField(null=True)
    updated_date = models.DateTimeField(null=True)

    rejection_reason = models.CharField(max_length=10, choices=REJECTION_CHOICES, null=True, blank=True)

    amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    usd_amount = models.DecimalField(default=0, editable=False, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    merchant_rate = models.DecimalField(default=0, max_digits=32, decimal_places=6)
    psp_rate = models.DecimalField(default=0, max_digits=32, decimal_places=6)
    psp_usd_amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)

    solution = models.ForeignKey(to=MerchantSolution, on_delete=models.CASCADE)

    payment_details = models.ForeignKey(to=PaymentDetails, on_delete=models.SET_NULL, null=True, related_name="inorders")

    arbitrage_comment = models.CharField(max_length=63)
    merchant_order_id = models.CharField(default="", max_length=256)

    pic = models.URLField(max_length=500)

    recalculated_amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)

    creation_date = models.DateTimeField(default=timezone.now, editable=False)

    merchant_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    trader_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    agent_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)

    recalculated = models.BooleanField(default=False)

    auto_closed = models.BooleanField(default=False)
    sms = models.ForeignKey(to=SMS, null=True, blank=True, on_delete=models.SET_NULL, related_name="inorder")

    @classmethod
    def create(cls, amount: float, solution: MerchantSolution, client_deposit_count, merchant_order_id: str = "", cross_border_currency: str = ""):
        amount = Decimal.from_float(amount) if isinstance(amount, float) else amount

        from payments.payin_trace import begin_routing_snap

        merchant_name = None
        if solution.merchant_id and getattr(solution.merchant, "user", None):
            merchant_name = solution.merchant.user.username
        begin_routing_snap({
            "merchant": merchant_name,
            "ftd": solution.ftd,
            "traffic": solution.traffic.name if solution.traffic_id else None,
            "traffic_id": str(solution.traffic_id) if solution.traffic_id else None,
            "ps": solution.payment_system.name if solution.payment_system_id else None,
            "amount": str(amount),
            "merchant_order_id": merchant_order_id,
            "cross_border_currency": (cross_border_currency or "").strip().upper(),
        })

        active_orders = cls.objects.filter(status__name__in=["New", "Money sent by user"], amount=amount, solution__payment_system=solution.payment_system)

        chosen_detail, usd_amount, payment_system_obj, success = choose_trader_in(
            amount, solution.payment_system, solution.traffic, active_orders, client_deposit_count, merchant=solution.merchant,
            cross_border_currency=cross_border_currency,
        )

        if not success:
            status = InOrderStatus.objects.get(name="Cannot process")
            order_obj = cls(status=status, amount=amount, usd_amount=usd_amount,
                            solution=solution, payment_details=None,
                            merchant_order_id=merchant_order_id, agent_fee=Decimal(0))
            from payments.dual_fx import apply_dual_fx_to_order

            apply_dual_fx_to_order(
                order_obj,
                None,
                amount=amount,
                payment_system=payment_system_obj,
                merchant=solution.merchant,
            )
            order_obj.save()
            return order_obj

        status = InOrderStatus.objects.get(name="New")

        from merchant.tiered_mdr import merchant_payin_fee
        from payments.dual_fx import quote_dual_fx

        quote = quote_dual_fx(
            amount=amount,
            payment_system=payment_system_obj,
            trader=chosen_detail.group.trader,
            merchant=solution.merchant,
            solution=solution,
        )
        usd_amount = quote.merchant_usd

        merchant_fee = merchant_payin_fee(
            solution=solution,
            amount=amount,
            usd_amount=usd_amount,
            cross_border_currency=cross_border_currency,
        )
        team_rate = payin_team_rate(
            chosen_detail.group.trader.team,
            payment_system_obj,
            chosen_detail.group.payment_system,
        )
        trader_fee = team_rate.mdr_in * quote.psp_usd / Decimal(100)

        from merchant.agent_fee import compute_in_order_agent_fee

        order_obj = cls(
            status=status,
            amount=amount,
            usd_amount=usd_amount,
            merchant_rate=quote.merchant_rate,
            psp_rate=quote.psp_rate,
            psp_usd_amount=quote.psp_usd,
            solution=solution,
            payment_details=chosen_detail,
            merchant_order_id=merchant_order_id,
            merchant_fee=merchant_fee,
            trader_fee=trader_fee,
            agent_fee=Decimal(0),
        )
        order_obj.agent_fee = compute_in_order_agent_fee(order_obj)
        order_obj.save()

        try:
            order_obj.freeze(comment="New in-order received")
        except ValidationError:
            order_obj.payment_details = None
            order_obj.status = InOrderStatus.objects.get(name="Cannot process")
            order_obj.updated_date = timezone.now()
            order_obj.save(update_fields=["payment_details", "status", "updated_date"])
            return order_obj

        group = PaymentDetailsGroup.objects.select_for_update().get(id=order_obj.payment_details.group.id)
        group.current_volume += amount
        group.updated_at = timezone.now()
        group.save()

        return order_obj

    def freeze(self, comment=""):
        # Курс команды (psp_usd / xe+N), не курс мерчанта. Иначе FX остаётся на ЛК трейдера.
        from payments.psp_payin import psp_order_usd_ledger_amount

        trader = self.payment_details.group.trader
        value = psp_order_usd_ledger_amount(self)
        if value <= 0:
            value = self.usd_amount

        transaction_type = TransactionType.objects.get(name="Freeze")
        Transaction.create(_from=trader.balance_usdt, _to=trader.frozen_balance_usdt,
                           value=value, _transaction_type=transaction_type, _linked_in_order=self,
                           _comment=comment)

    def unfreeze(self, comment=""):
        """Разморозка всех неоткатанных Freeze по заявке (PSP может иметь несколько freeze)."""
        from basics.models import Balance

        logger = logging.getLogger(__name__)
        transaction_type_2 = TransactionType.objects.get(name="Deposit")
        max_passes = 10

        for _ in range(max_passes):
            unreversed = None
            for freeze_tx in (
                Transaction.objects.filter(
                    linked_in_order=self,
                    transaction_type__name="Freeze",
                )
                .select_related("from_balance", "to_balance")
                .order_by("creation_date")
            ):
                already = Transaction.objects.filter(
                    linked_in_order=self,
                    transaction_type__name="Deposit",
                    from_balance=freeze_tx.to_balance,
                    to_balance=freeze_tx.from_balance,
                    creation_date__gte=freeze_tx.creation_date,
                ).exists()
                if not already:
                    unreversed = freeze_tx
                    break
            if unreversed is None:
                return

            from_balance = Balance.objects.select_for_update().get(pk=unreversed.to_balance_id)
            value = unreversed.value
            if from_balance.amount < value:
                logger.warning(
                    "InOrder %s unfreeze: frozen %.2f < freeze %.2f (%s); releasing available frozen",
                    self.id,
                    from_balance.amount,
                    value,
                    comment,
                )
                value = from_balance.amount
            if value <= 0:
                continue
            Transaction.create(
                _from=unreversed.to_balance,
                _to=unreversed.from_balance,
                value=value,
                _transaction_type=transaction_type_2,
                _linked_in_order=self,
                _comment=comment,
            )
        logger.warning("InOrder %s unfreeze: max passes reached (%s)", self.id, comment)

    def freeze_residual_usdt(self) -> Decimal:
        """Сколько USDT этой заявки всё ещё лежит на frozen (Freeze − Deposit − Charge)."""
        trader = self.payment_details.group.trader if self.payment_details_id else None
        if trader is None or not trader.frozen_balance_usdt_id:
            return Decimal("0")
        fid = trader.frozen_balance_usdt_id
        frozen_in = (
            Transaction.objects.filter(
                linked_in_order=self,
                transaction_type__name="Freeze",
                to_balance_id=fid,
            ).aggregate(s=Sum("value"))["s"]
            or Decimal("0")
        )
        released = (
            Transaction.objects.filter(
                linked_in_order=self,
                transaction_type__name="Deposit",
                from_balance_id=fid,
            ).aggregate(s=Sum("value"))["s"]
            or Decimal("0")
        )
        charged = (
            Transaction.objects.filter(
                linked_in_order=self,
                transaction_type__name="Charge",
                from_balance_id=fid,
            ).aggregate(s=Sum("value"))["s"]
            or Decimal("0")
        )
        residual = Decimal(str(frozen_in)) - Decimal(str(released)) - Decimal(str(charged))
        return residual if residual > 0 else Decimal("0")

    def release_freeze_residual(self, comment="Release leftover freeze"):
        """Вернуть на available остаток Freeze после Charge (double-freeze и т.п.)."""
        trader = self.payment_details.group.trader if self.payment_details_id else None
        if trader is None:
            return Decimal("0")
        residual = self.freeze_residual_usdt()
        if residual <= 0:
            return Decimal("0")
        frozen_bal = Balance.objects.select_for_update().get(pk=trader.frozen_balance_usdt_id)
        value = residual if frozen_bal.amount >= residual else frozen_bal.amount
        if value <= 0:
            return Decimal("0")
        transaction_type = TransactionType.objects.get(name="Deposit")
        Transaction.create(
            _from=trader.frozen_balance_usdt,
            _to=trader.balance_usdt,
            value=value,
            _transaction_type=transaction_type,
            _linked_in_order=self,
            _comment=comment,
        )
        return value

    def _topup_freeze_to(self, need: Decimal) -> None:
        """Доморозить заявку до need, не трогая чужой frozen на общем балансе."""
        need = Decimal(str(need or 0)).quantize(Decimal("0.01"))
        if need <= 0:
            return
        residual = self.freeze_residual_usdt().quantize(Decimal("0.01"))
        shortfall = (need - residual).quantize(Decimal("0.01"))
        if shortfall <= 0:
            return
        trader = self.payment_details.group.trader
        transaction_type = TransactionType.objects.get(name="Freeze")
        Transaction.create(
            _from=trader.balance_usdt,
            _to=trader.frozen_balance_usdt,
            value=shortfall,
            _transaction_type=transaction_type,
            _linked_in_order=self,
            _comment="FX freeze top-up before complete",
        )

    def decrease_current_volume(self):
        group = PaymentDetailsGroup.objects.select_for_update().get(id=self.payment_details.group.id)
        if self.creation_date.timestamp() // SYSTEM_INTERVAL_VALUE == int(timezone.now().timestamp()) // SYSTEM_INTERVAL_VALUE:
            group.current_volume -= self.amount
            group.updated_at = timezone.now()
            group.save()

    def complete(self):
        from payments.psp_payin import ensure_psp_frozen_for_complete

        ensure_psp_frozen_for_complete(self)
        trader = self.payment_details.group.trader
        from payments.psp_payin import is_psp_trader, psp_order_usd_ledger_amount

        charge_usd = psp_order_usd_ledger_amount(self)
        if charge_usd <= 0:
            charge_usd = self.usd_amount
        # Старые открытые заявки заморожены на merchant usd. Добираем FX до psp до Charge.
        if not is_psp_trader(trader):
            self._topup_freeze_to(charge_usd)

        status = InOrderStatus.objects.get(name="Completed")
        self.status = status
        self.updated_date = timezone.now()
        self.completion_date = timezone.now()

        aggregator_balance = Balance.objects.get(type=2)

        transaction_type_1 = TransactionType.objects.get(name="Charge")
        transaction_type_2 = TransactionType.objects.get(name="Deposit")

        from merchant.kzt_settlement import (
            in_order_credit_kzt,
            merchant_available_balance,
            uses_melbet_fiat_settlement,
        )

        for_trader = self.trader_fee
        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            for_merchant = in_order_credit_kzt(self)
            merchant_balance = merchant_available_balance(self.solution.merchant, self.solution.payment_system)
        else:
            for_merchant = self.usd_amount - self.merchant_fee
            merchant_balance = self.solution.merchant.balance

        to_aggregator = Transaction.create(_from=trader.frozen_balance_usdt, _to=aggregator_balance,
                                           value=charge_usd, _transaction_type=transaction_type_1,
                                           _linked_in_order=self, _comment="In-order completed")
        # Если заявка фризилась дважды (arbitrage / complete_after_*), Charge снимает
        # только usd_amount — остаток иначе навсегда зависает на frozen.
        self.release_freeze_residual("Release leftover freeze after complete")

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            # KZT merchant leg: не списываем USDT-агрегатор на сумму в тенге (только USDT от трейдера выше).
            blockchain = Balance.objects.get(type=3)
            from_aggregator_to_merchant = Transaction.create(
                _from=blockchain,
                _to=merchant_balance,
                value=for_merchant,
                _transaction_type=transaction_type_2,
                _linked_in_order=self,
                _comment="In-order completed",
            )
        else:
            from_aggregator_to_merchant = Transaction.create(_from=aggregator_balance, _to=merchant_balance,
                                                         value=for_merchant, _transaction_type=transaction_type_2,
                                                         _linked_in_order=self, _comment="In-order completed")

        from_aggregator_to_trader = Transaction.create(_from=aggregator_balance, _to=trader.balance_usdt,
                                                       value=for_trader,
                                                       _transaction_type=transaction_type_2, _linked_in_order=self,
                                                       _comment="Commission")

        if trader.team.teamlead is not None:
            # teamlead_percentage = % от оборота (usd_amount), не от trader_fee
            teamlead_share = (
                self.usd_amount * trader.team.teamlead_percentage / Decimal(100)
            ).quantize(Decimal("0.01"))
            if teamlead_share > 0:
                Transaction.create(
                    _from=trader.balance_usdt,
                    _to=trader.team.teamlead.balance,
                    value=teamlead_share,
                    _transaction_type=transaction_type_1,
                    _linked_in_order=self,
                    _comment="Teamlead commission",
                )

        from merchant.agent_fee import accrue_agent_commission

        accrue_agent_commission(self)

        self.payment_details.group.total_volume += self.amount
        self.payment_details.group.save()
        InOrderStatusChange.create(order=self, status=status)
        self.save()

        try:
            from appeals.notify import resolve_pending_appeals_for_order
            resolve_pending_appeals_for_order(self, approved=True)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("appeal approve notify failed order=%s", self.id)

    def automatically_complete(self, sms, balance=None):
        if self.status.name != "Money sent by user" and self.status.name != "New" and self.status.name != "Arbitrage":
            raise ValidationError({"error": f"Current status is {self.status.name}"})

        if balance is not None:
            self.payment_details.update_balance(Decimal(balance))

        self.auto_closed = True
        self.sms = sms
        self.complete()

        sms.status = 'success'
        sms.save()

        return "Success"

    def automatically_complete_arbitrage(self, sms, balance=None):
        if self.status.name != "Arbitrage":
            raise ValidationError({"error": f"Current status is {self.status.name}"})

        self.auto_closed = True
        self.sms = sms
        self.complete_after_arbitrage()

        if balance is not None:
            self.payment_details.update_balance(Decimal(balance))

        return "Success"

    def change_to_money_sent_by_user(self):
        if self.status.name != "New":
            raise ValidationError({
                                      'error': 'Wrong method is used. This method is for changing status from "New" to "Money sent by user"'})
        status = InOrderStatus.objects.get(name="Money sent by user")
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        InOrderStatusChange.create(order=self, status=status)

    def complete_after_new(self):
        if self.status.name != "New" and self.status.name != "Money sent by user":
            raise ValidationError({'error': 'Wrong status'})
        self.complete()

    def deal_time_expired(self):
        if self.status.name != "New" and self.status.name != "Money sent by user":
            raise ValidationError({'error': 'Wrong method is used. This method is for changing status from "New" to "Expired"'})
        status = InOrderStatus.objects.get(name="Expired")
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        self.decrease_current_volume()

        self.unfreeze("In-order expired")

        InOrderStatusChange.create(order=self, status=status)

    def apply_psp_paid_amount_recalc(self, paid_amount: Decimal) -> bool:
        """PSP подтвердил сумму, отличную от заявки (перерасчёт)."""
        paid_amount = Decimal(str(paid_amount)).quantize(Decimal("0.01"))
        if paid_amount <= 0 or paid_amount == self.amount:
            return False
        from payments.dual_fx import apply_dual_fx_to_order, rub_recalculation_rate

        trader = self.payment_details.group.trader
        quote = apply_dual_fx_to_order(
            self,
            trader,
            amount=paid_amount,
            payment_system=self.solution.payment_system,
            rate=rub_recalculation_rate(self.solution.payment_system),
        )
        new_usd = quote.merchant_usd
        team_rate = payin_team_rate(
            trader.team,
            self.solution.payment_system,
            self.payment_details.group.payment_system,
        )
        from merchant.tiered_mdr import merchant_payin_fee, order_cross_border

        self.amount = paid_amount
        self.usd_amount = new_usd
        self.merchant_fee = merchant_payin_fee(
            solution=self.solution,
            amount=paid_amount,
            usd_amount=new_usd,
            cross_border_currency=order_cross_border(self),
        )
        self.trader_fee = team_rate.mdr_in * quote.psp_usd / Decimal(100)
        from merchant.agent_fee import compute_in_order_agent_fee

        self.agent_fee = compute_in_order_agent_fee(self)
        self.recalculated = True
        self.recalculated_amount = paid_amount
        self.save()
        pay_in = self.pay_in.get()
        pay_in.amount = paid_amount
        pay_in.recalculated = True
        pay_in.save(update_fields=["amount", "recalculated", "updated_at"])
        return True

    def _merchant_credit_amount(self) -> Decimal:
        from merchant.kzt_settlement import in_order_credit_kzt, uses_melbet_fiat_settlement

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            return in_order_credit_kzt(self)
        return self.usd_amount - self.merchant_fee

    def _apply_completed_recalc_ledger(
        self,
        trader,
        *,
        old_charge_usd: Decimal,
        old_for_merchant: Decimal,
        old_for_trader: Decimal,
        new_charge_usd: Decimal,
        new_for_merchant: Decimal,
        new_for_trader: Decimal,
    ) -> None:
        from decimal import ROUND_HALF_UP

        from basics.models import Balance
        from merchant.kzt_settlement import merchant_available_balance, uses_melbet_fiat_settlement
        from payments.psp_payin import ensure_psp_frozen_for_complete, is_psp_trader

        aggregator = Balance.objects.get(type=2)
        tx_charge = TransactionType.objects.get(name="Charge")
        tx_deposit = TransactionType.objects.get(name="Deposit")
        comment = "PSP completed recalculation"

        d_charge = (new_charge_usd - old_charge_usd).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if is_psp_trader(trader):
            if d_charge > 0:
                ensure_psp_frozen_for_complete(self)
                Transaction.create(
                    _from=trader.frozen_balance_usdt,
                    _to=aggregator,
                    value=d_charge,
                    _transaction_type=tx_charge,
                    _linked_in_order=self,
                    _comment=comment,
                )
            elif d_charge < 0:
                Transaction.create(
                    _from=aggregator,
                    _to=trader.frozen_balance_usdt,
                    value=-d_charge,
                    _transaction_type=tx_deposit,
                    _linked_in_order=self,
                    _comment=comment,
                )
        else:
            # Живой трейдер: после успеха freeze уже списан, разницу берём с рабочего баланса.
            human_comment = "Success recalculation"
            if d_charge > 0:
                from appeals.services import _cover_freeze_from_insurance

                _cover_freeze_from_insurance(self, d_charge)
                Transaction.create(
                    _from=trader.balance_usdt,
                    _to=aggregator,
                    value=d_charge,
                    _transaction_type=tx_charge,
                    _linked_in_order=self,
                    _comment=human_comment,
                )
            elif d_charge < 0:
                Transaction.create(
                    _from=aggregator,
                    _to=trader.balance_usdt,
                    value=-d_charge,
                    _transaction_type=tx_deposit,
                    _linked_in_order=self,
                    _comment=human_comment,
                )

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            merchant_balance = merchant_available_balance(self.solution.merchant, self.solution.payment_system)
            blockchain = Balance.objects.get(type=3)
            d_merchant = (new_for_merchant - old_for_merchant).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if d_merchant > 0:
                Transaction.create(
                    _from=blockchain,
                    _to=merchant_balance,
                    value=d_merchant,
                    _transaction_type=tx_deposit,
                    _linked_in_order=self,
                    _comment=comment,
                )
            elif d_merchant < 0:
                Transaction.create(
                    _from=merchant_balance,
                    _to=blockchain,
                    value=-d_merchant,
                    _transaction_type=tx_charge,
                    _linked_in_order=self,
                    _comment=comment,
                )
        else:
            merchant_balance = self.solution.merchant.balance
            d_merchant = (new_for_merchant - old_for_merchant).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if d_merchant > 0:
                Transaction.create(
                    _from=aggregator,
                    _to=merchant_balance,
                    value=d_merchant,
                    _transaction_type=tx_deposit,
                    _linked_in_order=self,
                    _comment=comment,
                )
            elif d_merchant < 0:
                Transaction.create(
                    _from=merchant_balance,
                    _to=aggregator,
                    value=-d_merchant,
                    _transaction_type=tx_charge,
                    _linked_in_order=self,
                    _comment=comment,
                )

        d_trader = (new_for_trader - old_for_trader).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if d_trader > 0:
            Transaction.create(
                _from=aggregator,
                _to=trader.balance_usdt,
                value=d_trader,
                _transaction_type=tx_deposit,
                _linked_in_order=self,
                _comment=comment,
            )
        elif d_trader < 0:
            Transaction.create(
                _from=trader.balance_usdt,
                _to=aggregator,
                value=-d_trader,
                _transaction_type=tx_charge,
                _linked_in_order=self,
                _comment=comment,
            )

    def apply_psp_completed_recalc(self, paid_amount: Decimal) -> bool:
        """Перерасчёт после Completed (Bitzone re_calculation после closed)."""
        from decimal import ROUND_HALF_UP

        from payments.psp_payin import psp_order_usd_ledger_amount

        if self.status.name != "Completed":
            raise ValidationError({"error": "Wrong status for completed PSP recalc"})
        paid_amount = Decimal(str(paid_amount)).quantize(Decimal("0.01"))
        if paid_amount <= 0 or paid_amount == self.amount:
            return False

        trader = self.payment_details.group.trader
        old_amount = self.amount
        old_merchant_usd = self.usd_amount
        old_agent_fee = Decimal(self.agent_fee or 0)
        old_charge = psp_order_usd_ledger_amount(self)
        if old_charge <= 0:
            old_charge = self.usd_amount
        old_for_merchant = self._merchant_credit_amount()
        old_for_trader = self.trader_fee

        from payments.dual_fx import apply_dual_fx_to_order, rub_recalculation_rate

        quote = apply_dual_fx_to_order(
            self,
            trader,
            amount=paid_amount,
            payment_system=self.solution.payment_system,
            rate=rub_recalculation_rate(self.solution.payment_system),
        )
        new_usd = quote.merchant_usd
        team_rate = payin_team_rate(
            trader.team,
            self.solution.payment_system,
            self.payment_details.group.payment_system,
        )
        from merchant.tiered_mdr import merchant_payin_fee, order_cross_border

        new_merchant_fee = merchant_payin_fee(
            solution=self.solution,
            amount=paid_amount,
            usd_amount=new_usd,
            cross_border_currency=order_cross_border(self),
        )
        new_trader_fee = team_rate.mdr_in * quote.psp_usd / Decimal(100)

        self.amount = paid_amount
        self.usd_amount = new_usd
        self.merchant_fee = new_merchant_fee
        self.trader_fee = new_trader_fee
        new_charge = psp_order_usd_ledger_amount(self)
        if new_charge <= 0:
            new_charge = new_usd
        new_for_merchant = self._merchant_credit_amount()
        new_for_trader = new_trader_fee

        self._apply_completed_recalc_ledger(
            trader,
            old_charge_usd=old_charge,
            old_for_merchant=old_for_merchant,
            old_for_trader=old_for_trader,
            new_charge_usd=new_charge,
            new_for_merchant=new_for_merchant,
            new_for_trader=new_for_trader,
        )
        from payments.psp_payin import is_psp_trader

        if not is_psp_trader(trader):
            self._apply_human_recalc_shares(trader, old_merchant_usd, new_usd, old_agent_fee)

        self.recalculated = True
        self.recalculated_amount = paid_amount
        self.save()

        group = self.payment_details.group
        group.total_volume += paid_amount - old_amount
        group.save(update_fields=["total_volume"])

        pay_in = self.pay_in.get()
        pay_in.amount = paid_amount
        pay_in.recalculated = True
        pay_in.save(update_fields=["amount", "recalculated", "updated_at"])
        pay_in.send_callback({"status": pay_in.status.name})
        return True

    def _apply_human_recalc_shares(self, trader, old_usd, new_usd, old_agent_fee: Decimal) -> None:
        """Доли тимлида и агента на разницу суммы. Основной USDT уже списан в ledger."""
        lead = trader.team.teamlead if trader.team_id else None
        pct = Decimal(getattr(trader.team, "teamlead_percentage", 0) or 0) if trader.team_id else Decimal("0")
        if lead is not None and pct > 0 and lead.balance_id is not None:
            old_share = (Decimal(old_usd) * pct / Decimal(100)).quantize(Decimal("0.01"))
            new_share = (Decimal(new_usd) * pct / Decimal(100)).quantize(Decimal("0.01"))
            delta = (new_share - old_share).quantize(Decimal("0.01"))
            if delta != 0:
                tx_charge = TransactionType.objects.get(name="Charge")
                tx_deposit = TransactionType.objects.get(name="Deposit")
                if delta > 0:
                    Transaction.create(
                        _from=trader.balance_usdt,
                        _to=lead.balance,
                        value=delta,
                        _transaction_type=tx_charge,
                        _linked_in_order=self,
                        _comment="Teamlead commission",
                    )
                else:
                    Transaction.create(
                        _from=lead.balance,
                        _to=trader.balance_usdt,
                        value=-delta,
                        _transaction_type=tx_deposit,
                        _linked_in_order=self,
                        _comment="Teamlead commission",
                    )

        from merchant.agent_fee import compute_in_order_agent_fee

        self.agent_fee = compute_in_order_agent_fee(self)
        agent_delta = (Decimal(self.agent_fee or 0) - Decimal(old_agent_fee or 0)).quantize(Decimal("0.01"))
        if agent_delta == 0:
            return
        merchant = self.solution.merchant if self.solution_id else None
        agent = getattr(merchant, "agent", None) if merchant is not None else None
        if agent is None or agent.balance_id is None:
            return
        chain = Balance.objects.get(type=3)
        if agent_delta > 0:
            Transaction.create(
                _from=chain,
                _to=agent.balance,
                value=agent_delta,
                _transaction_type=TransactionType.objects.get(name="Deposit"),
                _linked_in_order=self,
                _comment="Agent commission",
            )
        else:
            Transaction.create(
                _from=agent.balance,
                _to=chain,
                value=-agent_delta,
                _transaction_type=TransactionType.objects.get(name="Charge"),
                _linked_in_order=self,
                _comment="Agent commission",
            )

    def complete_from_psp_success(self, paid_amount: Decimal | None = None) -> None:
        """Завершение pay-in по success webhook PSP (в т.ч. Expired + перерасчёт)."""
        state = self.status.name if self.status else None
        needs_recalc = (
            paid_amount is not None
            and paid_amount > 0
            and paid_amount != self.amount
        )
        if state in ("New", "Money sent by user"):
            if needs_recalc:
                self.recalculate(paid_amount)
            else:
                self.complete_after_new()
        elif state == "Expired":
            if needs_recalc:
                self.apply_psp_paid_amount_recalc(paid_amount)
            self.complete_after_expired()
        elif state == "Cancelled":
            if needs_recalc:
                self.apply_psp_paid_amount_recalc(paid_amount)
            self.complete_after_cancelled()
        elif state == "Cancelled by trader":
            if needs_recalc:
                self.apply_psp_paid_amount_recalc(paid_amount)
            self.complete_after_cancelled_by_trader()
        elif state == "Arbitrage":
            if needs_recalc:
                self.recalculate(paid_amount)
            else:
                self.complete_after_arbitrage()
        else:
            raise ValidationError({"error": f"Cannot complete from PSP in state {state}"})

    def complete_after_expired(self):

        if self.status.name != "Expired":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "Expired" to "Completed"'})

        self.save()
        self.freeze("Complete expired order")
        self.complete()

    def complete_after_cancelled(self):
        """Оплата подтверждена PSP после локальной отмены (rollback create, cancel_order, fail webhook)."""
        if self.status.name != "Cancelled":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "Cancelled" to "Completed"'})

        self.save()
        self.freeze("Complete cancelled order (PSP paid)")
        self.complete()

    def complete_after_cancelled_by_trader(self):
        """Провайдер подтвердил оплату после отклонения трейдером."""
        if self.status.name != "Cancelled by trader":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "Cancelled by trader" to "Completed"'
            })

        self.save()
        self.freeze("Complete cancelled-by-trader order (PSP paid)")
        self.complete()

    def arbitrage(self):
        if self.status.name not in ["Cancelled", "Expired", "Cancelled by support", "Cancelled by trader"]:
            raise ValidationError({'error': 'Wrong status for this action.'})

        status = InOrderStatus.objects.get(name="Arbitrage")
        arbitrage_count = InOrderStatusChange.objects.filter(status=status, order=self).count()

        if arbitrage_count >= ARBITRAGE_LIMIT:
            raise ValidationError({'error': 'Arbitrage limit exceeded for this order'})

        self.freeze("Arbitrage")
        self.arbitrage_comment = "Arbitrage called by client"
        arbitrage_block_payment_group(self)

        self.status = status
        self.payment_details.save()
        self.updated_date = timezone.now()
        self.save()
        InOrderStatusChange.create(order=self, status=status)

    def arbitrage_support(self):
        if self.status.name != "Expired":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status to "Arbitrage"'})

        # Same path as the appeal bot: a zero working balance is covered from the team insurance.
        from appeals.services import cover_appeal_freeze_from_insurance

        cover_appeal_freeze_from_insurance(self)
        self.freeze("Freeze for arbitrage")

        status = InOrderStatus.objects.get(name="Arbitrage")
        self.arbitrage_comment = "Arbitrage called by support"
        arbitrage_block_payment_group(self)
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        InOrderStatusChange.create(order=self, status=status)

    def arbitrage_expired(self):
        if self.status.name not in ("Money sent by user", "New"):
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status to "Arbitrage"'})
        status = InOrderStatus.objects.get(name="Arbitrage")
        self.arbitrage_comment = "Arbitrage due to inactivity"
        arbitrage_block_payment_group(self)
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        InOrderStatusChange.create(order=self, status=status)

    def complete_after_recalc(self):
        if self.status.name != "Recalculation":
            raise ValidationError({'error': 'Wrong status'})
        if self.arbitrage_comment == POST_SUCCESS_RECALC_COMMENT:
            self.confirm_post_success_recalc()
            return

        self.complete()

    def complete_after_arbitrage(self):
        if self.status.name != "Arbitrage":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "Arbitrage" to "Completed"'})
        if self.arbitrage_comment == POST_SUCCESS_RECALC_COMMENT:
            raise ValidationError({
                'error': 'Это перерасчёт успешной заявки. Подтвердите новую сумму через перерасчёт.',
            })

        arbitrage_orders = InOrder.objects.filter(status__name="Arbitrage", payment_details__group=self.payment_details.group)
        if arbitrage_orders.count() == 1 and self.payment_details.group.status == 4:
            self.payment_details.group.status = 1
            self.payment_details.group.save()
        self.complete()

    def cancel_order(self):
        if self.status.name != "New":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "New" to "Cancelled"'})
        status = InOrderStatus.objects.get(name="Cancelled")

        self.status = status
        self.updated_date = timezone.now()
        self.decrease_current_volume()
        self.save()

        self.unfreeze("In-order cancelled by user")

        InOrderStatusChange.create(order=self, status=status)

    def cancel_by_support(self):
        if self.arbitrage_comment == POST_SUCCESS_RECALC_COMMENT and self.status.name in (
            "Recalculation",
            "Arbitrage",
        ):
            self.restore_completed_after_rejected_recalc()
            return
        if self.status.name != "Recalculation":
            raise ValidationError({
                'error': 'Wrong status"'})
        status = InOrderStatus.objects.get(name="Cancelled by support")
        self.status = status
        self.updated_date = timezone.now()
        self.decrease_current_volume()
        self.save()

        self.unfreeze("In-order cancelled by support")

        InOrderStatusChange.create(order=self, status=status)

    def cancel_by_trader(self, rejection_reason):
        if self.status.name != "Arbitrage":
            raise ValidationError({
                'error': 'Wrong method is used. This method is for changing status from "Arbitrage" to "Cancelled by support"'})
        if self.arbitrage_comment == POST_SUCCESS_RECALC_COMMENT:
            self.restore_completed_after_rejected_recalc()
            return
        status = InOrderStatus.objects.get(name="Cancelled by trader")

        arbitrage_orders = InOrder.objects.filter(status__name="Arbitrage",
                                                  payment_details__group=self.payment_details.group)
        if arbitrage_orders.count() == 1 and self.payment_details.group.status == 4:
            self.payment_details.group.status = 1
            self.payment_details.group.save()

        self.status = status
        self.updated_date = timezone.now()
        self.rejection_reason = rejection_reason
        self.decrease_current_volume()
        self.save()

        self.unfreeze("In-order cancelled by trader")

        InOrderStatusChange.create(order=self, status=status)

        try:
            from appeals.notify import resolve_pending_appeals_for_order
            resolve_pending_appeals_for_order(self, approved=False)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("appeal reject notify failed order=%s", self.id)

    def trader_recalculate(self, new_amount: Decimal):
        if self.status.name != "Arbitrage":
            raise ValidationError({'error': 'Wrong status!'})
        self.recalculated_amount = new_amount

        arbitrage_orders = InOrder.objects.filter(status__name="Arbitrage",
                                                  payment_details__group=self.payment_details.group)
        if arbitrage_orders.count() == 1 and self.payment_details.group.status == 4:
            self.payment_details.group.status = 1
            self.payment_details.group.save()
        status = InOrderStatus.objects.get(name="Recalculation")
        self.status = status
        self.save()
        InOrderStatusChange.create(order=self, status=status)
        from payments.recalc_confirm import queue_recalc_confirmation

        queue_recalc_confirmation(self, "rin")
        return

        # self.recalculate(new_amount)

    def support_recalculate(self, new_amount: Decimal):
        if self.status.name != "Recalculation":
            raise ValidationError({'error': 'Wrong status!'})
        if self.arbitrage_comment == POST_SUCCESS_RECALC_COMMENT:
            self.recalculated_amount = new_amount
            self.confirm_post_success_recalc()
            return
        self.recalculate(new_amount)
        return

    def open_recalc_arbitrage(self, new_amount: Decimal):
        """Саппорт отправляет трейдеру перерасчёт уже успешной заявки."""
        if self.status.name != "Completed":
            raise ValidationError({'error': 'Перерасчёт после успеха доступен только для успешной заявки'})
        new_amount = Decimal(str(new_amount)).quantize(Decimal("0.01"))
        if new_amount <= 0:
            raise ValidationError({'error': 'Сумма должна быть больше нуля'})
        if new_amount == self.amount:
            raise ValidationError({'error': 'Amount has not changed'})
        self.recalculated_amount = new_amount
        self.arbitrage_comment = POST_SUCCESS_RECALC_COMMENT
        status = InOrderStatus.objects.get(name="Arbitrage")
        self.status = status
        self.updated_date = timezone.now()
        arbitrage_block_payment_group(self)
        self.save()
        InOrderStatusChange.create(order=self, status=status)

    def confirm_post_success_recalc(self):
        """Провести новую сумму по уже успешной заявке: списать у трейдера только разницу."""
        if self.status.name != "Recalculation":
            raise ValidationError({'error': 'Wrong status!'})
        if self.arbitrage_comment != POST_SUCCESS_RECALC_COMMENT:
            raise ValidationError({'error': 'Это не перерасчёт успешной заявки'})
        paid = Decimal(self.recalculated_amount or 0).quantize(Decimal("0.01"))
        if paid <= 0:
            raise ValidationError({'error': 'Сумма перерасчёта не задана'})
        completed = InOrderStatus.objects.get(name="Completed")
        self.status = completed
        self.updated_date = timezone.now()
        self.save(update_fields=["status", "recalculated_amount", "updated_date"])
        applied = self.apply_psp_completed_recalc(paid)
        if not applied:
            raise ValidationError({'error': 'Сумма не изменилась'})
        self.arbitrage_comment = ""
        self.save(update_fields=["arbitrage_comment"])
        InOrderStatusChange.create(order=self, status=completed)

    def restore_completed_after_rejected_recalc(self):
        """Отклонение перерасчёта возвращает заявку в успех с исходной суммой."""
        if self.arbitrage_comment != POST_SUCCESS_RECALC_COMMENT:
            raise ValidationError({'error': 'Это не перерасчёт успешной заявки'})
        completed = InOrderStatus.objects.get(name="Completed")
        self.status = completed
        self.recalculated_amount = Decimal("0")
        self.arbitrage_comment = ""
        self.updated_date = timezone.now()
        self.save(update_fields=["status", "recalculated_amount", "arbitrage_comment", "updated_date"])
        InOrderStatusChange.create(order=self, status=completed)

    def recalculate(self, new_amount: Decimal):
        # Тот же dual FX, что при создании. Деление на голый курс PS оставляло
        # psp_usd от старой суммы, и касса показывала курсовую прибыль из разрыва.
        from payments.dual_fx import apply_dual_fx_to_order, rub_recalculation_rate
        from merchant.tiered_mdr import merchant_payin_fee, order_cross_border
        trader = self.payment_details.group.trader
        quote = apply_dual_fx_to_order(
            self,
            trader,
            amount=new_amount,
            payment_system=self.solution.payment_system,
            rate=rub_recalculation_rate(self.solution.payment_system),
        )
        new_usd_amount = quote.merchant_usd
        new_merchant_fee = merchant_payin_fee(
            solution=self.solution,
            amount=new_amount,
            usd_amount=new_usd_amount,
            cross_border_currency=order_cross_border(self),
        )
        team_rate = payin_team_rate_or_none(
            trader.team,
            self.solution.payment_system,
            self.payment_details.group.payment_system,
        )
        if team_rate is not None:
            new_trader_fee = team_rate.mdr_in * quote.psp_usd / Decimal(100)
        else:
            new_trader_fee = trader.team.rate_in * quote.psp_usd / Decimal(100)

        if self.creation_date.timestamp() // SYSTEM_INTERVAL_VALUE == int(timezone.now().timestamp()) // SYSTEM_INTERVAL_VALUE:
            self.payment_details.group.current_volume -= self.amount + new_amount
            self.payment_details.group.updated_at = timezone.now()
            self.payment_details.group.save()

        self.unfreeze("Recalculation")

        self.amount = new_amount
        self.usd_amount = new_usd_amount
        self.merchant_fee = new_merchant_fee
        self.trader_fee = new_trader_fee
        from merchant.agent_fee import compute_in_order_agent_fee

        self.agent_fee = compute_in_order_agent_fee(self)
        self.recalculated = True
        self.save()

        self.freeze("Recalculation")

        self.pay_in.get().recalculate(new_amount)
        self.complete()

    def move(self, new_details):

        if self.status.name not in ["New", "Cancelled", "Cancelled by trader", "Cancelled by support", "Expired"]:
            raise ValidationError({'error': 'Wrong status for this action'})

        new_trader_fee = new_details.group.trader.team.rate_in * self.usd_amount / Decimal(100)

        if self.status.name == "New":
            self.decrease_current_volume()
            self.unfreeze("In-order moved")

        self.trader_fee = new_trader_fee
        self.payment_details = new_details
        self.save()

        new_details.group.current_volume += self.amount
        new_details.group.updated_at = timezone.now()
        new_details.group.save()

        self.freeze("In-order moved")
        self.complete()


class InOrderStatusChange(models.Model):
    status = models.ForeignKey(to=InOrderStatus, on_delete=models.DO_NOTHING, related_name="change")
    order = models.ForeignKey(to=InOrder, on_delete=models.CASCADE, related_name="status_change")
    timedelta = models.IntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    @classmethod
    def _sync_pay_in_for_status(cls, order: InOrder, status: InOrderStatus) -> None:
        pay_in = order.pay_in.order_by("-created_at").first()
        if pay_in is None:
            logging.getLogger(__name__).warning(
                "InOrder %s status=%s: no linked PayIn — skip pay_in sync",
                order.id,
                status.name,
            )
            return
        if status.name == "Completed":
            pay_in.success()
        elif status.name in ["Money sent by user", "Arbitrage", "Recalculation", "New"]:
            pay_in.in_progress()
        else:
            pay_in.failed()

    @classmethod
    def create(cls, order: InOrder, status: InOrderStatus):
        last_change = cls.objects.filter(order=order)

        if not last_change.exists():
            timedelta = (timezone.now() - order.creation_date).total_seconds()
        else:
            last_change_obj = last_change.latest('created_at')
            timedelta = (timezone.now() - last_change_obj.created_at).total_seconds()

        status_change_obj = cls(status=status, order=order, timedelta=timedelta)
        status_change_obj.save()

        cls._sync_pay_in_for_status(order, status)
        return status_change_obj


class OutOrder(models.Model):
    REJECTION_CHOICES = [
        ("wrong_reqs", "Wrong Requisites"),
        ("red_scr", "Red Screen"),
    ]

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)

    creation_date = models.DateTimeField(default=timezone.now, editable=False)
    first_creation_date = models.DateTimeField(default=timezone.now, editable=False)

    status = models.ForeignKey(to=OutOrderStatus, on_delete=models.SET_NULL, null=True)
    rejection_reason = models.CharField(max_length=10, choices=REJECTION_CHOICES, null=True, blank=True)

    completion_date = models.DateTimeField(null=True)
    updated_date = models.DateTimeField(null=True)

    amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    usd_amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    recalculated_amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32,
                                              decimal_places=2)

    solution = models.ForeignKey(to=MerchantSolution, on_delete=models.CASCADE)

    payment_details = models.ForeignKey(to=PaymentDetails, on_delete=models.SET_NULL, null=True, related_name="outorders")

    destination_details = models.JSONField(default=dict)

    merchant_order_id = models.CharField(max_length=255, default="")

    pic = models.URLField()
    previous_orders = models.ManyToManyField(to='self')

    merchant_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    trader_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    agent_fee = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)

    recalculated = models.BooleanField(default=False)

    auto_closed = models.BooleanField(default=False)
    sms_sent = models.BooleanField(default=False)
    pdf_sent = models.BooleanField(default=False)
    pdf_comment = models.CharField(max_length=32)
    sms = models.ForeignKey(to=SMS, null=True, blank=True, on_delete=models.SET_NULL, related_name="outorder")

    @classmethod
    def create(cls, amount: float, solution: MerchantSolution, details: dict, merchant_order_id: str = "", time=timezone.now(), excluded_orders=None):
        details_correct = check_details(solution.payment_system, details)
        amount = Decimal.from_float(amount) if isinstance(amount, float) else amount

        if not details_correct:
            return ValidationError({"error": "Wrong details format!"})

        if excluded_orders is not None:
            excluded = [order.payment_details.group.trader for order in excluded_orders]
        else:
            excluded = None

        chosen_detail, usd_amount, success = choose_trader_out(
            amount, solution.payment_system, solution.traffic, excluded, merchant=solution.merchant,
        )

        if not success:
            status = OutOrderStatus.objects.get(name="Cannot process")
            order_obj = cls(status=status, amount=amount, usd_amount=usd_amount,
                            solution=solution,
                            payment_details=None, destination_details=details,
                            merchant_order_id=merchant_order_id, agent_fee=Decimal(0))
            order_obj.save()
            return order_obj

        trader = chosen_detail.group.trader
        from merchant.kzt_settlement import (
            merchant_available_balance,
            uses_melbet_fiat_settlement,
        )

        if uses_melbet_fiat_settlement(solution.merchant, solution.payment_system):
            # merchant_fee в фиате (KZT/KGS ledger); trader_fee сразу в USDT
            # (complete кредитует balance_usdt = usd_amount + trader_fee).
            for_merchant, _, for_platform = calculate_fees(amount, solution, trader, direction="out")
            merchant_fee = for_merchant - amount
            _, for_trader_usd, _ = calculate_fees(usd_amount, solution, trader, direction="out")
            trader_fee = for_trader_usd - usd_amount
            merchant_bal = merchant_available_balance(solution.merchant, solution.payment_system)
            from merchant.kzt_settlement import balance_allows_negative_ledger

            kzt_insufficient = (
                merchant_bal.amount < for_merchant
                and not balance_allows_negative_ledger(merchant_bal)
            )
            if kzt_insufficient or time > solution.payment_system.constrain_time_out + timezone.now():
                status = OutOrderStatus.objects.get(name="Cannot process")
                order_obj = cls(status=status, amount=amount, usd_amount=usd_amount,
                                solution=solution,
                                payment_details=None, destination_details=details,
                                merchant_order_id=merchant_order_id, agent_fee=Decimal(0))
                order_obj.save()
                return order_obj
        else:
            for_merchant, for_trader, for_platform = calculate_fees(usd_amount, solution, trader, direction="out")
            merchant_fee = for_merchant - usd_amount
            trader_fee = for_trader - usd_amount

            if solution.merchant.balance.amount < for_merchant or time > solution.payment_system.constrain_time_out + timezone.now():
                status = OutOrderStatus.objects.get(name="Cannot process")
                order_obj = cls(status=status, amount=amount, usd_amount=usd_amount,
                                solution=solution,
                                payment_details=None, destination_details=details,
                                merchant_order_id=merchant_order_id, agent_fee=Decimal(0))
                order_obj.save()
                return order_obj

        status = OutOrderStatus.objects.get(name="New")
        order_obj = cls(status=status, amount=amount, usd_amount=usd_amount,
                        payment_details=chosen_detail, solution=solution, destination_details=details,
                        merchant_order_id=merchant_order_id, first_creation_date=time, merchant_fee=merchant_fee, trader_fee=trader_fee, agent_fee=Decimal(0))

        order_obj.save()

        group = PaymentDetailsGroup.objects.select_for_update().get(id=chosen_detail.group.id)
        group.current_out_volume += amount
        group.updated_at = timezone.now()
        group.save()

        order_obj.freeze("New out-order received")

        if excluded_orders is not None:
            for order in excluded_orders:
                order_obj.previous_orders.add(order)
            order_obj.save()

        return order_obj

    def freeze(self, comment=""):
        transaction_type = TransactionType.objects.get(name="Freeze")
        from merchant.kzt_settlement import (
            merchant_available_balance,
            merchant_frozen_balance,
            out_order_freeze_kzt,
            uses_melbet_fiat_settlement,
        )

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            for_merchant = out_order_freeze_kzt(self)
            Transaction.create(
                _from=merchant_available_balance(self.solution.merchant, self.solution.payment_system),
                _to=merchant_frozen_balance(self.solution.merchant, self.solution.payment_system),
                value=for_merchant,
                _transaction_type=transaction_type,
                _linked_out_order=self,
                _comment=comment,
            )
        else:
            for_merchant = self.usd_amount + self.merchant_fee
            Transaction.create(_from=self.solution.merchant.balance, _to=self.solution.merchant.frozen_balance,
                               value=for_merchant, _transaction_type=transaction_type,
                               _linked_out_order=self,
                               _comment=comment)

    def unfreeze(self, comment=""):
        transaction_type_2 = TransactionType.objects.get(name="Deposit")
        from merchant.kzt_settlement import (
            merchant_available_balance,
            merchant_frozen_balance,
            out_order_freeze_kzt,
            uses_melbet_fiat_settlement,
        )

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            for_merchant = out_order_freeze_kzt(self)
            Transaction.create(
                _from=merchant_frozen_balance(self.solution.merchant, self.solution.payment_system),
                _to=merchant_available_balance(self.solution.merchant, self.solution.payment_system),
                value=for_merchant,
                _transaction_type=transaction_type_2,
                _linked_out_order=self,
                _comment=comment,
            )
        else:
            for_merchant = self.usd_amount + self.merchant_fee
            Transaction.create(_from=self.solution.merchant.frozen_balance,
                               _to=self.solution.merchant.balance,
                               value=for_merchant, _transaction_type=transaction_type_2,
                               _linked_out_order=self, _comment=comment)

    def decrease_current_volume(self):
        group = PaymentDetailsGroup.objects.select_for_update().get(id=self.payment_details.group.id)
        if self.creation_date.timestamp() // SYSTEM_INTERVAL_VALUE == int(timezone.now().timestamp()) // SYSTEM_INTERVAL_VALUE:
            group.current_out_volume -= self.amount
            group.updated_at = timezone.now()
            group.save()

    def complete(self):
        status = OutOrderStatus.objects.get(name="Completed")
        self.status = status
        self.updated_date = timezone.now()
        self.completion_date = timezone.now()

        aggregator_balance = Balance.objects.get(type=2)
        transaction_type_1 = TransactionType.objects.get(name="Charge")
        transaction_type_2 = TransactionType.objects.get(name="Deposit")

        trader = self.payment_details.group.trader
        merchant = self.solution.merchant

        from merchant.kzt_settlement import (
            merchant_frozen_balance,
            out_order_freeze_kzt,
            uses_melbet_fiat_settlement,
        )

        if uses_melbet_fiat_settlement(merchant, self.solution.payment_system):
            for_merchant = out_order_freeze_kzt(self)
            # Legacy outs хранили trader_fee в фиате (fee > usd) — конвертим.
            trader_fee_usd = self.trader_fee
            if (
                self.amount
                and self.usd_amount
                and self.trader_fee is not None
                and self.trader_fee > self.usd_amount
            ):
                trader_fee_usd = (self.trader_fee * self.usd_amount / self.amount).quantize(
                    Decimal("0.01")
                )
            for_trader = self.usd_amount + trader_fee_usd
            frozen_kzt = merchant_frozen_balance(merchant, self.solution.payment_system)
        else:
            for_merchant, for_trader = self.usd_amount + self.merchant_fee, self.usd_amount + self.trader_fee
            frozen_kzt = merchant.frozen_balance

        to_aggregator = Transaction.create(_from=frozen_kzt, _to=aggregator_balance,
                                           value=for_merchant, _transaction_type=transaction_type_1,
                                           _linked_out_order=self, _comment="Out-order completed")

        unfreeze = Transaction.create(_from=aggregator_balance, _to=trader.balance_usdt, value=for_trader, _transaction_type=transaction_type_2, _linked_out_order=self, _comment="Out-order completed")

        self.save()

        if trader.team.teamlead is not None:
            teamlead_share = (
                self.usd_amount * trader.team.teamlead_percentage / Decimal(100)
            ).quantize(Decimal("0.01"))
            if teamlead_share > 0:
                Transaction.create(
                    _from=trader.balance_usdt,
                    _to=trader.team.teamlead.balance,
                    value=teamlead_share,
                    _transaction_type=transaction_type_1,
                    _linked_out_order=self,
                    _comment="Teamlead commission",
                )

        OutOrderStatusChange.create(order=self, status=status)

    def money_sent(self):
        if self.status.name != "New":
            raise ValidationError({'details': 'Wrong method is used. This method is for changing status from "New" to "Money sent by trader"'})
        status = OutOrderStatus.objects.get(name="Money sent by trader")
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        OutOrderStatusChange.create(order=self, status=status)

    def auto_sms(self, sms, balance=None):
        self.sms_sent = True
        self.sms = sms
        self.save()

        if balance is not None:
            self.payment_details.update_balance(Decimal(balance))

        if (self.status.name == "Money sent by trader" or self.status.name == "New") and self.pdf_sent:
            self.complete()

        return "Success"

    def add_pdf(self, pdf_url, success, comment):
        if self.status.name != "Money sent by trader" and self.status.name != "New":
            raise ValidationError({"error": f"Current status is {self.status.name}"})
        self.pic = pdf_url

        if not success:
            manual_check = OutOrderStatus.objects.get(name='Manual check')
            self.status = manual_check
            self.pdf_comment = comment
            self.pdf_sent = True
            self.save()
            return

        self.pdf_sent = True
        self.save()

        if self.sms_sent:
            self.complete()

        return

    def arbitrage(self):
        if self.status.name != "Completed":
            raise ValidationError({
                'details': 'Wrong method is used. This method is for changing status from "Completed" to "Arbitrage"'})

        status = OutOrderStatus.objects.filter(name="Arbitrage").first()
        arbitrage_count = OutOrderStatusChange.objects.filter(status=status, order=self).count()

        if arbitrage_count >= ARBITRAGE_LIMIT:
            raise ValidationError({'details': 'Arbitrage limit exceeded for this order'})

        trader = self.payment_details.group.trader

        transaction_type = TransactionType.objects.get(name="Freeze")

        aggregator_balance = Balance.objects.get(type=2)

        from merchant.kzt_settlement import (
            merchant_available_balance,
            merchant_frozen_balance,
            out_order_freeze_kzt,
            uses_melbet_fiat_settlement,
        )

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            for_merchant = out_order_freeze_kzt(self)
            trader_fee_usd = self.trader_fee
            if (
                self.amount
                and self.usd_amount
                and self.trader_fee is not None
                and self.trader_fee > self.usd_amount
            ):
                trader_fee_usd = (self.trader_fee * self.usd_amount / self.amount).quantize(
                    Decimal("0.01")
                )
            for_trader = self.usd_amount + trader_fee_usd
            merchant_fr = merchant_frozen_balance(self.solution.merchant, self.solution.payment_system)
        else:
            for_merchant, for_trader = self.usd_amount + self.merchant_fee, self.usd_amount + self.trader_fee
            merchant_bal = self.solution.merchant.balance
            merchant_fr = self.solution.merchant.frozen_balance

        Transaction.create(_from=trader.balance_usdt, _to=aggregator_balance, value=for_trader, _transaction_type=transaction_type, _linked_out_order=self, _comment="Out-order arbitrage")
        Transaction.create(_from=aggregator_balance, _to=merchant_fr, value=for_merchant,
                           _transaction_type=transaction_type, _linked_out_order=self, _comment="Out-order arbitrage")

        arbitrage_block_payment_group(self)
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        OutOrderStatusChange.create(order=self, status=status)

    def deal_expired(self):
        if self.status.name != "New":
            raise ValidationError({
                'details': 'Wrong method is used. This method is for changing status from "New" to "Expired"'})
        status = OutOrderStatus.objects.get(name="Expired")
        self.status = status
        self.updated_date = timezone.now()
        self.save()

        self.unfreeze("Out-order expired")

        self.decrease_current_volume()

        excluded = [order for order in self.previous_orders.all()] if self.previous_orders.all().exists() else []

        excluded.append(self)

        new_instance = self.create(float(self.amount), self.solution, self.destination_details, self.merchant_order_id, self.first_creation_date, excluded_orders=excluded)

        new_instance.previous_orders.add(self)
        new_instance.save()

        pay_out_obj = self.pay_out.first()
        OutOrderStatusChange.create(order=self, status=status)

        pay_out_obj.order = new_instance
        pay_out_obj.save()

        if new_instance.status.name == "Cannot process":
            pay_out_obj.failed()

    def complete_after_arbitrage(self):
        if self.status.name != "Recalculation" and self.status.name != "Manual check":
            raise ValidationError({"error": "Wrong status"})
        self.complete()

    def cannot_process(self, reason):
        if self.status.name != "New":
            raise ValidationError({
                'details': 'Wrong method is used. This method is for changing status from "New" to "Cannot process"'})
        status = OutOrderStatus.objects.get(name="Cannot process")
        self.rejection_reason = reason
        self.status = status
        self.updated_date = timezone.now()
        self.save()

        self.unfreeze("Out-order cannot be processed")
        self.decrease_current_volume()

        OutOrderStatusChange.create(order=self, status=status)

        if reason in ["wrong_reqs"]:
            return

        # If the order is rejected due to other reasons, we move it along cascade

        excluded = [order for order in self.previous_orders.all()] if self.previous_orders.all().exists() else None

        if excluded is not None:
            excluded.append(self)
        else:
            excluded = [self]

        new_instance = self.create(float(self.amount), self.solution, self.destination_details, self.merchant_order_id,
                                   self.first_creation_date, excluded_orders=excluded)

        new_instance.previous_orders.add(self)
        new_instance.save()

        pay_out_obj = self.pay_out.first()

        pay_out_obj.order = new_instance
        pay_out_obj.save()

        if new_instance.status.name == "Cannot process":
            pay_out_obj.failed()

    def complete_after_money_sent(self):
        if self.status.name not in ["Money sent by trader", "New", "Arbitrage"]:
            raise ValidationError({
                'details': 'Wrong method is used. This method is for changing status from "Money sent by trader" to "Completed"'})
        self.complete()

    def cancel_support(self):
        if self.status.name == "Completed":
            transaction_type_1 = TransactionType.objects.get(name="Charge")
            transaction_type_2 = TransactionType.objects.get(name="Deposit")
            aggregator_balance = Balance.objects.get(type=2)
            trader = self.payment_details.group.trader

            if trader.team.teamlead is not None:
                teamlead_share = (
                    self.usd_amount * trader.team.teamlead_percentage / Decimal(100)
                ).quantize(Decimal("0.01"))
                from_teamlead_to_trader = Transaction.create(_from=trader.team.teamlead.balance,
                                                             _to=trader.balance_usdt,
                                                             value=teamlead_share, _transaction_type=transaction_type_1,
                                                             _linked_out_order=self, _comment="Order cancelled")

            Transaction.create(_from=trader.balance_usdt, _to=aggregator_balance,
                               value=self.usd_amount + self.trader_fee, _transaction_type=transaction_type_1,
                               _linked_out_order=self, _comment="Order cancelled")

            from merchant.kzt_settlement import (
                merchant_available_balance,
                out_order_freeze_kzt,
                uses_melbet_fiat_settlement,
            )

            if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
                refund = out_order_freeze_kzt(self)
                merchant_bal = merchant_available_balance(self.solution.merchant, self.solution.payment_system)
            else:
                refund = self.usd_amount + self.merchant_fee
                merchant_bal = self.solution.merchant.balance

            Transaction.create(_from=aggregator_balance, _to=merchant_bal,
                               value=refund, _transaction_type=transaction_type_2,
                               _linked_out_order=self, _comment="Order cancelled")

            status = OutOrderStatus.objects.get(name="Cancelled by support")
            self.status = status
            self.updated_date = timezone.now()
            self.save()
            OutOrderStatusChange.create(order=self, status=status)
            return

        if self.status.name != "Manual check" and self.status.name != "Recalculation":
            raise ValidationError({'error': 'Wrong status."'})
        status = OutOrderStatus.objects.get(name="Cancelled by support")
        self.status = status
        self.updated_date = timezone.now()
        self.save()

        self.unfreeze("Cancelled by support")
        self.decrease_current_volume()

        OutOrderStatusChange.create(order=self, status=status)

    def reset(self):
        if self.status.name != "Manual check":
            raise ValidationError({'error': 'Wrong status."'})

        status = OutOrderStatus.objects.get(name="New")
        self.status = status
        self.pdf_sent = False
        self.creation_date = timezone.now()
        self.pdf_comment = ""
        self.save()
        OutOrderStatusChange.create(order=self, status=status)

    def cancel_after_arbitrage(self):
        if self.status.name != "Arbitrage":
            raise ValidationError({
                'details': 'Wrong method is used. This method is for changing status from "Arbitrage" to "Cancelled by support"'})
        status = OutOrderStatus.objects.get(name="Cancelled by support")
        self.status = status
        self.updated_date = timezone.now()
        self.save()

        self.unfreeze("Cancelled by support")
        self.decrease_current_volume()

        OutOrderStatusChange.create(order=self, status=status)

    def trader_recalculation(self, new_amount: Decimal):
        if self.status.name != "New":
            raise ValidationError({'details': 'Cannot send to recalculation'})

        status = OutOrderStatus.objects.get(name="Recalculation")
        self.status = status
        self.updated_date = timezone.now()
        self.recalculated_amount = new_amount
        self.save()
        OutOrderStatusChange.create(order=self, status=status)
        from payments.recalc_confirm import queue_recalc_confirmation

        queue_recalc_confirmation(self, "rout")

    def recalculate(self, new_amount: Decimal):
        if self.status.name != "Recalculation":
            raise ValidationError({
                'details': 'Cannot recalculate not completed order'})

        from payments.dual_fx import rub_recalculation_rate

        rate = rub_recalculation_rate(self.solution.payment_system) or self.solution.payment_system.get_rate()
        new_usd_amount = new_amount / rate
        from merchant.kzt_settlement import merchant_fee_in_kzt, uses_melbet_fiat_settlement

        if uses_melbet_fiat_settlement(self.solution.merchant, self.solution.payment_system):
            new_merchant_fee = merchant_fee_in_kzt(new_amount, self.solution.mdr_out)
        else:
            new_merchant_fee = self.solution.mdr_out * new_usd_amount / Decimal(100)
        new_trader_fee = self.payment_details.group.trader.team.rate_out * new_usd_amount / Decimal(100)

        self.unfreeze("Recalculation")

        self.amount = new_amount
        self.usd_amount = new_usd_amount
        self.merchant_fee = new_merchant_fee
        self.trader_fee = new_trader_fee
        self.recalculated = True
        self.save()

        self.freeze("Recalculation")
        self.pay_out.get().recalculate(new_amount)
        self.complete()

    def manual_check(self):
        status = OutOrderStatus.objects.get(name="Manual check")
        self.status = status
        self.updated_date = timezone.now()
        self.save()
        OutOrderStatusChange.create(self, status=status)


class OutOrderStatusChange(models.Model):
    status = models.ForeignKey(to=OutOrderStatus, on_delete=models.DO_NOTHING, related_name="change")
    order = models.ForeignKey(to=OutOrder, on_delete=models.CASCADE, related_name="status_change")
    timedelta = models.IntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    @classmethod
    def create(cls, order: OutOrder, status: OutOrderStatus):
        last_change = cls.objects.filter(order=order)

        if not last_change.exists():
            timedelta = (timezone.now() - order.creation_date).total_seconds()
        else:
            last_change_obj = last_change.latest('created_at')
            timedelta = (timezone.now() - last_change_obj.created_at).total_seconds()

        status_change_obj = cls(status=status, order=order, timedelta=timedelta)
        status_change_obj.save()

        if not order.pay_out.exists():
            return status_change_obj

        if status.name == "Completed":
            order.pay_out.get().success()
        elif status.name == "Expired":
            pass
        elif status.name in ["Money sent by trader", "Arbitrage", "New", "Recalculation", "Manual check"]:
            order.pay_out.get().in_progress()
        else:
            order.pay_out.get().failed()

        return status_change_obj


class Transaction(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    from_balance = models.ForeignKey(to=Balance, null=True, on_delete=models.SET_NULL,
                                     related_name='outcoming_transactions', editable=False)
    to_balance = models.ForeignKey(to=Balance, null=True, on_delete=models.SET_NULL,
                                   related_name='incoming_transactions', editable=False)
    transaction_type = models.ForeignKey(to=TransactionType, null=True, on_delete=models.SET_NULL, editable=False)
    linked_in_order = models.ForeignKey(to=InOrder, null=True, on_delete=models.SET_NULL, editable=False)
    linked_out_order = models.ForeignKey(to=OutOrder, null=True, on_delete=models.SET_NULL, editable=False)
    creation_date = models.DateTimeField(default=timezone.now, editable=False)
    comment = models.CharField(default="-", max_length=256, editable=False)
    value = models.DecimalField(default=0, validators=[MinValueValidator(0)], editable=False, max_digits=32, decimal_places=2)

    @classmethod
    def create(cls, _from: Balance, _to: Balance, value: Decimal, _transaction_type=None, _linked_in_order=None,
               _linked_out_order=None, _comment="-", *, allow_negative=False):

        from_balance = Balance.objects.select_for_update().get(id=_from.id)
        to_balance = Balance.objects.select_for_update().get(id=_to.id)

        # from_balance = Balance.objects.get(id=_from.id)
        # to_balance = Balance.objects.get(id=_to.id)

        if (
            not allow_negative
            and from_balance.type != 3
            and from_balance.amount < value
            and _comment != "Crypto deposit"
        ):
            from merchant.kzt_settlement import balance_allows_negative_ledger, psp_available_allows_debit

            if not balance_allows_negative_ledger(from_balance) and not psp_available_allows_debit(from_balance, value):
                raise ValidationError({'details': 'Not enough funds to transfer money'})

        from_balance.amount -= value
        to_balance.amount += value

        from_balance.save()
        to_balance.save()

        transaction_obj = cls(from_balance=_from, to_balance=_to, transaction_type=_transaction_type,
                              linked_in_order=_linked_in_order, linked_out_order=_linked_out_order, comment=_comment, value=value)
        transaction_obj.save()

        return transaction_obj

    def is_incoming(self, user_balance):
        return self.to_balance == user_balance

    def get_from(self):
        if self.from_balance.type == 3:
            return "Blockchain"
        elif self.from_balance.type == 2:
            return "Platform's balance"
        elif self.from_balance.type == 1:
            if self.from_balance.trader_frozen.exists():
                name = self.from_balance.trader_frozen.get().user.username
            elif self.from_balance.teamlead.exists():
                name = self.from_balance.teamlead.get().user.username
            elif self.from_balance.frozen_agent.exists():
                name = self.from_balance.frozen_agent.get().user.username
            else:
                name = self.from_balance.frozen_merchant.get().user.username
            return f"{name}-frozen"
        else:
            if self.from_balance.available.exists():
                name = self.from_balance.available.get().user.username
            elif self.from_balance.teamlead.exists():
                name = self.from_balance.teamlead.get().user.username
            elif self.from_balance.available_agent.exists():
                name = self.from_balance.available_agent.get().user.username
            else:
                name = self.from_balance.available_merchant.get().user.username
            return f"{name}-available"

    def get_to(self):
        if self.to_balance.type == 3:
            return "Blockchain"
        elif self.to_balance.type == 2:
            return "Platform's balance"
        elif self.to_balance.type == 1:
            if self.to_balance.trader_frozen.exists():
                name = self.to_balance.trader_frozen.get().user.username
            elif self.from_balance.teamlead.exists():
                name = self.from_balance.teamlead.get().user.username
            elif self.to_balance.frozen_agent.exists():
                name = self.to_balance.frozen_agent.get().user.username
            else:
                name = self.to_balance.frozen_merchant.get().user.username
            return f"{name}-frozen"
        else:
            if self.to_balance.available_merchant_kzt.exists():
                name = self.to_balance.available_merchant_kzt.get().user.username
                return f"{name}-kzt-available"
            if self.to_balance.frozen_merchant_kzt.exists():
                name = self.to_balance.frozen_merchant_kzt.get().user.username
                return f"{name}-kzt-frozen"
            if self.to_balance.available.exists():
                name = self.to_balance.available.get().user.username
            elif self.to_balance.available_merchant.exists():
                name = self.to_balance.available_merchant.get().user.username
            elif self.to_balance.available_agent.exists():
                name = self.to_balance.available_agent.get().user.username
            elif self.from_balance.teamlead.exists():
                name = self.from_balance.teamlead.get().user.username
            else:
                name = self.to_balance.teamlead.get().user.username
            return f"{name}-available"


def withdrawal_frozen_balance(user: User) -> Balance:
    """Frozen USDT account for merchant / teamlead / trader withdrawals."""
    if getattr(user, "merchant", None) is not None:
        return user.merchant.frozen_balance
    teamlead = getattr(user, "teamlead", None)
    if teamlead is not None:
        if teamlead.frozen_balance_id is None:
            trader = getattr(user, "trader", None)
            if trader is not None and trader.frozen_balance_usdt_id:
                teamlead.frozen_balance = trader.frozen_balance_usdt
            else:
                teamlead.frozen_balance = Balance.objects.create(type=1, amount=Decimal("0"))
            teamlead.save(update_fields=["frozen_balance"])
        return teamlead.frozen_balance
    trader = getattr(user, "trader", None)
    if trader is not None:
        return trader.frozen_balance_usdt
    agent = getattr(user, "agent", None)
    if agent is not None:
        if agent.frozen_balance_id is None:
            agent.frozen_balance = Balance.objects.create(type=1, amount=Decimal("0"))
            agent.save(update_fields=["frozen_balance"])
        return agent.frozen_balance
    raise ValidationError({"details": "Cannot withdraw from this user"})


class WithdrawalRequest(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    status = models.IntegerField(default=0, validators=[MinValueValidator(0), MaxValueValidator(2)])  # 0 -requested, 1 - approved, 2 - rejected
    amount = models.DecimalField(default=0, validators=[MinValueValidator(0)], max_digits=32, decimal_places=2)
    balance = models.ForeignKey(to=Balance, on_delete=models.SET_NULL, null=True)
    address_to = models.CharField(max_length=50)
    comment = models.CharField(max_length=256)
    from_user = models.ForeignKey(to=User, on_delete=models.SET_NULL, null=True)
    date = models.DateTimeField(default=timezone.now, editable=False)

    @classmethod
    def create(cls, amount, _from: Balance, address_to, from_user: User):
        if _from.type != 0:
            raise ValidationError({'details': 'Cannot withdraw from this balance'})
        if _from.amount < amount:
            raise ValidationError({'details': 'Not enough funds to withdraw'})
        if 0 >= amount:
            raise ValidationError({'details': 'Amount should be more than zero!'})
        frozen_balance = withdrawal_frozen_balance(from_user)

        tx_type = TransactionType.objects.get(name="Freeze")

        Transaction.create(_from=_from, _to=frozen_balance, value=amount, _transaction_type=tx_type, _comment="Freeze before the withdrawal")
        withdraw_req = cls(status=0, amount=amount, balance=_from, address_to=address_to, comment="", from_user=from_user)
        withdraw_req.save()
        from django.db import transaction as db_transaction

        def _alert():
            try:
                from payments.admin_alerts import notify_withdrawal_created

                notify_withdrawal_created(withdraw_req)
            except Exception as exc:
                logging.error("admin alert withdrawal failed: %s", exc)

        db_transaction.on_commit(_alert)
        return withdraw_req

    def approve(self, withdraw_tx_id):
        if self.status != 0:
            raise ValidationError({'details': 'Wrong status'})

        transfer_balance = Balance.objects.get(type=3)
        tx_type = TransactionType.objects.get(name="Withdrawal")

        frozen_balance = withdrawal_frozen_balance(self.from_user)

        if self.amount > frozen_balance.amount:
            raise ValidationError({'details': 'Not enough funds to withdraw'})

        Transaction.create(_from=frozen_balance, _to=transfer_balance, value=self.amount, _transaction_type=tx_type,
                           _comment=withdraw_tx_id)
        self.status = 1
        self.comment = withdraw_tx_id
        self.save()

    def reject(self, comment):
        if self.status != 0:
            raise ValidationError({'details': 'Wrong status'})
        tx_type = TransactionType.objects.get(name="Deposit")

        frozen_balance = withdrawal_frozen_balance(self.from_user)

        Transaction.create(_from=frozen_balance, _to=self.balance, value=self.amount, _transaction_type=tx_type,
                           _comment="Withdrawal request declined")

        self.status = 2
        self.comment = comment
        self.save()


class Address(models.Model):
    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    address_public = models.CharField(default="", max_length=42)
    balance = models.ForeignKey(to=Balance, on_delete=models.CASCADE, related_name="address")

    def update_balance(self, new_balance):
        from merchant.models import Merchant
        from merchant.kzt_settlement import credit_melbet_crypto_deposit, is_melbet_merchant

        merchant = Merchant.objects.filter(balance_id=self.balance_id).first()
        if merchant is not None and is_melbet_merchant(merchant):
            return credit_melbet_crypto_deposit(merchant, Decimal(str(new_balance)))
        _from = Balance.objects.get(type=3)
        _type = TransactionType.objects.get(name="Deposit")
        Transaction.create(_from, self.balance, _transaction_type=_type, value=new_balance, _comment="Crypto deposit")
        return True


class WatchedDepositWallet(models.Model):
    """External TRC-20 USDT address watched via TronGrid (no private key / no sweep)."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    address_public = models.CharField(max_length=64, unique=True)
    trader = models.ForeignKey(to=Trader, on_delete=models.CASCADE, related_name="watched_deposit_wallets")
    enabled = models.BooleanField(default=True)
    # Only credit transfers at/after this moment (avoids backfilling old chain history).
    watch_from = models.DateTimeField(default=timezone.now)
    last_polled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)

    def __str__(self):
        return f"{self.address_public} → {getattr(self.trader.user, 'username', '?')}"


class CryptoDepositCredit(models.Model):
    """Idempotency log for TronGrid-watched deposits."""

    id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True, primary_key=True)
    wallet = models.ForeignKey(to=WatchedDepositWallet, on_delete=models.CASCADE, related_name="credits")
    tx_id = models.CharField(max_length=128, unique=True)
    amount = models.DecimalField(max_digits=32, decimal_places=2, default=0)
    from_address = models.CharField(max_length=128, blank=True, default="")
    block_at = models.DateTimeField(null=True, blank=True)
    credited = models.BooleanField(default=False)
    note = models.CharField(max_length=64, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
