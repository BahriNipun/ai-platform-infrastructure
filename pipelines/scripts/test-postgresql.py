"""Offline dev cost and lifecycle regression tests."""
import os
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch

import cost
import lifecycle

ENV = {"region": "northeurope", "platform": {"resource_group": "rg", "cluster": "aks"},
       "postgresql": {"name": "db"},
       "cost": {"threshold_eur": 30, "pipeline_monthly_eur": 0, "state_gb": 1},
       "capacity": {"vm_size": "D4ds_v4", "nodes": 1}}


class PostgresTests(unittest.TestCase):
    def test_bootstrap(self):
        init = runpy.run_path(str(Path(__file__).with_name("initialize-databases.py")))
        admin, app, meal = "admin" * 6, "app" * 12, "meal" * 9
        for fail in (True, False):
            commands = []

            def run(args, **kwargs):
                commands.append(args[3])
                self.assertEqual(args[1:3], ["-n", "database-init"])
                self.assertNotIn(admin, str(args))
                self.assertNotIn(app, str(args))
                self.assertNotIn(meal, str(args))
                if args[3] == "create":
                    self.assertNotIn(admin, kwargs["input"])
                    self.assertNotIn(app, kwargs["input"])
                    self.assertNotIn(meal, kwargs["input"])
                if args[3] == "exec":
                    self.assertTrue(kwargs["input"].startswith(admin + "\n" + app + "\n" + meal + "\n"))
                    self.assertTrue(kwargs["capture_output"])
                return subprocess.CompletedProcess(args, int(fail and args[3] == "exec"),
                                                   stdout="pod/database-init-test")

            with patch.dict(os.environ, POSTGRES_ADMIN_PASSWORD=admin, LITELLM_DB_PASSWORD=app, MEAL_DB_PASSWORD=meal), \
                    patch("subprocess.run", side_effect=run):
                if fail:
                    with self.assertRaises(SystemExit):
                        init["main"]()
                else:
                    init["main"]()
            self.assertEqual(commands, ["get", "create", "wait", "exec", "delete"])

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
