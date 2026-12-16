from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from basics.models import Balance, Currency, Language, PaymentDetailsGroup, Trader, TraderTeam
from basics.serializers import PaymentDetailsGroupShortSerializer
from basics.views import get_pdgroup_creation_data


@override_settings(
    KZT_C2C_BANK_PS_NAMES="Elkard,Kompanion,Mbank,Optima,O bank,Bai-Tushum",
    C2CKZT_NAME="C2CKZT",
    C2C_NAME="C2C",
    TRANSGRAN_PS_NAMES="MTS,VTB,SberBank,TBank,Ozon,PSB",
    PSB_BANK_PS_NAMES="Vasl Bank,Dushanbe City Bank",
)
class PdgroupCreationIncludesKztBanksTest(SimpleTestCase):
    @patch("basics.views.TrafficTypeSerializer")
    @patch("basics.views.CurrencySerializer")
    @patch("basics.views.PaymentSystemSerializer")
    @patch("basics.views.TrafficType.objects.all", return_value=[])
    @patch("basics.views.Currency.objects.all", return_value=[])
    @patch("basics.views.PaymentSystem.objects.filter")
    @patch("basics.permissions.TraderPermission.has_permission", return_value=True)
    def test_filter_includes_sbp_or_kzt_banks(
        self, _perm, ps_filter, _cur, _tt, ser_ps, _ser_cur, _ser_tt
    ):
        qs = MagicMock()
        qs.select_related.return_value = qs
        qs.filter.return_value = qs
        qs.distinct.return_value = qs
        ps_filter.return_value = qs
        ser_ps.return_value = SimpleNamespace(data=[])
        _ser_cur.return_value = SimpleNamespace(data=[])

        user = User(username="pd-create-trader")
        request = APIRequestFactory().get("/base/pdgroup-creation-data/")
        force_authenticate(request, user=user)
        response = get_pdgroup_creation_data(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(ps_filter.called)
        q = ps_filter.call_args[0][0] if ps_filter.call_args[0] else None
        self.assertIsNotNone(q)
        # Flatten Q children to confirm transgran + PSB Tajik banks participate.
        q_text = str(q)
        self.assertIn("PSB", q_text)
        self.assertIn("Vasl Bank", q_text)
        self.assertIn("Dushanbe City Bank", q_text)
        qs.select_related.assert_called()
        qs.distinct.assert_called_once()
        ser_ps.assert_called_once()


class PaymentDetailsGroupNullPsTest(TestCase):
    def test_short_serializer_survives_null_payment_system(self):
        language, _ = Language.objects.get_or_create(name="English")
        currency, _ = Currency.objects.get_or_create(symbol="RUB", defaults={"name": "Russian Ruble"})
        user = User.objects.create(username="pd-null-ps")
        team = TraderTeam.objects.create(name="pd-null-ps", rate_in=9, rate_out=9)
        trader = Trader.objects.create(
            user=user,
            language=language,
            currency=currency,
            team=team,
            balance_usdt=Balance.objects.create(type=0, amount=0),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=0),
        )
        group = PaymentDetailsGroup.objects.create(
            owner="orphan",
            trader=trader,
            currency=currency,
            payment_system=None,
            status=1,
            amount=0,
            in_active=True,
            out_active=False,
        )
        data = PaymentDetailsGroupShortSerializer(group).data
        self.assertEqual(data["payment_system"], "")
        self.assertEqual(data["trader"], "pd-null-ps")
        self.assertEqual(data["currency"], "RUB")
