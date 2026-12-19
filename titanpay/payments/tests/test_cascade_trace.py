from datetime import datetime, timezone
from unittest.mock import patch

from django.test import SimpleTestCase

from payments.payin_trace import (
    cascade_provider_responses,
    format_cascade_response,
    is_cascade_provider_response,
)


class CascadeResponseFormatTest(SimpleTestCase):
    def test_provider_name_comes_from_response_direction(self):
        self.assertTrue(is_cascade_provider_response("gipay_out_response"))
        self.assertFalse(is_cascade_provider_response("gipay_out_request"))
        row = format_cascade_response({
            "direction": "gipay_out_response",
            "created_at": datetime(2026, 12, 7, tzinfo=timezone.utc),
            "status_code": 422,
            "note": "GiPay",
            "body": {"error": "no requisites"},
        })
        self.assertEqual(row["provider"], "gipay")
        self.assertEqual(row["status_code"], 422)
        self.assertEqual(row["body"], {"error": "no requisites"})
        self.assertTrue(str(row["at"]).startswith("2026-12-07"))

    def test_plain_text_body_is_not_sent_as_json(self):
        row = format_cascade_response({
            "direction": "payplat_out_response",
            "body": "oops",
        })
        self.assertEqual(row["provider"], "payplat")
        self.assertEqual(row["body"], {})

    @patch("payments.models.PayInTraceLog.objects")
    def test_lookup_is_one_payin_and_only_responses(self, objects):
        objects.filter.return_value.order_by.return_value.values.return_value.__getitem__.return_value = [
            {
                "direction": "astrum_out_response",
                "created_at": None,
                "status_code": 200,
                "note": "",
                "body": {"id": "deal-1"},
            }
        ]
        entries, truncated = cascade_provider_responses("pay-in-1")
        objects.filter.assert_called_once_with(
            pay_in_id="pay-in-1",
            direction__endswith="_out_response",
        )
        self.assertFalse(truncated)
        self.assertEqual(entries[0]["provider"], "astrum")
        self.assertEqual(entries[0]["body"], {"id": "deal-1"})
