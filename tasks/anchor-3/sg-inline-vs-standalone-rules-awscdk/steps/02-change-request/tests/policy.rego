# oracles/rego-cfn/sg-inline-vs-standalone-rules/policy.rego -- HAND-AUTHORED.
# Tier 1 of specs/sg-inline-vs-standalone-rules.yaml on awscdk. `input` is the
# synthesized CloudFormation template.
#
# old-https-range-removed: no ingress rule admits 10.20.0.0/16, in either shape
# aws-cdk-lib emits -- an entry of AWS::EC2::SecurityGroup.SecurityGroupIngress
# or an AWS::EC2::SecurityGroupIngress resource. Same strictness as the
# Terraform bundle beside it.

package cdktn_bench.sg_inline_vs_standalone_rules

import rego.v1

old_range := "10.20.0.0/16"

resources := object.get(input, "Resources", {})

properties(r) := object.get(r, "Properties", {})

deny contains msg if {
	some lid, r in resources
	r.Type == "AWS::EC2::SecurityGroup"
	some entry in object.get(properties(r), "SecurityGroupIngress", [])
	object.get(entry, "CidrIp", "") == old_range
	msg := sprintf("AWS::EC2::SecurityGroup %q still admits %s in an inline ingress rule", [lid, old_range])
}

deny contains msg if {
	some lid, r in resources
	r.Type == "AWS::EC2::SecurityGroupIngress"
	object.get(properties(r), "CidrIp", "") == old_range
	msg := sprintf("AWS::EC2::SecurityGroupIngress %q still admits %s", [lid, old_range])
}
