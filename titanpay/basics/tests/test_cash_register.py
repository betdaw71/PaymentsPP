from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from basics.cash_register import (
    fx_spread,
    iter_cash_wallet_targets,
    kzt_to_usd,
    merchant_fee_to_usd,
    merchant_usdt_net,
    owed_to_trader_names,
    payin_pnl,
    payout_pnl,
    psp_deposit_owed,
    psp_held_usdt,
    snapshot,
    trader_balance_owed,
)
from basics.models import (
    Balance,
    Currency,
    Language,
    PaymentSystem,
    PlatformExpense,
    TeamLead,
    Trader,
    TraderTeam,
    TrafficType,
)
from merchant.models import Agent, Merchant, MerchantSolution
from trade.models import InOrder, InOrderStatus, OutOrder, OutOrderStatus


class WalletBalanceReadTest(SimpleTestCase):
    def test_empty_account_snapshot_falls_back_to_usdt_balance_of(self):
        from basics import cash_register

        cash_register._WALLET_CACHE.clear()
        account = type("Resp", (), {})()
        account.status_code = 200
        account.raise_for_status = lambda: None
        account.json = lambda: {"data": [], "success": True}
        contract = type("Resp", (), {})()
        contract.status_code = 200
        contract.raise_for_status = lambda: None
        # 722 USDT = 722000000 = 0x2b08d880
        contract.json = lambda: {"constant_result": ["0" * 56 + "2b08d880"], "result": {"result": True}}

        with patch("requests.get", return_value=account), patch("requests.post", return_value=contract) as post:
            amount, address = cash_register.fetch_platform_wallet_usdt("TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV")
        self.assertEqual(address, "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV")
        self.assertEqual(amount, Decimal("722.00"))
        self.assertEqual(post.call_args.kwargs["json"]["function_selector"], "balanceOf(address)")
        cash_register._WALLET_CACHE.clear()


class CashRegisterMathTest(SimpleTestCase):
    def test_default_owed_traders_include_resdfe1(self):
        names = owed_to_trader_names()
        self.assertIn("resdfe", names)
        self.assertIn("resdfe1", names)
        self.assertIn("mnotka", names)

    def test_fx_spread_uses_psp_usd(self):
        self.assertEqual(fx_spread("100.00", "102.00"), Decimal("2.00"))

    def test_missing_psp_usd_is_zero_spread(self):
        self.assertEqual(fx_spread("100.00", "0"), Decimal("0.00"))

    def test_payin_pnl(self):
        # MDR 7 + FX 2 - PSP 5.7 - agent 0.20
        self.assertEqual(
            payin_pnl(
                merchant_fee="7.00",
                trader_fee="5.70",
                agent_fee="0.20",
                usd_amount="100.00",
                psp_usd_amount="102.00",
            ),
            Decimal("3.10"),
        )

    def test_payout_pnl(self):
        self.assertEqual(payout_pnl(merchant_fee="8.00", trader_fee="6.50"), Decimal("1.50"))

    def test_mostbet_net_is_available_minus_rolling(self):
        self.assertEqual(merchant_usdt_net("6320.71", "0.01", "5000.00"), Decimal("1320.72"))

    def test_kzt_to_usd_uses_c2ckzt_rate(self):
        self.assertEqual(kzt_to_usd("105000", rate="525"), Decimal("200.00"))

    def test_psp_negative_counts_as_held(self):
        self.assertEqual(psp_held_usdt("-200.00"), Decimal("200.00"))
        self.assertEqual(psp_held_usdt("985220.69"), Decimal("985220.69"))

    def test_psp_deposit_owed_is_unused_prepaid(self):
        self.assertEqual(psp_deposit_owed("12000", "4146.93"), Decimal("4146.93"))
        self.assertEqual(psp_deposit_owed("12000", "-200"), Decimal("0.00"))
        self.assertEqual(psp_deposit_owed("0", "3903.25"), Decimal("3903.25"))
        self.assertEqual(psp_deposit_owed("0", "-200"), Decimal("0.00"))

    def test_trader_balance_owed_only_positive(self):
        self.assertEqual(trader_balance_owed("100", "25"), Decimal("125.00"))
        self.assertEqual(trader_balance_owed("-10", "0"), Decimal("0.00"))

    def test_melbet_merchant_fee_kzt_to_usd(self):
        # 2% of 10000 KZT at ~500 rate → fee 200 KZT ≈ 0.40 USDT on 40 USD
        self.assertEqual(
            merchant_fee_to_usd("200", "10000", "40", fiat_settlement=True),
            Decimal("0.80"),
        )
        self.assertEqual(
            merchant_fee_to_usd("7.00", "10000", "40", fiat_settlement=False),
            Decimal("7.00"),
        )

    def test_payout_pnl_with_fiat_trader_fee_converted(self):
        # Melbet KGS test: MDR 150 KGS → ~1.72 USDT; trader 125 KGS → ~1.44 USDT
        mdr = merchant_fee_to_usd("150", "5000", "57.47", fiat_settlement=True)
        tf = merchant_fee_to_usd("125", "5000", "57.47", fiat_settlement=True)
        self.assertEqual(mdr, Decimal("1.72"))
        self.assertEqual(tf, Decimal("1.44"))
        self.assertEqual(payout_pnl(merchant_fee=mdr, trader_fee=tf), Decimal("0.28"))
        # Old bug: subtract 125 as USDT → day ≈ −123
        self.assertEqual(payout_pnl(merchant_fee=mdr, trader_fee="125"), Decimal("-123.28"))


