# Shared private PostgreSQL for LiteLLM and Meal Coach

Terraform manages one private PostgreSQL 16 Flexible Server. Each application has a
separate database, login, vault and workload identity. Local Compose stays independent.

| Namespace | Database | Login | Key Vault secret | CSI provider and synced Secret |
| --- | --- | --- | --- | --- |
| gateway | litellm | litellm | litellm-database-url | litellm-runtime |
| meal-api | meal_coach | meal_api | meal-database-url | meal-api-runtime |

Both workloads share compute, storage, maintenance, backup and power state.
Adding Meal Coach does not provision another server or disk. Monitor aggregate load
and connection counts before scaling replicas. The existing cost table estimates
the server once and does not model incremental traffic or backups.

## Meal API deployment contract

During `terraform-infra` apply the database initializer runs [meal-coach.sql](../pipelines/scripts/meal-coach.sql)
as `platformadmin` in the `meal_coach` database. It creates seven tables and eight
named indexes in one transaction with the application grants. Repeated setup creates
missing objects and preserves existing rows. It does not alter existing column
definitions or load data from Supabase. Keep the standalone local copy in
`ai-meal-intelligence-coach/database/meal-coach.sql` identical.

In `meal-api`, use service account `runtime`,
pod labels `azure.workload.identity/use: "true"` and `app.kubernetes.io/instance: meal-api`,
and mount the `secrets-store.csi.k8s.io` volume read-only with
`secretProviderClass: meal-api-runtime`. Read `DATABASE_URL` from the matching
synced Secret. The URL uses SQLAlchemy's psycopg driver and verifies TLS against
`/etc/ssl/certs/ca-certificates.crt`. The [Meal API Deployment](../gitops/applications/meal-api/deployment.yaml) mounts it when scaled up.
No Meal API rollout or Supabase data import is part of provisioning.

The initializer revokes PUBLIC database privileges on both databases. Inventory
other clients first and explicitly authorize any required additional logins.
Each login has CONNECT on its own database. LiteLLM retains schema CREATE.
The Meal API gets schema USAGE and SELECT, INSERT, UPDATE and DELETE on its seven
tables. Only the platform needs to create Meal Coach tables. No application receives the administrator password.
Network policies constrain the destination subnet and port. PostgreSQL grants
enforce database isolation within the shared server.

Run `python pipelines/scripts/test-database-roles.py` with Docker to verify repeat
initialization, wrong-password rejection and isolation using a disposable server.
The test does not exercise Azure DNS, Key Vault, CSI or TLS.

## Cost decision

