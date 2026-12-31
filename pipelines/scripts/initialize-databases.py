"""Run a short-lived PostgreSQL client inside dev AKS from terraform-infra."""
import json
import os
from pathlib import Path
import re
import subprocess
import time

IMAGE = "postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93"


def bootstrap_sql():
    # The disposable client receives a single psql stream, without a mounted checkout.
    root = Path(__file__).parent
    roles = (root / "database-roles.sql").read_text(encoding="utf-8")
    schema = (root / "meal-coach.sql").read_text(encoding="utf-8")
    return roles.replace(r"\i meal-coach.sql", schema)


CLIENT = r"""
set -eu
IFS= read -r PGPASSWORD
IFS= read -r LITELLM_DB_PASSWORD
IFS= read -r MEAL_DB_PASSWORD
export PGPASSWORD LITELLM_DB_PASSWORD MEAL_DB_PASSWORD PGDATABASE=litellm PGCONNECT_TIMEOUT=10
psql -X -qw -v ON_ERROR_STOP=1 -U platformadmin -f -
check_access() {
  result=$(psql -X -Atqw -v ON_ERROR_STOP=1 -U "$1" -d "$2" -c "
    SELECT current_user = '$1' AND has_schema_privilege('public','USAGE')
           AND has_schema_privilege('public','CREATE') = ('$1' = 'litellm')
           AND NOT has_database_privilege('$3','CONNECT')")
  test "$result" = t
}
export PGPASSWORD="$LITELLM_DB_PASSWORD"
check_access litellm litellm meal_coach
export PGPASSWORD="$MEAL_DB_PASSWORD"
check_access meal_api meal_coach litellm
psql -X -qw -v ON_ERROR_STOP=1 -U meal_api -d meal_coach -c "
  SELECT 1 FROM public.users, public.meals, public.meal_analysis, public.glucose_readings,
                public.user_patterns, public.insights, public.food_patterns LIMIT 0" >/dev/null
"""


def pod():
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"generateName": "database-init-", "namespace": "database-init"},
        "spec": {
            "restartPolicy": "Never", "activeDeadlineSeconds": 300,
            "automountServiceAccountToken": False,
            "securityContext": {"runAsNonRoot": True, "runAsUser": 65532,
                                "seccompProfile": {"type": "RuntimeDefault"}},
            "containers": [{
                "name": "client", "image": IMAGE, "command": ["sleep", "300"],
                "securityContext": {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                                    "capabilities": {"drop": ["ALL"]}},
                "resources": {"requests": {"cpu": "20m", "memory": "32Mi"},
                              "limits": {"cpu": "250m", "memory": "128Mi"}},
                "env": [
                    {"name": "PGHOST", "value": "psql-nipunailabs-dev.postgres.database.azure.com"},
                    {"name": "PGSSLMODE", "value": "verify-full"},
                    {"name": "PGSSLROOTCERT", "value": "/etc/ssl/certs/ca-certificates.crt"},
                ],
            }],
        },
    }


def kube(*args, **kwargs):
    return subprocess.run(["kubectl", "-n", "database-init", *args], text=True,
                          timeout=200, **kwargs)


def main():
    admin = os.environ.pop("POSTGRES_ADMIN_PASSWORD")
    app = os.environ.pop("LITELLM_DB_PASSWORD")
    meal = os.environ.pop("MEAL_DB_PASSWORD")
    if (len(admin) < 20 or "\n" in admin or "\r" in admin or len({admin, app, meal}) != 3
            or not all(re.fullmatch(r"[A-Za-z0-9_-]{32,100}", pw) for pw in (app, meal))):
        raise SystemExit("Invalid PostgreSQL credentials format.")
    # Allow for initial Flux reconciliation and Azure role propagation.
    for attempt in range(41):
        result = kube("get", "networkpolicy", "private-postgres-only", "--request-timeout=8s",
                      capture_output=True)
        if result.returncode == 0:
            break
        if attempt == 40:
            raise SystemExit("Check database-init Flux policy, AKS connectivity and sc-dev RBAC.")
        time.sleep(10)
    name = kube("create", "-f", "-", "-o", "name", input=json.dumps(pod()),
                capture_output=True, check=True).stdout.strip()
    try:
        kube("wait", "--for=condition=Ready", "--timeout=150s", name, check=True)
        # Credentials travel only over stdin. Suppress SQL diagnostics that may echo values.
        result = kube("exec", "-i", name, "--", "sh", "-c", CLIENT,
                      input=admin + "\n" + app + "\n" + meal + "\n" + bootstrap_sql(), capture_output=True)
        if result.returncode:
            raise SystemExit("Database initialization failed. Check private DNS, TLS, credentials and grants.")
        print("PASS LiteLLM and Meal Coach logins, Meal Coach schema and database isolation")
    finally:
        kube("delete", name, "--ignore-not-found", "--wait=false", check=True)


if __name__ == "__main__":
    main()
