"""Offline dev cost and lifecycle regression tests."""
import unittest
from unittest.mock import patch

import cost
import lifecycle

ENV = {"region": "northeurope", "platform": {"resource_group": "rg", "cluster": "aks"},
       "postgresql": {"name": "db"},
       "cost": {"threshold_eur": 30, "pipeline_monthly_eur": 0, "state_gb": 1},
       "capacity": {"vm_size": "D4ds_v4", "nodes": 1}}


class PostgresTests(unittest.TestCase):
    def test_estimates(self):
        def fetch(region, service, predicate):
            for _, (kind, query, meter, unit, _) in cost.POSTGRES_METERS.items():
                if query == predicate and service == kind:
                    yield dict(currencyCode="EUR", type="Consumption", unitOfMeasure=unit,
                               tierMinimumUnits=0, meterName=meter, productName=service,
                               retailPrice=1, meterId="test")

        with patch.object(cost, "METERS", {}):
            report, warnings = cost.report(ENV, fetch)
            self.assertIn("| 33.00 | 53.00 | 763.00 |", report)
            self.assertTrue(warnings)
            _, warnings = cost.report(ENV, lambda *_: [])
            self.assertIn("PostgreSQL B1ms", warnings[0])
            self.assertIn("PostgreSQL storage", warnings[0])
            self.assertIn("Private DNS zone", warnings[0])

    def simulate(self, action, power, state, current=True):
        commands = []
        cluster = dict(name="aks", location="northeurope", provisioningState="Succeeded",
                       powerState={"code": power})
        db = dict(name="db", location="northeurope", state=state)

        def az(*args):
            command = args[1] if args[0] == "aks" else args[2]
            if command == "show":
                return cluster if args[0] == "aks" else db
            commands.append((args[0], command))
            if args[0] == "aks":
                cluster["powerState"]["code"] = "Running" if command == "start" else "Stopped"
            else:
                db["state"] = "Ready" if command == "start" else "Stopped"

        with patch.object(lifecycle, "az", az), patch.object(lifecycle.time, "sleep"),              patch.object(lifecycle, "session", return_value=current):
            lifecycle.reconcile(ENV, action, "1")
        return commands

    def test_start(self):
        self.assertEqual(self.simulate("start", "Stopped", "Stopped"),
                         [("postgres", "start"), ("aks", "start")])

    def test_stop(self):
        self.assertEqual(self.simulate("stop", "Running", "Ready"),
                         [("aks", "stop"), ("postgres", "stop")])
        self.assertEqual(self.simulate("stop", "Stopped", "Ready"), [("postgres", "stop")])
        self.assertEqual(self.simulate("stop", "Stopped", "Stopped"), [])

    def test_no_database_mutations(self):
        self.assertEqual(self.simulate("expire", "Running", "Ready", current=False), [])
        self.assertEqual(self.simulate("status", "Running", "Ready"), [])


if __name__ == "__main__":
    unittest.main()
