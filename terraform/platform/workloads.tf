locals {
  workloads       = toset(local.env.namespaces)
  service_account = "runtime"

  # sc-dev also initializes the databases. Use the service principal object ID.
  deployment_principal_id = local.env.database_initializer_object_id
  role_definitions        = "/subscriptions/${local.env.azure.subscription_id}/providers/Microsoft.Authorization/roleDefinitions"
}

resource "azurerm_user_assigned_identity" "runtime" {
  for_each = local.workloads

  name                = "id-${local.env.platform.cluster}-${each.key}"
  resource_group_name = module.platform.contract.resource_group
  location            = local.env.region
}

resource "azurerm_federated_identity_credential" "runtime" {
  for_each = azurerm_user_assigned_identity.runtime

  name      = local.service_account
  parent_id = each.value.id
  issuer    = module.platform.oidc_issuer_url
  subject   = "system:serviceaccount:${each.key}:${local.service_account}"
  audience  = ["api://AzureADTokenExchange"]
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

resource "azurerm_role_assignment" "deployment_secrets" {
  for_each = toset(["gateway", "meal-api"])

  scope              = azurerm_key_vault.workload[each.key].id
  role_definition_id = "${local.role_definitions}/b86a8fe4-44ce-4948-aee5-eccb2c155cd7" # Key Vault Secrets Officer
  principal_id       = local.deployment_principal_id
  principal_type     = "ServicePrincipal"
}

resource "azurerm_role_assignment" "gateway_certificates" {
  scope              = azurerm_key_vault.workload["gateway"].id
  role_definition_id = "${local.role_definitions}/a4417e6f-fecd-4de8-b567-7b0420556985" # Key Vault Certificates Officer
  principal_id       = local.deployment_principal_id
  principal_type     = "ServicePrincipal"
}
