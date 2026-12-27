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
    url             = local.env.flux.repository
    reference_type  = "branch"
    reference_value = local.env.flux.branch
  }

  kustomizations {
    name                       = "bootstrap"
    path                       = local.env.flux.path
    garbage_collection_enabled = false
    timeout_in_seconds         = 600
    recreating_enabled         = false

    post_build {
      substitute = {
        for namespace, identity in azurerm_user_assigned_identity.runtime :
        "runtime_${replace(namespace, "-", "_")}" => identity.client_id
      }
    }
  }
}
