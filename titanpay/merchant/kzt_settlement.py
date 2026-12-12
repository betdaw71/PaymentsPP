"""Melbet merchant settlement in KZT (C2CKZT) — separate from USDT merchant.balance."""
from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.db import transaction

from basics.models import Balance, Currency, PaymentSystem
from django.conf import settings

from merchant.models import Merchant

MELBET_USERNAME = "melbet"
MELBET_TEST_USERNAME = "melbet_test"
KZT_PS_NAME = "C2CKZT"
PHONE_KZT_PS_NAME = "PHONEKZT"
KGS_PS_NAME = "QRKGS"
C2C_KGS_PS_NAME = "C2CKGS"
PHONE_KGS_PS_NAME = "PHONEKGS"


def melbet_kzt_usernames() -> frozenset[str]:
    raw = getattr(settings, "MELBET_KZT_USERNAMES", MELBET_USERNAME)
    return frozenset(part.strip() for part in str(raw).split(",") if part.strip())


def is_melbet_merchant(merchant: Merchant | None) -> bool:
    if merchant is None or not getattr(merchant, "user", None):
        return False
    return merchant.user.username in melbet_kzt_usernames()


def melbet_kzt_ps_names() -> frozenset[str]:
    raw = getattr(settings, "MELBET_KZT_PS_NAMES", None)
    if raw:
        return frozenset(part.strip().upper() for part in str(raw).split(",") if part.strip())
    return frozenset({KZT_PS_NAME, PHONE_KZT_PS_NAME})


def uses_melbet_kzt_settlement(merchant: Merchant, payment_system) -> bool:
    return melbet_fiat_ledger(merchant, payment_system) == "KZT"


def melbet_kgs_ps_names() -> frozenset[str]:
    raw = getattr(settings, "MELBET_KGS_PS_NAMES", None)
    if raw:
        return frozenset(part.strip().upper() for part in str(raw).split(",") if part.strip())
    return frozenset({KGS_PS_NAME, C2C_KGS_PS_NAME, PHONE_KGS_PS_NAME})


def melbet_fiat_ledger(merchant: Merchant | None, payment_system) -> str | None:
    """Локальный ledger Melbet: 'KZT' | 'KGS' | None (тогда USDT)."""
    if not is_melbet_merchant(merchant) or payment_system is None:
        return None
    name = (payment_system.name or "").upper()
    if name in melbet_kzt_ps_names():
        return "KZT"
    if name in melbet_kgs_ps_names():
        return "KGS"
    symbol = ""
    currency = getattr(payment_system, "currency", None)
    if currency is not None:
        symbol = (getattr(currency, "symbol", None) or "").upper()
    if symbol == "KGS":
        return "KGS"
    return None


def uses_melbet_fiat_settlement(merchant: Merchant, payment_system) -> bool:
    return melbet_fiat_ledger(merchant, payment_system) is not None


def balance_allows_negative_ledger(balance: Balance) -> bool:
    if balance is None:
        return False
    if (
        Merchant.objects.filter(balance_kzt_id=balance.id).exists()
        or Merchant.objects.filter(frozen_balance_kzt_id=balance.id).exists()
        or Merchant.objects.filter(balance_kgs_id=balance.id).exists()
        or Merchant.objects.filter(frozen_balance_kgs_id=balance.id).exists()
    ):
        return True
    return False


def psp_available_allows_debit(balance: Balance, value) -> bool:
    """PSP trader available USDT may go negative down to -credit_limit."""
    if balance is None:
        return False
    from basics.models import Trader
    from payments.psp_payin import is_psp_trader

    trader = Trader.objects.filter(balance_usdt_id=balance.id).first()
    if trader is None or not is_psp_trader(trader):
        return False
    debit = Decimal(str(value or 0))
    limit = Decimal(str(trader.credit_limit or 0))
    return Decimal(str(balance.amount)) - debit >= -limit


@transaction.atomic
def ensure_kzt_balances(merchant: Merchant) -> Merchant:
    merchant = Merchant.objects.select_for_update().get(pk=merchant.pk)
    if merchant.balance_kzt_id is None:
        merchant.balance_kzt = Balance.objects.create(type=0, amount=Decimal("0"))
    if merchant.frozen_balance_kzt_id is None:
        merchant.frozen_balance_kzt = Balance.objects.create(type=1, amount=Decimal("0"))
    merchant.save(update_fields=["balance_kzt", "frozen_balance_kzt"])
    return merchant


def merchant_available_balance(merchant: Merchant, payment_system=None) -> Balance:
    if melbet_fiat_ledger(merchant, payment_system) == "KGS":
        ensure_kgs_balances(merchant)
        merchant.refresh_from_db()
        return merchant.balance_kgs
    ensure_kzt_balances(merchant)
    merchant.refresh_from_db()
    return merchant.balance_kzt


def merchant_frozen_balance(merchant: Merchant, payment_system=None) -> Balance:
    if melbet_fiat_ledger(merchant, payment_system) == "KGS":
        ensure_kgs_balances(merchant)
        merchant.refresh_from_db()
        return merchant.frozen_balance_kgs
    ensure_kzt_balances(merchant)
    merchant.refresh_from_db()
    return merchant.frozen_balance_kzt