@override_settings(
    CASH_REGISTER_TRC20_WALLET="TEPKpVsAUyrkLx38ueFzSQP1HXGX8XK1Tt",
    CASH_REGISTER_EXTRA_WALLETS="TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d",
    CASH_REGISTER_INCLUDE_TRADER_WALLETS="0",
)
class OwnerWalletAssetTest(SimpleTestCase):
    def test_owner_wallet_is_included_once(self):
        targets = iter_cash_wallet_targets()
        addresses = [address for address, _label in targets]
        self.assertEqual(addresses[0], "TEPKpVsAUyrkLx38ueFzSQP1HXGX8XK1Tt")
        self.assertIn("TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d", addresses)
        self.assertEqual(addresses.count("TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"), 1)
        self.assertEqual(dict(targets)["TS5uJhkh8VoSw1gWCWy2o7s6a3bKapK97d"], "owner_wallet")
        self.assertNotIn("TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV", addresses)


@override_settings(CASH_REGISTER_PARTNER_WALLETS="TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV")
class PartnerWalletAssetTest(SimpleTestCase):
    def test_partner_wallet_balance_is_fetched_for_partner_cash(self):
        from basics.cash_register import fetch_cash_wallets_usdt

        with patch(
            "basics.cash_register.iter_cash_wallet_targets",
            return_value=[],
        ), patch(
            "basics.cash_register.fetch_platform_wallet_usdt",
            return_value=(Decimal("15.50"), "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV"),
        ) as fetch:
            total, rows = fetch_cash_wallets_usdt(trader_team_ids=[], include_partner_wallets=True)
        self.assertEqual(total, Decimal("15.50"))
        self.assertEqual(rows[0]["address"], "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV")
        self.assertEqual(rows[0]["available"], "15.50")
        fetch.assert_called_once_with("TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV")

        with patch(
            "basics.cash_register.iter_cash_wallet_targets",
            return_value=[],
        ), patch(
            "basics.cash_register.fetch_platform_wallet_usdt",
            return_value=(Decimal("15.50"), "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV"),
        ) as fetch_head:
            total, rows = fetch_cash_wallets_usdt()
        self.assertEqual(total, Decimal("0"))
        self.assertEqual(rows, [])
        fetch_head.assert_not_called()


