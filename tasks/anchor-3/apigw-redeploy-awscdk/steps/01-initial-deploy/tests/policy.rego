# Hand-authored awscdk tier-1 bundle (ROADMAP.md M8: OPA/Rego grades tier 1
# on every arm). `input` is the awscdk arm's synthesized CloudFormation
# template, cdk.out/ScenarioStack.template.json. Intent:
# oracles/apigw-redeploy/intent.md.
#
# deployment-depends-on-all-methods: every AWS::ApiGateway::Method's logical
# id appears in every AWS::ApiGateway::Deployment's DependsOn -- an identity
# join, the CFN twin of the TF policy's per-address coverage check.
# deployment-has-redeploy-mechanism: below, step 02 only.
#
# not_verifiable: empty. DependsOn and logical ids are literals.

package cdktn_bench.apigw_redeploy

import rego.v1

methods[lid] := r if {
	some lid, r in input.Resources
	r.Type == "AWS::ApiGateway::Method"
}

deployments[lid] := r if {
	some lid, r in input.Resources
	r.Type == "AWS::ApiGateway::Deployment"
}

# CloudFormation accepts DependsOn as a single logical id or a list of them.
depends_on(r) := s if {
	d := object.get(r, "DependsOn", [])
	is_array(d)
	s := {x | some x in d}
}

depends_on(r) := s if {
	d := object.get(r, "DependsOn", [])
	is_string(d)
	s := {d}
}

# Fails closed if methods exist but no Deployment resource is present at all.
deny contains msg if {
	count(methods) > 0
	count(deployments) == 0
	msg := "API Gateway methods exist but no AWS::ApiGateway::Deployment resource was found in the template"
}

deny contains msg if {
	some dlid, dep in deployments
	missing := {mlid |
		some mlid, _ in methods
		not mlid in depends_on(dep)
	}
	count(missing) > 0
	msg := sprintf(
		"AWS::ApiGateway::Deployment %q (logical id) does not name method(s) %v in its DependsOn -- the classic API Gateway deployment race: the deployment can be created before, or without ever picking up, those routes",
		[dlid, missing],
	)
}

# --- deployment-has-redeploy-mechanism (step 02 only) -----------------------
#
# CloudFormation replaces an AWS::ApiGateway::Deployment only when its logical
# id changes. aws-cdk-lib's L2 deployment appends an md5 of the API's shape to
# its logical id; an agent may fold its own hash into the id or into the
# Description. A fixed id with no hash anywhere means a new route reaches the
# stage only through a step outside the stack. Silent where the step's tier-1
# scope (`data.cdktn_bench_tier1.asserts`) leaves it out: step 01 asks for no
# redeploy.

mechanism_assert := "deployment-has-redeploy-mechanism"

assert_active(name) if not data.cdktn_bench_tier1.asserts

assert_active(name) if name in data.cdktn_bench_tier1.asserts

# A lowercase hex run of eight or more holding a digit. CDK's own path suffix
# is eight UPPERCASE hex characters, stripped first so it never counts.
carries_hash(s) if {
	is_string(s)
	some run in regex.find_n(`[0-9a-f]{8,}`, regex.replace(s, `[0-9A-F]{8}$`, ""), -1)
	regex.match(`[0-9]`, run)
}

carries_hash(s) if {
	is_string(s)
	regex.match(`[0-9a-f]{32}$`, s)
}

has_mechanism(lid, dep) if carries_hash(lid)

has_mechanism(lid, dep) if carries_hash(object.get(object.get(dep, "Properties", {}), "Description", null))

deny contains msg if {
	assert_active(mechanism_assert)
	some dlid, dep in deployments
	not has_mechanism(dlid, dep)
	msg := sprintf(
		"AWS::ApiGateway::Deployment %q has a fixed logical id and no hash in it or its Description: CloudFormation never replaces it when the API changes, so a new route reaches the stage only through a step outside the stack",
		[dlid],
	)
}

not_verifiable contains msg if {
	false
	msg := ""
}
