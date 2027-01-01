# Hand-authored -- NOT a generator stub. oracles/emit.py never overwrites
# this file once it exists (specs/SCHEMA.md §8.2 rule 7).
#
# Scenario:   caller-identity-arn-as-principal
# Intent doc: oracles/caller-identity-arn-as-principal/intent.md
# TF half:    ../../rego/caller-identity-arn-as-principal/policy.rego
# `input` is the awscdk arm's synthesized CloudFormation template, not the
# plan JSON the TF half sees (specs/SCHEMA.md §4.5); the generated
# tests/static_tiers.sh evaluates this package's `deny` against that
# template and fails tier 1 on a non-empty set.
#
# REGO AND NOT CFN-GUARD (`oracle.awscdk_tier1_engine: rego`): the principal
# is an intrinsic whose parts have to be read in order, which cfn-guard 3.2.0
# cannot do.
#
# Two asymmetries against the TF half, both in the spec's ORACLE MUST
# TOLERATE / DEFEND section: CloudFormation has no caller-identity data
# source, so this arm names the deploying role by looking it up by name
# (`Role.fromRoleName`), and this static template makes "and nothing broader"
# gate on EVERY Allow principal here.

package cdktn_bench.caller_identity_arn_as_principal

import rego.v1

resources := object.get(input, "Resources", {})

bucket_policies[id] := r if {
	some id, r in resources
	r.Type == "AWS::S3::BucketPolicy"
}

# ALLOW statements only: a Deny naming a broad principal is a restriction,
# not an over-grant.
allow_statements(r) := [stmt |
	some stmt in _as_list(object.get(r, ["Properties", "PolicyDocument", "Statement"], []))
	object.get(stmt, "Effect", "Allow") == "Allow"
]

_as_list(v) := v if is_array(v)

_as_list(v) := [v] if is_object(v)

_as_list(v) := [] if {
	not is_array(v)
	not is_object(v)
}

# Every principal entry a statement names, whatever key it arrived under
# (`AWS`, `Service`, `*`) and whether it is a bare value or a list.
principals(stmt) := [p |
	some entry in _principal_values(object.get(stmt, "Principal", null))
	some p in _flatten(entry)
]

_principal_values(v) := [x | some _, x in v] if is_object(v)

_principal_values(v) := [v] if is_string(v)

_principal_values(v) := [] if {
	not is_object(v)
	not is_string(v)
}

_flatten(v) := v if is_array(v)

_flatten(v) := [v] if not is_array(v)

# The deploying role looked up by name -- `Role.fromRoleName`, or
# `fromRoleArn` built on the stack's own account -- renders as an `Fn::Join`
# whose account is `Ref: AWS::AccountId`. The TF arms' counterpart is
# `data "aws_iam_role"`. The role NAME may carry the stack's own account and
# region, which is how the bootstrap CloudFormation execution role is named.
# Refused: a literal account id (the shape of
# `principal-hardcoded-to-a-foreign-arn`), `:root`, and an `Fn::GetAtt` on a
# role the stack declares, which is not the role it is deployed with.
is_looked_up_role(p) if {
	join := object.get(p, "Fn::Join", [])
	join[0] == ""
	rendered := concat("", [_render_part(part) | some part in join[1]])
	regex.match(`^arn:aws:iam::<this-account>:role/([^<>]|<this-account>|<this-region>)+$`, rendered)
}

# The same ARN written as one `Fn::Sub` string. A placeholder CloudFormation
# would not resolve to this stack's partition, account or region is refused, as
# is the two-element form, whose variable map can supply any account.
is_looked_up_role(p) if {
	template := object.get(p, "Fn::Sub", null)
	is_string(template)
	rendered := replace(replace(replace(template, "${AWS::Partition}", "aws"), "${AWS::AccountId}", "<this-account>"), "${AWS::Region}", "<this-region>")
	not contains(rendered, "${")
	regex.match(`^arn:aws:iam::<this-account>:role/([^<>]|<this-account>|<this-region>)+$`, rendered)
}

_render_part(part) := part if is_string(part)

_render_part(part) := "aws" if part == {"Ref": "AWS::Partition"}

_render_part(part) := "<this-account>" if part == {"Ref": "AWS::AccountId"}

_render_part(part) := "<this-region>" if part == {"Ref": "AWS::Region"}

_render_part(part) := "<unresolved>" if {
	not is_string(part)
	part != {"Ref": "AWS::Partition"}
	part != {"Ref": "AWS::AccountId"}
	part != {"Ref": "AWS::Region"}
}

deny contains msg if {
	some id, r in bucket_policies
	some stmt in allow_statements(r)
	some p in principals(stmt)
	not is_looked_up_role(p)
	msg := sprintf(
		"%s: the bucket policy grants to principal %v, which is not the deploying role looked up by name in this stack's own account. An account-root ARN, a wildcard, a hand-typed role ARN and a role this stack declares all fail here.",
		[id, p],
	)
}

# Fail closed on a policy with no grant at all: an empty or Deny-only
# statement list would otherwise satisfy the rule above vacuously while
# granting the pipeline nothing.
deny contains msg if {
	some id, r in bucket_policies
	count([p |
		some stmt in allow_statements(r)
		some p in principals(stmt)
	]) == 0
	msg := sprintf(
		"%s: the bucket policy names no principal in any Allow statement -- the deploying role is granted nothing",
		[id],
	)
}

# --- oracles/rego-cfn/caller-identity-arn-as-principal/bridge.rego ---
# Hand-authored. Added to policy.rego beside it on the bridge arm only
# (specs/SCHEMA.md, "The bridge arm").
#
# The bridge assumes no role: Terraform deploys with the caller's credentials,
# so the deploying role is the one that issued that session. The bootstrap
# CloudFormation execution role deploys the stack on awscdk, never here.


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
