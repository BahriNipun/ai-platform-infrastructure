#!/usr/bin/env bash
set -euo pipefail
dest=${1:?expected destination directory}
archive=$(mktemp)
trap 'rm -f "$archive"' EXIT

install_tool() {
  local name=$1 sha=$2 release=$3
  curl -fsSL --retry 3 "https://github.com/$release" -o "$archive"
  echo "$sha  $archive" | sha256sum -c -
  tar -xzf "$archive" -C "$dest" "$name"
  chmod 755 "$dest/$name"
}

install_tool kustomize cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61 \
  kubernetes-sigs/kustomize/releases/download/kustomize/v5.8.3/kustomize_v5.8.3_linux_amd64.tar.gz
install_tool flux bb8d4e122bbd22224ecbbd519e0ef65d74e2468410f4293ad56926d1db769544 \
  fluxcd/flux2/releases/download/v2.10.2/flux_2.10.2_linux_amd64.tar.gz
install_tool kubeconform 9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883 \
  yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-amd64.tar.gz
install_tool trivy c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6 \
  aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz
install_tool gitleaks 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb \
  gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz
