# One-time Azure DevOps setup

## Enable validation now

1. In Azure DevOps project `nipun-ai-labs`, connect the Azure Pipelines GitHub App to this repository only. Grant access to a Microsoft-hosted Ubuntu job. Confirm parallel job entitlement and cost.
2. Create pipeline `ci-validation` from GitHub using existing YAML `/pipelines/ci-validation.yml`. Leave variables, variable groups, secure files, environments and Azure connections empty. Keep fork secrets and elevated fork permissions disabled. Require maintainer review before running untrusted forks. Limit job token scope to the project and referenced repositories. Give the build service read access only.
3. Run main and open a docs-only PR. Verify both runs use hosted agents and finish without login or backend access. Require the resulting GitHub status check and independent review on main. Protect changes to YAML, scripts and Terraform. A deliberate formatting error should block merge. Revert it and verify green.

## Require GitOps validation on main

The Azure Pipelines definition [platform-gitops-validation](https://dev.azure.com/nipunailabs/89ffc91b-5e04-4d1d-b478-563cb9f5ebbd/_build?definitionId=8) uses [pipelines/gitops-validation.yml](../pipelines/gitops-validation.yml). Keep it disconnected from Azure service connections, environments, secret variables and privileged agent pools. The job checks every PR targeting main, including documentation changes, so a path filter cannot leave the required check pending.

1. Publish the YAML, installer, lint config and validator together. Confirm the Azure Pipelines GitHub App reports a successful run for that revision.
2. Before enabling cluster-scoped reconciliation, protect main with an active GitHub branch ruleset requiring pull requests and the exact successful GitOps check from the Azure Pipelines app. Preserve other required checks. Require review of changes to the validation pipeline, scripts and privileged Flux layers. Confirm direct pushes and failed checks block merges. Creating the Azure pipeline alone does not enforce this.
3. Verify with a test PR that grants a tenant Role access to Secrets. Expect the GitOps check to fail. Remove the change and confirm the new revision passes.

The job scans the checkout and fetched history using Gitleaks with redaction, lints YAML, renders the dev root and each referenced path using Kustomize, and builds all child Kustomizations using the Flux CLI in dry-run mode. Kubeconform uses pinned Kubernetes 1.36 and custom resource schemas. Missing schemas fail validation. Python checks tenant inventory, dependency order, reconciliation accounts, pruning, namespace boundaries, identity wiring and network policies.

Trivy evaluates rendered objects with bundled configuration checks. High and critical findings fail the job except KSV-0056 for the exact tenant deployment Roles that manage Services. Service changes can redirect traffic, so review selectors carefully. The validator checks the complete application rule set and corresponding RoleBindings and blocks changes to those permissions. Review this exception when updating application RBAC.

## Prepare privileged access

Use one Azure Resource Manager service connection named `sc-dev` for dev. Each AzureCLI@2 task sets azureSubscription directly. If you rename the connection, update [bootstrap](../pipelines/templates/bootstrap.yml), [infrastructure](../pipelines/terraform-infra.yml) and [cluster power](../pipelines/templates/power.yml). No secrets or queue-time endpoint selection are needed.

1. In nipun-ai-labs open Project settings → Service connections → New service connection → Azure Resource Manager. Select workload identity federation. Use one single-tenant app registration and service principal. For manual setup, enter the tenant, subscription and client IDs and copy the generated issuer and subject exactly to the app's federated credential with audience `api://AzureADTokenExchange` for Azure public cloud. Verify and save.
2. Disable access for all pipelines. Under Pipeline permissions explicitly authorize the pipelines using terraform-bootstrap.yml, terraform-infra.yml and cluster-lifecycle.yml. Keep ci-validation and PR jobs disconnected. Add protected main branch control on the connection. Do not add an approval check to sc-dev or the dev environment.
3. All GitHub repositories in nipun-ai-labs can use the same protected platform deployment workflow. If repositories are in separate Azure DevOps projects in the same organization, an organization administrator can use the connection's Security → Project permissions to share it. Confirm the local endpoint name and restrict pipeline permissions in each project. Keep mutating jobs together in nipun-ai-labs so they share the exclusive lock on `dev`. See [Microsoft's service connection permissions guide](https://learn.microsoft.com/en-us/azure/devops/pipelines/policies/service-connection-permissions?view=azure-devops).
4. Treat every job using sc-dev as privileged. Azure grants are cumulative for the shared principal. Approval gates and folders cannot restrict its token to a particular operation or namespace. Protect edits to YAML, templates and scripts. Keep application-controlled code and untrusted artifacts out of credentialed jobs. Future application releases should request a protected platform workflow with fixed repository-to-namespace mappings, approved digests and namespace-scoped deployment authorization. Direct use of sc-dev by application code would break tenant isolation. Prove the separate Kubernetes authorization boundary in Milestone 3 before onboarding.

### Manual Graph consent for gateway provisioning

Before enabling `provisionGatewayIdentity`, open the Entra app registration for
`sc-dev` using the client ID shown in the Azure DevOps service connection.
Under **API permissions**, select **Add a permission → Microsoft Graph →
Application permissions → Application.ReadWrite.OwnedBy**. Have an authorized
tenant administrator grant consent and verify the status shows **Granted**.
This permission is shared by all pipelines using `sc-dev`. Terraform and CI
do not grant or revoke it. Start a fresh pipeline run after consent.

### Expected Azure IDs

Set `variables.serviceConnection` to the Azure DevOps service connection name. Keep the nested settings indented under `variables.infrastructure: |`. In that block, set `azure.subscription_id` and `azure.tenant_id` once in [dev variables](../environments/dev/variables.yml). Bootstrap and lifecycle verify the Azure account. The infrastructure provider uses the configured subscription and tenant. No Azure DevOps variables or Library group are needed for these IDs. Keep credentials, tokens and client secrets out of Git. Protect changes to this file through main branch review.

Have a subscription administrator register Microsoft.Storage, Microsoft.Network, Microsoft.Compute, Microsoft.ContainerService, Microsoft.ContainerRegistry and Microsoft.ManagedIdentity.

For PostgreSQL permissions and pipeline secrets, see the [database setup](postgresql.md).

### Terraform owns both resource groups

Leave both groups absent for a fresh installation. Names and location come from [variables.yml](../environments/dev/variables.yml). Bootstrap creates `azurerm_resource_group.state` and protects it against destruction. Dev creates `module.platform.azurerm_resource_group.dev` in its own state. Infrastructure destroy preserves the backend unless you select Include backend. [Full sandbox teardown](provisioning.md#final-backend-decommission) requires deletion rights over both groups, plus blob access to all backend containers. Reserve both groups exclusively for their owning roots.

**First-run grants** differ from ongoing access. Before creation, give the shared federated identity subscription-level resource group read and write (`Microsoft.Resources/subscriptions/resourceGroups/read` and `Microsoft.Resources/subscriptions/resourceGroups/write`). Verify provider and name availability reads. Group creation permission alone cannot create resources inside the new group. See [Azure RBAC scope inheritance](https://learn.microsoft.com/en-us/azure/role-based-access-control/scope-overview).

For one-pass creation, use time-limited permissions inherited from the subscription for the specific resource operations below. Bootstrap needs storage account, blob service, container and management policy operations plus Entra blob data access. Infrastructure needs AKS, network, managed identity, registry and restricted role assignment operations. Keep dev state access scoped to the existing state container. Review the impact on other resources before assigning any inherited permissions. Avoid subscription-wide Owner or Contributor. If these temporary rights are inappropriate for a shared subscription, split creation at a reviewed group-only Terraform apply in a protected job, retain its state securely, assign the scoped grants, then resume from that state. The standard pipelines assume one-pass access.

After creation, replace temporary access with the following scoped grants. Restore the creation permissions for a rebuild after teardown.

Grant these permissions to the same sc-dev principal. Each row describes which operation needs the grant. Remove temporary grants promptly.

| Operation | Scope and access |
| --- | --- |
| Bootstrap | Contributor on the state group and Storage Blob Data Contributor for bootstrap and state access during initial creation or recovery. Remove broad backend rights after bootstrap and restore only for authorized maintenance. |
| Infrastructure | Subscription Reader for inventory, Contributor on the dev group, Storage Blob Data Contributor on the tfstate container. Limit Role Based Access Control Administrator delegation on the dev group to Network Contributor, Managed Identity Operator, AcrPull and Key Vault Secrets User for service principals. Restrict the last role to runtime identities on their respective vaults. Register `Microsoft.KeyVault` before provisioning. |
| Lifecycle | Dev group Contributor already permits AKS read, start and stop. Assign Storage Blob Data Contributor on the session container after removing broad bootstrap access. |

Terraform assigns sc-dev **Key Vault Secrets Officer** on the gateway and meal-api vaults
and **Key Vault Certificates Officer** on the gateway vault. Allow the Terraform principal
to create and delete these assignments for its own object ID only at the corresponding
vault scopes when restricting RBAC delegation. Runtime identities retain Key Vault Secrets User.
Existing inherited grants remain effective until separately removed. If a new grant has not
propagated and Key Vault returns 403, verify the assignment and retry after propagation.

For cluster-wide namespace visibility, also allow sc-dev to assign and remove Azure Kubernetes Service RBAC Reader on the dev AKS cluster for only the user object IDs in `aks_reader_user_object_ids`. Keep this delegation separate from the service principal grants. After apply, verify with `kubectl auth can-i list namespaces` as the configured user.

Flux grants the named Entra user permission to forward any pod port in [inference](../gitops/infrastructure/inference-port-forward.yaml) and [gateway](../gitops/infrastructure/gateway-port-forward.yaml). Existing Reader access provides service and pod discovery. Verify with `kubectl --context aks-ai-labs-dev auth can-i create pods --subresource=portforward -n gateway`. Expect `yes` for gateway and inference and `no` for meal-web. Review changes to the username alongside the GitOps validator. To revoke access, set the binding's subjects to an empty list and update the validator before merging. Verify denial before deleting the manifests because infrastructure pruning is disabled.

Container scope is the storage account ARM ID followed by `/blobServices/default/containers/tfstate`. Assign no Azure roles to CI. Restrict connection administration to platform owners. Configure [resource checks](https://learn.microsoft.com/en-us/azure/devops/pipelines/process/approvals?view=azure-devops) outside YAML. Require protected refs/heads/main on privileged connections and environments. Create one environment named `dev`. Under Approvals and checks add an exclusive lock with no approval step. Authorize the named deployment pipelines. Use this same environment across dev release stages with sequential lock behavior. Remove any existing human approval checks on shared dev resources that could block unattended runs. If production is introduced, configure its approvals separately on `prod`. See [provisioning](provisioning.md) for the manual privileged pipelines.

## Backend handoff and recovery

Both Terraform roots read the tenant and subscription directly from [dev variables](../environments/dev/variables.yml). Bootstrap needs no tfvars file. For manual infrastructure recovery, copy `terraform/platform/terraform.tfvars.example` to `terraform/platform/terraform.tfvars` and set a supported Kubernetes patch. Remove old subscription and tenant assignments from local tfvars. Keep generated backend files and local tfvars outside Git. Treat backend location changes as state migrations. Supply ARM_CLIENT_ID, ARM_TENANT_ID, ARM_SUBSCRIPTION_ID, ARM_USE_OIDC=true and short-lived federation through the authorized task. For [Azure DevOps backend authentication](https://developer.hashicorp.com/terraform/language/backend/azurerm), supply ARM_OIDC_AZURE_SERVICE_CONNECTION_ID and expose the job token only to the protected task as SYSTEM_ACCESSTOKEN. Never put tokens in backend files or logs.

Bootstrap starts with local state on a secured runner. The first bootstrap apply creates the state group and storage from a saved plan, then migrates before the hosted runner is discarded. If interrupted after resource creation, recover by import on a secured runner. Terraform initializes its backend before reading locals. The following commands illustrate manual recovery. The helper uses Terraform's YAML decoder to render ignored backend files. Generate bootstrap configuration only after local creation and before migration, then regenerate before init on subsequent runs. Generate dev configuration before each dev init.

```powershell
# First migration from the repository root
./pipelines/scripts/Write-BackendConfig.ps1 -Target bootstrap
terraform -chdir=terraform/bootstrap init -migrate-state -lockfile=readonly
terraform -chdir=terraform/bootstrap state list

# Separate dev job
./pipelines/scripts/Write-BackendConfig.ps1 -Target dev
terraform -chdir=terraform/platform init -backend-config=dev.tfbackend -lockfile=readonly
```

Confirm migration interactively on the secured runner or use -force-copy only after checking the destination is empty. Subsequent bootstrap jobs use ordinary init. Dev starts remotely at tfstate/platform/dev.tfstate. Never migrate bootstrap into that key. Stop on any unexpected empty state.

Native blob leases serialize Terraform writers. On lock failure identify the owning run and wait. Only after confirming no writer remains, use terraform force-unlock with the recorded lock ID in the affected root. For 403s check federation claims, container scope and RBAC propagation. Never enable storage keys as a workaround.

For recovery freeze jobs, preserve the current blob and version ID, undelete a deleted container within 30 days, then promote the selected previous blob version to current using Entra data access. Check lineage, serial and resource IDs in a secure session and review a refresh-only plan before resuming. If local bootstrap state is lost before migration, import existing resources into the bootstrap root. Never recreate storage blindly. Keep version backups restricted and review retention costs. Normal teardown targets dev only.


### Existing groups

Existing groups already tracked at the same Terraform addresses need no migration. If a group exists without matching state, stop before applying. Inspect the subscription, region and full resource inventory. Recover missing state first. Only for approved adoption of an existing group, use Terraform import in a protected recovery session with the correct root and full ARM resource ID. Import any existing child resources as well. If bootstrap has no remote storage yet, keep its local state on that secured runner through storage creation and migration. Never delete an existing group to bypass the ownership check.

### Regional restrictions

The single `region: northeurope` setting in the dev YAML controls both resource groups, backend storage and workloads. Confirm subscription eligibility for each service before provisioning.

For [Azure location eligibility errors](https://learn.microsoft.com/en-us/azure/azure-resource-manager/troubleshooting/error-region-access-policy), verify access before changing regions. For a tracked dev group in another region, run plan and review the replacement. Check the group inventory before approving replacement or deletion. The infrastructure pipeline does not check whether the group is empty. Bootstrap still rejects a backend group in another region. Back up both Terraform states and plan a separate migration before replacing groups. Do not delete the active backend.
