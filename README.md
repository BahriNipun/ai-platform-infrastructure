# Shared AI platform on AKS

Use the [Azure DevOps setup guide](docs/setup.md) to configure the shared `sc-dev` service connection and a single `dev` environment with an exclusive lock. The infrastructure Terraform root is [terraform/platform](terraform/platform). Edit [variables.yml](environments/dev/variables.yml) for Azure IDs, names, regions, networking and capacity. The infrastructure pipeline defaults to Kubernetes 1.36.6. Set `aksVersion` to override it with an exact GA patch supported in North Europe.

## Run the sandbox

| Goal | Pipeline | Selection |
|---|---|---|
| Create or verify Terraform storage | [terraform-bootstrap](pipelines/terraform-bootstrap.yml) | Run `plan`, then `apply` |
| Preview changes and monthly cost | [terraform-infra](pipelines/terraform-infra.yml) | `plan` |
| Deploy the platform | terraform-infra | `apply` |
| Pause or resume AKS | [cluster-lifecycle](pipelines/cluster-lifecycle.yml) | `stop` or `start` |
| Delete dev and keep Terraform storage | terraform-infra | `destroy` |
| Delete dev and both Terraform states | terraform-infra | `destroy` with **Include backend** |

**Apply and destroy run without a second prompt.** Apply creates a fresh plan and can replace resources. Full teardown deletes both resource groups, registry images and state history. Keep backups outside the sandbox. To rebuild, restore the [first-run permissions](docs/setup.md#terraform-owns-both-resource-groups) and start with bootstrap.

Stopping AKS leaves billable resources in place. See [shutdown and session expiry](docs/lifecycle.md), [costs and teardown](docs/provisioning.md), [architecture](docs/foundation.md) and [requirements](REQUIREMENTS.md).

## Flux v2 GitOps

Terraform installs the Azure Flux extension and a cluster-scoped bootstrap in `platform-gitops`. The Azure-managed `platform` GitRepository reads public `main` anonymously over HTTPS without Git write credentials. Protect main and require platform review of all changes, especially [source settings](environments/dev/variables.yml), [bootstrap](gitops/dev), and privileged manifests. Anyone able to change the bootstrap can administer the cluster.

The bootstrap has a ten-minute timeout. Each child waits for health with a five-minute timeout, retries failures after one minute and reconciles every ten minutes. Flux uses `dependsOn` to gate each step on readiness.

1. [Tenants](gitops/tenants) provisions the six dev namespaces with restricted Pod Security enforcement. Review existing workloads for compatibility before applying.
2. [Policies](gitops/policies) installs a Role, ResourceQuota, LimitRange and network policies in each namespace.
3. [Infrastructure](gitops/infrastructure) binds each reconciliation account to its namespace Role and creates the separate runtime account.
4. [Applications](gitops/applications) reconcile independently using those accounts. Add Deployments, Services and ConfigMaps to the appropriate namespace directory and list them in its kustomization. These directories start empty. A deployment can run as a runtime identity in that namespace, so review application changes accordingly.

Only application reconcilers prune removed resources. Deleting an application Kustomization orphans its inventory. To retire an app, first remove its resources from Git, verify pruning, then remove the reconciler and retire its RBAC separately. Bootstrap and shared layers retain removed objects, including obsolete grants.

Register `Microsoft.KubernetesConfiguration`, merge the hierarchy to main and review the `terraform-infra` plan for scope replacement before applying. An existing namespace-scoped bootstrap may fail until the scope changes. Check the AKS GitOps configuration and verify the source and all ten child Kustomizations are Ready. With impersonation privileges, expect yes, no and no for these authorization checks.

```powershell
kubectl -n platform-gitops get gitrepositories.source.toolkit.fluxcd.io,kustomizations.kustomize.toolkit.fluxcd.io
$account = 'system:serviceaccount:platform-gitops:reconcile-inference'
kubectl auth can-i patch deployments -n inference --as=$account
kubectl auth can-i patch deployments -n gateway --as=$account
kubectl auth can-i create namespaces --as=$account
```

After migration, manually remove the retained marker with `kubectl -n platform-gitops delete configmap gitops-bootstrap --ignore-not-found`.

## Tenant defaults

The [shared policy base](gitops/policies/base) applies to all six namespaces. The [inference overlay](gitops/policies/inference) allows extra space for model storage and rolling updates. These are starting budgets. Check actual node allocatable resources and system reservations before rollout.

| Namespace | Pods | CPU requests / limits | Memory requests / limits | Ephemeral storage requests / limits |
| --- | --- | --- | --- | --- |
| inference | 8 | 1200m / 5 | 3Gi / 5Gi | 12Gi / 24Gi |
| Each other tenant | 8 | 350m / 2 | 1Gi / 2Gi | 2Gi / 4Gi |

Default deny allows DNS to CoreDNS. Pods labeled for workload identity also get TCP 443 to the AzureActiveDirectory and AzureKeyVault.NorthEurope IPv4 service tag ranges. These shared ranges allow other endpoints within the tags. Vault RBAC enforces isolation. Refresh ranges through the infrastructure pipeline when Azure publishes updates. Add explicit rules for application traffic and model downloads. NetworkPolicies are additive, so review any pre-existing allows.

If the earlier ClusterRole configuration was deployed, verify the new `namespace-reconciler` bindings first. Review and retire the old `application-reconciler` bindings and then the `platform-application-reconciler` ClusterRole if unused. Shared pruning is disabled.

Verify each tenant after Flux reports Ready.

```powershell
foreach ($ns in 'inference','gateway','agents','evaluation','meal-api','meal-web') {
  kubectl get namespace $ns --show-labels
  kubectl -n $ns get resourcequota,limitrange,role,rolebinding,networkpolicy
  kubectl -n $ns get serviceaccount runtime -o yaml
}
```

## Workload identity and Key Vault

For each configured namespace, Terraform provisions a runtime identity and a dedicated Standard vault. The identity can read secrets only in its own vault. The vault uses an authenticated public endpoint. A trusted secret administrator supplies values outside Terraform and Git. Review retention before removing a namespace. Purge protection prevents immediate name reuse after deletion.

### Identity publication

After apply, [the infrastructure pipeline](pipelines/terraform-infra.yml) renders service accounts, service tag ranges and verification overlays from the Terraform deployment contracts and Azure service tags. Only reviewed manifests reach Flux. The generator allowlists public fields and excludes Terraform state, credentials and secret values. For drift, configure the protected Azure DevOps secret variable `identityPrToken` on terraform-infra with GitHub contents and pull requests write access limited to this repository. Protect main against direct writes. Flux retains anonymous read access. Without the token, the publication step fails on changes after the infrastructure apply has completed. Check the latest PR before rerunning.

Merge the initial GitOps changes before removing the old Terraform substitutions. Review the namespace, client ID and vault pairs in each generated PR. After an identity changes, roll existing pods through a reviewed Deployment template change so the admission webhook injects the new client ID. The [shared component](gitops/applications/identity) adds the workload identity pod label and selects `runtime` for Deployments in the six overlays. Restrict workload creation in each namespace. Use `WorkloadIdentityCredential` with the contract's `key_vault_uri` in application code.

### Verify isolation

Flux runs six [verification Jobs](gitops/identity-checks) after infrastructure is ready. Each requires a matching injected client ID, a federated token exchange, HTTP 200 for listing one page of secret metadata in its own vault and HTTP 403 with ForbiddenByRbac in another tenant's vault. No secret values are requested. These checks cover one foreign vault per tenant. They run independently of application reconciliation.

```powershell
kubectl -n platform-gitops get kustomization identity-checks
kubectl get jobs -A -l app.kubernetes.io/name=vault-access
kubectl logs -n inference -l app.kubernetes.io/name=vault-access --tail=10
```

Look for six completed Jobs and both PASS messages per Job. A failed Job remains for diagnosis. To rerun, delete the specific completed or failed Job with operator permissions and let Flux recreate it. After rebuilding the registry, restore the pinned verifier before reconciliation.

```sh
az acr import --name acrnipunailabsdev --source docker.io/library/python@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e --image platform/identity-probe:py313-2dafa4c95926 --only-show-errors
```

## Validate locally

CI checks formatting, backend settings and Terraform configuration. Bootstrap and infrastructure deployments run `terraform validate` after initializing their respective roots.

From a clean checkout with Terraform 1.14.6 on PATH and PowerShell 7.3 or later, run the same checks as CI.

```powershell
pwsh -NoProfile -File ./pipelines/validate.ps1
```

Python needs the Europe/Amsterdam time zone database. On Windows, install the tzdata package if missing with `python -m pip install tzdata`. The first initialization downloads locked AzureRM 4.64.0 packages. No Azure login, backend, kubeconfig or subscription values are needed.
