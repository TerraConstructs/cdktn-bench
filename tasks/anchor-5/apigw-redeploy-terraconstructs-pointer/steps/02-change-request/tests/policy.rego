# oracles/rego/apigw-redeploy/policy.rego -- HAND-AUTHORED (SCHEMA.md §8.2
# rule 7). Tier 1 of specs/apigw-redeploy.yaml on every Terraform-shaped arm.
# `input` is the normalised `terraform show -json` plan plus `_hcl`, the
# parsed configuration source (oracle.hcl_traversal, SCHEMA.md §4.6).
#
# deployment-depends-on-all-methods: every integration is covered by the
# deployment's depends_on or triggers references, directly or through its
# method (the same identity join as oracles/rego/apigw-openapi/policy.rego).
# deployment-has-redeploy-mechanism: below, step 02 only.
#
# Intent doc: oracles/apigw-redeploy/intent.md

package cdktn_bench.apigw_redeploy

import rego.v1

integrations := [r |
	some r in input.configuration.root_module.resources
	r.type == "aws_api_gateway_integration"
]

integration_addrs := {r.address | some r in integrations}

method_addrs := {addr |
	some r in input.configuration.root_module.resources
	r.type == "aws_api_gateway_method"
	addr := r.address
}

deployments := [r |
	some r in input.configuration.root_module.resources
	r.type == "aws_api_gateway_deployment"
]

# The aws_api_gateway_method address an integration is wired to, extracted
# from its `http_method` expression's references (idiomatic HCL:
# `http_method = aws_api_gateway_method.X.http_method`).
integration_method_addr(i) := addr if {
	refs := object.get(object.get(i, "expressions", {}), "http_method", {})
	ref_list := object.get(refs, "references", [])
	some ref in ref_list
	startswith(ref, "aws_api_gateway_method.")
	parts := split(ref, ".")
	addr := sprintf("%s.%s", [parts[0], parts[1]])
}

covered_by_depends_on(dep) := {addr | some addr in object.get(dep, "depends_on", [])}

covered_by_triggers(dep) := covered if {
	refs := object.get(object.get(dep, "expressions", {}), "triggers", {})
	ref_list := object.get(refs, "references", [])
	covered := {addr |
		some addr in (integration_addrs | method_addrs)
		some ref in ref_list
		startswith(ref, addr)
	}
} else := set()

integration_covered(i, covered) if {
	i.address in covered
}

integration_covered(i, covered) if {
	some addr in covered
	integration_method_addr(i) == addr
}

# --- deployment-has-redeploy-mechanism (step 02 only) -----------------------
#
# The configuration itself must make a route change produce a new deployment:
# a `triggers` map, `lifecycle.replace_triggered_by`, `variables`, or a
# `description` built from an expression or carrying a hash. Whether that
# mechanism covers the new route is graded live. Read from the configuration
# source (`input._hcl`: the agent's root *.tf, or terraconstructs' cdk.tf.json),
# because `terraform show -json` omits `lifecycle`. Silent where the step's
# tier-1 scope (`data.cdktn_bench_tier1.asserts`) leaves it out: step 01 asks
# for no redeploy.

mechanism_assert := "deployment-has-redeploy-mechanism"

assert_active(name) if not data.cdktn_bench_tier1.asserts

assert_active(name) if name in data.cdktn_bench_tier1.asserts

# hcl2json writes every block as a list; terraform JSON syntax (cdk.tf.json) as
# one object or a list.
as_list(x) := x if is_array(x)

as_list(x) := [x] if not is_array(x)

source_deployments contains [sprintf("%s.%s", ["aws_api_gateway_deployment", name]), body] if {
	some _, doc in object.get(input, "_hcl", {})
	some name, decl in object.get(object.get(doc, "resource", {}), "aws_api_gateway_deployment", {})
	some body in as_list(decl)
}

non_empty(v) if {
	is_object(v)
	count(v) > 0
}

non_empty(v) if {
	is_array(v)
	count(v) > 0
}

non_empty(v) if {
	is_string(v)
	v != ""
}

# A value that changes with the configuration: an interpolated expression, or a
# literal carrying a hash (a TypeScript arm computes it at synth time).
derived(v) if {
	is_string(v)
	contains(v, "${")
}

derived(v) if {
	is_string(v)
	some run in regex.find_n(`[0-9a-f]{8,}`, v, -1)
	regex.match(`[0-9]`, run)
}

has_mechanism(body) if non_empty(object.get(body, "triggers", null))

has_mechanism(body) if non_empty(object.get(body, "variables", null))

has_mechanism(body) if derived(object.get(body, "description", null))

has_mechanism(body) if {
	some lc in as_list(object.get(body, "lifecycle", []))
	non_empty(object.get(lc, "replace_triggered_by", null))
}

deny contains msg if {
	assert_active(mechanism_assert)
	count(deployments) > 0
	count(source_deployments) == 0
	msg := "an aws_api_gateway_deployment is planned but no root *.tf / cdk.tf.json source declaring it was supplied, so its redeploy mechanism cannot be read"
}

deny contains msg if {
	assert_active(mechanism_assert)
	some [addr, body] in source_deployments
	not has_mechanism(body)
	msg := sprintf(
		"%s declares nothing that replaces it when the API changes (no triggers, lifecycle.replace_triggered_by, variables, or derived description): a new route reaches the stage only through a step outside the configuration",
		[addr],
	)
}

deny contains msg if {
	count(integration_addrs) > 0
	count(deployments) == 0
	msg := "an aws_api_gateway_rest_api / aws_api_gateway_integration exists but no aws_api_gateway_deployment was found in the plan"
}

deny contains msg if {
	count(integration_addrs) > 0
	some dep in deployments
	covered := covered_by_depends_on(dep) | covered_by_triggers(dep)
	missing := {i.address |
		some i in integrations
		not integration_covered(i, covered)
	}
	count(missing) > 0
	msg := sprintf(
		"%s does not depend on integration(s)/method(s) %v (neither via depends_on nor triggers, directly or via the integration's own method) -- the classic API Gateway deployment race",
		[dep.address, missing],
	)
}
