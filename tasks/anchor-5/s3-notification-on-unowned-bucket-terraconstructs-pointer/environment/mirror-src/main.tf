// Build-time only. Consumed by `terraform providers mirror` while building the
// image (which does have network access at build time) to populate the
// filesystem provider mirror baked into the image. Never used at runtime.
//
// One entry per `@cdktn/provider-*` package terraconstructs peer-depends on,
// named after the package, except the one excluded at the end: any of them can end up in the synthesized
// `terraform.required_providers`, and the image's CLI config has no network
// fallback, so a missing one fails `terraform init`.
//
// Each version MUST equal what `cdktn synth` emits: the prebuilt bindings pin
// an exact version (`cdktn.provider.version` in the binding's package.json).
// The "emits" line above each entry names the installed binding.
terraform {
  required_providers {
    // @cdktn/provider-aws 26.1.0 emits hashicorp/aws 6.74.0
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
    // @cdktn/provider-archive 15.0.0 emits hashicorp/archive 2.8.1
    // `compute.Code.fromInline(...)` synthesizes a DataArchiveFile.
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
    // @cdktn/provider-cfncompat 2.1.0 emits cdktn-io/cfncompat 0.4.0
    // Every custom resource synthesizes a `cfncompat_custom_resource`.
    cfncompat = {
      source  = "cdktn-io/cfncompat"
      version = "0.4.0"
    }
    // @cdktn/provider-cloudinit 15.0.0 emits hashicorp/cloudinit 2.4.1
    // Every built-in `compute.UserData` renders through a DataCloudinitConfig.
    cloudinit = {
      source  = "hashicorp/cloudinit"
      version = "2.4.1"
    }
    // @cdktn/provider-time 15.0.0 emits hashicorp/time 0.14.2
    // Versioned buckets and delegated DNS zones can synthesize a Sleep.
    time = {
      source  = "hashicorp/time"
      version = "0.14.2"
    }
    // @cdktn/provider-tls 15.0.0 emits hashicorp/tls 4.4.2
    // `compute.KeyPair` synthesizes a PrivateKey when it generates the key.
    tls = {
      source  = "hashicorp/tls"
      version = "4.4.2"
    }

    // Not mirrored: `kreuzwerker/docker`, which only Docker image assets
    // synthesize. Building one needs a Docker daemon this container does not
    // have, so mirroring it would only move the failure past `init`.
  }
}
