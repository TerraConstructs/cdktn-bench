# arms/bridge

**AWS CDK (TypeScript)** with `aws-cdk-lib` L2 constructs, synthesized to
Terraform instead of CloudFormation and deployed by `npx cdk deploy`. The agent
writes the same library as in `arms/awscdk`; the backend is Terraform with the
`cdktn-io/awscc` provider. The two comparisons this arm exists for, and what
confounds them, are in `../../DECISIONS.md` Amendment 71 (the bridge arm, DRAFT).

## Layout

```
arms/bridge/
    README.md                 this file
    preflight.sh              host-side: verify tarballs, build, run the in-container check
    tarballs.manifest.json    name, version, digests, repo and commit of each tarball
    build-tarballs.sh         rebuilds the tarballs on a Linux build host
    patches/                  the uncommitted edits one tarball was packed with
    environment/
        Dockerfile            arms/awscdk's, plus terraform, a provider mirror and the tarballs
        vendor.sha256         checksums the Dockerfile checks, then deletes from the image
        preflight.sh          in-container check
        terraformrc           filesystem mirror only, no network fallback
        mirror-src/main.tf    the two mirrored providers
        workspace/            arms/awscdk's workspace, with the packages from vendor/
```

## The vendored tarballs

Six packages (`aws-cdk-lib`, `cdktn`, `@cdktn/awscc`, `@cdktn/awscdk-backend`,
`@cdktn/awscdk-engine`, `aws-cdk`) are on no registry. Git ignores their bytes.

- `scripts/bridge_tarballs.py fetch --from <dir>` copies them into
  `environment/workspace/vendor/` and refuses a file whose sha256 is not the one
  in the manifest.
- `make build-arms`, `scripts/prebuild-tasks.sh` and `scripts/run-bench.sh` run
  `stage`, because regenerating a task empties its own `vendor/`. The last two do
  so only when a bridge task is selected.
- `make gen`, `make test` and `make check` work without them.
- `package-lock.json` pins the archive bytes, so a rebuild needs `adopt`, a new
  lock and a new manifest. Rows under two manifests are never pooled.

Keep a copy of the six files outside the checkout: no rebuild has been compared
with them, and `build-tarballs.sh` has not been run.

## Pins

Everything `arms/awscdk` pins has the same version here, except `aws-cdk-lib`
(a fork of the same 2.278.0) and the `aws-cdk` CLI (a fork, version `0.0.0`).
`generator/tests/test_bridge_image.py` enforces it.

| Item | Version | Where |
| --- | --- | --- |
| terraform | 1.17.3 | `Dockerfile` |
| `cdktn-io/awscc` | 1.112.1 | `mirror-src/main.tf`, equal to the bindings' own |
| `cdktn-io/cfncompat` | 0.4.0 | `mirror-src/main.tf` |

`cdk` on `PATH` links to the workspace's own CLI, so `cdk` and `npx cdk` are one
program.

## Build the image

On the build host, with the six files in `<dir>`:

```
uv run python scripts/bridge_tarballs.py fetch --from <dir>
uv run python scripts/bridge_tarballs.py verify
arms/bridge/preflight.sh          # docker build, then the in-container check
uv run python scripts/bridge_tarballs.py stage
```

## Working rules for the harness

- **Never run terraform inside `cdk.out/terraform/stacks/<Stack>`.** The engine
  refuses a `.terraform` directory or a lock file there. Every harness command
  works in a temporary copy.
- State is one local file, `/app/project/terraform.ScenarioStack.tfstate`.
- Grading projects `cdk.tf.json` back to the CloudFormation template shape and
  uses the awscdk arm's asserts and policies (`specs/SCHEMA.md`, "The bridge arm").
