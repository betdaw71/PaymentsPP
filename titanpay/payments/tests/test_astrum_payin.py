from django.test import SimpleTestCase, override_settings

from payments.astrum_client import (
    astrum_map_requisite,
    astrum_payin_webhook_outcome,
)


class AstrumMapRequisiteTest(SimpleTestCase):
    def test_card_from_result(self):
        req = astrum_map_requisite(
            {
                "success": True,
                "result": {
                    "innerId": "deal-1",
                    "requisite": "4400 4301 8283 9016",
                    "methodName": "Kaspi",
                    "firstName": "IVAN",
                    "lastName": "PETROV",
                },
            }
        )
        self.assertEqual(req["card_number"], "4400430182839016")
        self.assertEqual(req["bank"], "Kaspi")
        self.assertEqual(req["owner"], "IVAN PETROV")

    def test_phone_requisite(self):
        req = astrum_map_requisite({"result": {"requisite": "+77001234567", "methodName": "SBP"}})
        self.assertEqual(req["phone"], "+77001234567")
        self.assertEqual(req["bank"], "SBP")

    def test_empty_without_requisite(self):
        self.assertEqual(astrum_map_requisite({"success": True, "result": {}}), {})


class AstrumPayinWebhookOutcomeTest(SimpleTestCase):
    def test_success_statuses(self):
        for st in ("auto_success", "hand_success", "corrected"):
            self.assertEqual(astrum_payin_webhook_outcome({"status": st}), "success")

    def test_fail_statuses(self):
        for st in ("auto_decline", "chargeback"):
            self.assertEqual(astrum_payin_webhook_outcome({"status": st}), "fail")

    def test_nested_result_and_ignore(self):
        self.assertEqual(
            astrum_payin_webhook_outcome({"result": {"status": "auto_success"}}),
            "success",
        )
        self.assertIsNone(astrum_payin_webhook_outcome({"status": "waiting"}))


@override_settings(ASTRUM_TRADER_USERNAME="astrum_kzt")
class AstrumShareAliasTest(SimpleTestCase):
    def test_asterisk_alias_in_share_map(self):
        from payments.psp_payin import parse_routing_share_map

        parsed = parse_routing_share_map({"asterisk": 30, "gipay1": 70})
        self.assertEqual(str(parsed["astrum_kzt"]), "30")
        self.assertEqual(str(parsed["gipay1"]), "70")


@override_settings(
    ASTRUM_TRADER_USERNAME="astrum_kzt",
    ASTRUM_LOCAL_TRADER_USERNAME="astrum_local_kzt",
    ASTRUM_LOCAL_MERCHANTS="pandapay_local_kzt,pandapay_kz_local",
    PAYIN_C2C_KZT_AS_C2CKZT_MERCHANTS="pandapay",
)
class AstrumLocalMerchantGateTest(SimpleTestCase):
    def test_local_cabinet_is_not_visible_to_other_merchants(self):
        from types import SimpleNamespace

        from payments.astrum_client import astrum_trader_allowed_for_merchant

        local = SimpleNamespace(user=SimpleNamespace(username="astrum_local_kzt"))
        transgran = SimpleNamespace(user=SimpleNamespace(username="astrum_kzt"))
        panda = SimpleNamespace(user=SimpleNamespace(username="pandapay_local_kzt"))
        aggrepay = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        self.assertTrue(astrum_trader_allowed_for_merchant(local, panda))
        self.assertFalse(astrum_trader_allowed_for_merchant(local, aggrepay))
        self.assertFalse(astrum_trader_allowed_for_merchant(local, None))
        self.assertTrue(astrum_trader_allowed_for_merchant(transgran, aggrepay))

    def test_local_cabinet_opens_for_any_local_kzt_method_except_pandapay_transgran(self):
        from types import SimpleNamespace

        from payments.astrum_client import astrum_trader_allowed_for_merchant

        local = SimpleNamespace(user=SimpleNamespace(username="astrum_local_kzt"))
        aggrepay = SimpleNamespace(user=SimpleNamespace(username="aggrepay"))
        pandapay = SimpleNamespace(user=SimpleNamespace(username="pandapay"))
        local_merchant = SimpleNamespace(user=SimpleNamespace(username="pandapay_kz_local"))
        c2c_kzt = SimpleNamespace(name="C2C", currency=SimpleNamespace(symbol="KZT"))
        phone_kzt = SimpleNamespace(name="PHONEKZT", currency=SimpleNamespace(symbol="KZT"))
        c2ckzt = SimpleNamespace(name="C2CKZT", currency=SimpleNamespace(symbol="KZT"))
        c2c_rub = SimpleNamespace(name="C2C", currency=SimpleNamespace(symbol="RUB"))
        self.assertTrue(
            astrum_trader_allowed_for_merchant(local, local_merchant, payment_system=c2c_kzt)
        )
        self.assertTrue(
            astrum_trader_allowed_for_merchant(local, aggrepay, payment_system=c2c_kzt)
        )
        self.assertTrue(
            astrum_trader_allowed_for_merchant(local, aggrepay, payment_system=phone_kzt)
        )
        self.assertFalse(
            astrum_trader_allowed_for_merchant(local, aggrepay, payment_system=c2ckzt)
        )
        self.assertFalse(
            astrum_trader_allowed_for_merchant(local, aggrepay, payment_system=c2c_rub)
        )
        self.assertFalse(
            astrum_trader_allowed_for_merchant(local, pandapay, payment_system=c2c_kzt)
        )


@override_settings(
    ASTRUM_LOCAL_TRADER_USERNAME="astrum_local_kzt",
    ASTRUM_LOCAL_METHOD_TYPE_ID="5",
    ASTRUM_LOCAL_METHOD_NAME_ID="11",
    ASTRUM_LOCAL_PHONE_METHOD_TYPE_ID="6",
    ASTRUM_LOCAL_PHONE_METHOD_NAME_ID="12",
)
class AstrumLocalMethodSelectionTest(SimpleTestCase):
    def test_phonekzt_uses_phone_method_ids(self):
        from types import SimpleNamespace

        from payments.astrum_client import _astrum_payin_method_ids, profile_for_username

        profile = profile_for_username("astrum_local_kzt")
        phonekzt = SimpleNamespace(name="PHONEKZT")
        self.assertEqual(_astrum_payin_method_ids(phonekzt, profile), (6, 12))

    def test_c2c_keeps_default_local_method_ids(self):
        from types import SimpleNamespace

        from payments.astrum_client import _astrum_payin_method_ids, profile_for_username

        profile = profile_for_username("astrum_local_kzt")
        c2c = SimpleNamespace(name="C2C")
        self.assertEqual(_astrum_payin_method_ids(c2c, profile), (5, 11))
