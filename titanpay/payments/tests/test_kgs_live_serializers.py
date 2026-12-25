"""Живые Melbet KGS реквизиты: phone для PHONE, QR payload для QRKGS, card для C2CKGS."""
from django.test import SimpleTestCase

from payments.serializers import (
    PaymentDetailsCardSerializer,
    PaymentDetailsGenericSerializer,
    PaymentDetailsPsbSerializer,
    PaymentDetailsQrKgsSerializer,
    PaymentDetailsSberPaySerializer,
    get_in_ps_serializer,
)


class MelbetKgsLiveSerializerTest(SimpleTestCase):
    def test_phone_uses_phone_serializer(self):
        self.assertIs(get_in_ps_serializer("PHONEKGS"), PaymentDetailsSberPaySerializer)
        self.assertIs(get_in_ps_serializer("phonekgs"), PaymentDetailsSberPaySerializer)
        self.assertIs(get_in_ps_serializer("PHONEKZT"), PaymentDetailsSberPaySerializer)

    def test_qrkgs_uses_qr_serializer(self):
        self.assertIs(get_in_ps_serializer("QRKGS"), PaymentDetailsQrKgsSerializer)

    def test_c2ckgs_uses_card_serializer(self):
        self.assertIs(get_in_ps_serializer("C2CKGS"), PaymentDetailsCardSerializer)

    def test_psb_and_nspk_have_serializers(self):
        self.assertIs(get_in_ps_serializer("PSB"), PaymentDetailsPsbSerializer)
        self.assertIs(get_in_ps_serializer("NSPKQR"), PaymentDetailsQrKgsSerializer)

    def test_unknown_ps_falls_back_to_generic(self):
        self.assertIs(get_in_ps_serializer("BRAND_NEW_PS"), PaymentDetailsGenericSerializer)
        self.assertIs(get_in_ps_serializer(""), PaymentDetailsGenericSerializer)
