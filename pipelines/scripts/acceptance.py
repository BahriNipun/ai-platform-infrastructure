"""Dev acceptance checks. Only the explicit drift command changes a live resource."""
import argparse
import copy
import datetime as dt
import json
import subprocess
import time


TENANTS = ("agents", "evaluation", "gateway", "inference", "meal-api", "meal-web")
NAME = "platform-acceptance"
CONTEXT = "aks-ai-labs-dev"
LABEL = "app.kubernetes.io/instance=" + NAME


def kubectl(ns, *args, body=None, reject=None):
    result = subprocess.run(
        ["kubectl", "--context", CONTEXT, "--request-timeout=20s", "-n", ns, *args],
        input=json.dumps(body) if body else None, capture_output=True, text=True)
    if reject:
        if result.returncode == 0 or reject not in result.stderr:
            raise SystemExit(f"{ns}: expected {reject}, received {result.stderr or 'accepted'}")
        print(ns, "PASS", reject)
    elif result.returncode:
        raise SystemExit(result.stderr)
    return result.stdout.strip()


def get(ns, *args):
    return json.loads(kubectl(ns, "get", *args, "-o", "json"))


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def baseline():
    active = {x["metadata"]["name"] for x in get("default", "namespaces")["items"]
              if x["status"]["phase"] == "Active"}
    require(set(TENANTS) <= active, f"Missing active tenants: {set(TENANTS) - active}")
    expected = {"platform-bootstrap", "tenants", "policies", "infrastructure",
                *("app-" + ns for ns in TENANTS)}
    namespace = "platform-gitops"
    revision = get(namespace, "gitrepositories.source.toolkit.fluxcd.io", "platform")["status"]["artifact"]["revision"]
    for obj in get(namespace, "kustomizations.kustomize.toolkit.fluxcd.io")["items"]:
        name, status = obj["metadata"]["name"], obj["status"]
        ready = any(c["type"] == "Ready" and c["status"] == "True" for c in status["conditions"])
        require(ready and not obj["spec"].get("suspend") and status["lastAppliedRevision"] == revision
                and status["observedGeneration"] == obj["metadata"]["generation"], f"{name} not current")
        expected.discard(name)
    require(not expected, f"Missing Flux layers: {expected}")
    print("PASS namespaces and Flux", revision)


def deployment_name(ns):
    return {"inference": "llm", "meal-api": "meal-api", "meal-web": "meal-web"}.get(ns, NAME)


def verify(version):
    baseline()
    for ns in TENANTS:
        deploy = get(ns, "deployment", deployment_name(ns))
        if ns in ("meal-api", "meal-web"):
            require(deploy["spec"].get("replicas", 1) > 0, f"{ns}: scaled to zero, cannot verify live traffic")
        status = deploy["status"]
        require(status.get("observedGeneration") == deploy["metadata"]["generation"]
                and status.get("availableReplicas") == status.get("updatedReplicas") == 1,
                f"{ns}: rollout incomplete")
        selector = "app=llm" if ns == "inference" else LABEL
        if ns in ("meal-api", "meal-web"):
            selector = f"app.kubernetes.io/instance={ns}"
        pods = get(ns, "pods", "-l", selector)["items"]
        require(len(pods) == 1, f"{ns}: expected one pod")
        pod = pods[0]
        if ns in ("inference", "meal-api", "meal-web"):
            container_name = "server" if ns == "inference" else ns
            server = next(c for c in pod["status"]["containerStatuses"] if c["name"] == container_name)
            require(server["ready"] and server["imageID"], f"{ns}: server is not ready")
            print(ns, "PASS", server["imageID"])
            continue
        require(pod["metadata"]["labels"]["app.kubernetes.io/version"] == version
                and all(c["ready"] and c["imageID"] for c in pod["status"]["containerStatuses"]),
                f"{ns}: unexpected release or unhealthy container")
        logs = kubectl(ns, "logs", pod["metadata"]["name"], "-c", "probe",
                       "--since=60s", "--timestamps", "--tail=12")
        checks = [line.split(maxsplit=1) for line in logs.splitlines() if " CHECK " in line]
        require(checks and checks[-1][1] == f"CHECK {ns} {version} PASS",
                f"{ns}: no recent passing network check\n{logs}")
        print(checks[-1][0], checks[-1][1], pod["metadata"]["uid"])


def admission():
    for ns in TENANTS:
        container = get(ns, "deployment", deployment_name(ns))["spec"]["template"]["spec"]["containers"][0]
        pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"generateName": "acceptance-"},
               "spec": {"automountServiceAccountToken": False, "restartPolicy": "Never",
                        "securityContext": {"runAsNonRoot": True, "runAsUser": 65532,
                                            "seccompProfile": {"type": "RuntimeDefault"}},
                        "containers": [{"name": "check", "image": container["image"],
                                        "securityContext": container["securityContext"],
                                        "resources": container["resources"]}]}}
        # Leave room for the running LLM within the namespace CPU quota.
        if ns == "inference":
            pod["spec"]["containers"][0]["resources"]["requests"]["cpu"] = "20m"
        args = ("create", "--dry-run=server", "-f", "-")
        # A valid control must pass admission before either negative result counts.
        kubectl(ns, *args, body=pod)
        large = copy.deepcopy(pod)
        resources = large["spec"]["containers"][0]["resources"]
        resources["requests"]["cpu"] = resources["limits"]["cpu"] = "10"
        kubectl(ns, *args, body=large, reject="exceeded quota: tenant")
        pod["spec"]["containers"][0]["securityContext"]["privileged"] = True
        kubectl(ns, *args, body=pod, reject='violates PodSecurity "restricted')


def drift():
    ns = "inference"
    key = "platform.ai/drift-test"
    def value():
        return get(ns, "deployment", deployment_name(ns))["metadata"]["annotations"].get(key)

    require(value() == "managed", "Missing managed test annotation")
    kubectl(ns, "annotate", "deployment", deployment_name(ns), key + "=changed", "--overwrite")
    require(value() == "changed", "Did not observe drift")
    deadline = time.monotonic() + 780
    while time.monotonic() < deadline:
        time.sleep(15)
        if value() == "managed":
            print("PASS managed annotation restored")
            return
    raise SystemExit("Drift not corrected within 13 minutes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("check", choices=["baseline", "verify", "admission", "drift"])
    parser.add_argument("--version", default="v1")
    args = parser.parse_args()
    print(dt.datetime.now(dt.timezone.utc).isoformat(), CONTEXT, args.check)
    if args.check == "verify":
        verify(args.version)
    else:
        {"baseline": baseline, "admission": admission, "drift": drift}[args.check]()
