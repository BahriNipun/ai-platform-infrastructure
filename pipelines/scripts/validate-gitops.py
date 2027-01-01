"""Build the same local paths as dev Flux without a kubeconfig or cloud credentials."""
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml


RAW = "https://raw.githubusercontent.com/"
K8S = RAW + "yannh/kubernetes-json-schema/d1c4696e4196b30341bd6831f1eaead0585ce936/"
CRDS = RAW + "datreeio/CRDs-catalog/b2fda0af6c83ddb67f0f3190d0170c5daac622e6/"
FLUX = "kustomize.toolkit.fluxcd.io/v1"
ROLE = "platform-application-reconciler"
VERBS = ["get", "list", "watch", "create", "patch", "update", "delete"]
APPLICATION_RULES = [
    {"apiGroups": ["apps"], "resources": ["replicasets"], "verbs": ["get", "list", "watch"]},
    {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]},
    {"apiGroups": ["apps"], "resources": ["deployments"], "verbs": VERBS},
    {"apiGroups": [""], "resources": ["services", "configmaps"], "verbs": VERBS},
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


PORT_FORWARD_NAMESPACES = {"inference", "gateway", "meal-api", "meal-web"}


def valid_port_forward(doc):
    ns = doc["metadata"].get("namespace")
    if ns not in PORT_FORWARD_NAMESPACES or doc["metadata"]["name"] != f"{ns}-port-forward":
        return False
    group = "rbac.authorization.k8s.io"
    if doc["kind"] == "Role":
        return doc.get("rules") == [
            {"apiGroups": [""], "resources": ["pods/portforward"], "verbs": ["create"]}
        ]
    return (doc["kind"] == "RoleBinding"
            and doc.get("roleRef") == {"apiGroup": group, "kind": "Role", "name": f"{ns}-port-forward"}
            and doc.get("subjects") == [{"apiGroup": group, "kind": "User",
                                         "name": "nipun@bahrinipungmail.onmicrosoft.com"}])


