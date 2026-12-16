terraform {
  required_version = ">= 1.13.5, < 2.0.0"
}

locals {
  intent = jsondecode(file("${path.module}/../intent.json"))
  prefixes = {
    lan = {
      for v in local.intent.lan_ids : tostring(v) => (
        v == 10 ? cidrsubnet(local.intent.site_cidr, 8, v) : cidrsubnet(local.intent.vpc_cidr, 8, v - 10)
      )
    }
    wan = [
      for k in range(local.intent.wan_count) : cidrsubnet(cidrsubnet(local.intent.site_cidr, 8, 250), 6, k)
    ]
  }
}

output "prefixes" {
  value = local.prefixes
}
