"""Мерчант PSB должен видеть банк группы, даже если bank_name у реквизита пустой."""
from django.test import SimpleTestCase

from payments.serializers import PaymentDetailsPsbSerializer
from payments.utils import translate_bank


class _PS:
    def __init__(self, name):
        self.name = name


class _Group:
    def __init__(self, ps_name, owner):
        self.payment_system = _PS(ps_name)
        self.owner = owner


class _Detail:
    def __init__(self, *, phone, owner, bank_name, group_ps):
        self.card_number = ""
        self.phone = phone
        self.bank_name = bank_name
        self.group = _Group(group_ps, owner)


class PsbMerchantBankTests(SimpleTestCase):
    def test_translate_bank_keeps_tajik_group_names(self):
        self.assertEqual(translate_bank("Vasl Bank"), "Vasl Bank")
        self.assertEqual(translate_bank("Dushanbe City Bank"), "Dushanbe City Bank")
        self.assertIsNone(translate_bank("PSB"))

    def test_empty_bank_name_falls_back_to_vasl_group(self):
        detail = _Detail(
            phone="+992989008613",
            owner="Акбарализода Соҳибҷон",
            bank_name=None,
            group_ps="Vasl Bank",
        )
        data = PaymentDetailsPsbSerializer(detail).data
        self.assertEqual(data["phone"], "+992989008613")
        self.assertEqual(data["owner"], "Акбарализода Соҳибҷон")
        self.assertEqual(data["bank"], "Vasl Bank")

    def test_filled_bank_name_still_wins(self):
        detail = _Detail(
            phone="+992781035522",
            owner="Яхшиева Манзура",
            bank_name="НБКО Васл",
            group_ps="Vasl Bank",
        )
        data = PaymentDetailsPsbSerializer(detail).data
        self.assertEqual(data["bank"], "НБКО Васл")