def valid_gateway_onboarding(doc, principal):
    meta = doc["metadata"]
    if meta.get("namespace") != "gateway" or meta["name"] != "gateway-onboarding":
        return False
    group = "rbac.authorization.k8s.io"
    if doc["kind"] == "Role":
        return doc.get("rules") == [
            {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list"]},
            {"apiGroups": [""], "resources": ["pods/portforward"], "verbs": ["create"]},
        ]
    return (doc["kind"] == "RoleBinding"
            and doc.get("roleRef") == {"apiGroup": group, "kind": "Role", "name": meta["name"]}
            and doc.get("subjects") == [{"apiGroup": group, "kind": "User", "name": principal}])


def build(out):
    env = yaml.safe_load(Path("environments/dev/variables.yml").read_text())
    dev = yaml.safe_load(env["variables"]["infrastructure"])
    tenants = set(dev["namespaces"])
    require(tenants and len(tenants) == len(dev["namespaces"]), "Empty or duplicate dev namespaces")
    root = dev["flux"]["path"]
    namespace = dev["flux"]["namespace"]
    require(root == "./gitops/dev" and namespace == "platform-gitops", "Unexpected bootstrap")
    bootstrap = subprocess.check_output(["kustomize", "build", root])
    (out / "bootstrap.yaml").write_bytes(bootstrap)
    expected = {"tenants": None, "policies": "tenants", "infrastructure": "policies"}
    expected.update({"app-" + ns: "infrastructure" for ns in tenants})
    seen = set()
    objects = {}
    for obj in yaml.safe_load_all(bootstrap):
        if obj["kind"] != "Kustomization":
            require(obj["kind"] in {"Role", "RoleBinding"} and
                    obj["metadata"]["namespace"] == namespace, "Unexpected bootstrap resource")
            continue
        name, spec = obj["metadata"]["name"], obj["spec"]
        require(name in expected and name not in seen, f"Unexpected reconciliation {name}")
        seen.add(name)
        tenant = name[4:] if name.startswith("app-") else None
        path = "./gitops/" + ("applications/" + tenant if tenant else name)
        parent = expected[name]
        require(obj["apiVersion"] == FLUX and obj["metadata"]["namespace"] == namespace
                and spec["sourceRef"] == {"kind": "GitRepository", "name": "platform"}
                and spec["path"] == path and not spec.get("suspend")
                and spec.get("dependsOn", []) == ([{"name": parent}] if parent else [])
                and spec["wait"] is True and spec["timeout"]
                and spec["prune"] is bool(tenant)
                and spec.get("targetNamespace") == tenant
                and spec["serviceAccountName"] == ("reconcile-" + tenant if tenant else "flux-applier"),
                f"Invalid Flux settings for {name}")
        print(f"Building {name} from {path}", flush=True)
        subprocess.run(["kustomize", "build", path], stdout=subprocess.DEVNULL, check=True)
        source = out.parent / "source.yaml"
        source.write_text(yaml.safe_dump(obj))
        data = subprocess.check_output(["flux", "build", "kustomization", name,
                                        "--namespace", namespace, "--dry-run",
                                        "--path", path, "--kustomization-file", source])
        docs = [doc for doc in yaml.safe_load_all(data) if doc]
        require(docs or tenant, f"Empty platform layer {name}")
        if docs:
            (out / f"{name}.yaml").write_bytes(data)
        for doc in docs:
            meta, kind = doc["metadata"], doc["kind"]
            ns = meta.get("namespace")
            key = kind, ns, meta["name"]
            require(key not in objects, f"Duplicate resource {key}")
            objects[key] = doc
            if kind in {"Role", "RoleBinding", "ClusterRole", "ClusterRoleBinding"}:
                require(ns in tenants and (
                    (name == "policies" and kind == "Role" and meta["name"] == ROLE
                     and doc["rules"] == APPLICATION_RULES)
                    or (name == "infrastructure" and kind == "RoleBinding"
                        and meta["name"] == "namespace-reconciler")
                    or (name == "infrastructure" and (valid_port_forward(doc)
                        or valid_gateway_onboarding(doc, dev["database_initializer_object_id"])))), f"Unexpected RBAC {key}")
            if tenant:
                require(ns == tenant and kind in {"Deployment", "Service", "ConfigMap"},
                        f"Unexpected application object {key}")
                if kind == "Service":
                    require(doc["spec"].get("type", "ClusterIP") == "ClusterIP"
                            and not doc["spec"].get("externalIPs"), f"External Service {key}")
    for kind in ("Role", "RoleBinding"):
        require((kind, "gateway", "gateway-onboarding") in objects, "Missing gateway onboarding RBAC")
    for ns in PORT_FORWARD_NAMESPACES:
        for kind in ("Role", "RoleBinding"):
            require((kind, ns, f"{ns}-port-forward") in objects, f"Missing port-forward {kind} in {ns}")
    require(seen == set(expected), f"Missing layers {set(expected) - seen}")
    require({n for k, _, n in objects if k == "Namespace"} == tenants | {"database-init"},
            "Namespace drift")
    require(("NetworkPolicy", "database-init", "private-postgres-only") in objects,
            "Missing database initializer network policy")
    for ns in tenants | {"database-init"}:
        labels = objects["Namespace", None, ns]["metadata"]["labels"]
        for mode in ("enforce", "audit", "warn"):
            require(labels["pod-security.kubernetes.io/" + mode] == "restricted", f"PSA drift in {ns}")
        if ns == "database-init":
            continue
        for kind, name in [("ResourceQuota", "tenant"), ("LimitRange", "defaults"),
                           ("ServiceAccount", "runtime"), ("Role", "platform-application-reconciler")]:
            require((kind, ns, name) in objects, f"Missing {kind} in {ns}")
        binding = objects["RoleBinding", ns, "namespace-reconciler"]
        require(binding["roleRef"] == {"kind": "Role", "name": "platform-application-reconciler",
                                       "apiGroup": "rbac.authorization.k8s.io"}
                and binding["subjects"] == [{"kind": "ServiceAccount", "namespace": namespace,
                                            "name": "reconcile-" + ns}]
                and ("ServiceAccount", namespace, "reconcile-" + ns) in objects,
                f"Invalid reconciler binding in {ns}")


def scan(out):
    subprocess.run(["kubeconform", "-strict", "-summary", "-exit-on-error",
                    "-kubernetes-version", "1.36.0",
                    "-schema-location", K8S + "v1.36.0-standalone-strict/{{.ResourceKind}}{{.KindSuffix}}.json",
                    "-schema-location", CRDS + "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json",
                    out], check=True)
    report = json.loads(subprocess.check_output([
        "trivy", "config", "--skip-check-update", "--misconfig-scanners", "kubernetes",
        "--severity", "HIGH,CRITICAL", "--format", "json", out]))
    require(report.get("Results"), "Trivy did not scan any resources")
    failures = []
    for result in report["Results"]:
        for issue in result.get("Misconfigurations", []):
            print(result["Target"], issue["ID"], issue["Title"])
            # Only the exact tenant Roles and bindings verified in build() may manage Services.
            if (result["Target"] == "policies.yaml" and issue["ID"] == "KSV-0056"
                    and issue["Message"].startswith(f"Role '{ROLE}' ")):
                print("Accepted namespace-scoped Service reconciliation permission")
                continue
            failures.append(issue["ID"])
    require(not failures, f"Trivy found {len(failures)} high or critical issues")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        rendered = Path(temp) / "rendered"
        rendered.mkdir()
        build(rendered)
        scan(rendered)
