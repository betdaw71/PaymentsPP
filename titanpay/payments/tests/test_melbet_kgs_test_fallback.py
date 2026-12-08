from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from merchant.kzt_settlement import (
    is_melbet_kgs_test_trader_username,
    uses_melbet_kgs_test_requisites,
)


def _merchant(username):
    return SimpleNamespace(user=SimpleNamespace(username=username))


def _ps(name):
    return SimpleNamespace(name=name)


@override_settings(
    MELBET_KZT_USERNAMES="melbet,melbet_test",
    MELBET_KGS_PS_NAMES="QRKGS,C2CKGS,PHONEKGS",
    MELBET_KGS_TEST_TRADER_USERNAME="melbet_kgs_test",
)
class MelbetKgsTestRequisiteGateTests(SimpleTestCase):
    def test_both_melbet_merchants_on_local_kgs(self):
        for username in ("melbet", "melbet_test"):
            for ps_name in ("C2CKGS", "PHONEKGS", "QRKGS"):
                self.assertTrue(
                    uses_melbet_kgs_test_requisites(_merchant(username), _ps(ps_name)),
                    f"{username} {ps_name}",
                )

    def test_other_merchant_and_other_methods_stay_off(self):
        self.assertFalse(uses_melbet_kgs_test_requisites(_merchant("aggrepay"), _ps("C2CKGS")))
        self.assertFalse(uses_melbet_kgs_test_requisites(_merchant("melbet"), _ps("C2CKZT")))
        self.assertFalse(uses_melbet_kgs_test_requisites(_merchant("melbet"), _ps("PHONEKZT")))
        self.assertFalse(uses_melbet_kgs_test_requisites(None, _ps("QRKGS")))

    def test_empty_username_disables_the_gate(self):
        with override_settings(MELBET_KGS_TEST_TRADER_USERNAME=""):
            self.assertFalse(uses_melbet_kgs_test_requisites(_merchant("melbet_test"), _ps("QRKGS")))
            self.assertFalse(is_melbet_kgs_test_trader_username("melbet_kgs_test"))

    def test_username_match(self):
        self.assertTrue(is_melbet_kgs_test_trader_username("melbet_kgs_test"))
        self.assertFalse(is_melbet_kgs_test_trader_username("prisma1"))
        self.assertFalse(is_melbet_kgs_test_trader_username("melbet_c2ckzt_test"))
