output "oidc_issuer_url" {
  value = azurerm_kubernetes_cluster.dev.oidc_issuer_url
}

output "cluster_id" {
  value = azurerm_kubernetes_cluster.dev.id
}

output "contract" {
  value = {
    cluster_name          = azurerm_kubernetes_cluster.dev.name
    resource_group        = local.group
    registry_login_server = azurerm_container_registry.dev.login_server
    region                = local.region
  }
}

output "virtual_network_id" {
  value = azurerm_virtual_network.dev.id
}
