output "deployment_contract" {
  value = { for namespace in local.env.namespaces :
    namespace => merge(module.platform.contract, {
      namespace     = namespace
      key_vault_uri = azurerm_key_vault.workload[namespace].vault_uri
      service_account = {
        apiVersion = "v1"
        kind       = "ServiceAccount"
        metadata = {
          name      = local.service_account
          namespace = namespace
          annotations = {
            "azure.workload.identity/client-id" = azurerm_user_assigned_identity.runtime[namespace].client_id
          }
        }
      }
    })
  }
}
