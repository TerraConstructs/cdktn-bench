# cdktn-bench / hcl-modules arm — Terraform composed from `terraform-aws-modules`
# registry modules.
#
# Derived from arms/hcl-raw/environment/Dockerfile: same digest-pinned base, same
# pinned terraform/opa/jq/hcl2json/AWS-CLI fetches with the same
# probe-then-fallback and sha256 pins, the same build-time uv + AWS Docs MCP
# install behind this arm's tuned equipping, same /app/project workspace
# contract. The
# two Terraform arms must differ ONLY in whether the agent composes registry
# modules, or a cross-arm score difference could be a toolchain difference.
#
# What this arm ADDS, all of it DECISIONS.md Amendment 46 (the module arm's
# delivery decisions) and explained at the step that builds it:
#   /opt/terraform-modules   the vendored, pruned module tree + manifest.json,
#                            COPYed from the build context, verified at build
#   /opt/tf-registry/        the loopback registry the sidecar runs (46 (a):
#                            sidecar and agent are one image, two commands)
#   terraformrc host block   makes a registry module source resolve to that
#                            sidecar with no discovery request and no DNS
#   nine mirrored providers  the eight the vendored tree declares (not just
#                            aws), plus hashicorp/archive as on hcl-raw
#
# Base image is digest-pinned (not just tag-pinned) so a rebuild months from
# now can't silently swap the OS layer under an already-measured toolchain —
# see ../../DECISIONS.md "Pinning standard". Re-pin by running
# `docker pull debian:bookworm-slim && docker inspect --format='{{index
# .RepoDigests 0}}' debian:bookworm-slim` and updating both the tag and the
# digest together.
FROM debian:bookworm-slim@sha256:abd67ffcfa541b485a3dff59865ab629aa048a6c613e639d36e7456b0b229241
ARG TERRAFORM_VERSION=1.17.3
ARG AWS_PROVIDER_VERSION=6.74.0
# NOTE: deliberately no default value here. TARGETARCH is one of BuildKit's
# predefined platform ARGs, auto-populated from --platform (or the builder's
# native platform if --platform is omitted). Giving it a literal default
# (e.g. "=amd64") would SHADOW that auto-injected value — a well-known
# Docker/BuildKit footgun — and silently install the wrong-arch terraform
# binary on an arm64 build host. Leave it bare.
ARG TARGETARCH

LABEL org.opencontainers.image.title="cdktn-bench hcl-modules" \
      org.opencontainers.image.description="Terraform registry-module arm: terraform CLI, offline provider mirror, vendored terraform-aws-modules tree and its loopback registry responder" \
      cdktn-bench.arm="hcl-modules" \
      cdktn-bench.terraform.version="${TERRAFORM_VERSION}" \
      cdktn-bench.aws-provider.version="${AWS_PROVIDER_VERSION}"

