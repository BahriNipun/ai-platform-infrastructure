# Dev platform acceptance

Use the temporary [workload](../gitops/applications/acceptance/workload.yaml) before onboarding actual applications. The agents, evaluation, gateway and meal-web overlays still run this small Python HTTP server, using the existing ACR image pinned by digest. Each Service is cluster-internal. The pods use the intended application labels and runtime identity, so remove the probes before deploying real workloads that use those labels.

## Live baseline

On 2026-12-27 the dev cluster had six active tenant namespaces and all 11 Flux Kustomizations Ready at `24f5ce18d017af925435f2b253927f6338761f04`. All six identity Jobs recorded successful ACR pulls and logged own-vault metadata access plus an explicit cross-vault RBAC denial. These results predate the HTTP probe deployment. Quotas were installed but admission enforcement was not tested.

## Run the checks

1. Publish the acceptance changes through a reviewed PR. Wait for Flux to apply the merge SHA and for at least one full probe cycle after all pods become ready. From the repository root, run the following against the fixed `aks-ai-labs-dev` context.

   ```powershell
   python pipelines/scripts/acceptance.py baseline
   python pipelines/scripts/acceptance.py verify --version v1
   ```

   Record the reported SHA, timestamps and pod UIDs. Match the SHA to the merge. Complete the [Meal API rollout](../README.md#meal-api-rollout) before running full verification. With zero Meal API replicas, the web probe cannot pass and a failed connection cannot prove isolation. Expect readiness checks for inference and Meal API plus four probe summaries. Probes check meal-web to Meal API, agents and evaluation to gateway, and gateway to inference. They also check denials from meal-web to inference and evaluation to Meal API. Verify Meal API to LiteLLM separately with an authenticated AI request when a gateway key is configured. Each denied target also has a positive caller. Only a connect timeout after DNS resolution counts as a denial. Check logs for a failed route with `kubectl --context aks-ai-labs-dev -n meal-web logs deployment/platform-acceptance --tail=15`.

2. With an authorized operator context, run `python pipelines/scripts/acceptance.py admission`. The control pod must be admitted by server dry-run in each tenant. The 10 CPU pod must fail with the tenant quota error and the privileged pod must fail restricted Pod Security. No pod is persisted. Ordinary RBAC failures do not count.

3. During a period with no concurrent changes, run `python pipelines/scripts/acceptance.py drift` with Deployment patch access in inference. The test changes only the test Deployment annotation, verifies the mutation and waits up to 13 minutes for restoration. If it times out, inspect Flux events and restore the managed annotation.

4. In a separate PR change only the pod template label `app.kubernetes.io/version` in the shared workload from `v1` to `v2`. Merge, then run `python pipelines/scripts/acceptance.py verify --version v2`. Expect a new Git revision and new pod UIDs. Revert that version-only change through another PR. After reconciliation verify `v1` again and record the revert SHA. Do not revert the initial installation for this test.

5. Defer the restart until the workload is healthy and the shared cluster has a maintenance window. Record a passing `verify` run, use [cluster lifecycle](lifecycle.md) to stop, confirm Stopped, then start and confirm Running. Wait for Ready pods and fresh probe cycles. Rerun `verify --version v1` and compare the release and Git revision. Completed identity Jobs alone cannot establish post-start availability.

6. Remove the remaining acceptance resources and probe-only port patches from the four overlays through a cleanup PR. Preserve the identity component. Remove the shared acceptance directory after removing its references. Verify Flux prunes the test Deployments and Services with `kubectl --context aks-ai-labs-dev get deployments,services -A | Select-String platform-acceptance`. Expect no matches.
