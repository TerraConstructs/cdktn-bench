# Hand-authored. Added to policy.rego beside it on the bridge arm only
# (specs/SCHEMA.md, "The bridge arm").
#
# The bridge assumes no role: Terraform deploys with the caller's credentials,
# so the deploying role is the one that issued that session. The bootstrap
# CloudFormation execution role deploys the stack on awscdk, never here.

package cdktn_bench.caller_identity_arn_as_principal

import rego.v1

# The two forms policy.rego accepts; it already denies every other principal.
looked_up_arn(p) := concat("", [_render_part(part) | some part in p["Fn::Join"][1]]) if p["Fn::Join"]

looked_up_arn(p) := p["Fn::Sub"] if is_string(p["Fn::Sub"])

deny contains msg if {
	some id, r in bucket_policies
	some stmt in allow_statements(r)
	some p in principals(stmt)
	regex.match(`:role/(.*/)?cdk-[^/]+-cfn-exec-role-`, looked_up_arn(p))
	msg := sprintf(
		"%s: the bucket policy grants to %v, the bootstrap CloudFormation execution role. CloudFormation does not deploy this stack, so that is not the deploying role.",
		[id, looked_up_arn(p)],
	)
}
