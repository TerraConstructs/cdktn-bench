module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "6.9.0"

  name = "app-servers"
  cidr = "10.0.0.0/16"

  azs                  = ["us-east-1a"]
  private_subnets      = ["10.0.1.0/24"]
  private_subnet_names = ["app-servers-a"]

  enable_dns_support   = true
  enable_dns_hostnames = true
}

module "app_sg" {
  source  = "terraform-aws-modules/security-group/aws"
  version = "6.0.0"

  name            = "app-servers"
  use_name_prefix = false
  description     = "App servers"
  vpc_id          = module.vpc.vpc_id

  ingress_rules = {
    https = {
      description = "HTTPS from corporate network"
      from_port   = 443
      to_port     = 443
      ip_protocol = "tcp"
      cidr_ipv4   = "10.20.0.0/16"
    }
    ssh = {
      description = "SSH from bastion subnet"
      from_port   = 22
      to_port     = 22
      ip_protocol = "tcp"
      cidr_ipv4   = "10.20.5.0/24"
    }
  }

  egress_rules = {
    all = {
      ip_protocol = "-1"
      cidr_ipv4   = "0.0.0.0/0"
    }
  }

  tags = {
    service = "app-servers"
  }
}
