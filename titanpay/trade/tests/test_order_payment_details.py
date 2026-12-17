"""Список заявок не должен падать на новой PS (PSB / NSPKQR / любая следующая)."""
from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from trade.serializers import generic_order_payment_details, payment_details_payload_for_order


def _detail(**kwargs):
    defaults = {
        "card_number": None,
        "phone": None,
        "deposit_number": "",
        "qr_payload": None,
        "bank_name": None,
        "group": SimpleNamespace(owner="Ivan"),
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class OrderPaymentDetailsUnknownPsTests(SimpleTestCase):
    def test_generic_keeps_filled_fields(self):
        pd = _detail(
            card_number="4111111111111111",
            phone="+992900000000",
            qr_payload="https://qr.nspk.ru/abc",
            bank_name="Vasl Bank",
        )
        data = generic_order_payment_details(pd)
        self.assertEqual(data["card_number"], "4111111111111111")
        self.assertEqual(data["phone"], "+992900000000")
        self.assertEqual(data["qr_payload"], "https://qr.nspk.ru/abc")
        self.assertEqual(data["bank_name"], "Vasl Bank")
        self.assertEqual(data["owner"], "Ivan")
        self.assertNotIn("deposit_number", data)

    def test_unknown_ps_does_not_raise_not_supported(self):
        pd = _detail(card_number="5555555555554444", phone="+79990000000")
        try:
            data = payment_details_payload_for_order(pd, "SOME_NEW_PS")
        except ValidationError as exc:
            self.fail(f"orders list raised ValidationError: {exc}")
        self.assertEqual(data.get("card_number"), "5555555555554444")
        self.assertEqual(data.get("phone"), "+79990000000")
        self.assertEqual(data.get("owner"), "Ivan")

    def test_none_details_are_empty(self):
        self.assertEqual(payment_details_payload_for_order(None, "PSB"), {})
        self.assertEqual(generic_order_payment_details(None), {})
