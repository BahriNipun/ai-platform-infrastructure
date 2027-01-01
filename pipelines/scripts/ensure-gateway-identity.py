"""Dev bootstrap. Only public audience and certificate data enter Git."""
import base64
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import time
from uuid import UUID

import yaml


NAME = "ai-labs-dev-gateway"
HOST = "litellm.gateway.svc.cluster.local"
CERT = "gateway-tls-pem"
GRAPH = "https://graph.microsoft.com/v1.0"


def az(*args):
    result = subprocess.check_output(["az", *args, "-o", "json", "--only-show-errors"])
    return json.loads(result) if result.strip() else None


def graph(method, path, body=None):
    args = ["rest", "--method", method, "--url", GRAPH + path]
    if body is not None:
        args += ["--body", json.dumps(body)]
    return az(*args)


def audience():
    # The service principal behind sc-dev owns this dedicated, single-tenant app.
    found = graph("GET", f"/applications?$filter=displayName%20eq%20'{NAME}'")["value"]
    if not found:
        app = graph("POST", "/applications", {"displayName": NAME, "signInAudience": "AzureADMyOrg",
                    "tags": ["ai-labs-gateway-managed"]})
    else:
        app, = found
    if ("ai-labs-gateway-managed" not in app.get("tags", []) or
            app["signInAudience"] != "AzureADMyOrg"):
        raise ValueError("Unexpected gateway application ownership or tenant configuration")
    client = str(UUID(app["appId"]))
    audience_uri = "api://" + client
    if app.get("identifierUris") not in (None, [], [audience_uri]):
        raise ValueError("Unexpected existing audience")
    if (app.get("identifierUris") != [audience_uri] or
            app.get("api", {}).get("requestedAccessTokenVersion") != 2 or
            not any(c["name"] == "idtyp" for c in (app.get("optionalClaims") or {}).get("accessToken", []))):
        graph("PATCH", "/applications/" + str(UUID(app["id"])), {
            "identifierUris": [audience_uri], "api": {"requestedAccessTokenVersion": 2},
            "optionalClaims": {"accessToken": [{"name": "idtyp", "essential": True}]}})
    if not graph("GET", f"/servicePrincipals?$filter=appId%20eq%20'{client}'")["value"]:
        graph("POST", "/servicePrincipals", {"appId": client})
    return client


def certificate(vault):
    args = ["--vault-name", vault, "--name", CERT]
    if not any(item["name"] == CERT for item in az("keyvault", "certificate", "list", "--vault-name", vault)):
        policy = {"issuerParameters": {"name": "Self"},
                  "keyProperties": {"exportable": True, "keyType": "RSA", "keySize": 2048},
                  "secretProperties": {"contentType": "application/x-pem-file"},
                  "x509CertificateProperties": {"subject": "CN=" + HOST, "validityInMonths": 12,
                       "subjectAlternativeNames": {"dnsNames": [HOST]},
                       "keyUsage": ["digitalSignature", "keyEncipherment"],
                       "ekus": ["1.3.6.1.5.5.7.3.1"]}}
        az("keyvault", "certificate", "create", *args, "--policy", json.dumps(policy))
        for _ in range(30):
            if any(item["name"] == CERT for item in az("keyvault", "certificate", "list", "--vault-name", vault)):
                break
            time.sleep(2)
    item = az("keyvault", "certificate", "show", *args)
    if (not item["attributes"]["enabled"] or
            item["policy"]["secretProperties"]["contentType"] != "application/x-pem-file" or
            item["policy"]["x509CertificateProperties"]["subjectAlternativeNames"]["dnsNames"] != [HOST]):
        raise ValueError("Unexpected dev certificate")
    return ssl.DER_cert_to_PEM_cert(base64.b64decode(item["cer"], validate=True))


def render(contract):
    match = re.fullmatch(r"https://(kv-gateway-[a-f0-9]{10})\.vault\.azure\.net/", contract["key_vault_uri"])
    if contract["namespace"] != "gateway" or not match:
        raise ValueError("Unexpected gateway vault")
    client = audience()
    pem = certificate(match[1])
    docs = [{"apiVersion": "v1", "kind": "ConfigMap",
             "metadata": {"name": "gateway-identity", "namespace": ns},
             "data": {"audience": client, **({"ca.crt": pem} if ns == "meal-api" else {})}}
            for ns in ("gateway", "meal-api")]
    return yaml.safe_dump_all(docs, sort_keys=False)


if __name__ == "__main__":
    data = render(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")))
    root = Path("gitops/infrastructure")
    (root / "gateway-identity.yaml").write_text(data)
    k = root / "kustomization.yaml"
    if "gateway-identity.yaml" not in yaml.safe_load(k.read_text())["resources"]:
        k.write_text(k.read_text().rstrip() + "\n  - gateway-identity.yaml\n")
