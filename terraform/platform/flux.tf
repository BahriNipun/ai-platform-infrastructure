resource "azurerm_kubernetes_cluster_extension" "flux" {
  name           = "flux"
  cluster_id     = module.platform.cluster_id
  extension_type = "microsoft.flux"
}

resource "azurerm_kubernetes_flux_configuration" "platform" {
  name       = "platform"
  cluster_id = azurerm_kubernetes_cluster_extension.flux.cluster_id
  namespace  = local.env.flux.namespace
  scope      = "cluster"

  git_repository {
    sync_interval_in_seconds = 60
    url                      = local.env.flux.repository
    reference_type           = "branch"
    reference_value          = local.env.flux.branch
  }

  kustomizations {
    name                       = "bootstrap"
    path                       = local.env.flux.path
    garbage_collection_enabled = false
    sync_interval_in_seconds   = 300
    timeout_in_seconds         = 600
    recreating_enabled         = false
  }
}
