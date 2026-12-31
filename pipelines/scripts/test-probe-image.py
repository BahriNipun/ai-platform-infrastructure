"""Offline checks for the apply-only ACR import."""
import json
import subprocess
import unittest
from unittest.mock import patch

import yaml

import probe_image as probe


DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
REPO = probe.REPOSITORY


class ProvisioningTests(unittest.TestCase):
    def setUp(self):
        mock = patch("probe_image.subprocess.check_output")
        self.cli = mock.start()
        self.addCleanup(mock.stop)

    def test_platform_pin_and_registry(self):
        variables = yaml.safe_load((probe.ROOT / "environments/dev/variables.yml").read_text())
        registry = yaml.safe_load(variables["variables"]["infrastructure"])["platform"]["registry"]
        contracts = {"dev": {"registry_login_server": registry + ".azurecr.io"}}
        workload = probe.WORKLOAD.read_text()
        name, digest = probe.target(contracts, workload)
        self.assertEqual(name, registry)
        fixture = probe.ROOT / "pipelines/fixtures/identity-checks/base/job.yaml"
        self.assertIn(f"{registry}.azurecr.io/{REPO}@{digest}", fixture.read_text())
        for wrong in (workload.replace(registry, "another"), workload.replace(digest, "latest"),
                      workload.replace(digest, digest.upper()), workload.replace(REPO, "other")):
            with self.assertRaises(ValueError):
                probe.target(contracts, wrong)

    def test_existing_untagged_digest_skips_import(self):
        self.cli.side_effect = [json.dumps([REPO]), json.dumps([{"digest": DIGEST, "tags": []}])]
        probe.ensure("devacr", DIGEST)
        self.assertEqual(self.cli.call_count, 2)
        self.assertEqual(self.cli.call_args.args[0][2:4], ["manifest", "list-metadata"])

    def test_fresh_registry_and_new_digest(self):
        for responses in (["[]"], [json.dumps([REPO]), json.dumps([{"digest": OTHER}])]):
            self.cli.reset_mock()
            self.cli.side_effect = responses + ["", json.dumps({"digest": DIGEST})]
            probe.ensure("devacr", DIGEST)
            imported, verified = [call.args[0] for call in self.cli.call_args_list[-2:]]
            self.assertEqual(imported[2:5], ["import", "--name", "devacr"])
            self.assertIn("docker.io/library/python@" + DIGEST, imported)
            self.assertNotIn("--force", imported)
            self.assertEqual(verified[2:4], ["repository", "show"])
            tag = imported[imported.index("--image") + 1]
            self.assertTrue(tag.startswith(REPO + ":"))
            self.assertEqual(verified[verified.index("--image") + 1], tag)

    def test_wrong_digest_fails(self):
        self.cli.side_effect = ["[]", "", json.dumps({"digest": OTHER})]
        with self.assertRaises(RuntimeError):
            probe.ensure("devacr", DIGEST)

    def test_cli_errors_stop_provisioning(self):
        for before in ([], [json.dumps([REPO])], ["[]"], ["[]", ""]):
            self.cli.reset_mock()
            self.cli.side_effect = before + [subprocess.CalledProcessError(1, "az")]
            with self.assertRaises(subprocess.CalledProcessError):
                probe.ensure("devacr", DIGEST)
            self.assertEqual(self.cli.call_count, len(before) + 1)

    def test_apply_only_after_contract_export(self):
        pipeline = yaml.safe_load((probe.ROOT / "pipelines/terraform-infra.yml").read_text(encoding="utf-8"))
        steps = pipeline["stages"][0]["jobs"][0]["strategy"]["runOnce"]["deploy"]["steps"]
        apply = next(s["${{ if eq(parameters.action, 'apply') }}"] for s in steps
                     if "${{ if eq(parameters.action, 'apply') }}" in s)
        self.assertEqual(str(steps).count("probe_image.py"), 1)
        self.assertIn("terraform output -json deployment_contract", apply[0]["parameters"]["command"])
        self.assertIn("probe_image.py", apply[1]["inputs"]["inlineScript"])


if __name__ == "__main__":
    unittest.main()
