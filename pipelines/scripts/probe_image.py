"""Provision the GitOps network probe by digest after platform apply."""
import json
from pathlib import Path
import re
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKLOAD = ROOT / "gitops/applications/acceptance/workload.yaml"
REPOSITORY = "platform/identity-probe"


def target(contracts, workload):
    servers = {contract["registry_login_server"] for contract in contracts.values()}
    server, = servers
    if not re.fullmatch(r"[a-z0-9]{5,50}\.azurecr\.io", server):
        raise ValueError("Invalid Terraform registry login server")
    deployment, = [doc for doc in yaml.safe_load_all(workload)
                   if doc and doc["kind"] == "Deployment"
                   and doc["metadata"]["name"] == "platform-acceptance"]
    containers = deployment["spec"]["template"]["spec"]["containers"]
    image, = [c["image"] for c in containers if c["name"] == "probe"]
    prefix = f"{server}/{REPOSITORY}@"
    if not image.startswith(prefix) or not re.fullmatch(r"sha256:[0-9a-f]{64}", image[len(prefix):]):
        raise ValueError("Expected the probe pinned by SHA-256 in the Terraform registry")
    return server.split(".")[0], image[len(prefix):]


def acr(*args):
    return subprocess.check_output(["az", "acr", *args, "--only-show-errors", "-o", "json"],
                                   text=True)


def ensure(registry, digest):
    # An empty registry has no probe repository. Never interpret a CLI error as absence.
    repositories = json.loads(acr("repository", "list", "--name", registry))
    present = False
    if REPOSITORY in repositories:
        manifests = json.loads(acr("manifest", "list-metadata", "--registry", registry,
                                   "--name", REPOSITORY))
        present = any(item["digest"] == digest for item in manifests)
    if present:
        print(f"Already present: {REPOSITORY}@{digest}")
        return

    tag = "python-" + digest.split(":")[1][:16]
    acr("import", "--name", registry, "--source", f"docker.io/library/python@{digest}",
        "--image", f"{REPOSITORY}:{tag}")
    imported = json.loads(acr("repository", "show", "--name", registry,
                              "--image", f"{REPOSITORY}:{tag}"))
    if imported["digest"] != digest:
        raise RuntimeError(f"Imported probe digest differs from {digest}")
    print(f"Verified import: {REPOSITORY}@{digest}")


if __name__ == "__main__":
    contracts = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ensure(*target(contracts, WORKLOAD.read_text(encoding="utf-8")))
