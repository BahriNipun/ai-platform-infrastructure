locals {
  env = yamldecode(yamldecode(file("${path.module}/../../environments/dev/variables.yml")).variables.infrastructure)
}

module "platform" {
  source                 = "../modules/aks"
  reader_user_object_ids = local.env.aks_reader_user_object_ids
  tenant_id              = local.env.azure.tenant_id
  kubernetes_version     = var.kubernetes_version
  capacity               = local.env.capacity
  network                = local.env.network
  region                 = local.env.region
  names                  = local.env.platform
}
