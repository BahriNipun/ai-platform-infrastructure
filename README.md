# Shared AI platform on AKS

This repository defines the shared dev cluster and the workloads that Flux deploys to it. Terraform provisions Azure resources. Flux reads the reviewed manifests on `main` and reconciles six namespaces. The inference namespace runs Qwen on CPU. The Meal API namespace has a staged FastAPI Deployment. The remaining four namespaces retain network acceptance probes.

[Run the sandbox](#run-the-sandbox) | [Follow an inference release](#inference-releases) | [Check connectivity](#application-traffic) | [Verify vault access](#verify-isolation)

## Platform delivery

```mermaid
flowchart TD
    TF["Azure DevOps: terraform-infra"] -->|Terraform apply| Azure["AKS, ACR, managed identities and vaults"]
    TF -->|When access settings change| IdentityPR["Workload Identity & Access Configuration PR"]
    CI["kubernetes-ai-inference pipeline"] -->|PublishDev| Registry["Dev ACR: weights and CPU runtime"]
    CI -->|PromoteDev| ImagePR["Image digests and model checksum PR"]
    IdentityPR -->|Review and merge| Main["ai-platform-infrastructure / main"]
    ImagePR -->|Review and merge| Main
    Azure -->|Installs Flux| Bootstrap["platform-bootstrap"]
    Main -->|Flux reads gitops/dev| Bootstrap
    Bootstrap --> Tenants["tenants"]
    Tenants --> Policies["policies"]
    Policies --> Infra["infrastructure"]
    Infra --> Apps["Six independent app reconcilers"]
    Apps --> LLM["app-inference: llm Deployment and Service"]
    Apps --> Probes["Five acceptance workloads"]
    Registry -->|Kubelet pulls by digest| LLM
```


## Shared PostgreSQL for LiteLLM and Meal Coach

[Dev PostgreSQL setup and costs](docs/postgresql.md) covers the private Flexible Server,
separate application logins and vaults, and shared lifecycle. Platform apply also initializes
the [Meal Coach schema](pipelines/scripts/meal-coach.sql). Set the additional protected
`MEAL_DB_PASSWORD` variable on `terraform-infra` before planning. The database-only
teardown still targets only LiteLLM. Full teardown deletes both databases. Back up first.

## Run the sandbox

Use the [Azure DevOps setup guide](docs/setup.md) to configure the shared `sc-dev` service connection and a single `dev` environment with an exclusive lock. The infrastructure Terraform root is [terraform/platform](terraform/platform). Edit [variables.yml](environments/dev/variables.yml) for Azure IDs, names, regions, networking and capacity. The infrastructure pipeline defaults to Kubernetes 1.36.6. Set `aksVersion` to override it with an exact GA patch supported in North Europe.

| Goal | Pipeline | Selection |
|---|---|---|
| Create or verify Terraform storage | [terraform-bootstrap](pipelines/terraform-bootstrap.yml) | Run `plan`, then `apply` |
| Preview changes and monthly cost | [terraform-infra](pipelines/terraform-infra.yml) | `plan` |
| Deploy the platform | terraform-infra | `apply` |
| Pause or resume AKS | [cluster-lifecycle](pipelines/cluster-lifecycle.yml) | `stop` or `start` |
| Delete only the LiteLLM database and retain the server | terraform-infra | `destroy-database` |
| Delete dev and keep Terraform storage | terraform-infra | `destroy` |
| Delete dev and both Terraform states | terraform-infra | `destroy` with **Include backend** |

**Apply and both destroy actions run without a second prompt.** Apply creates a fresh plan and can replace resources. Full teardown deletes both resource groups, registry images and state history. Keep backups outside the sandbox. To rebuild, restore the [first-run permissions](docs/setup.md#terraform-owns-both-resource-groups) and start with bootstrap.

Stopping AKS leaves billable resources in place. See [shutdown and session expiry](docs/lifecycle.md), [costs and teardown](docs/provisioning.md), [architecture](docs/foundation.md) and [requirements](REQUIREMENTS.md).

## Flux v2 GitOps

Terraform installs the Azure Flux extension and a cluster-scoped bootstrap in `platform-gitops`. The Azure-managed `platform` GitRepository reads public `main` anonymously over HTTPS without Git write credentials. Protect main and require platform review of all changes, especially [source settings](environments/dev/variables.yml), [bootstrap](gitops/dev), and privileged manifests. Anyone able to change the bootstrap can administer the cluster.

Flux polls main every minute. The bootstrap and all child Kustomizations reconcile every five minutes. Children retry failures after one minute. The bootstrap and identity checks have ten-minute timeouts. Other layers have five-minute timeouts. Flux uses `dependsOn` to gate each step on readiness.

1. [Tenants](gitops/tenants) provisions the six dev namespaces with restricted Pod Security enforcement. Review existing workloads for compatibility before applying.
2. [Policies](gitops/policies) installs a Role, ResourceQuota, LimitRange and network policies in each namespace.
3. [Infrastructure](gitops/infrastructure) binds each reconciliation account to its namespace Role and creates the separate runtime account.
4. [Applications](gitops/applications) reconcile independently using those accounts. Add Deployments, Services and ConfigMaps to the appropriate namespace directory and list them in its kustomization. A deployment can run as a runtime identity in that namespace, so review application changes accordingly.

Application reconcilers prune removed resources. Deleting an application Kustomization orphans its inventory. To retire an app, first remove its resources from Git, verify pruning, then remove the reconciler and retire its RBAC separately. Bootstrap and shared layers retain removed objects, including obsolete grants.

Register `Microsoft.KubernetesConfiguration`, merge the hierarchy to main and review the `terraform-infra` plan for scope replacement before applying. An existing namespace-scoped bootstrap may fail until the scope changes. Check the AKS GitOps configuration and verify the source and all ten child Kustomizations are Ready. With impersonation privileges, expect yes, no and no for these authorization checks.

```powershell
kubectl -n platform-gitops get gitrepositories.source.toolkit.fluxcd.io,kustomizations.kustomize.toolkit.fluxcd.io
$account = 'system:serviceaccount:platform-gitops:reconcile-inference'
kubectl auth can-i patch deployments -n inference --as=$account
kubectl auth can-i patch deployments -n gateway --as=$account
kubectl auth can-i create namespaces --as=$account
```

After migration, manually remove the retained marker with `kubectl -n platform-gitops delete configmap gitops-bootstrap --ignore-not-found`.

## Inference releases

The [inference pipeline](https://github.com/BahriNipun/kubernetes-ai-inference/blob/main/pipelines/inference-images.yml) builds the scanner, model weights and CPU runtime. Trivy, ModelAudit and isolated inference tests must pass before publishing. The scanner stays in CI.

1. `PublishDev` pushes the weights and runtime to `acrnipunailabsdev` and records both digest references, the source commit and the GGUF checksum in `dev-image-digests/images.env`.
2. `PromoteDev` renders the proposed [inference overlay](gitops/applications/inference). If the release differs, it opens a PR against this repository. Configure the [promotion credential](https://github.com/BahriNipun/kubernetes-ai-inference#gitops-promotion) on the inference pipeline separately from `identityPrToken`.
3. Review both image digests and the model checksum together in [deployment.yaml](gitops/applications/inference/deployment.yaml). Check [GitOps validation](pipelines/gitops-validation.yml) before merging. Publishing to ACR alone leaves the running version unchanged.
4. After merge, `app-inference` reconciles the Deployment and [ClusterIP Service](gitops/applications/inference/service.yaml). The init container checks the GGUF checksum and copies the weights into a per-pod volume. The CPU server mounts it read-only. The single replica uses `Recreate`, so expect a brief interruption during updates.

To roll back, first confirm the previous digests still exist in ACR. Revert the promotion through a reviewed PR. After a registry rebuild, restore the [shared probe image](#verify-isolation) and republish the inference images before expecting all workloads to start.

## Meal API rollout

The [Meal API overlay](gitops/applications/meal-api) replaces the acceptance Deployment
and Service. Flux prunes those old resources on reconciliation. The new internal endpoint
is `http://meal-api.meal-api.svc.cluster.local:8080/api`. It has no ready endpoints
while the Deployment is at zero replicas.

1. Complete [shared PostgreSQL setup](docs/postgresql.md). Confirm the schema check
   passed and `kubectl -n meal-api get secretproviderclass meal-api-runtime` succeeds.
2. Merge the overlay into `main`. After publishing to dev ACR, Meal Coach CI opens
   a `promote/meal-api-<build ID>` PR that pins the verified digest in
   [deployment.yaml](gitops/applications/meal-api/deployment.yaml). Review and merge it.
   Promotion preserves replicas. Once the database and secrets are ready, set
   `replicas: 1` in a separate PR. CI rejects an active placeholder.
3. After Flux reconciles, run the following against the dev context.

```powershell
kubectl --context aks-ai-labs-dev -n meal-api rollout status deployment/meal-api --timeout=5m
kubectl --context aks-ai-labs-dev -n meal-api get endpointslice -l kubernetes.io/service-name=meal-api
kubectl --context aks-ai-labs-dev -n meal-web get deployment meal-web
kubectl --context aks-ai-labs-dev -n evaluation logs deployment/platform-acceptance -c probe --tail=10
```

Flux reconciles the private Meal Web Service and Deployment from `gitops/applications/meal-web`.
The first release replaces `:pending-release` with the verified `MEAL_WEB_IMAGE` digest from
`dev-image-digests/images.env` and sets replicas to 1. Until then live acceptance
reports the inactive workload. After activation verify the rollout and test
`/health/ready` and `/api/users` through an authorized port-forward to service/meal-web on 8080.
The frontend readiness probe checks static files only.

Expect `meal-api deny PASS` from evaluation.
These checks require a ready API. Readiness checks PostgreSQL. Liveness does not
depend on PostgreSQL or LiteLLM. Meal API uses workload identity for gateway calls.
Qwen handles text analysis and suggestions. Photo forwarding is disabled. Use synthetic data
only. There is no public ingress or profile authentication.

### Port-forward Meal Web and Meal API in dev

Flux reconciles separate port-forward Roles and bindings for
[Meal API](gitops/infrastructure/meal-api-port-forward.yaml) and
[Meal Web](gitops/infrastructure/meal-web-port-forward.yaml)
with the infrastructure layer. The named developer uses existing AKS Reader access
to find the Service and pods. The additional permission allows forwarding to any
pod port in the corresponding namespace. It grants no shell, Secret or workload write access.
The infrastructure layer has pruning disabled. To revoke access through GitOps,
update the validator and reconcile an empty binding subject list before removing the resources from Git.

After reconciliation, check for `yes` and start the desired loopback-only tunnel.

For Meal Web, open http://127.0.0.1:17080 while the command runs. Press Ctrl+C to stop.

```powershell
kubectl --context aks-ai-labs-dev -n meal-web auth can-i create pods --subresource=portforward
kubectl --context aks-ai-labs-dev -n meal-web port-forward --address 127.0.0.1 service/meal-web 17080:8080
```

For direct Meal API access from Postman, use the following commands.

```powershell
kubectl --context aks-ai-labs-dev -n meal-api auth can-i create pods --subresource=portforward
kubectl --context aks-ai-labs-dev -n meal-api port-forward --address 127.0.0.1 service/meal-api 17072:8080
```

Keep the terminal open. Set the Postman collection variable `baseUrl` to
`http://127.0.0.1:17072` and send `GET {{baseUrl}}/health/ready`.
Only use synthetic data. Journal writes persist in shared dev PostgreSQL.
Press Ctrl+C to close the tunnel.

## Application traffic

The arrows show routes allowed by the [network policies](gitops/policies). The gateway currently probes `GET /health` on the internal Service at `http://llm.inference.svc.cluster.local:8080`. There is no public inference endpoint.

```mermaid
flowchart LR
    Web["meal-web"] -->|meal-http| API["meal-api"]
    API -->|gateway-http| Gateway["gateway"]
    API -->|TCP 5432| Meals["meal_coach"]
    Gateway -->|TCP 5432| Proxy["litellm"]
    subgraph Private PostgreSQL Flexible Server
        Meals
        Proxy
    end
    Agents["agents"] -->|gateway-http| Gateway
    Eval["evaluation"] -->|gateway-http| Gateway
    Gateway -->|TCP 8080| Service["inference / llm"]
    Service --> Server["llama.cpp / Qwen"]
```

With the dev AKS context selected, check that Flux applied the merged revision, the server is ready and the Service has an endpoint.

```powershell
kubectl -n platform-gitops get kustomizations.kustomize.toolkit.fluxcd.io app-inference app-gateway app-meal-web
kubectl -n inference rollout status deployment/llm --timeout=5m
kubectl -n inference get endpointslice -l kubernetes.io/service-name=llm
kubectl -n inference logs deployment/llm -c install-approved
kubectl -n gateway logs deployment/platform-acceptance -c probe --tail=10
kubectl -n meal-web get deployment meal-web
```

Look for `/tmp/model.gguf: OK`, `inference allow PASS` from gateway. These checks cover model integrity, health and network isolation. Use the [inference smoke test](https://github.com/BahriNipun/kubernetes-ai-inference/blob/main/smoke.ps1) with an explicit AKS context and kubeconfig to test chat generation. It requires port-forward permission in `inference`.

## Tenant defaults

The [shared policy base](gitops/policies/base) supplies container defaults and an eight-pod ceiling per namespace. Each tenant overlay sets its resource budget. Agents and evaluation currently run the same acceptance workload.

| Namespace | CPU requests / limits | Memory requests / limits | Ephemeral storage requests / limits | Rollout |
| --- | --- | --- | --- | --- |
| inference | 1200m / 5 | 3Gi / 5Gi | 12Gi / 24Gi | Recreate |
| gateway | 500m / 4500m | 1536Mi / 4Gi | 2Gi / 4Gi | RollingUpdate |
| meal-api | 300m / 2500m | 768Mi / 2Gi | 512Mi / 2Gi | RollingUpdate |
| meal-web | 100m / 750m | 256Mi / 512Mi | 512Mi / 2Gi | RollingUpdate |
| agents | 100m / 500m | 256Mi / 512Mi | 256Mi / 1Gi | RollingUpdate |
| evaluation | 100m / 500m | 256Mi / 512Mi | 256Mi / 1Gi | RollingUpdate |

Rolling updates allow one surge pod per Deployment and keep the previous replica until the replacement is available. Inference stops the old server before loading new weights. Expect a gap in AI availability during that update.

Run `python pipelines/scripts/test-budgets.py` from the repository root to check the rendered quotas. CI includes one active Meal Web replica, the optional authentication proxy and simultaneous acceptance probe updates. The calculation covers the desired revision and its surge. Check for larger previous revisions, terminating pods, jobs, system reservations and actual node allocatable capacity before rollout. Namespace quotas do not reserve node capacity.

The [network isolation contract](docs/network-isolation.md) defines permitted routes, pod labels, named ports and verification steps. External AI providers and model downloads have no dedicated allow rules.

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

After apply, [the infrastructure pipeline](pipelines/terraform-infra.yml) renders service accounts, service tag ranges and offline test fixtures from the Terraform deployment contracts and Azure service tags. Only reviewed manifests reach Flux. The generator allowlists public fields and excludes Terraform state, credentials and secret values. For drift, configure the protected Azure DevOps secret variable `identityPrToken` on terraform-infra with GitHub contents and pull requests write access limited to this repository. Protect main against direct writes. Flux retains anonymous read access. Without the token, the publication step fails on changes after the infrastructure apply has completed. Check the latest PR before rerunning.

Merge the initial GitOps changes before removing the old Terraform substitutions. Review the namespace, client ID and vault pairs in each generated PR. After an identity changes, roll existing pods through a reviewed Deployment template change so the admission webhook injects the new client ID. The [shared component](gitops/applications/identity) adds the workload identity pod label and selects `runtime` for Deployments in the six overlays. Restrict workload creation in each namespace. Use `WorkloadIdentityCredential` with the contract's `key_vault_uri` in application code.

### Verify isolation

CI uses [offline fixtures](pipelines/fixtures/identity-checks) to check identity wiring and simulate vault responses. These tests do not verify live Azure access.

Existing clusters retain the old `identity-checks` reconciler because bootstrap garbage collection is disabled. Its empty path lets Flux prune the old Jobs. Once its inventory is empty, a cluster operator can delete that reconciler from `platform-gitops`.

On every `terraform-infra` apply, the pipeline checks the registry exported by
Terraform for the digest pinned in the [network probe Deployment](gitops/applications/acceptance/workload.yaml).
If absent, it imports that exact digest from `docker.io/library/python` into
`platform/identity-probe` and verifies the registry digest before continuing.
An existing digest is reused even when untagged. Plan and destroy actions skip this step.

The `sc-dev` connection needs repository and manifest read access and permission
to import images into the platform registry. Lookup errors, import failures and
digest mismatches fail the apply job. A subsequent apply repeats the check.
Run `python pipelines/scripts/test-probe-image.py` for offline coverage.

## Validate locally

CI checks formatting, backend settings and Terraform configuration. Bootstrap and infrastructure deployments run `terraform validate` after initializing their respective roots.

From a clean checkout with Terraform 1.14.6 on PATH and PowerShell 7.3 or later, run the same checks as CI.

```powershell
pwsh -NoProfile -File ./pipelines/validate.ps1
```

Python needs the Europe/Amsterdam time zone database. On Windows, install the tzdata package if missing with `python -m pip install tzdata`. The first initialization downloads locked AzureRM 4.64.0 packages. No Azure login, backend, kubeconfig or subscription values are needed.

## Dev gateway identity rollout

The default deployments retain the existing transport until both images, the
customer registry and TLS trust are ready. Keep the application internal.
Use this sequence in a dev maintenance window.

1. Merge the platform preparation. Build and promote the gateway and Meal API
   releases containing workload auth support. Run customer onboarding and confirm
   the Meal API client ID matches the runtime ServiceAccount annotation.
2. Run the existing dev infrastructure apply with provisionGatewayIdentity enabled.
   The sc-dev identity needs permission to manage its own Entra application and
   service principal and to manage certificates in the gateway vault. The Azure
   CLI step creates these resources outside Terraform state. Review the identity
   PR containing only public trust data and audience IDs and wait for Flux.
3. In a coordinated platform PR append ../gateway-auth under components in
   gitops/applications/gateway/kustomization.yaml and ../meal-api-auth under
   components in gitops/applications/meal-api/kustomization.yaml. Confirm both
   images support this change. The Service keeps port 4000 and switches to HTTPS.
   This changes the shared listener for all consumers. Migrate remaining callers
   before cutover. Flux may reconcile these namespaces at different times.
4. Verify chat through Meal API using workload identity,
   customer limits and a blocked customer. On failure revert the component
   additions together. A 401 points to token verification, 403 to customer/model
   policy and 503 to identity, registry or credential availability.

The dev certificate pins the exact internal DNS name. Schedule replacement
before the 12-month expiry. Update public trust and restart both workloads
during certificate changes. CSI refresh alone does not reload Uvicorn TLS or
the Meal API SSL context. Account for the Entra application and service
principal separately during platform teardown.
