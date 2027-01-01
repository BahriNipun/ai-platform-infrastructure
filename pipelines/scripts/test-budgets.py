"""Check rendered dev quotas offline, including opt-in auth and a bootstrapped frontend."""
from collections import Counter
from decimal import Decimal
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


def render(path):
    return list(yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(path)])))


def quantity(resource, value):
    """Normalize our manifest units to millicores, MiB or pod count."""
    text = str(value)
    if resource == "cpu":
        return Decimal(text[:-1]) if text.endswith("m") else Decimal(text) * 1000
    if resource == "pods":
        return int(text)
    return Decimal(text[:-2]) * {"Mi": 1, "Gi": 1024}[text[-2:]]


def pod_budget(pod, defaults):
    # Regular init containers run sequentially before the application containers.
    init = pod.get("initContainers", [])
    if any(c.get("restartPolicy") == "Always" for c in init):
        raise ValueError("Account for restartable init sidecars before enabling them")
    budget = {"pods": 1}
    for kind, fallback in [("requests", "defaultRequest"), ("limits", "default")]:
        for resource in ("cpu", "memory", "ephemeral-storage"):
            def amount(container):
                values = container.get("resources", {}).get(kind, {})
                return quantity(resource, values.get(resource, defaults[fallback][resource]))

            running = sum(amount(c) for c in pod["containers"])
            startup = max((amount(c) for c in init), default=0)
            budget[f"{kind}.{resource}"] = max(running, startup)
    return budget


class RolloutTests(unittest.TestCase):
    def test_tenant_peaks(self):
        policies = render("gitops/policies")
        tenants = yaml.safe_load(Path("gitops/policies/kustomization.yaml").read_text())["resources"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "applications"
            shutil.copytree("gitops/applications", root)
            for ns in tenants:
                with self.subTest(namespace=ns):
                    self.check_namespace(ns, root / ns, policies)

    def check_namespace(self, ns, app, policies):
        objects = [d for d in policies if d["metadata"].get("namespace") == ns]
        hard, = [d["spec"]["hard"] for d in objects if d["kind"] == "ResourceQuota"]
        defaults, = [item for d in objects if d["kind"] == "LimitRange"
                     for item in d["spec"]["limits"] if item["type"] == "Container"]
        config = app / "kustomization.yaml"
        data = yaml.safe_load(config.read_text())
        component = f"../{ns}-auth"
        if ns in ("gateway", "meal-api") and component not in data["components"]:
            data["components"].append(component)
            config.write_text(yaml.safe_dump(data))

        peak = Counter()
        deployments = [d for d in render(app) if d["kind"] == "Deployment"]
        self.assertTrue(deployments)
        for deployment in deployments:
            spec = deployment["spec"]
            count = max(1, spec.get("replicas", 1))
            strategy = spec["strategy"]
            if ns == "inference":
                self.assertEqual(strategy["type"], "Recreate")
            else:
                self.assertEqual(strategy["type"], "RollingUpdate")
                self.assertEqual(strategy["rollingUpdate"], {"maxSurge": 1, "maxUnavailable": 0})
                count += strategy["rollingUpdate"]["maxSurge"]
            for key, amount in pod_budget(spec["template"]["spec"], defaults).items():
                peak[key] += count * amount

        print(ns, " ".join(f"{key}={value}" for key, value in peak.items()))
        for key, value in peak.items():
            capacity = quantity(key.split(".")[-1], hard[key])
            self.assertLessEqual(value, capacity, f"{ns} rollout exceeds {key}")


if __name__ == "__main__":
    unittest.main()
