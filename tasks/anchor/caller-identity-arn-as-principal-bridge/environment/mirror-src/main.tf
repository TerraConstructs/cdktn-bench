// Build-time only. Consumed by `terraform providers mirror` while building the
// image (which does have network access at build time) to populate the
// filesystem provider mirror baked into the image. Never used at runtime.
//
// Each version MUST equal what `cdk synth` emits, because the image's CLI
// config has no network fallback: a missing one fails `terraform init`.
terraform {
  required_providers {
    // Every resource with a CloudFormation type.
    awscc = {
      source  = "cdktn-io/awscc"
      version = "1.112.1"
    }
    // Pseudo parameters, availability zones, intrinsic functions and custom
    // resources.
    cfncompat = {
      source  = "cdktn-io/cfncompat"
      version = "0.4.0"
    }
  }
}
