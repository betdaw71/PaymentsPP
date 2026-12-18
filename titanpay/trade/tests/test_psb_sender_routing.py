from django.test import SimpleTestCase, TestCase, override_settings

from basics.models import Currency, PaymentSystem
from trade.routing.ps_names import routing_payment_systems, transgran_ps_names


class TransgranSenderNamesTest(SimpleTestCase):
    @override_settings(TRANSGRAN_PS_NAMES="MTS,VTB,SberBank,TBank,Ozon,PSB")
    def test_uralsib_and_gazprom_stay_in_transgran_when_env_is_old(self):
        names = transgran_ps_names()
        self.assertIn("PSB", names)
        self.assertIn("Uralsib", names)
        self.assertIn("Gazprombank", names)


@override_settings(PSB_BANK_PS_NAMES="Vasl Bank,Dushanbe City Bank")
class PsbSenderRoutingTest(TestCase):
    def setUp(self):
        self.rub = Currency.objects.create(name="Ruble", symbol="RUB")
        fields = {"required_fields": {}, "currency": self.rub}
        self.uralsib = PaymentSystem.objects.create(name="Uralsib", **fields)
        self.gazprom = PaymentSystem.objects.create(name="Gazprombank", **fields)
        self.vasl = PaymentSystem.objects.create(name="Vasl Bank", **fields)
        self.dushanbe = PaymentSystem.objects.create(name="Dushanbe City Bank", **fields)

    def test_uralsib_routes_to_tajik_psb_banks(self):
        names = {ps.name for ps in routing_payment_systems(self.uralsib)}
        self.assertEqual(names, {"Uralsib", "Vasl Bank", "Dushanbe City Bank"})

    def test_gazprom_routes_to_tajik_psb_banks(self):
        names = {ps.name for ps in routing_payment_systems(self.gazprom)}
        self.assertEqual(names, {"Gazprombank", "Vasl Bank", "Dushanbe City Bank"})
