import os
import unittest
from unittest.mock import patch

import cost
import pipeline_config


class Readiness(unittest.TestCase):
    def setUp(self):
        self.env = pipeline_config.config()

    def test_dev_target_without_pipeline_variables(self):
        target = self.env["azure"]
        with patch.dict(os.environ, {}, clear=True):
            pipeline_config.check_identity(dict(tenantId=target["tenant_id"], id=target["subscription_id"],
                                          state="Enabled"), self.env)

    def test_invalid_target(self):
        for key in ("subscription_id", "tenant_id"):
            for bad in (None, "bad", "00000000-0000-0000-0000-000000000000"):
                target = dict(self.env["azure"], **{key: bad})
                with self.subTest(key=key, bad=bad), self.assertRaisesRegex(ValueError, key):
                    pipeline_config.expected_identity({"azure": target})

    def test_wrong_azure_account(self):
        target = self.env["azure"]
        account = dict(tenantId=target["tenant_id"], id=target["subscription_id"], state="Enabled")
        for field in ("id", "tenantId"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                pipeline_config.check_identity(dict(account, **{field: "00000000-0000-0000-0000-000000000000"}),
                                         self.env)

    def test_price_selection(self):
        row = dict(currencyCode="EUR", type="Consumption", unitOfMeasure="1 Hour",
                   tierMinimumUnits=0, productName="Linux", meterName="D4ds v4",
                   meterId="test", retailPrice=1)
        def synthetic(region, service, predicate):
            if service == "Virtual Machines":
                self.assertIn(self.env["capacity"]["vm_size"], predicate)
                return [row, dict(row, productName="Windows")]
            return []
        self.env["cost"]["pipeline_monthly_eur"] = 0
        body, review = cost.report(self.env, synthetic)
        self.assertIn("**Priced subtotal** | 0.00 | 20.00 | 730.00", body)
        self.assertTrue(review)
        with self.assertRaises(ValueError):
            cost.select([row, row], "D4ds v4", "1 Hour")

    def test_budget_warning_only_above_threshold_with_all_rates(self):
        self.env["cost"].update(pipeline_monthly_eur=30, threshold_eur=30)
        with patch.dict(cost.METERS, {}, clear=True):
            body, warnings = cost.report(self.env)
            self.assertIn("Excludes bandwidth", body)
            self.assertEqual(warnings, [])
            self.env["cost"]["pipeline_monthly_eur"] = 31
            _, warnings = cost.report(self.env)
            self.assertEqual(warnings, ["20-hour subtotal exceeds EUR 30."])

    def test_unavailable_prices_require_review(self):
        def offline(*args):
            raise TimeoutError()
        body, review = cost.report(self.env, offline)
        self.assertTrue(review)
        self.assertIn("Linux nodes (TimeoutError)", body)

    def test_storage_and_compute_use_dev_region(self):
        calls = []

        def capture(region, service, predicate):
            calls.append((service, region))
            return []

        cost.report(self.env, capture)
        self.assertIn(("Storage", "northeurope"), calls)
        self.assertIn(("Virtual Machines", "northeurope"), calls)
