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

The infrastructure pipeline installs the Azure Flux extension and configures reconciliation from [gitops/dev](gitops/dev) on `main`. The source and target namespace are set in [variables.yml](environments/dev/variables.yml). Keep secrets out of this public repository.

Before applying, make sure `Microsoft.KubernetesConfiguration` is registered and the GitOps directory is on the remote branch. Run `terraform-infra` with `plan`, review the extension and configuration, then run `apply`. No separate bootstrap pipeline is needed for Flux.

Check the AKS GitOps configuration named `platform` for compliance and run `kubectl -n platform-gitops get configmap gitops-bootstrap -o yaml`. The expected value of `data.environment` is `dev`. Reconciliation is limited to that namespace. Removing a manifest from Git does not delete the live object because pruning is disabled.

## Workload identity and Key Vault

For each configured namespace, Terraform provisions a runtime identity and a dedicated Standard vault. The identity can read secrets only in its own vault. The vault uses an authenticated public endpoint. A trusted secret administrator supplies values outside Terraform and Git. Review retention before removing a namespace. Purge protection prevents immediate name reuse after deletion.

After infrastructure apply, the platform operator can use the downloaded deployment contract to install the service account in an existing namespace. For example, from the artifact directory with the dev cluster selected:

```powershell
$contract = Get-Content ./inference.json -Raw | ConvertFrom-Json
$contract.service_account | ConvertTo-Json -Depth 6 | kubectl apply -f -
```

Restrict who can create pods or change service accounts in that namespace. Set the following fields on the Deployment pod template:

```yaml
spec:
  template:
    metadata:
      labels:
        azure.workload.identity/use: "true"
    spec:
      serviceAccountName: runtime
```

Pass the contract's `key_vault_uri` to the application's Azure Key Vault SDK and authenticate using `WorkloadIdentityCredential`. Verify that a known secret can be read without logging its value and that access to another application's vault is denied. The Flux bootstrap configuration cannot install accounts across tenant namespaces.

## Validate locally

CI checks formatting, backend settings and Terraform configuration. Bootstrap and infrastructure deployments run `terraform validate` after initializing their respective roots.

From a clean checkout with Terraform 1.14.6 on PATH and PowerShell 7.3 or later, run the same checks as CI.

```powershell
pwsh -NoProfile -File ./pipelines/validate.ps1
```

Python needs the Europe/Amsterdam time zone database. On Windows, install the tzdata package if missing with `python -m pip install tzdata`. The first initialization downloads locked AzureRM 4.64.0 packages. No Azure login, backend, kubeconfig or subscription values are needed.
