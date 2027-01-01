"""Verify the complete rendered allowlist, including both halves of each route."""
import ipaddress
import subprocess
import unittest

import yaml


TENANTS = {"meal-web", "meal-api", "gateway", "agents", "evaluation", "inference"}
GATEWAY_PORTS = {"litellm": 4443, "platform-acceptance": 8080}
CALLERS = ("meal-api", "agents", "evaluation")


def selector(name, instance=None):
    labels = {"app.kubernetes.io/name": name}
    if instance:
        labels["app.kubernetes.io/instance"] = instance
    return {"matchLabels": labels}


def peer(namespace, name=None, instance=None):
    return {
        "namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": namespace}},
        "podSelector": selector(name or namespace, instance),
    }


def rule(direction, port, *peers):
    return {direction: list(peers), "ports": [{"protocol": "TCP", "port": port}]}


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
                         | {("gateway", name + "-ingress") for name in GATEWAY_PORTS}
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
        expected = {ns: {"podSelector": selector("llm" if ns == "inference" else ns),
                         "policyTypes": ["Ingress", "Egress"]} for ns in TENANTS}
        expected["meal-web"]["egress"] = [rule("to", "meal-http", peer("meal-api"))]
        expected["meal-api"]["ingress"] = [rule("from", "meal-http", peer("meal-web"))]
        expected["gateway"]["policyTypes"] = ["Egress"]
        expected["gateway"]["egress"] = [rule("to", 8080, peer("inference", "llm"))]
        expected["inference"]["ingress"] = [rule("from", 8080, peer("gateway"))]
        for ns in CALLERS:
            expected[ns]["egress"] = [rule("to", port, peer("gateway", instance=name))
                                      for name, port in GATEWAY_PORTS.items()]
        for ns, spec in expected.items():
            self.assertEqual(self.policies[ns, "application-traffic"], spec, ns)
        for name, port in GATEWAY_PORTS.items():
            self.assertEqual(self.policies["gateway", name + "-ingress"], {
                "podSelector": selector("gateway", name),
                "policyTypes": ["Ingress"],
                "ingress": [rule("from", port, *(peer(ns) for ns in CALLERS))]})

    def test_gateway_listeners(self):
        rendered = subprocess.check_output(["kubectl", "kustomize", "gitops/applications/gateway"])
        listeners = {}
        for doc in yaml.safe_load_all(rendered):
            if doc["kind"] != "Deployment":
                continue
            template = doc["spec"]["template"]
            name = template["metadata"]["labels"]["app.kubernetes.io/instance"]
            ports = [p["containerPort"] for c in template["spec"]["containers"] for p in c.get("ports", [])]
            listeners[name], = ports
        self.assertEqual(listeners, GATEWAY_PORTS)


if __name__ == "__main__":
    unittest.main()