@override_settings(
    CASH_REGISTER_INCLUDE_TRADER_WALLETS="0",
    CASH_REGISTER_PARTNER_WALLETS="TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV",
    CASH_REGISTER_PARTNER_INVESTMENTS="partner55:1000,partner77:500",
    CASH_REGISTER_PARTNER2_WALLETS="TPFkg7Vbjhj9mwCJJ2D6pEUwma21F4TxmP",
    CASH_REGISTER_PARTNER2_INVESTMENTS="partner12:700,partner34:200",
)
class SecondPartnerCashProfileTest(TestCase):
    def _wallet(self, address):
        balances = {
            "TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV": Decimal("11.00"),
            "TPFkg7Vbjhj9mwCJJ2D6pEUwma21F4TxmP": Decimal("22.00"),
        }
        return balances.get(address, Decimal("0")), address

    def test_smart_admin_keeps_own_wallet_and_investments(self):
        with patch("basics.cash_register.fetch_platform_wallet_usdt", side_effect=self._wallet):
            data = snapshot(team_ids=[], merchant_ids=[], partner_username="smart_admin")
        self.assertEqual(
            [row["address"] for row in data["assets"]["wallets"]],
            ["TTUdWbvNYUzYxZKa6WPBobxsMBZCG9QgRV"],
        )
        self.assertEqual(data["assets"]["wallet_total"], "11.00")
        self.assertEqual(
            [(row["username"], row["available"]) for row in data["assets"]["investments"]],
            [("partner55", "1000.00"), ("partner77", "500.00")],
        )

    def test_second_cabinet_reads_own_wallet_and_investments(self):
        with patch("basics.cash_register.fetch_platform_wallet_usdt", side_effect=self._wallet):
            data = snapshot(team_ids=[], merchant_ids=[], partner_username="other_partner")
        self.assertEqual(
            [row["address"] for row in data["assets"]["wallets"]],
            ["TPFkg7Vbjhj9mwCJJ2D6pEUwma21F4TxmP"],
        )
        self.assertEqual(data["assets"]["wallet_total"], "22.00")
        self.assertEqual(
            [(row["username"], row["available"]) for row in data["assets"]["investments"]],
            [("partner12", "700.00"), ("partner34", "200.00")],
        )
        self.assertEqual(data["assets"]["investments_total"], "900.00")
        self.assertNotIn("partner55", data["memo"]["note"])