@transaction.atomic
def ensure_kgs_balances(merchant: Merchant) -> Merchant:
    merchant = Merchant.objects.select_for_update().get(pk=merchant.pk)
    if merchant.balance_kgs_id is None:
        merchant.balance_kgs = Balance.objects.create(type=0, amount=Decimal("0"))
    if merchant.frozen_balance_kgs_id is None:
        merchant.frozen_balance_kgs = Balance.objects.create(type=1, amount=Decimal("0"))
    merchant.save(update_fields=["balance_kgs", "frozen_balance_kgs"])
    return merchant


def merchant_fee_in_kzt(amount: Decimal, mdr_in: Decimal) -> Decimal:
    return (mdr_in * amount / Decimal(100)).quantize(Decimal("0.01"))


def in_order_credit_kzt(in_order) -> Decimal:
    return (in_order.amount - in_order.merchant_fee).quantize(Decimal("0.01"))


def out_order_freeze_kzt(out_order) -> Decimal:
    return (out_order.amount + out_order.merchant_fee).quantize(Decimal("0.01"))


def c2ckzt_payment_system() -> PaymentSystem | None:
    return PaymentSystem.objects.filter(
        name__iexact=KZT_PS_NAME,
        currency__symbol__iexact="KZT",
    ).first()


def credit_melbet_crypto_deposit(merchant: Merchant, usdt_amount: Decimal) -> bool:
    """USDT detected on chain → credit melbet balance_kzt at C2CKZT rate."""
    from trade.models import Transaction, TransactionType

    ps = c2ckzt_payment_system()
    if ps is None:
        raise ValueError("C2CKZT payment system not found")
    rate = ps.get_rate()
    if not rate or rate <= 0:
        raise ValueError("C2CKZT rate is not configured")
    kzt_amount = (Decimal(str(usdt_amount)) * Decimal(str(rate))).quantize(Decimal("0.01"))
    ensure_kzt_balances(merchant)
    merchant.refresh_from_db()
    blockchain = Balance.objects.get(type=3)
    tx_type = TransactionType.objects.get(name="Deposit")
    Transaction.create(
        blockchain,
        merchant.balance_kzt,
        _transaction_type=tx_type,
        value=kzt_amount,
        _comment=f"Crypto deposit (KZT @ C2CKZT rate {rate})",
    )
    return True


def debit_melbet_crypto_prepaid(
    merchant: Merchant,
    *,
    usdt_amount: Decimal,
    rate: Decimal,
    comment: str | None = None,
):
    """Melbet prepaid USDT → debit balance_kzt (further into minus) at the agreed KZT rate.

    Do not use credit_melbet_crypto_deposit for prepaid: that credits ₸.
    """
    from trade.models import Transaction, TransactionType

    usdt = Decimal(str(usdt_amount))
    rate_d = Decimal(str(rate))
    kzt_amount = (usdt * rate_d).quantize(Decimal("0.01"))
    if usdt <= 0 or rate_d <= 0 or kzt_amount <= 0:
        raise ValueError(f"Invalid prepaid usdt={usdt} rate={rate_d} kzt={kzt_amount}")

    ensure_kzt_balances(merchant)
    merchant.refresh_from_db()
    blockchain = Balance.objects.get(type=3)
    tx_type = TransactionType.objects.get(name="Deposit")
    text = comment or f"Manual crypto prepaid {usdt} USDT @ {rate_d} = {kzt_amount} KZT"
    return Transaction.create(
        merchant.balance_kzt,
        blockchain,
        _transaction_type=tx_type,
        value=kzt_amount,
        _comment=text,
    )


def melbet_kzt_test_trader_username(merchant: Merchant | None) -> str | None:
    """Тестовый трейдер в роутинге — только для melbet KZT мерчантов (не для всех C2CKZT)."""
    if not is_melbet_merchant(merchant):
        return None
    name = (getattr(settings, "MELBET_KZT_TEST_TRADER_USERNAME", None) or "").strip()
    return name or None


def melbet_kgs_test_trader_username() -> str:
    """Имя тестового трейдера локального KGS. Пусто — выключен."""
    return (getattr(settings, "MELBET_KGS_TEST_TRADER_USERNAME", None) or "").strip()


def is_melbet_kgs_test_trader_username(username: str | None) -> bool:
    name = melbet_kgs_test_trader_username()
    return bool(name) and (username or "").strip() == name


def uses_melbet_kgs_test_requisites(merchant: Merchant | None, payment_system) -> bool:
    """Тестовые реквизиты KGS только у melbet и melbet_test и только на локальных методах."""
    if not melbet_kgs_test_trader_username() or not is_melbet_merchant(merchant):
        return False
    if payment_system is None:
        return False
    ps_name = (getattr(payment_system, "name", None) or "").strip().upper()
    return ps_name in melbet_kgs_ps_names()


def get_melbet_merchant(username: str | None = None) -> Merchant | None:
    if username:
        user = User.objects.filter(username=username).first()
        if user is None:
            return None
        return Merchant.objects.filter(user=user).first()
    for name in (MELBET_USERNAME, MELBET_TEST_USERNAME):
        if name not in melbet_kzt_usernames():
            continue
        user = User.objects.filter(username=name).first()
        if user is None:
            continue
        merchant = Merchant.objects.filter(user=user).first()
        if merchant is not None:
            return merchant
    return None
