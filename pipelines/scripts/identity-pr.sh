#!/usr/bin/env bash
set -euo pipefail
repo=BahriNipun/ai-platform-infrastructure
branch="gitops/identities-$BUILD_BUILDID"
git add -- gitops/infrastructure/runtime.yaml gitops/policies/base/identity-egress.yaml \
  pipelines/fixtures/identity-checks/kustomization.yaml pipelines/fixtures/identity-checks/*/kustomization.yaml
if [[ -f gitops/infrastructure/gateway-identity.yaml ]]; then
  git add -- gitops/infrastructure/gateway-identity.yaml gitops/infrastructure/kustomization.yaml
fi
if git diff --cached --quiet; then
  echo "Identity manifests are current."
  exit 0
fi
if [[ -z "${GH_TOKEN:-}" || "$GH_TOKEN" == '$(identityPrToken)' ]]; then
  echo "##vso[task.logissue type=error]Identity manifests changed. Configure the protected identityPrToken secret for GitHub PR publication."
  exit 1
fi
git switch -c "$branch"
git -c user.name="Platform GitOps" -c user.email="gitops@users.noreply.github.com" \
  commit -m "Refresh dev workload identities and Azure egress ranges"
git -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
  push "https://github.com/$repo.git" "HEAD:refs/heads/$branch"
gh pr create --repo "$repo" --base main --head "$branch" \
  --title "Refresh dev workload identity manifests ($BUILD_BUILDID)" \
  --body "Review the generated service accounts, gateway Key Vault binding, offline vault fixtures and service tag changes from infrastructure run $BUILD_BUILDID. Merge to reconcile through Flux."
