mock_provider "aws" {
  override_during = plan
}

# Supply only computed identities. Keep the configured relationships under test.
override_resource {
  target          = aws_vpc.lab
  override_during = plan
  values          = { id = "vpc-00000000000000001" }
}

override_resource {
  target          = aws_subnet.private["us-east-1a"]
  override_during = plan
  values          = { id = "subnet-0000000000000000a" }
}

override_resource {
  target          = aws_subnet.private["us-east-1b"]
  override_during = plan
  values          = { id = "subnet-0000000000000000b" }
}

override_resource {
  target          = aws_route_table.private
  override_during = plan
  values          = { id = "rtb-00000000000000001" }
}

override_resource {
  target          = aws_vpn_gateway.office
  override_during = plan
  values          = { id = "vgw-00000000000000001" }
}

run "private_office_routes" {
  command = plan

  assert {
    condition = aws_vpc.lab.cidr_block == "172.20.0.0/16" && length(aws_subnet.private) == 2 && alltrue([
      for zone, cidr in { "us-east-1a" = "172.20.10.0/24", "us-east-1b" = "172.20.20.0/24" } :
      aws_subnet.private[zone].availability_zone == zone &&
      aws_subnet.private[zone].cidr_block == cidr &&
      aws_subnet.private[zone].vpc_id == aws_vpc.lab.id &&
      !aws_subnet.private[zone].map_public_ip_on_launch
    ])
    error_message = "Each service needs its own private /24 and zone in the simulated VPC."
  }

  assert {
    condition = length(aws_route_table_association.private) == 2 && alltrue([
      for zone, subnet in aws_subnet.private :
      aws_route_table_association.private[zone].subnet_id == subnet.id &&
      aws_route_table_association.private[zone].route_table_id == aws_route_table.private.id
    ])
    error_message = "Both subnets must use the private route table."
  }

  assert {
    condition = (
      aws_vpn_gateway.office.vpc_id == aws_vpc.lab.id &&
      aws_route_table.private.vpc_id == aws_vpc.lab.id &&
      aws_route.office.route_table_id == aws_route_table.private.id &&
      aws_route.office.destination_cidr_block == "10.11.10.0/24" &&
      aws_route.office.gateway_id == aws_vpn_gateway.office.id
    )
    error_message = "The office prefix must point at the VPC's attached virtual private gateway."
  }
}
