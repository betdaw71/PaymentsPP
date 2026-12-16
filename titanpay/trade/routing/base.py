from trade.routing.sber import SberRouting
from trade.routing.sberpay import SberPayRouting
from trade.routing.sbp import SBPRouting
from trade.routing.sberdep import SberDepRouting
from rest_framework.exceptions import ValidationError
from titanpay.settings import (
    C2C_NAME,
    C2CKZT_NAME,
    C2CMMK_NAME,
    C2CTRY_NAME,
    CONCORDED_KBZPAY_PS_NAME,
    CONCORDED_WAVEPAY_PS_NAME,
    GRX_KZT_QR_PS_NAME,
    GRX_OZON_PS_NAME,
    XBET_NSPK_PS_NAME,
    PROTOCOL_C2C_NAME,
    PLUTUS_TEST_PS_NAME,
    SBERDEP_NAME,
    SBERPAY_NAME,
    SBER_NAME,
    SBP_NAME,
    UPI_INTENT_NAME,
)
from trade.routing.ps_names import (
    kzt_c2c_bank_ps_names,
    kzt_c2c_merchant_ps_names,
    melbet_kgs_ps_names,
    psb_bank_ps_names,
    transgran_ps_names,
)

sber = SberRouting()
sberpay = SberPayRouting()
sbp = SBPRouting()
sberdep = SberDepRouting()


def route(payment_system):
    if payment_system.name == SBER_NAME:
        return sber
    elif payment_system.name == SBERPAY_NAME:
        return sberpay
    elif payment_system.name == SBP_NAME:
        return sbp
    elif payment_system.name == SBERDEP_NAME:
        return sberdep
    elif payment_system.name == UPI_INTENT_NAME:
        # FairPay: локальная группа трейдера (fairpay_agg) с «картой» — тот же отбор, что SberRouting
        return sber
    elif payment_system.name in _c2c_style_ps_names():
        # C2C / PSP H2H (в т.ч. MMK KBZPay, WavePay через Concored) + Melbet KGS QR/card/phone
        return sber
    raise ValidationError("There is no routing for this payment system")


def _c2c_style_ps_names():
    names = {
        C2C_NAME,
        C2CKZT_NAME,
        PROTOCOL_C2C_NAME,
        C2CTRY_NAME,
        CONCORDED_KBZPAY_PS_NAME,
        CONCORDED_WAVEPAY_PS_NAME,
        C2CMMK_NAME,
        # C2C / C2CKZT / PHONEKZT — иначе PHONEKZT падает с "There is no routing"
        *kzt_c2c_merchant_ps_names(),
        *kzt_c2c_bank_ps_names(),
        *melbet_kgs_ps_names(),
        *psb_bank_ps_names(),
        GRX_OZON_PS_NAME,
        GRX_KZT_QR_PS_NAME,
        XBET_NSPK_PS_NAME,
        *transgran_ps_names(),
    }
    test_ps = (PLUTUS_TEST_PS_NAME or "").strip()
    if test_ps:
        names.add(test_ps)
    return names