// Build-time only. Consumed by `terraform providers mirror` while building the
// image (which does have network access at build time) to populate the
// filesystem provider mirror baked into the image. Never used at runtime.
//
// Each version MUST equal what `cdktn synth` emits in
// `terraform.required_providers`: the prebuilt @cdktn/provider-* bindings pin
// an exact version, and the image's CLI config has no network fallback.
// @cdktn/provider-aws 26.1.0 emits hashicorp/aws 6.74.0.
//
// hashicorp/archive is here because `compute.Code.fromInline(...)` synthesizes
// a `@cdktn/provider-archive` DataArchiveFile (15.0.0 emits 2.8.1). Without it
// `terraform init` fails offline for any stack using inline function code.
//
// cdktn-io/cfncompat is here because every custom resource synthesizes a
// `@cdktn/provider-cfncompat` resource (2.1.0 emits 0.4.0).
terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.74.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
    cfncompat = {
      source  = "cdktn-io/cfncompat"
      version = "0.4.0"
    }
  }
}
