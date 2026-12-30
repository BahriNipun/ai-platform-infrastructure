# Private PostgreSQL for LiteLLM

The platform Terraform pipeline owns this dev dependency. The gateway release
pipeline only promotes its application image. Local Compose remains independent.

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
   power operations, subnet delegation, private DNS zone and link operations,
   and secret management on the gateway vault. The runtime keeps read access.
2. Set protected secret variables on terraform-infra for POSTGRES_ADMIN_PASSWORD
   (20+ characters meeting Azure password rules) and LITELLM_DB_PASSWORD
   (a distinct random 32–100 character value using letters, digits, _ or -).
   Both use ephemeral inputs and write-only provider arguments. Retain the
   originals in a secure credential store. Never commit or log them.
3. Check the server name in environments/dev/variables.yml is available. Run terraform-infra plan, inspect
   costs and changes, then apply. The private subnet is 10.40.1.0/27. The
   gateway policy permits LiteLLM egress to that subnet on TCP 5432.
4. Merge the Flux infrastructure changes to main before running apply. Keep AKS
   and PostgreSQL running. The dev service connection needs cluster user
   credential access and permission to assign Azure Kubernetes Service RBAC
   Writer on the dedicated `database-init` namespace to its configured Entra
   service principal object ID. Keep other workloads and Secrets out of this
   namespace. Writer can manage pods, policies and Secrets there.
5. On apply, Terraform creates the database and writes `litellm-database-url`
   to the gateway vault. The hosted agent uses Azure CLI, kubectl and kubelogin
   to start a temporary PostgreSQL client in AKS. Flux supplies the restricted
   namespace and a policy allowing DNS and private PostgreSQL egress. The client
   verifies the server certificate and hostname. Passwords travel over exec
   stdin and are absent from the pod manifest.
6. Look for `PASS LiteLLM database login and public schema USAGE and CREATE`.
   [Initialization](../pipelines/scripts/initialize-litellm.py) runs on every
   apply. It creates a missing login, reapplies grants and checks the application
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
   Merge the generated `gateway/litellm-runtime` SecretProviderClass in
   `gitops/infrastructure/runtime.yaml` after the add-on is installed. Check
   `kubectl -n gateway get secretproviderclass litellm-runtime` before changing
   the LiteLLM replica count from zero to one in a reviewed gateway overlay PR.
   The first pod mount triggers creation of the Kubernetes Secret. The Secret
   can disappear when the last consuming pod is removed. Verify rollout with
   `kubectl -n gateway rollout status deployment/litellm`. Restart the pods
   after rotating secrets because environment variables are read at startup.
   Never give LiteLLM the administrator login.

Increment password_version for administrator rotation. For application
rotation coordinate the SQL change, app_password_version increment, vault
update and gateway restart. The two passwords rotate independently.

## Data retention

Export and test a restore outside the sandbox before deletion. Stop LiteLLM
and disconnect other database clients. Both destructive actions run without
another prompt in the platform Terraform pipeline.

- `destroy-database` targets only the LiteLLM database. The pipeline applies
  the saved plan only when exactly that database will be deleted. The server,
  network, Key Vault URL and backend remain in place. Server charges continue.
  The next platform `apply` recreates an empty database. Reapply the SQL grants
  and restore data or run migrations before restarting LiteLLM.
- `destroy` tears down the dev platform including PostgreSQL, AKS and the
  registry. Include backend also removes Terraform storage and state history.

Use the lifecycle stop action to pause compute while retaining data.
