"""Shared configuration and Azure CLI helpers for cost and lifecycle scripts."""
import json
import re
import subprocess
from pathlib import Path
from uuid import UUID


def config():
    root = Path(__file__).resolve().parents[2] / "environments"
    result = subprocess.run(
        ["terraform", "console", "-no-color"], cwd=root,
        input='jsonencode(yamldecode(yamldecode(file("dev/variables.yml")).variables.infrastructure))\n',
        text=True, check=True, capture_output=True)
    return json.loads(json.loads(result.stdout))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def az(*args):
    result = subprocess.check_output(
        ["az", *args, "--only-show-errors", "-o", "json"], text=True)
    return json.loads(result) if result.strip() else None


def expected_identity(env):
    target = env.get("azure", {})
    for key in ("subscription_id", "tenant_id"):
        value = target.get(key)
        require(isinstance(value, str) and
                re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value, re.I) and UUID(value).int,
                f"Set azure.{key} to a nonzero GUID in environments/dev/variables.yml")
    return target


def check_identity(account, env):
    target = expected_identity(env)
    require(UUID(account["id"]) == UUID(target["subscription_id"]), "Unexpected Azure subscription")
    require(UUID(account["tenantId"]) == UUID(target["tenant_id"]), "Unexpected Azure tenant")
    require(account["state"] == "Enabled", "Subscription disabled")
    return target


def group_exists(name, region=None):
    present = az("group", "exists", "-n", name)
    require(isinstance(present, bool), "Could not determine resource group existence")
    if present and region:
        require(az("group", "show", "-n", name)["location"] == region,
                f"Unexpected location for resource group {name}")
    return present
