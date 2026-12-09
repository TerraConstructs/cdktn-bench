// Build-time only. Consumed by `terraform providers mirror` while building the
// image (which does have network access at build time) to populate the
// filesystem provider mirror baked into the image. Never used at runtime.
//
// Each version MUST equal what this arm's `cdktn synth` emits in
// `terraform.required_providers`: the prebuilt @cdktn/provider-* bindings pin
// an exact version, and the image's terraformrc has no network fallback.
// @cdktn/provider-aws 26.1.0 emits hashicorp/aws 6.74.0, the same version
// arms/hcl-raw and arms/hcl-modules mirror (DECISIONS.md Amendment 60).
//
// hashicorp/archive is here because `compute.Code.fromInline(...)` synthesizes
// a `@cdktn/provider-archive` DataArchiveFile (15.0.0 emits 2.8.1). Without it
// `terraform init` fails offline for every fixture using the arm's idiomatic
// inline-code L2 path, a failure unrelated to any catch.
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
  }
}
