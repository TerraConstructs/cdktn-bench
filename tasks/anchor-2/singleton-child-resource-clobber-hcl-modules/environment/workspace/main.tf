data "aws_caller_identity" "current" {}

module "reports" {
  source  = "terraform-aws-modules/s3-bucket/aws"
  version = "5.18.0"

  bucket        = "harbrook-reports-archive-${data.aws_caller_identity.current.account_id}"
  force_destroy = true

  tags = {
    Name = "reports-archive"
  }

  lifecycle_rule = [
    {
      id      = "expire-raw-logs"
      enabled = true

      filter = {
        prefix = "logs/"
      }

      expiration = {
        days = 30
      }
    },
  ]
}
