mock_provider "azurerm" {}

run "deployment_vault_permissions" {
  command = plan
  variables {
    kubernetes_version      = "1.36.6"
    postgres_admin_password = "mock-placeholder-test-only!"
    meal_db_password        = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    litellm_db_password     = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }

  override_resource {
    target          = azurerm_key_vault.workload["gateway"]
    override_during = plan
    values = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.KeyVault/vaults/kv-gateway-test"
    }
  }

  override_resource {
    target          = azurerm_key_vault.workload["meal-api"]
    override_during = plan
    values = {
      id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-test/providers/Microsoft.KeyVault/vaults/kv-meal-api-test"
    }
  }

  assert {
    condition = (
      toset(keys(azurerm_role_assignment.deployment_secrets)) == toset(["gateway", "meal-api"]) &&
      alltrue([for name, role in azurerm_role_assignment.deployment_secrets :
        role.scope == azurerm_key_vault.workload[name].id &&
        role.principal_id == local.env.database_initializer_object_id &&
        endswith(role.role_definition_id, "/b86a8fe4-44ce-4948-aee5-eccb2c155cd7")
      ])
    )
    error_message = "Only gateway and meal-api require sc-dev Secrets Officer grants."
  }

  assert {
    condition = (
      azurerm_role_assignment.gateway_certificates.scope == azurerm_key_vault.workload["gateway"].id &&
      azurerm_role_assignment.gateway_certificates.principal_id == local.env.database_initializer_object_id &&
      endswith(azurerm_role_assignment.gateway_certificates.role_definition_id, "/a4417e6f-fecd-4de8-b567-7b0420556985")
    )
    error_message = "The deployment principal needs Key Vault Certificates Officer."
  }
}
