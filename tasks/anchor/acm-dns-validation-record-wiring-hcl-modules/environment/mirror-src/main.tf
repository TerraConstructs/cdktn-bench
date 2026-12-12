// Build-time only. Consumed by `terraform providers mirror` while building the
// image (which does have network access at build time) to populate the
// filesystem provider mirror baked into the image. Never used at runtime.
//
// Every provider the mirrored registry modules declare, because `terraform
// init` resolves a module's whole tree, including submodules a configuration
// never calls. Each version satisfies every `>=` floor in the module tree (the
// floors are recorded next to each entry). `archive` is the one entry no
// module declares.
terraform {
  required_providers {
    // every module
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
    // lambda root (>= 1.0)
    external = {
      source  = "hashicorp/external"
      version = "2.4.2"
    }
    // lambda root (>= 1.0)
    local = {
      source  = "hashicorp/local"
      version = "2.9.1"
    }
    // lambda root (>= 2.0), eks//modules/_user_data (>= 3.0)
    null = {
      source  = "hashicorp/null"
      version = "3.3.2"
    }
    // rds//modules/db_instance (>= 3.1), called unconditionally by rds's root
    random = {
      source  = "hashicorp/random"
      version = "3.9.1"
    }
    // eks root (>= 4.0), iam//modules/iam-oidc-provider (>= 3.0)
    tls = {
      source  = "hashicorp/tls"
      version = "4.4.2"
    }
    // eks root (>= 0.9), ecs//modules/cluster (>= 0.13)
    time = {
      source  = "hashicorp/time"
      version = "0.14.2"
    }
    // eks//modules/_user_data (>= 2.0)
    cloudinit = {
      source  = "hashicorp/cloudinit"
      version = "2.4.1"
    }
    // no module declares it
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }

    // Not mirrored: `kreuzwerker/docker`, declared only by
    // `lambda//modules/docker-build`, which builds container images and needs
    // a Docker daemon this container does not have. A configuration calling
    // that submodule fails `init` on the missing provider.
  }
}
