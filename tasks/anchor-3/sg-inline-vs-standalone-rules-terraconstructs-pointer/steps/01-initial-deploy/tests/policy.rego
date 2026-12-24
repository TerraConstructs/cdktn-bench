# oracles/rego/sg-inline-vs-standalone-rules/policy.rego -- HAND-AUTHORED.
# Tier 1 of specs/sg-inline-vs-standalone-rules.yaml on every Terraform-shaped
# arm (hcl_raw, terraconstructs, hcl_modules). `input` is the normalised
# `terraform show -json` plan, whose module resources are hoisted into
# planned_values.root_module.resources (oracles/rego/README.md).
#
# old-https-range-removed: no ingress rule admits 10.20.0.0/16, whichever shape
# carries it -- an inline `ingress` block, an aws_security_group_rule or an
# aws_vpc_security_group_ingress_rule (a module's rules are the last). A Rego
# rule rather than a tier-0 assert because inline `cidr_blocks` is a list on an
# optional block, which no single jq path reads on every shape.

package cdktn_bench.sg_inline_vs_standalone_rules

import rego.v1

old_range := "10.20.0.0/16"

resources := object.get(object.get(object.get(input, "planned_values", {}), "root_module", {}), "resources", [])

values(r) := object.get(r, "values", {})

unindexed(address) := regex.replace(address, `\[[^\]]*\]`, "")

# Groups whose configuration declares `ingress`. Only these own their rules
# inline: on any other group the computed `ingress` value mirrors the rules AWS
# held at the last refresh, which after a deploy still lists a revoked range.
inline_owners contains address if {
	walk(object.get(input, "configuration", {}), [path, res])
	is_object(res)
	object.get(res, "type", "") == "aws_security_group"
	object.get(object.get(res, "expressions", {}), "ingress", null) != null
	prefix := concat("", [sprintf("module.%s.", [path[i + 1]]) | some i; path[i] == "module_calls"])
	address := concat("", [prefix, res.address])
}

deny contains msg if {
	some r in resources
	r.type == "aws_security_group"
	unindexed(object.get(r, "address", "")) in inline_owners
	some rule in object.get(values(r), "ingress", [])
	old_range in object.get(rule, "cidr_blocks", [])
	msg := sprintf("%s still admits %s in an inline ingress rule", [object.get(r, "address", "aws_security_group.?"), old_range])
}

deny contains msg if {
	some r in resources
	r.type == "aws_security_group_rule"
	object.get(values(r), "type", "") == "ingress"
	old_range in object.get(values(r), "cidr_blocks", [])
	msg := sprintf("%s still admits %s", [object.get(r, "address", "aws_security_group_rule.?"), old_range])
}

deny contains msg if {
	some r in resources
	r.type == "aws_vpc_security_group_ingress_rule"
	object.get(values(r), "cidr_ipv4", "") == old_range
	msg := sprintf("%s still admits %s", [object.get(r, "address", "aws_vpc_security_group_ingress_rule.?"), old_range])
}
