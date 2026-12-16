terraform {
  required_version = ">= 1.13.5, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "= 6.75.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
}

module "ipam" {
  source = "../ipam"
}

locals {
  intent = jsondecode(file("${path.module}/../intent.json"))
  subnets = {
    for i, zone in local.intent.zones : zone => module.ipam.prefixes.lan[tostring(local.intent.lan_ids[i + 1])]
  }
}

resource "aws_vpc" "lab" {
  cidr_block = local.intent.vpc_cidr
}

resource "aws_subnet" "private" {
  for_each = local.subnets

  vpc_id                  = aws_vpc.lab.id
  availability_zone       = each.key
  cidr_block              = each.value
  map_public_ip_on_launch = false
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.lab.id
}

resource "aws_route_table_association" "private" {
  for_each = aws_subnet.private

  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

resource "aws_vpn_gateway" "office" {
  vpc_id = aws_vpc.lab.id
}

resource "aws_route" "office" {
  route_table_id         = aws_route_table.private.id
  destination_cidr_block = module.ipam.prefixes.lan["10"]
  gateway_id             = aws_vpn_gateway.office.id
}