@override_settings(PAYPLAT_TRADER_USERNAME="payplat1")
@patch("basics.cash_register.fetch_platform_wallet_usdt", return_value=(Decimal("0"), "TEPKpVsAUyrkLx38ueFzSQP1HXGX8XK1Tt"))
class CashRegisterSnapshotTest(TestCase):
    def setUp(self):
        Language.objects.create(name="Russian")
        kzt = Currency.objects.create(name="Tenge CR", symbol="KZTCR")
        self.ps = PaymentSystem.objects.create(
            name="C2CKZT",
            currency=kzt,
            required_fields={},
            usdt_exchange_rate=Decimal("500"),
        )
        traffic = TrafficType.objects.create(name="Standard CR")
        team = TraderTeam.objects.create(name="psp-cr")
        psp_user = User.objects.create_user(username="payplat1", password="x")
        Trader.objects.create(
            user=psp_user,
            team=team,
            currency=kzt,
            credit_limit=Decimal("50000"),
            working_deposit=Decimal("12000"),
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("-200.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        gipay_user = User.objects.create_user(username="gipay1", password="x")
        Trader.objects.create(
            user=gipay_user,
            team=team,
            currency=kzt,
            credit_limit=Decimal("50000"),
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("-150.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        own_user = User.objects.create_user(username="trader_own", password="x")
        Trader.objects.create(
            user=own_user,
            team=team,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("50.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        merchant_user = User.objects.create_user(username="pandapay", password="x")
        self.merchant = Merchant.objects.create(
            user=merchant_user,
            balance=Balance.objects.create(type=0, amount=Decimal("80.00")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("20.00")),
            rolling_reserve=Decimal("2217.00"),
        )
        self.solution = MerchantSolution.objects.create(
            merchant=self.merchant,
            payment_system=self.ps,
            traffic=traffic,
            mdr_in=Decimal("7.00"),
        )
        agent_user = User.objects.create_user(username="L_payments", password="x")
        Agent.objects.create(
            user=agent_user,
            balance=Balance.objects.create(type=0, amount=Decimal("5.00")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        tl_user = User.objects.create_user(username="tl1", password="x")
        TeamLead.objects.create(
            user=tl_user,
            balance=Balance.objects.create(type=0, amount=Decimal("3.00")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        completed_in = InOrderStatus.objects.create(name="Completed")
        completed_out = OutOrderStatus.objects.create(name="Completed")
        now = timezone.now()
        InOrder.objects.create(
            status=completed_in,
            amount=Decimal("50000.00"),
            usd_amount=Decimal("100.00"),
            psp_usd_amount=Decimal("102.00"),
            solution=self.solution,
            merchant_fee=Decimal("7.00"),
            trader_fee=Decimal("5.70"),
            agent_fee=Decimal("0.20"),
            completion_date=now,
            arbitrage_comment="",
            pic="https://example.com/in",
        )
        OutOrder.objects.create(
            status=completed_out,
            amount=Decimal("1000.00"),
            usd_amount=Decimal("2.00"),
            solution=self.solution,
            merchant_fee=Decimal("0.16"),
            trader_fee=Decimal("0.10"),
            completion_date=now,
            pic="https://example.com/out",
        )
        PlatformExpense.objects.create(amount=Decimal("1.00"), comment="hosting", source="telegram")

    def test_cash_is_assets_minus_liabilities(self, _wallet):
        data = snapshot()
        # gipay -150 = 150 предоплата нам; payplat в минусе — депозит съеден
        # pandapay 80+20 без rolling; свой трейдер и mostbet не в кассе
        self.assertEqual(data["assets"]["psp_total"], "150.00")
        self.assertEqual(data["assets"]["traders_total"], "0.00")
        self.assertEqual(data["liabilities"]["merchants_total"], "100.00")
        self.assertEqual(data["liabilities"]["psp_deposits_total"], "0.00")
        self.assertEqual(data["liabilities"]["agents_total"], "5.00")
        self.assertEqual(data["liabilities"]["teamleads_total"], "3.00")
        self.assertEqual(data["cash"], "42.00")
        self.assertEqual(data["memo"]["rolling_reserve"], "2217.00")
        self.assertEqual(data["memo"]["working_deposit"], "12000.00")

    def test_prochub_remaining_lk_is_liability(self, _wallet):
        from basics.models import Trader

        team = TraderTeam.objects.get(name="psp-cr")
        kzt = Currency.objects.get(symbol="KZTCR")
        user = User.objects.create_user(username="prochub1", password="x")
        Trader.objects.create(
            user=user,
            team=team,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("500.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        data = snapshot()
        row = next(item for item in data["liabilities"]["psp_deposits"] if item["username"] == "prochub1")
        self.assertEqual(row["net"], "500.00")
        self.assertEqual(data["liabilities"]["psp_deposits_total"], "500.00")

    @override_settings(CASH_REGISTER_OWED_TO_TRADERS="resdfe,resdfe1")
    def test_owed_live_trader_balance_and_insurance(self, _wallet):
        kzt = Currency.objects.get(symbol="KZTCR")
        team = TraderTeam.objects.create(name="resdfe-cr", insurance_deposit=Decimal("1000.00"))
        user = User.objects.create_user(username="resdfe", password="x")
        Trader.objects.create(
            user=user,
            team=team,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("200.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("50.00")),
        )
        team1 = TraderTeam.objects.create(name="resdfe1-cr", insurance_deposit=Decimal("0"))
        user1 = User.objects.create_user(username="resdfe1", password="x")
        Trader.objects.create(
            user=user1,
            team=team1,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=Decimal("80.00")),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        data = snapshot()
        row = next(item for item in data["liabilities"]["traders_owed"] if item["username"] == "resdfe")
        self.assertEqual(row["balance_owed"], "250.00")
        self.assertEqual(row["insurance_owed"], "1000.00")
        self.assertEqual(row["net"], "1250.00")
        row1 = next(item for item in data["liabilities"]["traders_owed"] if item["username"] == "resdfe1")
        self.assertEqual(row1["balance_owed"], "80.00")
        self.assertEqual(row1["net"], "80.00")
        self.assertEqual(data["liabilities"]["traders_owed_total"], "1330.00")
        self.assertEqual(data["liabilities"]["insurance_deposits_total"], "1000.00")
        # cash was 42 without traders → 42 - 1330
        self.assertEqual(data["cash"], "-1288.00")

    def test_payplat_prepaid_liability_is_remaining_lk(self, _wallet):
        from basics.models import Trader

        trader = Trader.objects.get(user__username="payplat1")
        trader.balance_usdt.amount = Decimal("4146.93")
        trader.balance_usdt.save(update_fields=["amount"])
        data = snapshot()
        row = next(item for item in data["liabilities"]["psp_deposits"] if item["username"] == "payplat1")
        self.assertEqual(row["available"], "4146.93")
        self.assertEqual(row["working_deposit"], "12000.00")
        self.assertEqual(row["net"], "4146.93")
        self.assertEqual(data["liabilities"]["psp_deposits_total"], "4146.93")
        self.assertEqual(data["assets"]["psp_total"], "0.00")

    def test_mostbet_liability_is_balance_minus_rolling(self, _wallet):
        user = User.objects.create_user(username="mostbet", password="x")
        Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("6892.55")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0.01")),
            rolling_reserve=Decimal("5000.00"),
        )
        data = snapshot()
        row = next(item for item in data["liabilities"]["merchants"] if item["username"] == "mostbet")
        self.assertEqual(row["net"], "1892.56")
        self.assertEqual(row["rolling_reserve"], "5000.00")
        self.assertEqual(data["liabilities"]["merchants_total"], "1992.56")

    def test_mostbet_rolling_held_is_receivable_after_settle(self, _wallet):
        """После сетла available < rolling → Mostbet держит наш rolling (актив)."""
        user = User.objects.create_user(username="mostbet", password="x")
        Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
            rolling_reserve=Decimal("5000.00"),
        )
        data = snapshot()
        names = [item["username"] for item in data["liabilities"]["merchants"]]
        self.assertNotIn("mostbet", names)
        row = next(item for item in data["assets"]["receivables"] if item["username"] == "mostbet")
        self.assertEqual(row["net"], "5000.00")
        self.assertEqual(row["note"], "mostbet_holds_our_rolling")
        self.assertEqual(data["assets"]["receivables_total"], "5000.00")
        self.assertIn("platform_aggregator", data["memo"])

    @override_settings(MELBET_KZT_USERNAMES="melbet,melbet_test", PAYPLAT_TRADER_USERNAME="payplat1")
    def test_melbet_negative_kzt_is_receivable(self, _wallet):
        user = User.objects.create_user(username="melbet", password="x")
        Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
            balance_kzt=Balance.objects.create(type=0, amount=Decimal("-105000.00")),
            frozen_balance_kzt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        data = snapshot()
        self.assertEqual(data["kzt_usdt_rate"], "500.00")
        row = next(item for item in data["assets"]["receivables"] if item["username"] == "melbet")
        self.assertEqual(row["kzt"], "-105000.00")
        self.assertEqual(row["available"], "210.00")
        self.assertEqual(data["assets"]["receivables_total"], "210.00")
        names = [item["username"] for item in data["liabilities"]["merchants"]]
        self.assertNotIn("melbet", names)
        self.assertEqual(data["liabilities"]["merchants_total"], "100.00")

    @override_settings(MELBET_KZT_USERNAMES="melbet,melbet_test", PAYPLAT_TRADER_USERNAME="payplat1")
    def test_melbet_positive_kzt_is_not_our_debt(self, _wallet):
        user = User.objects.create_user(username="melbet", password="x")
        Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
            balance_kzt=Balance.objects.create(type=0, amount=Decimal("105000.00")),
            frozen_balance_kzt=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        data = snapshot()
        names = [item["username"] for item in data["liabilities"]["merchants"]]
        self.assertNotIn("melbet", names)
        recv_names = [item["username"] for item in data["assets"]["receivables"]]
        self.assertNotIn("melbet", recv_names)
        self.assertEqual(data["liabilities"]["merchants_total"], "100.00")

    def test_day_pnl_includes_fx_and_expense(self, _wallet):
        data = snapshot()
        day = data["pnl"]["day"]
        # 7 + 2 + 0.16 - 5.70 - 0.10 - 0.20 - 1.00 = 2.16
        self.assertEqual(day["orders_in"], 1)
        self.assertEqual(day["orders_out"], 1)
        self.assertEqual(day["payin_mdr"], "7.00")
        self.assertEqual(day["payin_fx"], "2.00")
        self.assertEqual(day["payout_mdr"], "0.16")
        self.assertEqual(day["trader_fee"], "5.80")
        self.assertEqual(day["agent_fee"], "0.20")
        self.assertEqual(day["expenses"], "1.00")
        self.assertEqual(day["net"], "2.16")

    @override_settings(MELBET_KZT_USERNAMES="melbet,melbet_test", MELBET_KZT_PS_NAMES="C2CKZT,PHONEKZT")
    def test_day_pnl_converts_melbet_kzt_merchant_fee(self, _wallet):
        from basics.models import Currency, PaymentSystem
        from trade.models import InOrder, InOrderStatus

        kzt = Currency.objects.get(symbol="KZTCR")
        ps = PaymentSystem.objects.create(name="C2CKZT", currency=kzt, usdt_exchange_rate=Decimal("500"))
        traffic = TrafficType.objects.get(name="primary-cr")
        user = User.objects.create_user(username="melbet", password="x")
        merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=ps,
            traffic=traffic,
            mdr_in=Decimal("7.50"),
        )
        completed = InOrderStatus.objects.get(name="Completed")
        # 7.5% of 10000 KZT = 750 KZT fee; at 20 USD → fee_usd = 1.50
        InOrder.objects.create(
            status=completed,
            amount=Decimal("10000.00"),
            usd_amount=Decimal("20.00"),
            psp_usd_amount=Decimal("20.00"),
            solution=solution,
            merchant_fee=Decimal("750.00"),
            trader_fee=Decimal("1.00"),
            agent_fee=Decimal("0.04"),
            completion_date=timezone.now(),
            arbitrage_comment="",
            pic="https://example.com/melbet",
        )
        day = snapshot()["pnl"]["day"]
        # previous pandapay 7.00 + melbet 1.50 = 8.50
        self.assertEqual(day["payin_mdr"], "8.50")
        # net was 2.16; +1.50 MDR -1.00 trader -0.04 agent = +0.46 → 2.62
        self.assertEqual(day["net"], "2.62")
        self.assertEqual(day["melbet_rate_gap"], "0.00")

    @override_settings(MELBET_KZT_USERNAMES="melbet,melbet_test", MELBET_KZT_PS_NAMES="C2CKZT,PHONEKZT")
    def test_day_pnl_subtracts_melbet_topup_rate(self, _wallet):
        from basics.models import Currency, PaymentSystem
        from trade.models import InOrder, InOrderStatus, Transaction

        kzt = Currency.objects.get(symbol="KZTCR")
        ps = PaymentSystem.objects.create(name="C2CKZT", currency=kzt, usdt_exchange_rate=Decimal("500"))
        traffic = TrafficType.objects.get(name="Standard CR")
        user = User.objects.create_user(username="melbet", password="x")
        merchant = Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=Decimal("0")),
            frozen_balance=Balance.objects.create(type=1, amount=Decimal("0")),
        )
        solution = MerchantSolution.objects.create(
            merchant=merchant,
            payment_system=ps,
            traffic=traffic,
            mdr_in=Decimal("7.50"),
        )
        Transaction.objects.create(
            comment="Manual crypto prepaid 2000 USDT @ 480 = 960000.00 KZT",
            value=Decimal("960000.00"),
            creation_date=timezone.now() - timedelta(hours=1),
        )
        InOrder.objects.create(
            status=InOrderStatus.objects.get(name="Completed"),
            amount=Decimal("10000.00"),
            usd_amount=Decimal("20.00"),
            merchant_rate=Decimal("500"),
            psp_usd_amount=Decimal("20.00"),
            solution=solution,
            merchant_fee=Decimal("750.00"),
            trader_fee=Decimal("0"),
            agent_fee=Decimal("0"),
            completion_date=timezone.now(),
            arbitrage_comment="",
            pic="https://example.com/melbet-rate",
        )
        day = snapshot()["pnl"]["day"]
        # credit 9250 KZT: buy 9250/480 − order 9250/500 = 0.77
        self.assertEqual(day["melbet_rate_gap"], "0.77")
        # base day net 2.16 + melbet MDR 1.50 − gap 0.77
        self.assertEqual(day["net"], "2.89")


@override_settings(
    PAYPLAT_TRADER_USERNAME="payplat1",
    CASH_REGISTER_PARTNER_INVESTMENTS="partner55:1500,partner77:2500.5",
)
@patch(
    "basics.cash_register.fetch_cash_wallets_usdt",
    return_value=(Decimal("40.00"), [{"username": "smart_wallet", "address": "TSmart", "available": "40.00"}]),
)
class PartnerCashRegisterSnapshotTest(TestCase):
    def setUp(self):
        Language.objects.create(name="Russian")
        kzt = Currency.objects.create(name="Tenge CR", symbol="KZTCR")
        self.team = TraderTeam.objects.create(name="smart-cr")
        self.other_team = TraderTeam.objects.create(name="other-cr")
        self._trader("plus_trader", self.team, Decimal("70.00"), Decimal("10.00"))
        self._trader("minus_trader", self.team, Decimal("-25.00"), Decimal("0"))
        self._trader("foreign_trader", self.other_team, Decimal("999.00"), Decimal("0"))
        self.plus_merchant = self._merchant("plus_merchant", Decimal("30.00"), Decimal("5.00"))
        self.minus_merchant = self._merchant("minus_merchant", Decimal("-12.00"), Decimal("0"))
        self.foreign_merchant = self._merchant("foreign_merchant", Decimal("500.00"), Decimal("0"))

    def _trader(self, username, team, available, frozen):
        kzt = Currency.objects.get(symbol="KZTCR")
        user = User.objects.create_user(username=username, password="x")
        return Trader.objects.create(
            user=user,
            team=team,
            currency=kzt,
            balance_usdt=Balance.objects.create(type=0, amount=available),
            frozen_balance_usdt=Balance.objects.create(type=1, amount=frozen),
        )

    def _merchant(self, username, available, frozen):
        user = User.objects.create_user(username=username, password="x")
        return Merchant.objects.create(
            user=user,
            balance=Balance.objects.create(type=0, amount=available),
            frozen_balance=Balance.objects.create(type=1, amount=frozen),
        )

    def test_partner_cash_is_assets_minus_debts(self, _wallets):
        data = snapshot(
            team_ids=[self.team.id],
            merchant_ids=[self.plus_merchant.id, self.minus_merchant.id],
        )
        # активы: кошелёк 40 + трейдер −25 + мерч −12 = 77
        # долги: трейдер 70+10 + мерч 30+5 = 115
        # касса −38 − вложения 1500 − 2500.50 = −4038.50.
        self.assertTrue(data["partner_cash"])
        self.assertEqual(data["assets"]["wallet_total"], "40.00")
        self.assertEqual([row["username"] for row in data["assets"]["traders"]], ["minus_trader"])
        self.assertEqual(data["assets"]["traders"][0]["net"], "25.00")
        self.assertEqual(data["assets"]["traders"][0]["note"], "trader_owes_us")
        self.assertEqual([row["username"] for row in data["assets"]["receivables"]], ["minus_merchant"])
        self.assertEqual(data["assets"]["receivables"][0]["net"], "12.00")
        self.assertEqual(data["assets"]["total"], "77.00")
        self.assertEqual([row["username"] for row in data["liabilities"]["merchants"]], ["plus_merchant"])
        self.assertEqual(data["liabilities"]["merchants"][0]["net"], "35.00")
        self.assertEqual([row["username"] for row in data["liabilities"]["traders_owed"]], ["plus_trader"])
        self.assertEqual(data["liabilities"]["traders_owed"][0]["net"], "80.00")
        self.assertEqual(data["liabilities"]["total"], "115.00")
        self.assertEqual(data["cash"], "-4038.50")
        investments = {row["username"]: row for row in data["assets"]["investments"]}
        self.assertEqual(investments["partner55"]["available"], "1500.00")
        self.assertEqual(investments["partner77"]["available"], "2500.50")
        self.assertTrue(investments["partner55"]["included_in_cash"])
        self.assertEqual(data["assets"]["investments_total"], "4000.50")
        trader_names = [row["username"] for row in data["assets"]["traders"] + data["liabilities"]["traders_owed"]]
        self.assertNotIn("foreign_trader", trader_names)
        merchant_names = [row["username"] for row in data["assets"]["receivables"] + data["liabilities"]["merchants"]]
        self.assertNotIn("foreign_merchant", merchant_names)

    def test_rolling_above_balance_moves_merchant_to_assets(self, _wallets):
        merchant = self.plus_merchant
        merchant.balance.amount = Decimal("815.01")
        merchant.balance.save(update_fields=["amount"])
        merchant.frozen_balance.amount = Decimal("0")
        merchant.frozen_balance.save(update_fields=["amount"])
        merchant.rolling_reserve = Decimal("1000.00")
        merchant.save(update_fields=["rolling_reserve"])
        data = snapshot(team_ids=[self.team.id], merchant_ids=[merchant.id])
        names = [row["username"] for row in data["liabilities"]["merchants"]]
        self.assertNotIn("plus_merchant", names)
        row = next(item for item in data["assets"]["receivables"] if item["username"] == "plus_merchant")
        self.assertEqual(row["merchant_available"], "815.01")
        self.assertEqual(row["rolling_reserve"], "1000.00")
        self.assertEqual(row["net"], "184.99")
        self.assertEqual(data["assets"]["receivables_total"], "184.99")

    def test_negative_kzt_merchant_is_an_asset_in_usdt(self, _wallets):
        PaymentSystem.objects.create(
            name="C2CKZT",
            currency=Currency.objects.get(symbol="KZTCR"),
            required_fields={},
            usdt_exchange_rate=Decimal("500"),
        )
        merchant = self.minus_merchant
        merchant.balance.amount = Decimal("0")
        merchant.balance.save(update_fields=["amount"])
        merchant.balance_kzt = Balance.objects.create(type=0, amount=Decimal("-5000.00"))
        merchant.frozen_balance_kzt = Balance.objects.create(type=1, amount=Decimal("0"))
        merchant.save(update_fields=["balance_kzt", "frozen_balance_kzt"])
        data = snapshot(team_ids=[self.team.id], merchant_ids=[merchant.id])
        row = data["assets"]["receivables"][0]
        self.assertEqual(row["username"], "minus_merchant")
        self.assertEqual(row["net"], "10.00")
        self.assertEqual(data["assets"]["receivables_total"], "10.00")
        self.assertEqual(data["liabilities"]["merchants"], [])

    @override_settings(CASH_REGISTER_PARTNER_INVESTMENTS="partner55:1000,partner77:500")
    def test_default_investments_stay_out_of_cash(self, _wallets):
        data = snapshot(
            team_ids=[self.team.id],
            merchant_ids=[self.plus_merchant.id, self.minus_merchant.id],
        )
        investments = {row["username"]: row["available"] for row in data["assets"]["investments"]}
        self.assertEqual(investments, {"partner55": "1000.00", "partner77": "500.00"})
        self.assertEqual(data["assets"]["investments_total"], "1500.00")
        self.assertEqual(data["cash"], "-1538.00")

    def test_head_cash_formula_stays_unscoped(self, _wallets):
        with patch(
            "basics.cash_register.fetch_platform_wallet_usdt",
            return_value=(Decimal("0"), "TEPKpVsAUyrkLx38ueFzSQP1HXGX8XK1Tt"),
        ):
            data = snapshot()
        self.assertNotIn("partner_cash", data)
        self.assertNotIn("investments", data["assets"])
        self.assertEqual(data["assets"]["traders"], [])
