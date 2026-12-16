# oracles/rego/apigw-openapi/policy.rego -- HAND-AUTHORED (SCHEMA.md §8.2
# rule 7). Tier 1 of specs/apigw-openapi.yaml on every Terraform-shaped arm;
# `input` is the normalised `terraform show -json` plan.
#
# deployment-depends-on-all-methods: every aws_api_gateway_integration is
# covered by the deployment's dependency graph -- its `depends_on` list (a
# plain array of addresses, not under .expressions) or a reference from its
# `triggers` (matched by prefix: references carry both "TYPE.NAME" and
# "TYPE.NAME.attr") -- directly or through the method it is wired to. An API
# imported from an OpenAPI `body` declares no integrations, and the rule holds
# vacuously. The route set itself is graded by the live check.
#
# Intent doc: oracles/apigw-openapi/intent.md

package cdktn_bench.apigw_openapi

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
# `http_method = aws_api_gateway_method.X.http_method`). Undefined when the
# method is hardcoded on both resources; the integration must then be covered
# directly.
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

# An integration is covered if its own address is, or the method it is wired
# to is: a deployment that depends on the methods depends on the routes.
integration_covered(i, covered) if {
	i.address in covered
}

integration_covered(i, covered) if {
	some addr in covered
	integration_method_addr(i) == addr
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
