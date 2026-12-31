mock_provider "azurerm" {}

run "private_database" {
  command = plan
  module {
    source = "../modules/postgresql"
  }
  variables {
    admin_password = "mock-placeholder-test-only!"
    region         = "northeurope"
    resource_group = "rg-dev"
    vnet_id        = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-dev/providers/Microsoft.Network/virtualNetworks/vnet-dev"
    settings       = { name = "psql-example-dev", subnet = "10.40.1.0/27", password_version = 1 }
  }
  assert {
    condition = (
      contains(azurerm_subnet.database.service_endpoints, "Microsoft.Storage") &&
      !azurerm_postgresql_flexible_server.dev.public_network_access_enabled &&
      azurerm_postgresql_flexible_server.dev.storage_mb == 32768 &&
      azurerm_postgresql_flexible_server.dev.sku_name == "B_Standard_B1ms" &&
      !azurerm_postgresql_flexible_server.dev.auto_grow_enabled &&
      azurerm_postgresql_flexible_server_database.litellm.name == "litellm" &&
      azurerm_postgresql_flexible_server_database.meal_coach.name == "meal_coach" &&
      azurerm_postgresql_flexible_server_database.meal_coach.charset == "UTF8"
    )
    error_message = "Invalid dev database defaults"
  }
}
