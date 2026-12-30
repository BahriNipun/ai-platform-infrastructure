"""Create a gateway key once under the dev pipeline lock. Never read or rotate an existing key."""
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

NAME = "litellm-master-key"


def ensure(contract):
    match = re.fullmatch(r"https://(kv-gateway-[a-f0-9]{10})\.vault\.azure\.net/", contract["key_vault_uri"])
    if contract["namespace"] != "gateway" or not match:
        raise ValueError("Unexpected gateway vault contract")
    vault = match.group(1)
    args = ["az", "keyvault", "secret"]
    metadata = json.loads(subprocess.check_output(
        args + ["list", "--vault-name", vault, "--output", "json", "--only-show-errors"]))
    for item in metadata:
        if item["name"].lower() == NAME:
            if not item["attributes"]["enabled"]:
                raise SystemExit("Existing gateway master key is disabled. Review it before proceeding.")
            print("Keeping existing gateway master key.")
            return
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "key"
        path.touch(mode=0o600)
        path.write_text("sk-" + secrets.token_urlsafe(48), encoding="ascii")
        subprocess.run(args + ["set", "--vault-name", vault, "--name", NAME,
                               "--file", str(path), "--output", "none", "--only-show-errors"],
                       check=True, stdout=subprocess.DEVNULL)
    print("Created gateway master key.")


if __name__ == "__main__":
    ensure(json.loads(Path(sys.argv[1]).read_text()))
