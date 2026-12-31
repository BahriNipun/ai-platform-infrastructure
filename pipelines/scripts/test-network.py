"""Verify the complete rendered allowlist, including both halves of each route."""
import ipaddress
import subprocess
import unittest

import yaml


TENANTS = {"meal-web", "meal-api", "gateway", "agents", "evaluation", "inference"}
ROUTES = {
    ("meal-web", "meal-api", "meal-http"),
    ("meal-api", "gateway", "gateway-http"),
    ("agents", "gateway", "gateway-http"),
    ("evaluation", "gateway", "gateway-http"),
    ("gateway", "inference", 8080),
}


def selector(name):
    return {"matchLabels": {"app.kubernetes.io/name": name}}


def peer(namespace, name):
    return {
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": namespace}},
        "podSelector": selector(name),
    }


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = subprocess.check_output(["kubectl", "kustomize", "gitops/policies"])
        cls.policies = {}
        for doc in yaml.safe_load_all(rendered):
            if doc["kind"] == "NetworkPolicy":
                meta = doc["metadata"]
                cls.policies[meta["namespace"], meta["name"]] = doc["spec"]

    def test_inventory(self):
        names = {"default-deny", "allow-dns", "identity-https",
                 "application-traffic", "allow-platform-metrics"}
        self.assertEqual(set(self.policies), {(ns, name) for ns in TENANTS for name in names}
                         | {("gateway", "litellm-postgresql"), ("meal-api", "meal-postgresql")})

    def test_postgresql(self):
        from pathlib import Path
        config = yaml.safe_load(Path("environments/dev/variables.yml").read_text())
        env = yaml.safe_load(config["variables"]["infrastructure"])
        subnet = ipaddress.IPv4Network(env["postgresql"]["subnet"])
        self.assertTrue(subnet.subnet_of(ipaddress.IPv4Network(env["network"]["vnet"])))
        self.assertFalse(subnet.overlaps(ipaddress.IPv4Network(env["network"]["subnet"])))
        self.assertEqual(self.policies["gateway", "litellm-postgresql"], {
            "podSelector": {"matchLabels": {"app.kubernetes.io/instance": "litellm"}},
            "policyTypes": ["Egress"],
            "egress": [{"to": [{"ipBlock": {"cidr": str(subnet)}}],
                        "ports": [{"protocol": "TCP", "port": 5432}]}]})

        self.assertEqual(self.policies["meal-api", "meal-postgresql"], {
            "podSelector": {"matchLabels": {"app.kubernetes.io/instance": "meal-api"}},
            "policyTypes": ["Egress"],
            "egress": [{"to": [{"ipBlock": {"cidr": str(subnet)}}],
                        "ports": [{"protocol": "TCP", "port": 5432}]}]})

    def test_shared_exceptions(self):
        for ns in TENANTS:
            with self.subTest(namespace=ns):
                self.assertEqual(self.policies[ns, "default-deny"], {
                    "podSelector": {}, "policyTypes": ["Ingress", "Egress"]})
                self.assertEqual(self.policies[ns, "allow-dns"], {
                    "podSelector": {}, "policyTypes": ["Egress"],
                    "egress": [{
                        "to": [{"namespaceSelector": {"matchLabels": {
                            "kubernetes.io/metadata.name": "kube-system"}},
                            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}],
                        "ports": [{"protocol": p, "port": 53} for p in ("UDP", "TCP")]}]})
                self.assertEqual(self.policies[ns, "allow-platform-metrics"], {
                    "podSelector": {"matchLabels": {"platform.ai/metrics": "enabled"}},
                    "policyTypes": ["Ingress"],
                    "ingress": [{"from": [peer("monitoring", "prometheus")],
                                 "ports": [{"protocol": "TCP", "port": "metrics"}]}]})
                policy = self.policies[ns, "identity-https"]
                rule, = policy["egress"]
                self.assertEqual(policy, {
                    "podSelector": {"matchLabels": {"azure.workload.identity/use": "true"}},
                    "policyTypes": ["Egress"],
                    "egress": [{"to": rule["to"], "ports": [{"protocol": "TCP", "port": 443}]}]})
                self.assertTrue(rule["to"])
                for destination in rule["to"]:
                    net = ipaddress.IPv4Network(destination["ipBlock"]["cidr"])
                    self.assertTrue(net.is_global and net.prefixlen >= 8)
                    self.assertEqual(destination, {"ipBlock": {"cidr": str(net)}})

    def test_exact_routes(self):
        for direction, field in [("ingress", "from"), ("egress", "to")]:
            actual = set()
            for ns in TENANTS:
                policy = self.policies[ns, "application-traffic"]
                self.assertEqual(policy["podSelector"], selector("llm" if ns == "inference" else ns))
                self.assertEqual(policy["policyTypes"], ["Ingress", "Egress"])
                for rule in policy.get(direction, []):
                    port, = rule["ports"]
                    self.assertEqual(port, {"port": port["port"], "protocol": "TCP"})
                    self.assertTrue(rule[field])
                    for endpoint in rule[field]:
                        remote = endpoint["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"]
                        self.assertEqual(endpoint, peer(remote, "llm" if remote == "inference" else remote))
                        src, dst = (ns, remote) if field == "to" else (remote, ns)
                        actual.add((src, dst, port["port"]))
            self.assertEqual(actual, ROUTES, direction)


if __name__ == "__main__":
    unittest.main()