The platform always provisions PostgreSQL and includes it in the cost report. North Europe [Azure retail prices](https://prices.azure.com/api/retail/prices)
checked on 2026-12-29 give these approximate monthly amounts in EUR.

| Compute hours | PostgreSQL compute | Disk and private DNS | Added | Platform subtotal |
|---|---:|---:|---:|---:|
| 0 | 0.00 | 4.15 | 4.15 | 28.75 |
| 20 | 0.33 | 4.15 | 4.47 | 33.67 |
| 730 | 11.98 | 4.15 | 16.12 | 208.41 |

Totals use unrounded rates. The €30 threshold is advisory. DNS queries, extra
backup storage, network usage, pipeline capacity and taxes can add charges.
The estimate assumes AKS and PostgreSQL have equal compute hours. The B1ms
server uses 32 GiB fixed storage, seven days of local backups and no HA.
Monitor disk usage and burst credits. Storage will not grow automatically.

Use the existing cluster-lifecycle pipeline. Start brings PostgreSQL up first.
Stop and session expiry stop AKS first, then PostgreSQL. The 20:00 Amsterdam
schedule also checks the database when AKS is already stopped. Keep that
schedule active because [Azure restarts stopped servers after seven days](https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/how-to-stop-server).
Check both states after any failed operation or infrastructure apply.
A newly provisioned server starts running immediately.

## Provision through the platform pipeline

1. Confirm Microsoft.DBforPostgreSQL registration and B1ms availability in
   North Europe. Grant sc-dev the required Flexible Server management and
   power operations, subnet delegation, and private DNS zone and link operations.
   Terraform grants sc-dev secret management on the [gateway and meal-api vaults](setup.md#prepare-privileged-access). The runtime keeps read access.
2. Set protected secret variables on terraform-infra for POSTGRES_ADMIN_PASSWORD
   (20+ characters meeting Azure password rules), LITELLM_DB_PASSWORD and MEAL_DB_PASSWORD.
   Use distinct random application passwords of 32–100 letters, digits, underscores
   or hyphens. All three use ephemeral inputs and write-only provider arguments. Retain the
   originals in a secure credential store. Never commit or log them.
3. Check the server name in environments/dev/variables.yml is available. Run terraform-infra plan, inspect
   costs and changes, then apply. The private subnet is 10.40.1.0/27. The
   gateway and meal-api policies permit labeled clients to reach TCP 5432.
4. Merge the Flux infrastructure changes to main before running apply. Keep AKS
   and PostgreSQL running. The dev service connection needs cluster user
   credential access and permission to assign Azure Kubernetes Service RBAC
   Writer on the dedicated `database-init` namespace to its configured Entra
   service principal object ID. Keep other workloads and Secrets out of this
   namespace. Writer can manage pods, policies and Secrets there.
5. On apply, Terraform creates both databases and writes the connection URLs
   to their respective vaults. The hosted agent uses Azure CLI, kubectl and kubelogin
   to start a temporary PostgreSQL client in AKS. Flux supplies the restricted
   namespace and a policy allowing DNS and private PostgreSQL egress. The client
   verifies the server certificate and hostname. Passwords travel over exec
   stdin and are absent from the pod manifest.
6. Look for `PASS LiteLLM and Meal Coach logins, Meal Coach schema and database isolation`.
   [Initialization](../pipelines/scripts/initialize-databases.py) runs on every
   apply. It creates missing logins, reapplies grants and checks the application
   credentials. A mismatch fails verification without resetting the password.
   If initialization fails, Terraform changes have already applied. Check the
   Flux policy, role propagation, database power, DNS and credentials before
   retrying apply. An interrupted run may leave a terminated client pod after
   its five-minute deadline. Plan and destroy actions skip initialization.
7. Apply enables the AKS Key Vault CSI add-on. The pipeline uses sc-dev to
   list gateway secret metadata and create a random `litellm-master-key` only
   when absent. Existing keys are preserved. Keep the dev exclusive lock and
   avoid concurrent manual key changes. The gateway runtime identity reads
   both secrets from its own vault.
8. Configure `identityPrToken` on terraform-infra for the infrastructure PR.
   Merge both generated SecretProviderClass resources listed above in
   `gitops/infrastructure/runtime.yaml` after the add-on is installed. Check
   `kubectl -n gateway get secretproviderclass litellm-runtime` before changing
   the LiteLLM replica count from zero to one in a reviewed gateway overlay PR.
   The first pod mount triggers creation of the Kubernetes Secret. The Secret
   can disappear when the last consuming pod is removed. Verify rollout with
   `kubectl -n gateway rollout status deployment/litellm`. Restart the pods
   after rotating secrets because environment variables are read at startup.
   Never give LiteLLM the administrator login.

Increment password_version for administrator rotation. For application
rotation coordinate the SQL password change, protected pipeline variable update,
vault write and affected workload restart. Increment `app_password_version` for
LiteLLM or `meal_password_version` for Meal Coach. Apply never resets existing SQL logins.

## Data retention

Before destructive changes, export each affected database separately with pg_dump,
restore into an isolated server with pg_restore and verify application access and row
counts. Stop affected workloads and disconnect other database clients. Both destructive actions run without
another prompt in the platform Terraform pipeline.

- `destroy-database` targets only the LiteLLM database. The pipeline applies
  the saved plan only when exactly that database will be deleted. The server,
  Meal Coach database, network, Key Vault URLs and backend remain in place. Server charges continue.
  The next platform `apply` recreates an empty database. Reapply the SQL grants
  and restore any required data before restarting LiteLLM.
- `destroy` tears down the dev platform including PostgreSQL, AKS and the
  registry. Include backend also removes Terraform storage and state history.

Use the lifecycle stop action to pause compute while retaining data.
