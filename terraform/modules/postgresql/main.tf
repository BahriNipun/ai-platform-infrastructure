variable "resource_group" { type = string }
variable "region" { type = string }
variable "vnet_id" { type = string }
variable "admin_password" {
  type      = string
  sensitive = true
  ephemeral = true
}

variable "settings" {
  type = object({
    name             = string
    subnet           = string
    password_version = number
  })
}

resource "azurerm_subnet" "database" {
  name                 = "snet-postgresql"
  resource_group_name  = var.resource_group
  virtual_network_name = basename(var.vnet_id)
  address_prefixes     = [var.settings.subnet]
  service_endpoints    = ["Microsoft.Storage"]

  delegation {
    name = "postgresql"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_private_dns_zone" "database" {
  name                = "private.postgres.database.azure.com"
  resource_group_name = var.resource_group
}

resource "azurerm_private_dns_zone_virtual_network_link" "database" {
  name                  = "postgresql"
  resource_group_name   = var.resource_group
  private_dns_zone_name = azurerm_private_dns_zone.database.name
  virtual_network_id    = var.vnet_id
}

resource "azurerm_postgresql_flexible_server" "dev" {
  name                              = var.settings.name
  location                          = var.region
  resource_group_name               = var.resource_group
  version                           = "16"
  sku_name                          = "B_Standard_B1ms"
  storage_mb                        = 32768
  auto_grow_enabled                 = false
  backup_retention_days             = 7
  geo_redundant_backup_enabled      = false
  public_network_access_enabled     = false
  delegated_subnet_id               = azurerm_subnet.database.id
  private_dns_zone_id               = azurerm_private_dns_zone.database.id
  administrator_login               = "platformadmin"
  administrator_password_wo         = var.admin_password
  administrator_password_wo_version = var.settings.password_version

  depends_on = [azurerm_private_dns_zone_virtual_network_link.database]

  lifecycle {
    ignore_changes = [zone]
  }
}

resource "azurerm_postgresql_flexible_server_database" "litellm" {
  name      = "litellm"
  server_id = azurerm_postgresql_flexible_server.dev.id
  collation = "en_US.utf8"
  charset   = "UTF8"
}

resource "azurerm_postgresql_flexible_server_database" "meal_coach" {
  name      = "meal_coach"
  server_id = azurerm_postgresql_flexible_server.dev.id
  collation = "en_US.utf8"
  charset   = "UTF8"
}

# Keep the Key Vault URL independent of database-only teardown.
output "server_host" {
  value = azurerm_postgresql_flexible_server.dev.fqdn
}

output "connection" {
  value = {
    host          = azurerm_postgresql_flexible_server.dev.fqdn
    database      = azurerm_postgresql_flexible_server_database.litellm.name
    meal_database = azurerm_postgresql_flexible_server_database.meal_coach.name
    port          = 5432
  }
}
