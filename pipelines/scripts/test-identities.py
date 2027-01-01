"""Offline manifest and probe checks. Never contact Azure or the Kubernetes API."""
import io
import os
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml


def manifests(layer):
    return list(yaml.safe_load_all(subprocess.check_output(
        ["kubectl", "kustomize", layer])))


class IdentityTests(unittest.TestCase):
    def test_gateway_onboarding_rbac(self):
        validate = runpy.run_path("pipelines/scripts/validate-gitops.py")["valid_gateway_onboarding"]
        variables = yaml.safe_load(Path("environments/dev/variables.yml").read_text())
        principal = yaml.safe_load(variables["variables"]["infrastructure"])["database_initializer_object_id"]
        docs = [d for d in manifests("gitops/infrastructure") if d["metadata"]["name"] == "gateway-onboarding"]
        role, binding = sorted(docs, key=lambda d: d["kind"])
        self.assertTrue(validate(role, principal))
        self.assertTrue(validate(binding, principal))
        self.assertFalse(validate(binding, "other"))
        role["rules"][1]["resources"] = ["pods/exec"]
        self.assertFalse(validate(role, principal))

    def test_master_key(self):
        ensure = runpy.run_path("pipelines/scripts/ensure-master-key.py")["ensure"]
        contract = {"namespace": "gateway", "key_vault_uri": "https://kv-gateway-0123456789.vault.azure.net/"}
        with patch("subprocess.check_output") as metadata, patch("subprocess.run") as create:
            metadata.return_value = '[{"name":"litellm-master-key","attributes":{"enabled":true}}]'
            ensure(contract)
            create.assert_not_called()
            metadata.return_value = '[{"name":"litellm-master-key","attributes":{"enabled":false}}]'
            with self.assertRaises(SystemExit):
                ensure(contract)
            create.assert_not_called()
            metadata.return_value = "[]"
            ensure(contract)
            args = create.call_args.args[0]
            self.assertIn("--file", args)
            self.assertNotIn("--value", args)
            self.assertFalse(Path(args[args.index("--file") + 1]).exists())

    def test_meal_database_secret(self):
        docs = [d for d in manifests("gitops/infrastructure") if d["metadata"].get("namespace") == "meal-api"]
        account, = [d for d in docs if d["kind"] == "ServiceAccount" and d["metadata"]["name"] == "runtime"]
        provider, = [d for d in docs if d["kind"] == "SecretProviderClass"]
        client = account["metadata"]["annotations"]["azure.workload.identity/client-id"]
        vault = provider["spec"]["parameters"]["keyvaultName"]
        self.assertTrue(vault.startswith("kv-meal-api-"))
        render = runpy.run_path("pipelines/scripts/render-identities.py")["meal_provider"]
        self.assertEqual(provider, yaml.safe_load(render(client, f"https://{vault}.vault.azure.net/")))
        self.assertEqual(provider["spec"]["secretObjects"], [{
            "secretName": "meal-api-runtime", "type": "Opaque",
            "data": [{"key": "DATABASE_URL", "objectName": "meal-database-url"}]}])

    def test_meal_api_workload(self):
        docs = manifests("gitops/applications/meal-api")
        self.assertCountEqual([(d["kind"], d["metadata"]["name"]) for d in docs],
                              [("Deployment", "meal-api"), ("Service", "meal-api")])
        spec = {d["kind"]: d["spec"] for d in docs}
        deployment, service = spec["Deployment"], spec["Service"]
        template = deployment["template"]
        labels = template["metadata"]["labels"]
        pod = template["spec"]
        container, = pod["containers"]
        self.assertEqual(container["name"], "meal-api")
        image = container["image"]
        if image == "acrnipunailabsdev.azurecr.io/meal/meal-api:pending-release":
            self.assertEqual(deployment.get("replicas", 1), 0, "Pin the published Meal API digest before rollout")
        else:
            self.assertRegex(image, r"^acrnipunailabsdev\.azurecr\.io/meal/meal-api@sha256:[0-9a-f]{64}$")
        self.assertEqual(labels["app.kubernetes.io/name"], "meal-api")
        self.assertEqual(labels["app.kubernetes.io/instance"], "meal-api")
        self.assertEqual(service["type"], "ClusterIP")
        self.assertEqual(service["selector"], deployment["selector"]["matchLabels"])
        self.assertTrue(service["selector"].items() <= labels.items())
        port, = service["ports"]
        self.assertEqual((port["port"], port["targetPort"]), (8080, "meal-http"))
        self.assertEqual(container["ports"], [{"name": "meal-http", "containerPort": 8080}])
        for probe, path in [("startupProbe", "/health/live"), ("livenessProbe", "/health/live"),
                            ("readinessProbe", "/health/ready")]:
            self.assertEqual(container[probe]["httpGet"], {"path": path, "port": "meal-http"})
        self.assertEqual(labels["azure.workload.identity/use"], "true")
        self.assertEqual(pod["serviceAccountName"], "runtime")
        volume, = [v for v in pod["volumes"] if "csi" in v]
        self.assertEqual(volume["csi"]["volumeAttributes"]["secretProviderClass"], "meal-api-runtime")
        self.assertTrue(any(m["name"] == volume["name"] and m["readOnly"] for m in container["volumeMounts"]))
        env = {v["name"]: v for v in container["env"]}
        self.assertEqual(env["DATABASE_URL"]["valueFrom"]["secretKeyRef"],
                         {"name": "meal-api-runtime", "key": "DATABASE_URL"})
        scheme = "https" if "AI_GATEWAY_AUDIENCE" in env else "http"
        self.assertEqual(env["AI_GATEWAY_BASE_URL"]["value"], scheme + "://litellm.gateway.svc.cluster.local:4000/v1")
        allowed = {"AI_GATEWAY_BASE_URL"}
        if scheme == "https":
            allowed.update({"AI_GATEWAY_AUDIENCE", "AI_GATEWAY_CA_FILE"})
        self.assertEqual({name for name in env if name.startswith("AI_GATEWAY_")}, allowed)
        for name in ("AI_MEAL_ANALYSIS_MODEL", "AI_MEAL_SUGGESTION_MODEL"):
            self.assertEqual(env[name]["value"], "qwen")
        self.assertEqual(env["AI_PHOTO_MODEL"]["value"], "")

    def test_meal_web(self):
        deployment, service = sorted(manifests("gitops/applications/meal-web"), key=lambda d: d["kind"])
        spec = deployment["spec"]
        template = spec["template"]
        pod = template["spec"]
        web, = pod["containers"]
        self.assertEqual(web["name"], "meal-web")
        if web["image"] == "acrnipunailabsdev.azurecr.io/meal/meal-web:pending-release":
            self.assertEqual(spec["replicas"], 0)
        else:
            self.assertRegex(web["image"], r"^acrnipunailabsdev\.azurecr\.io/meal/meal-web@sha256:[0-9a-f]{64}$")
        self.assertEqual(service["spec"]["type"], "ClusterIP")
        self.assertEqual(service["spec"]["selector"], spec["selector"]["matchLabels"])
        self.assertTrue(service["spec"]["selector"].items() <= template["metadata"]["labels"].items())
        self.assertEqual(service["spec"]["ports"][0]["targetPort"], web["ports"][0]["name"])
        self.assertEqual(web["ports"][0]["containerPort"], 8080)
        self.assertEqual(web["env"], [{"name": "MEAL_API_UPSTREAM", "value": "meal-api.meal-api.svc.cluster.local:8080"}])
        self.assertEqual(web["readinessProbe"]["httpGet"]["path"], "/health/ready")
        self.assertTrue(web["securityContext"]["readOnlyRootFilesystem"])
        self.assertEqual(web["volumeMounts"], [{"name": "tmp", "mountPath": "/tmp"}])

    def test_gateway_bootstrap(self):
        ensure = runpy.run_path("pipelines/scripts/ensure-gateway-identity.py")["render"]
        uid = "11111111-2222-3333-4444-555555555555"
        contract = {"namespace": "gateway", "key_vault_uri": "https://kv-gateway-0123456789.vault.azure.net/"}
        app = {"id": uid, "appId": uid, "tags": ["ai-labs-gateway-managed"],
               "signInAudience": "AzureADMyOrg"}
        cert = {"attributes": {"enabled": True}, "cer": "YWJj",
                "policy": {"secretProperties": {"contentType": "application/x-pem-file"},
                           "x509CertificateProperties": {"subjectAlternativeNames": {
                               "dnsNames": ["litellm.gateway.svc.cluster.local"]}}}}
        with patch.dict(ensure.__globals__) as env:
            from unittest.mock import Mock
            env["az"] = Mock(side_effect=[[], {}, [{"name": "gateway-tls-pem"}], cert])
            env["graph"] = Mock(side_effect=[{"value": []}, app, None, {"value": []}, {}])
            first = ensure(contract)
            docs = list(yaml.safe_load_all(first))
            self.assertEqual(docs[0]["data"], {"audience": uid})
            self.assertIn("BEGIN CERTIFICATE", docs[1]["data"]["ca.crt"])
            app.update(identifierUris=["api://" + uid], api={"requestedAccessTokenVersion": 2},
                       optionalClaims={"accessToken": [{"name": "idtyp"}]})
            env["graph"] = Mock(side_effect=[{"value": [app]}, {"value": [app]}])
            env["az"] = Mock(side_effect=[[{"name": "gateway-tls-pem"}], cert])
            self.assertEqual(first, ensure(contract))
            self.assertTrue(all(c.args[0] == "GET" for c in env["graph"].call_args_list))

    def check_gateway_rollout_quota(self, deployments):
        # Normalize the units used by the platform to millicores and MiB.
        def quantity(resource, value):
            value = str(value)
            if resource == "cpu":
                return int(value[:-1]) if value.endswith("m") else int(value) * 1000
            if value.endswith("Gi"):
                return int(value[:-2]) * 1024
            self.assertTrue(value.endswith("Mi"), value)
            return int(value[:-2])

        quota, = [d["spec"]["hard"] for d in manifests("gitops/policies/gateway")
                  if d["kind"] == "ResourceQuota" and d["metadata"]["name"] == "tenant"]
        self.assertIn("platform-acceptance", [d["metadata"]["name"] for d in deployments])
        for kind in ("requests", "limits"):
            for resource in ("cpu", "memory"):
                key = f"{kind}.{resource}"
                total = 0
                for deployment in deployments:
                    spec = deployment["spec"]
                    # Each current Deployment has one replica and one rolling-update surge pod.
                    count = spec.get("replicas", 1) + 1
                    for container in spec["template"]["spec"]["containers"]:
                        total += count * quantity(resource, container["resources"][kind][resource])
                self.assertLessEqual(total, quantity(resource, quota[key]), key)

    def test_gateway_workload_auth(self):
        import shutil
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "applications"
            shutil.copytree("gitops/applications", root)
            for name in ("gateway", "meal-api"):
                config = root / name / "kustomization.yaml"
                data = yaml.safe_load(config.read_text())
                component = "../" + name + "-auth"
                if component not in data["components"]:
                    data["components"].append(component)
                config.write_text(yaml.safe_dump(data))
            deployments = [d for d in manifests(root / "gateway") if d["kind"] == "Deployment"]
            self.check_gateway_rollout_quota(deployments)
            gateway, = [d for d in deployments if d["metadata"]["name"] == "litellm"]
            items = {c["name"]: c for c in gateway["spec"]["template"]["spec"]["containers"]}
            proxy = items["auth-proxy"]
            self.assertEqual(items["litellm"]["image"], proxy["image"])
            self.assertIn("127.0.0.1", items["litellm"]["args"])
            self.assertFalse(items["litellm"].get("ports"))
            self.assertNotIn("envFrom", proxy)
            self.assertEqual(proxy["ports"][0]["name"], "gateway-http")
            meal, = [d for d in manifests(root / "meal-api") if d["kind"] == "Deployment"]
            env = {e["name"]: e for e in meal["spec"]["template"]["spec"]["containers"][0]["env"]}
            self.assertTrue(env["AI_GATEWAY_BASE_URL"]["value"].startswith("https://"))
            self.assertIn("AI_GATEWAY_AUDIENCE", env)

    def test_gateway_secrets(self):
        render = runpy.run_path("pipelines/scripts/render-identities.py")["gateway_provider"]
        provider = yaml.safe_load(render("test-id", "https://kv-gateway-0123456789.vault.azure.net/"))
        self.assertEqual(provider["spec"]["parameters"]["clientID"], "test-id")
        secret, = provider["spec"]["secretObjects"]
        self.assertEqual({d["key"]: d["objectName"] for d in secret["data"]},
                         {"DATABASE_URL": "litellm-database-url", "LITELLM_MASTER_KEY": "litellm-master-key"})
        gateway, = [d for d in manifests("gitops/applications/gateway")
                    if d["kind"] == "Deployment" and d["metadata"]["name"] == "litellm"]
        pod = gateway["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "runtime")
        app, = [c for c in pod["containers"] if c["name"] == "litellm"]
        self.assertTrue(app["securityContext"]["readOnlyRootFilesystem"])
        self.assertEqual(app["envFrom"][0]["secretRef"]["name"], secret["secretName"])
        volume, = [v for v in pod["volumes"] if "csi" in v]
        self.assertEqual(volume["csi"]["volumeAttributes"]["secretProviderClass"], provider["metadata"]["name"])
        self.assertTrue(any(m["name"] == volume["name"] and m["readOnly"] for m in app["volumeMounts"]))

    def test_retired_checks(self):
        self.assertFalse(manifests("gitops/identity-checks"))
        self.assertNotIn("identity-checks", [m["metadata"]["name"] for m in manifests("gitops/dev")])

    def test_wiring(self):
        names = {m["metadata"]["name"] for m in manifests("gitops/tenants") if m["kind"] == "Namespace"}
        accounts = {m["metadata"]["namespace"]: m["metadata"]["annotations"]["azure.workload.identity/client-id"]
                    for m in manifests("gitops/infrastructure") if m["kind"] == "ServiceAccount"
                    and m["metadata"]["name"] == "runtime"}
        self.assertEqual(names, set(accounts))
        self.assertEqual(len(names), len(set(accounts.values())))
        jobs = manifests("pipelines/fixtures/identity-checks")
        self.assertCountEqual(names, [job["metadata"]["namespace"] for job in jobs])
        own, other = [], []
        for job in jobs:
            ns = job["metadata"]["namespace"]
            template = job["spec"]["template"]
            self.assertEqual(template["metadata"]["labels"]["azure.workload.identity/use"], "true")
            self.assertEqual(template["spec"]["serviceAccountName"], "runtime")
            env = {v["name"]: v["value"] for v in template["spec"]["containers"][0]["env"]}
            self.assertEqual(env["EXPECTED_CLIENT_ID"], accounts[ns])
            self.assertTrue(env["OWN_VAULT"].startswith(f"https://kv-{ns}-"))
            self.assertNotEqual(env["OWN_VAULT"], env["OTHER_VAULT"])
            own.append(env["OWN_VAULT"])
            other.append(env["OTHER_VAULT"])
        self.assertCountEqual(own, other)
        policies = manifests("gitops/policies")
        self.assertCountEqual(names, [p["metadata"]["namespace"] for p in policies
                                      if p["metadata"]["name"] == "identity-https"])

    def test_probe(self):
        code = manifests("pipelines/fixtures/identity-checks")[0]["spec"]["template"]["spec"]["containers"][0]["args"][0]
        env = dict(AZURE_CLIENT_ID="id", EXPECTED_CLIENT_ID="id", AZURE_TENANT_ID="tenant",
                   AZURE_FEDERATED_TOKEN_FILE="fake", OWN_VAULT="https://own", OTHER_VAULT="https://other")
        for own, other, reason, success in [(200, 403, "ForbiddenByRbac", True),
                                            (403, 403, "ForbiddenByRbac", False),
                                            (200, 403, "ForbiddenByFirewall", False),
                                            (200, 200, "", False)]:
            with self.subTest(own=own, other=other, reason=reason), patch.dict(os.environ, env), \
                    patch.object(Path, "read_text", return_value="fake"), \
                    patch("http.client.HTTPSConnection") as https:
                token = io.BytesIO(b'{"access_token":"fake"}')
                token.status = 200
                allowed = io.BytesIO()
                allowed.status = own
                denied = io.BytesIO(b'{"error":{"innererror":{"code":"' + reason.encode() + b'"}}}')
                denied.status = other
                https.return_value.getresponse.side_effect = [token, allowed, denied]
                if success:
                    exec(code, {})
                else:
                    with self.assertRaises(SystemExit):
                        exec(code, {})


if __name__ == "__main__":
    unittest.main()
