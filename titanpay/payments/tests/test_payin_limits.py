from unittest.mock import patch

from django.test import SimpleTestCase

from payments.payin_limits import (
    PayinBudget,
    begin_provider_call,
    payin_create_budget,
    payin_http_timeout,
)


class PayinLimitsTest(SimpleTestCase):
    def test_timeout_is_unchanged_outside_create(self):
        self.assertEqual(payin_http_timeout(60), 60)

    def test_cascade_stops_after_provider_limit(self):
        budget = PayinBudget(provider_timeout_ms=1500, cascade_budget_ms=2000, max_cascade_providers=2)
        from payments import payin_limits

        token = payin_limits._BUDGET.set(budget)
        try:
            self.assertTrue(begin_provider_call())
            self.assertTrue(begin_provider_call())
            self.assertFalse(begin_provider_call())
            self.assertEqual(budget.stop_reason, "provider_limit")
            self.assertEqual(budget.attempts, 2)
        finally:
            payin_limits._BUDGET.reset(token)

    def test_http_timeout_uses_provider_cap_during_create(self):
        budget = PayinBudget(provider_timeout_ms=1500, cascade_budget_ms=2000, max_cascade_providers=2)
        from payments import payin_limits

        token = payin_limits._BUDGET.set(budget)
        try:
            self.assertEqual(payin_http_timeout(60), 1.5)
            self.assertEqual(payin_http_timeout(None), 1.5)
            self.assertEqual(payin_http_timeout((5, 60)), (1.5, 1.5))
        finally:
            payin_limits._BUDGET.reset(token)

    @patch("payments.payin_limits.limits_payload", return_value={
        "provider_timeout_ms": 1500,
        "cascade_budget_ms": 2000,
        "max_cascade_providers": 2,
    })
    def test_budget_context_is_reentrant(self, _limits):
        with payin_create_budget() as outer:
            with payin_create_budget() as inner:
                self.assertIs(outer, inner)