# Baseline agent-container utility set shared with arms/awscdk,
# arms/terraconstructs and arms/hcl-raw — see ../../DECISIONS.md
# "Agent-container baseline contract". gnupg is needed for the HashiCorp
# apt-key step below. python3 is load-bearing in THIS arm rather than
# incidental: the registry sidecar (/opt/tf-registry/responder.py) and the
# build-time manifest verification below are both stdlib Python and this is
# the interpreter they run on.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      gnupg \
      unzip \
      git \
      less \
      python3 \
    && rm -rf /var/lib/apt/lists/*

# --- ASSET_MIRROR: base URL of a local mirror of the pinned build-time
# --- downloads below (scripts/asset_mirror.py serve). The default is
# --- NON-EMPTY and nothing overrides it, so every builder -- `make build-arms`,
# --- scripts/prebuild-tasks.sh, and the no-build-arg `docker compose build`
# --- the harness runs -- hashes these RUN lines identically and shares one
# --- layer cache. Each fetch below probes the mirror and falls back to
# --- upstream when it does not answer, so a build with no mirror running
# --- still succeeds; see docs/asset-mirror.md.
# --- Every fetch still runs its hardcoded `sha256sum -c`, so the mirror is a
# --- SOURCE and never an authority: a substituted file fails the build.
ARG ASSET_MIRROR=http://host.lima.internal:8899

# --- AWS CLI v2 (agent-container parity with arms/awscdk/arms/terraconstructs;
# --- not required by preflight.sh, which proves the toolchain works with zero
# --- AWS surface area) ---
RUN ARCH=$(uname -m) && \
    if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then \
        CLI_URL="https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip"; \
    else \
        CLI_URL="https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip"; \
    fi && \
    ASSET_MIRROR_URL="$ASSET_MIRROR/$(basename "$CLI_URL")" && \
    { curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1 && CLI_URL="$ASSET_MIRROR_URL" || true; } && \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /tmp/awscliv2.zip "$CLI_URL" && \
    unzip -q /tmp/awscliv2.zip -d /tmp && \
    /tmp/aws/install && \
    rm -rf /tmp/aws /tmp/awscliv2.zip

# --- terraform CLI: pinned version, downloaded + sha256-verified against
# --- HashiCorp's published SHA256SUMS for this release (hardcoded below, not
# --- fetched at build time, so a compromised releases.hashicorp.com response
# --- would be caught rather than trusted).
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) TF_SHA256="c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510" ;; \
      arm64) TF_SHA256="f776c79bfd8ab9c2ddef36a2a2c27b8b44f9cd0ab56f7e6ce1e39e5884a985db" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/terraform_${TERRAFORM_VERSION}_linux_${TARGETARCH}.zip"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /tmp/terraform.zip "$URL"; \
    echo "${TF_SHA256}  /tmp/terraform.zip" | sha256sum -c -; \
    unzip -q /tmp/terraform.zip -d /usr/local/bin; \
    chmod 0755 /usr/local/bin/terraform; \
    rm -f /tmp/terraform.zip

# --- opa (Open Policy Agent) 1.23.1: static pinned binary, sha256-verified
# --- against what was actually downloaded at pin time (opa doesn't publish
# --- a signed SHA256SUMS file the way terraform does, so this hash is
# --- pinned from a verified-good download rather than cross-checked against
# --- an upstream manifest -- see ../../../DECISIONS.md "tier-1 grading
# --- tools installed in every arm image"). This is the tool
# --- generator/gen.py's generated tests/static_tiers.sh runs for this arm's
# --- tier-1 (`opa eval -d policy.rego 'data.<pkg>.deny' < plan.json`).
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) OPA_SHA256="28e00fd0db09f55ebed607fbb8b94071ade8a01b98827a8133657b576220e237" ;; \
      arm64) OPA_SHA256="6fa7e7d9b462956b8de01b2e9a309290651c8b2c3c92558b8e3ef2df6d9c16a3" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://github.com/open-policy-agent/opa/releases/download/v1.23.1/opa_linux_${TARGETARCH}_static"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/opa_linux_${TARGETARCH}_static"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /usr/local/bin/opa "$URL"; \
    echo "${OPA_SHA256}  /usr/local/bin/opa" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/opa; \
    opa version

# --- jq 1.8.2: pinned prebuilt binary, sha256-verified against the release's
# --- own sha256sum.txt. jq is a GRADING ENGINE, not a convenience: the
# --- generated tests/ops.py runs every tier-0 structural assert through it,
# --- so it is pinned exactly like opa. Debian bookworm's apt jq is 1.6,
# --- whose behaviour differs from the 1.8.x the host gates run
# --- (../../../docs/gates.md). Same version, URL and checksums in all three
# --- arms, so one jq behaviour grades tier 0 everywhere.
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) JQ_SHA256="b1c22172dd303f3be49e935aa56aa48a8b7a46e0bc838b4997d3bb451495870f" ;; \
      arm64) JQ_SHA256="8b85c817833814ddca00a144c33705546355afccf0cf39b188f3cdb48b852309" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://github.com/jqlang/jq/releases/download/jq-1.8.2/jq-linux-${TARGETARCH}"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/jq-linux-${TARGETARCH}"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /usr/local/bin/jq "$URL"; \
    echo "${JQ_SHA256}  /usr/local/bin/jq" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/jq; \
    jq --version

# --- hcl2json (tmccombs/hcl2json) 0.6.9: static pinned binary, sha256-
# --- verified. UNLIKE the opa pin above, this one CAN be cross-checked
# --- against an upstream manifest — the project publishes
# --- hcl2json_0.6.9_checksums.txt alongside the release, and both hashes
# --- below were taken from it (and re-verified against the bytes actually
# --- downloaded), so the caveat in the opa block does not apply here.
# ---
# --- The binaries are published UNARCHIVED, so this is a straight
# --- curl + `sha256sum -c` with no unpack step — the same shape as the opa
# --- block, one step shorter than terraform's zip.
# ---
# --- WHAT IT IS FOR: `generator/gen.py::build_hcl_merge_block` emits a step
# --- into this arm's tests/static_tiers.sh (only for a spec that opts in via
# --- `oracle.hcl_traversal`) that runs `hcl2json` over every `*.tf` in
# --- /app/project and merges the result into the plan JSON under one
# --- reserved key before `opa eval` runs. The ENGINE stays opa and the
# --- reward contract is unchanged. It does no I/O beyond reading the file it
# --- is handed — no network at trial time, same as opa.
# ---
# --- NOT INSTALLED IN THE OTHER TWO ARMS, deliberately: awscdk resolves TS
# --- variables at synth time and the CloudFormation template names its
# --- referent in an `Fn::GetAtt`; cdktn does the same and emits no `locals`
# --- block at all (verified across five real cdk.tf.json documents). Neither
# --- arm has anything left to resolve, so neither pays the 4.1 MB.
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) HCL2JSON_SHA256="b609e37094948c0b77cd8c6c0baaf8af2bd168c685c6e3334d671cc9692c34a5" ;; \
      arm64) HCL2JSON_SHA256="cb2ccf59a830829fe122e8dfb85d6ef2500aceda5af45a7c1052a4d2c46541f9" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://github.com/tmccombs/hcl2json/releases/download/v0.6.9/hcl2json_linux_${TARGETARCH}"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/hcl2json_linux_${TARGETARCH}"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /usr/local/bin/hcl2json "$URL"; \
    echo "${HCL2JSON_SHA256}  /usr/local/bin/hcl2json" | sha256sum -c -; \
    chmod 0755 /usr/local/bin/hcl2json; \
    hcl2json -version

# --- uv: the installer that puts the pinned MCP server below into this image.
# --- Pinned tarball + hardcoded sha256, fetched through the same mirror probe as
# --- every other asset here (docs/asset-mirror.md). The checksum is the one
# --- astral-sh publishes beside the release asset
# --- (uv-<triple>-unknown-linux-gnu.tar.gz.sha256), re-verified against the
# --- bytes downloaded, so this pin is cross-checked upstream the way terraform's
# --- and hcl2json's are and unlike opa's.
ARG UV_VERSION=0.13.13
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) UV_TRIPLE="x86_64-unknown-linux-gnu"; UV_SHA256="f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9" ;; \
      arm64) UV_TRIPLE="aarch64-unknown-linux-gnu"; UV_SHA256="0fde2c32458c8679c6abfd391a99a3c313527d777859ac2331aa9882bff0aa9e" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/uv-${UV_TRIPLE}.tar.gz"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/uv-${UV_TRIPLE}.tar.gz"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /tmp/uv.tar.gz "$URL"; \
    echo "${UV_SHA256}  /tmp/uv.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/uv.tar.gz -C /tmp; \
    install -m 0755 "/tmp/uv-${UV_TRIPLE}/uv" /usr/local/bin/uv; \
    install -m 0755 "/tmp/uv-${UV_TRIPLE}/uvx" /usr/local/bin/uvx; \
    rm -rf /tmp/uv.tar.gz "/tmp/uv-${UV_TRIPLE}"; \
    uv --version

# --- where `uv tool install` lands, and the interpreter it is allowed to use.
# --- UV_TOOL_BIN_DIR is on PATH, so the console script each server's wheel
# --- declares IS the command equipping/levels/<arm>.tuned*.yaml declares and
# --- gates/tuned_equipping.py resolves. UV_PYTHON_DOWNLOADS=never forbids a
# --- python-build-standalone fetch, which would be an unpinned interpreter: both
# --- servers floor at Python >=3.10 and this image's apt python3 is 3.11.
ENV UV_TOOL_DIR=/opt/uv-tools \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    UV_PYTHON_DOWNLOADS=never

# --- AWS Docs MCP server, a `stdio` server this arm's tuned equipping declares
# --- (equipping/levels/*.tuned*.yaml, pinned in equipping/MANIFEST.json).
# --- Installed at BUILD time and pinned by ARG so the image digest covers the
# --- version; never resolved by `uvx` at launch, because claude-code logs an MCP
# --- server it cannot start and carries on, so a trial-time fetch failure would
# --- publish a tuned row whose container had no server.
ARG AWS_DOCUMENTATION_MCP_VERSION=1.2.8
RUN set -eu; \
    uv tool install --no-cache --python /usr/bin/python3 \
      "awslabs.aws-documentation-mcp-server==${AWS_DOCUMENTATION_MCP_VERSION}"; \
    command -v awslabs.aws-documentation-mcp-server

# --- pre-warm the provider filesystem mirror. This step needs network (image
# --- build time only); nothing after this layer does. mirror-src/main.tf
# --- declares the UNION of every provider the vendored module tree names, not
# --- just hashicorp/aws: `terraform init` resolves a module's whole tree, so a
# --- provider only a never-called submodule declares still has to be present.
# --- The entries are every distinct `source = "<namespace>/<name>"` under
# --- ./modules/ except `kreuzwerker/docker` (lambda's docker-build submodule
# --- needs a Docker daemon the agent container has not got, and mirroring it
# --- took 370s of a 415s step against Harbor's 600s build_timeout_sec);
# --- generator/tests/test_hcl_modules_image.py recomputes that set. `aws` is
# --- pinned to the same version as arms/hcl-raw so the Terraform-shaped arms
# --- resolve identical provider schemas (Amendments 48 and 60). One entry no
# --- module declares: `hashicorp/archive`, pinned as on hcl-raw and
# --- terraconstructs, so every Terraform-shaped arm can package Lambda code
# --- in-band and none ships the `zip` CLI.
WORKDIR /opt/mirror-src
COPY mirror-src/main.tf ./main.tf
RUN terraform providers mirror /opt/terraform-plugin-mirror \
    && rm -rf /opt/mirror-src/.terraform*

# --- the vendored module tree + its integrity check.
# ---
# --- READABLE BY THE AGENT, and that is not an oversight: Amendment 46 (c)'s
# --- first half ("the tree is unreadable to the agent user") is VOID as built.
# --- No arm Dockerfile declares a `USER` and generator/gen.py REFUSES one for a
# --- seeded spec, because Harbor's ScriptRunner prepares /logs/pre_invoke as
# --- root, so the agent is uid 0 and file modes hide nothing from it. The half
# --- that carries (c) is the second: the verifier denies any
# --- .terraform/modules/modules.json entry whose Source is not a registry
# --- source, so reading this tree tells an agent what exists but copying it in
# --- is not a solution. That deny lands with the pilot policies in phase 5.
# ---
# --- NO MODULE BYTES ARE FETCHED HERE. ./modules/ is committed in this build
# --- context (scripts/vendor_modules.py writes it; the owner re-runs that on a
# --- version bump), so this COPY is the only way a module reaches the image
# --- and `docker build --network none` would still produce this layer.
# ---
# --- ./vendor_modules.py is a byte copy of scripts/vendor_modules.py, present
# --- because a Docker build context cannot reach above itself;
# --- generator/tests/test_hcl_modules_image.py fails if the two differ. Only
# --- `--verify` runs here, and it is stdlib-only and offline by construction.
# --- It re-hashes every file against manifest.json and fails on a changed
# --- byte, a missing file, an extra file or an extra directory, so a tree that
# --- was edited in place — or a manifest that no longer describes it — stops
# --- the build instead of shipping.
COPY modules/ /opt/terraform-modules/
COPY vendor_modules.py /opt/vendor_modules.py
RUN python3 /opt/vendor_modules.py --verify --root /opt/terraform-modules

# --- the loopback module-registry responder. Stdlib Python, no outbound
# --- socket anywhere in it. It ships in the AGENT image and not only in the
# --- sidecar because they are the same image run with different commands
# --- (Amendment 46 (a)): one digest in the equipping hash covers both.
COPY tf-registry/responder.py /opt/tf-registry/responder.py

# --- CLI config: filesystem_mirror for providers (no direct{} fallback, so a
# --- provider missing from the mirror fails loudly) plus the forced
# --- registry.terraform.io host block that points `modules.v1` at the sidecar.
# --- TF_CLI_CONFIG_FILE makes this the default for every `terraform`
# --- invocation in the container, agent trials included. See ./terraformrc.
# --- `tf-registry` there is the compose service of the sidecar
# --- (./docker-compose.yaml; Amendment 46 (a): the sidecar is this image, and
# --- (g): allow_internet stays at Harbor's default because the forced host
# --- block, not the network policy, masks the public registry). The URL is
# --- static, so ./preflight.sh and gates/tf_registry.py substitute 127.0.0.1
# --- into a copy rather than editing it. The provider_installation block is
# --- byte-identical to arms/hcl-raw's (test_hcl_modules_image.py).
# --- Like every file COPY'd here, terraformrc, mirror-src/main.tf and the
# --- fixtures are agent-readable: they carry plain prose only, and the
# --- rationale lives in this file and docs/design/tf-module-registry-loopback.md.
COPY terraformrc /etc/terraform.d/cli.tfrc
ENV TF_CLI_CONFIG_FILE=/etc/terraform.d/cli.tfrc \
    TF_IN_AUTOMATION=true \
    TF_INPUT=false \
    CHECKPOINT_DISABLE=1

# --- preflight fixtures + script, baked into the image so `preflight.sh` runs
# --- standalone with no extra mounts. It starts the responder on loopback and
# --- writes its own CLI config pointing there, because the config above names
# --- the compose service and a single `docker run` has no such name.
WORKDIR /opt/preflight
COPY fixtures/ ./fixtures/
COPY preflight.sh ./preflight.sh
RUN chmod +x ./preflight.sh

# Agent working directory — matches arms/hcl-raw's, arms/awscdk's and
# arms/terraconstructs' /app/project convention (see ../../DECISIONS.md
# "Agent-container baseline contract").
#
# --- Workspace scaffold ---------------------------------------------------
# provider.tf is COPY'd as its own file, separately from main.tf, because
# main.tf is output_contract.entry_file — the file a normal agent solution
# fully rewrites from scratch. Keeping the bootstrap in a file the generator
# never treats as entry_file makes it structurally impossible for such a
# rewrite to delete the provider block — see ../../hcl-raw/README.md
# "Generated-task workspace split".
#
# provider.tf is byte-identical to arms/hcl-raw's: the two Terraform arms
# differ only in whether the agent composes registry modules, so a provider
# configuration difference would confound every cross-arm comparison. Every
# file COPY'd here is agent-readable, so the rationale lives in this file and
# generator/tests/test_agent_visible_vocabulary.py holds the copies to plain
# workspace prose.
WORKDIR /app/project
COPY workspace/provider.tf ./provider.tf
COPY workspace/main.tf ./main.tf

# --- Seeded workspace reference inputs (generator-appended) ---------------
# One COPY per file generator/gen.py wrote into this task's
# environment/workspace/ that the arm-level COPYs above do not already
# cover — spec `seeded_files` (specs/SCHEMA.md §2.5). Without these the files
# exist only in the build context and on the host (where the host-side gates
# read them directly), never inside the agent's container, while instruction.md
# tells the agent to read them.
# Named file-by-file, never a blanket `COPY workspace/ ./`, to preserve
# the arm Dockerfiles' deliberate named-COPY discipline. Generated — regenerate
# with `make gen` / `make gen-all`, never hand-edit (SCHEMA.md §0).
WORKDIR /app/project
COPY workspace/docs/widgets-api.md ./docs/widgets-api.md
COPY workspace/lambda/placeholder.zip ./lambda/placeholder.zip

CMD ["/bin/bash"]
