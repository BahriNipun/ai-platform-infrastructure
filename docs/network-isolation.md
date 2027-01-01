# Dev network isolation

The [AKS module](../terraform/modules/aks/main.tf) configures Azure CNI Overlay with Cilium for the data plane and policy engine. The dev cluster reported Cilium policy enforcement and one ready Cilium agent out of one desired. No migration is needed before onboarding. Keep standard Kubernetes NetworkPolicies for the current TCP and DNS rules.

## Application contract

All six namespaces deny ingress and egress by default. Each approved connection requires matching source egress and destination ingress. The two selectors in each peer must match the same pod. Set `app.kubernetes.io/name` on the **pod template** to the namespace name, except for inference where it must be `llm`. Pods without those labels receive no application routes.

| Caller namespace | Destination namespace | Destination pod TCP port |
| --- | --- | --- |
| meal-web | meal-api | `meal-http` |
| meal-api | gateway | 4443 (litellm), 8080 (platform-acceptance) |
| agents | gateway | 4443 (litellm), 8080 (platform-acceptance) |
| evaluation | gateway | 4443 (litellm), 8080 (platform-acceptance) |
| gateway | inference | 8080 |

Gateway rules match both the name and instance labels. The LiteLLM Service maps HTTPS 4000 to the proxy on 4443. Numeric policy ports avoid ambiguous Cilium named-port resolution. The separate acceptance Service uses 8080.

Declare named ports under `spec.template.spec.containers[].ports[].name` with the actual listener number. Set the Service's `targetPort` to the same name. The Service port name alone is insufficient. Verify the actual Services and listener ports before onboarding. Keep Services internal and authenticate shared APIs. Anyone able to create pods in a namespace can set its workload labels.

## Shared traffic

- DNS permits UDP and TCP 53 to `k8s-app=kube-dns` in `kube-system`.
- Pods with `azure.workload.identity/use=true` can reach AzureActiveDirectory and AzureKeyVault.NorthEurope IPv4 service tag ranges over TCP 443. Refresh the ranges via the infrastructure pipeline. These shared ranges do not identify a tenant or vault. Keep vault RBAC in place.
- Administrative scraping is opt-in. Set `platform.ai/metrics=enabled` on the target pod and declare a dedicated TCP container port named `metrics`. Only `app.kubernetes.io/name=prometheus` pods in the platform-owned `monitoring` namespace receive this ingress permission. When installing the scraper, allow corresponding egress to the opted-in pods in these six namespaces in its own policy. No monitoring stack or general administrative ingress is provisioned here.
- Meal API and LiteLLM pods with their matching instance labels may access the private PostgreSQL subnet on TCP 5432. The Meal API listens on `meal-http` at port 8080. The meal-web probe calls `http://meal-api.meal-api.svc.cluster.local:8080/health/ready`.
- External AI providers, model downloads and other databases remain unapproved. Do not open internet-wide HTTPS. Before enabling a provider, review exact gateway destinations and use a controlled proxy or evaluate [AKS Advanced Container Networking Services FQDN filtering](https://learn.microsoft.com/en-us/azure/aks/container-network-security-fqdn-filtering-concepts), including costs and DNS requirements. Standard NetworkPolicy cannot match hostnames.

## Verification

Run `python pipelines/scripts/test-network.py` from the repository root with PyYAML and kubectl. CI checks the rendered policies, both halves of each route and shared exceptions. This does not exercise live traffic.

After reconciliation, check `kubectl get networkpolicy -A` for five shared policies per tenant and an additional PostgreSQL policy in gateway and meal-api. Gateway also has separate litellm-ingress and platform-acceptance-ingress policies. Review additional policies because permissions are additive. Shared pruning is disabled. To revoke a route, update the caller egress and destination ingress policies in place. Removing a manifest from Git alone leaves the live policy active.

With workloads running, confirm target endpoints are ready and DNS resolves before testing TCP from the actual caller pods. Check every allowed route above, then verify that meal-web cannot connect to llm on 8080 and evaluation cannot connect to meal-api. Use the same listening destinations as the positive checks. Verify that an unlabeled caller fails and that only the approved scraper can reach opted-in metrics ports. Distinguish an HTTP authentication error (TCP succeeded) from a network denial. Check the identity Jobs separately for Entra and vault access.
