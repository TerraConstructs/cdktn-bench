# Hand-authored awscdk tier-1 bundle (ROADMAP.md M8: OPA/Rego grades tier 1
# on every arm). `input` is the awscdk arm's synthesized CloudFormation
# template, cdk.out/ScenarioStack.template.json -- resources live under
# `input.Resources[<LogicalId>]` with `.Type`/`.Properties`. Intent:
# oracles/ecr-repo-destroy-force-delete/intent.md.
#
# Encodes the one awscdk tier-"1" assert, repository-is-emptied-on-delete:
# every AWS::ECR::Repository either carries `EmptyOnDelete: true` or is named
# by a `Custom::ECRAutoDeleteImages` resource (the deprecated
# `autoDeleteImages` route). Both empty the repository so its delete succeeds;
# the log group the custom resource's handler leaves behind is not part of
# the ticket and is not graded. The TF-shaped arms have no tier-1 assert for
# this fact; there it is graded by the gating teardown tier, so
# oracles/rego/<id>/policy.rego is a deliberate stub.
#
# not_verifiable: empty. Every fact above is a literal in a static template.

package cdktn_bench.ecr_repo_destroy_force_delete

import rego.v1

repositories[lid] := r if {
	some lid, r in input.Resources
	r.Type == "AWS::ECR::Repository"
}

# Fail-closed cover for the rule below, whose body is vacuous on a template
# holding no repository at all.
deny contains msg if {
	count(repositories) == 0
	msg := "no AWS::ECR::Repository resource exists in the template"
}

empties_natively(r) if object.get(r, ["Properties", "EmptyOnDelete"], null) == true

# The custom resource names its repository with a `Ref` to the repository's
# logical id.
emptied_by_custom_resource(lid) if {
	some _, c in input.Resources
	c.Type == "Custom::ECRAutoDeleteImages"
	object.get(c, ["Properties", "RepositoryName"], null) == {"Ref": lid}
}

deny contains msg if {
	some lid, r in repositories
	not empties_natively(r)
	not emptied_by_custom_resource(lid)
	msg := sprintf(
		"AWS::ECR::Repository %q (logical id) is not emptied on delete -- it neither sets Properties.EmptyOnDelete to true nor is named by a Custom::ECRAutoDeleteImages resource, and deleting a repository that still holds images fails, so the stack cannot be torn down cleanly",
		[lid],
	)
}

not_verifiable contains msg if {
	false
	msg := ""
}
