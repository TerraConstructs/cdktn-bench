# cdktn-bench / arms/bridge / environment/Dockerfile
#
# Agent container for the "bridge" arm: AWS CDK (TypeScript), aws-cdk-lib L2
# constructs, synthesized to Terraform and deployed by `cdk deploy`.
#
# It is arms/awscdk/environment/Dockerfile layer for layer, except for the
# terraform CLI, the provider mirror, the vendored npm tarballs and the `cdk`
# command, which is the workspace's own. A shared pin moves in both files
# together (generator/tests/test_bridge_image.py).
#
# Every file COPY'd here is readable by the agent.

FROM node:22.23.5-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb
ARG TERRAFORM_VERSION=1.17.3

# --- OS packages, and the terraform CLI from the HashiCorp apt repository ---
# The apt source and keyring are removed once terraform is installed: the
# harness runs `apt-get update` in this image at trial start, and a rotated
# signing key then fails it (NO_PUBKEY) and voids the trial.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl unzip less groff git python3 gnupg \
    && curl -fsSL https://apt.releases.hashicorp.com/gpg -o /tmp/hashicorp.gpg \
    && gpg --dearmor -o /usr/share/keyrings/hashicorp-archive-keyring.gpg /tmp/hashicorp.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/hashicorp-archive-keyring.gpg] https://apt.releases.hashicorp.com $(. /etc/os-release && echo "$VERSION_CODENAME") main" \
      > /etc/apt/sources.list.d/hashicorp.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends terraform=${TERRAFORM_VERSION}-* \
    && rm -f /etc/apt/sources.list.d/hashicorp.list /usr/share/keyrings/hashicorp-archive-keyring.gpg \
    && rm -rf /var/lib/apt/lists/* /tmp/hashicorp.gpg

# --- ASSET_MIRROR: a local mirror of the pinned downloads below, probed first
# --- with a fall back to upstream (docs/asset-mirror.md). Its default is the
# --- same in every arm so all builders share one layer cache; each fetch still
# --- checks its hardcoded sha256.
ARG ASSET_MIRROR=http://host.lima.internal:8899

# --- AWS CLI v2 ---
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

# --- no version check, telemetry or npm nag needs the network ---
ENV CDK_DISABLE_VERSION_CHECK=true \
    CDK_DISABLE_CLI_TELEMETRY=true \
    CHECKPOINT_DISABLE=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    NPM_CONFIG_FUND=false \
    NPM_CONFIG_AUDIT=false

# --- cfn-guard 3.4.0 ---
ARG TARGETARCH
RUN set -eu; \
    case "${TARGETARCH}" in \
      amd64) CFN_GUARD_ASSET="cfn-guard-v3-x86_64-linux-latest.tar.gz"; \
             CFN_GUARD_SHA256="5be26bbd2a6be7459e698baad25a0a1bf81359383387be4658a97cce64d1be2e" ;; \
      arm64) CFN_GUARD_ASSET="cfn-guard-v3-aarch64-linux-latest.tar.gz"; \
             CFN_GUARD_SHA256="9bb19685ab66fb7bb11ec67c6eeb63f10813693662c757eaf38f1e8f1d7579a3" ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    URL="https://github.com/aws-cloudformation/cloudformation-guard/releases/download/3.4.0/${CFN_GUARD_ASSET}"; \
    ASSET_MIRROR_URL="$ASSET_MIRROR/${CFN_GUARD_ASSET}"; \
    if curl -fsI --connect-timeout 2 --max-time 5 "$ASSET_MIRROR_URL" >/dev/null 2>&1; then URL="$ASSET_MIRROR_URL"; fi; \
    curl -fsSL --http1.1 --retry 5 --retry-all-errors -o /tmp/cfn-guard.tar.gz "$URL"; \
    echo "${CFN_GUARD_SHA256}  /tmp/cfn-guard.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/cfn-guard.tar.gz -C /tmp; \
    install -m 0755 /tmp/cfn-guard-v3-*-linux-latest/cfn-guard /usr/local/bin/cfn-guard; \
    rm -rf /tmp/cfn-guard.tar.gz /tmp/cfn-guard-v3-*-linux-latest; \
    cfn-guard --version

# --- opa 1.23.1, the policy engine every arm image carries ---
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

# --- jq 1.8.2, the assert engine every arm image carries ---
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

# --- uv, which installs the two servers below; never used at trial time ---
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
ENV UV_TOOL_DIR=/opt/uv-tools \
    UV_TOOL_BIN_DIR=/usr/local/bin \
    UV_PYTHON_DOWNLOADS=never

# --- AWS Docs and AWS CDK MCP servers, at the pins of arms/awscdk ---
ARG AWS_DOCUMENTATION_MCP_VERSION=1.2.8
RUN set -eu; \
    uv tool install --no-cache --python /usr/bin/python3 \
      "awslabs.aws-documentation-mcp-server==${AWS_DOCUMENTATION_MCP_VERSION}"; \
    command -v awslabs.aws-documentation-mcp-server
ARG AWS_CDK_MCP_VERSION=1.0.15
ARG AWS_CDK_MCP_SDK_VERSION=1.30.0
RUN set -eu; \
    uv tool install --no-cache --python /usr/bin/python3 \
      --with "mcp[cli]==${AWS_CDK_MCP_SDK_VERSION}" \
      "awslabs.cdk-mcp-server==${AWS_CDK_MCP_VERSION}"; \
    command -v awslabs.cdk-mcp-server

# --- Workspace scaffold ---------------------------------------------------
# /app/project is the agent's working directory: a CDK TypeScript project with
# its dependencies installed at build time. The vendored tarballs stay, because
# package-lock.json resolves `file:vendor/*.tgz`.
WORKDIR /app/project

COPY vendor.sha256 /tmp/vendor.sha256
COPY workspace/vendor ./vendor
RUN cd vendor && sha256sum -c /tmp/vendor.sha256 && rm -f /tmp/vendor.sha256 .gitkeep

COPY workspace/package.json workspace/package-lock.json ./
RUN npm ci
RUN ln -s /app/project/node_modules/.bin/cdk /usr/local/bin/cdk && cdk --version

COPY workspace/tsconfig.json workspace/cdk.json ./
COPY workspace/bin ./bin
COPY workspace/lib ./lib

# --- bake the TypeScript compile, so the first compile in a trial is the
# --- incremental one. Fatal on purpose: a workspace that does not type-check
# --- fails the image build instead of every trial.
RUN npx --no-install tsc -p tsconfig.json

# --- provider mirror: every provider `cdk synth` can emit, at the version it
# --- emits. Network at build time only; the CLI config has no fallback. ---
WORKDIR /opt/mirror-src
COPY mirror-src/main.tf ./main.tf
RUN terraform providers mirror /opt/terraform-plugin-mirror \
    && rm -rf /opt/mirror-src

COPY terraformrc /etc/terraform.d/cli.tfrc
ENV TF_CLI_CONFIG_FILE=/etc/terraform.d/cli.tfrc \
    TF_IN_AUTOMATION=true \
    TF_INPUT=false

WORKDIR /app/project

# --- Preflight -------------------------------------------------------
COPY preflight.sh /usr/local/bin/preflight.sh
RUN chmod +x /usr/local/bin/preflight.sh

CMD ["/bin/bash"]
