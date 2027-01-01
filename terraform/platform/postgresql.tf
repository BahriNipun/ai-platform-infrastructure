variable "postgres_admin_password" {
  type      = string
  sensitive = true
  ephemeral = true
  validation {
    condition = (
      length(var.postgres_admin_password) >= 20 &&
      !startswith(var.postgres_admin_password, "$(")
    )
    error_message = "Set the secret POSTGRES_ADMIN_PASSWORD (20+ characters)."
  }
}

module "postgresql" {
  source         = "../modules/postgresql"
  resource_group = module.platform.contract.resource_group
  region         = local.env.region
  vnet_id        = module.platform.virtual_network_id
  settings       = local.env.postgresql
  admin_password = var.postgres_admin_password
}

output "postgresql" {
  value = module.postgresql.connection
}

variable "litellm_db_password" {
  type      = string
  sensitive = true
  ephemeral = true
  validation {
    condition = (
      can(regex("^[A-Za-z0-9_-]{32,100}$", var.litellm_db_password)) &&
      var.litellm_db_password != var.postgres_admin_password
    )
    error_message = "Set a distinct secret LITELLM_DB_PASSWORD with 32-100 URL-safe letters, digits, underscores or hyphens."
  }
}

resource "azurerm_key_vault_secret" "litellm_database_url" {
  depends_on = [azurerm_role_assignment.deployment_secrets["gateway"]]

  name             = "litellm-database-url"
  key_vault_id     = azurerm_key_vault.workload["gateway"].id
  value_wo         = "postgresql://litellm:${var.litellm_db_password}@${module.postgresql.server_host}:5432/litellm?sslmode=require"
  value_wo_version = local.env.postgresql.app_password_version
}

variable "meal_db_password" {
  type      = string
  sensitive = true
  ephemeral = true
  validation {
    condition = (
      can(regex("^[A-Za-z0-9_-]{32,100}$", var.meal_db_password)) &&
      var.meal_db_password != var.postgres_admin_password &&
      var.meal_db_password != var.litellm_db_password
    )
    error_message = "Set a distinct MEAL_DB_PASSWORD with 32-100 URL-safe letters, digits, underscores or hyphens."
  }
}

resource "azurerm_key_vault_secret" "meal_database_url" {
  depends_on = [azurerm_role_assignment.deployment_secrets["meal-api"]]

  name             = "meal-database-url"
  key_vault_id     = azurerm_key_vault.workload["meal-api"].id
  value_wo         = "postgresql+psycopg://meal_api:${var.meal_db_password}@${module.postgresql.server_host}:5432/meal_coach?sslmode=verify-full&sslrootcert=/etc/ssl/certs/ca-certificates.crt"
  value_wo_version = local.env.postgresql.meal_password_version
}

# Only the disposable PostgreSQL client lives in this namespace.
resource "azurerm_role_assignment" "database_initializer" {
  scope                = "${module.platform.cluster_id}/namespaces/database-init"
  role_definition_name = "Azure Kubernetes Service RBAC Writer"
  principal_id         = local.deployment_principal_id
  principal_type       = "ServicePrincipal"
}
