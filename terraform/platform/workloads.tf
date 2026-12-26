locals {
  workloads       = toset(local.env.namespaces)
  service_account = "runtime"
}

resource "azurerm_user_assigned_identity" "runtime" {
  for_each = local.workloads

  name                = "id-${local.env.platform.cluster}-${each.key}"
  resource_group_name = module.platform.contract.resource_group
  location            = local.env.region
}

resource "azurerm_federated_identity_credential" "runtime" {
  for_each = azurerm_user_assigned_identity.runtime

  name                = local.service_account
  resource_group_name = each.value.resource_group_name
  parent_id           = each.value.id
  issuer              = module.platform.oidc_issuer_url
  subject             = "system:serviceaccount:${each.key}:${local.service_account}"
  audience            = ["api://AzureADTokenExchange"]
}

resource "azurerm_key_vault" "workload" {
  for_each = local.workloads

  # Vault names are globally unique and limited to 24 characters.
  name                       = "kv-${substr(each.key, 0, 10)}-${substr(sha256("${local.env.azure.subscription_id}/${local.env.platform.cluster}/${each.key}"), 0, 10)}"
  resource_group_name        = module.platform.contract.resource_group
  location                   = local.env.region
  tenant_id                  = local.env.azure.tenant_id
  sku_name                   = "standard"
  rbac_authorization_enabled = true
  purge_protection_enabled   = true
}

resource "azurerm_role_assignment" "runtime_secrets" {
  for_each = azurerm_user_assigned_identity.runtime

  scope                = azurerm_key_vault.workload[each.key].id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = each.value.principal_id
  principal_type       = "ServicePrincipal"
}
