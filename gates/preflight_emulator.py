"""Emulator pre-flight: grade a task's seed, reference and broken fixtures
against a local AWS emulator before any live battery is spent.

Per fixture: a fresh emulator, a fresh arm container, the seed
(pre_invoke/pre_invoke.sh), the fixture's solve.sh, the arm's own deploy
command (only on a spec with a live tier, as in the live trial), then the real
tests/test.sh. Expected: every non-broken solution scores 1.0 and every
solution/broken/* scores 0.0 -- the offline falsifiability gate's contract,
here with the live tiers running too.
A multi-step task runs that sequence once per step in the same containers,
grading each step with its own steps/<name>/tests/.

This is not a trial mode. Live AWS stays the only source of result rows
(DECISIONS.md Amendment 32); this writes no `*.row.json` and refuses to finish
if one appears. Tasks run only when the allowlist names their spec and arm.

Usage: gates/preflight_emulator.py tasks/<shard>/<task> [...] | --all
(or make preflight-emu TASK=... | make preflight-emu-all).
Design, emulator divergences and the allowlist rule: docs/preflight-emulator.md
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Self

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "generator"))
from gen import (
    ARM_DIRNAME,
    ARM_WORKSPACE_SUBDIR,
    SOLVE_STUB_MARKER,
    fixture_step_solves,
    patch_dockerfile_workspace_copies,
    task_dir,
    workspace_files_missing_from_dockerfile,
    write_environment,
)
from spec_model import Arm, Spec, load_spec

# The only place the emulator image is pinned. Bumping it invalidates every
# allowlist entry's evidence: re-prove before trusting the list again.
EMULATOR_IMAGE = (
    "ghcr.io/terraconstructs/aws-emulator:1.0.1029.1"
    "@sha256:4e9bdc45a39519547a0894c9dfd5479e2effc615eb5e759bd9a1d8b56cea8cce"
)
EMU_PORT = 9297
EMU_ACCOUNT = "000000000000"
REGION = "us-east-1"
# Names the emulator answers on inside the per-fixture network. `*.localhost`
# cannot be used: glibc in the arm images resolves every `*.localhost` name to
# 127.0.0.1, i.e. the arm container itself.
EMU_DOMAIN = "emu.test"
EMU_ALIASES = (
    EMU_DOMAIN,
    f"{EMU_ACCOUNT}.{EMU_DOMAIN}",  # S3 Control prefixes the account id
    f"sfn.{EMU_DOMAIN}",
    f"sync-sfn.{EMU_DOMAIN}",  # StartSyncExecution's `sync-` host prefix
)
# A REST API stage is invoked at this host on port 443, which the arm
# container forwards to the emulator once an API exists (route_execute_api).
EXECUTE_API_DOMAIN = f"execute-api.{REGION}.amazonaws.com"
EMU_TLS_NAMES = f"{EMU_DOMAIN},*.{EMU_DOMAIN},*.sfn.{EMU_DOMAIN},*.{EXECUTE_API_DOMAIN}"
EXECUTE_API_FORWARDER = """\
import asyncio, sys

async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()

async def handle(reader, writer):
    up_reader, up_writer = await asyncio.open_connection(sys.argv[1], int(sys.argv[2]))
    await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer), return_exceptions=True)

async def main():
    server = await asyncio.start_server(handle, "127.0.0.1", 443)
    async with server:
        await server.serve_forever()

asyncio.run(main())
"""
EMU_RUN_DIR = f"/home/emulator/.aws/emulator/{EMU_PORT}"

ALLOWLIST = REPO_ROOT / "gates" / "preflight_emulator_allowlist.toml"
OUTPUT_ROOT = REPO_ROOT / ".preflight-emu"
NAME_PREFIX = "preflight-emu"
# aws-bench assumes this role for any phase whose task.toml names none.
DEFAULT_ROLE = "OrganizationAccountAccessRole"
PHASE_TIMEOUT = 1800
STAGE = "/preflight-stage"
# Per arm, the directories the toolchain fills (mounted as tmpfs). Not
# /app/project itself on the Node arms: node_modules comes from the image.
SCRATCH_MOUNTS: dict[str, tuple[str, ...]] = {
    "awscdk": ("/app/project/cdk.out", "/root/.npm"),
    "terraconstructs": ("/app/project/cdktf.out", "/root/.npm"),
    "bridge": ("/app/project/cdk.out", "/root/.npm"),
    "hcl_raw": ("/app/project",),
    "hcl_modules": ("/app/project",),
}

ARM_BY_DIRNAME = {v: k for k, v in ARM_DIRNAME.items()}
TASK_NAME_RE = re.compile(r"^(?P<spec>.+)-(?P<arm>" + "|".join(ARM_BY_DIRNAME) + r")$")


class PreflightError(Exception):
    """The task cannot be run on the emulator at all (not a grading verdict)."""


# The neighbours tier's generator-owned negative (specs/SCHEMA.md §5.3).
NEIGHBOUR_DESTROYED = "broken/neighbour-destroyed"
NEIGHBOURS_RECORD = "/logs/neighbours-record.json"
# The deploy column of a static-only task, which the live trial never deploys.
NOT_RUN = "not run"


@dataclass(frozen=True)
class TaskStep:
    """One `[[steps]]` entry of a multi-step task.toml."""

    name: str
    min_reward: float | None
    verifier_env: dict[str, str]


@dataclass(frozen=True)
class StepPlan:
    """What one step of a fixture runs and the reward its verifier must give."""

    step: str
    rel_solve: str
    expect: float


@dataclass
class Fixture:
    label: str
    rel_solve: str
    expect: float
    # On a task with the neighbours tier: the outcome its scored step must
    # carry, `any` for none in particular; every earlier step must say `pass`.
    expect_neighbours: str | None = None
    # Multi-step only: one entry per step the live trial runs; the last is scored.
    plan: tuple[StepPlan, ...] = ()


@dataclass
class StepOutcome:
    step: str
    static: str = "-"
    deploy_rc: str = "-"
    reward: str = "-"
    neighbours: str = "-"
    note: str = ""


def _reward_is(reward: str, expect: float) -> bool:
    try:
        return float(reward) == expect
    except ValueError:
        return False


@dataclass
class FixtureResult:
    fixture: Fixture
    seed: str = "-"
    static: str = "-"
    deploy_rc: str = "-"
    reward: str = "-"
    neighbours: str = "-"
    secs: float = 0.0
    note: str = ""
    steps: list[StepOutcome] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        plan = self.fixture.plan
        if plan and (len(self.steps) != len(plan)
                     or not all(_reward_is(s.reward, p.expect) for s, p in zip(self.steps, plan))):
            return False
        expected = self.fixture.expect_neighbours
        # Multi-step: the survival tier runs at every step (specs/SCHEMA.md
        # §5.3); every step before the scored one must leave the neighbours standing.
        if expected is not None and plan and any(s.neighbours != "pass" for s in self.steps[:-1]):
            return False
        return _reward_is(self.reward, self.fixture.expect) and (
            expected in (None, "any") or self.neighbours == expected)


@dataclass
class TaskRun:
    task: Path
    spec_id: str
    arm: Arm
    results: list[FixtureResult] = field(default_factory=list)
    error: str = ""
    secs: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.results) and all(r.ok for r in self.results)


def sh(argv: list[str], *, check: bool = True, timeout: int | None = 120, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, check=check, timeout=timeout, **kw)


def docker_rm(*names: str) -> None:
    for n in names:
        sh(["docker", "rm", "-f", n], check=False)


def image_id(ref: str) -> str:
    p = sh(["docker", "image", "inspect", "-f", "{{.Id}}", ref], check=False)
    return p.stdout.strip() if p.returncode == 0 else ""


def ensure_emulator_image() -> str:
    if not image_id(EMULATOR_IMAGE):
        sh(["docker", "pull", EMULATOR_IMAGE], timeout=900)
    return EMULATOR_IMAGE.split("@", 1)[1]


def load_allowlist() -> dict[tuple[str, str], str]:
    data = tomllib.loads(ALLOWLIST.read_text())
    return {(e["spec"], e["arm"]): e["reason"] for e in data.get("trusted", [])}


def spec_path(spec_id: str) -> Path:
    """A real spec, or the generator-testing toy under specs/_toy/."""
    for candidate in (REPO_ROOT / "specs" / f"{spec_id}.yaml", REPO_ROOT / "specs" / "_toy" / f"{spec_id}.yaml"):
        if candidate.is_file():
            return candidate
    return REPO_ROOT / "specs" / f"{spec_id}.yaml"


def identify(task: Path) -> tuple[str, Arm]:
    """(spec id, arm) for a bare task dir, cross-checked against the generator's
    own placement so a renamed or tuned dir is never mistaken for another."""
    m = TASK_NAME_RE.match(task.name)
    if not m:
        raise PreflightError(f"{task.name}: not a bare <spec>-<arm> task dir (tuned and other forms are unsupported)")
    spec_id, arm = m["spec"], ARM_BY_DIRNAME[m["arm"]]
    if not spec_path(spec_id).is_file():
        raise PreflightError(f"{task.name}: no specs/{spec_id}.yaml")
    return spec_id, arm


def expected_task_dockerfile(spec: Spec, arm: Arm, scratch: Path) -> str:
    """The arm's Dockerfile plus exactly the seeded-files COPY block the
    generator appends for this spec: its own workspace, generated into
    `scratch`, measured against the arm's own Dockerfile."""
    arm_text = (REPO_ROOT / "arms" / ARM_DIRNAME[arm] / "environment" / "Dockerfile").read_text()
    ws = ARM_WORKSPACE_SUBDIR[arm]
    env = scratch / "environment"
    write_environment(spec, arm, env)
    (env / "Dockerfile").write_text(arm_text)
    return patch_dockerfile_workspace_copies(arm_text, ws, workspace_files_missing_from_dockerfile(env, ws))


def check_environment_matches_arm(task: Path, arm: Arm, spec: Spec | None = None) -> None:
    """The arm image stands in for the task image, which is sound only when
    every byte the task's Dockerfile builds from equals the arm's, except the
    workspace sources copied in per fixture (lockfiles included in the check).
    With `spec`, the Dockerfile may also carry the generator's seeded-files
    COPY block for it: those files are workspace sources too."""
    task_env = task / "environment"
    arm_env = REPO_ROOT / "arms" / ARM_DIRNAME[arm] / "environment"
    ws = ARM_WORKSPACE_SUBDIR[arm]
    exempt_top = {ws, "preflight.sh"}
    if spec is not None and spec.seeded_files:
        exempt_top.add("Dockerfile")
        with tempfile.TemporaryDirectory() as scratch:
            expected = expected_task_dockerfile(spec, arm, Path(scratch))
        if (task_env / "Dockerfile").read_text() != expected:
            raise PreflightError(
                "task environment/Dockerfile is not the arm's plus the generator's seeded-files "
                "COPY block for this spec; the arm image would not be this task's image"
            )
    lockfiles = {"package.json", "package-lock.json"}
    diffs: list[str] = []
    for root, other in ((task_env, arm_env), (arm_env, task_env)):
        for p in sorted(root.rglob("*")):
            if p.is_dir() or {"node_modules", "__pycache__", ".terraform"} & set(p.parts):
                continue
            rel = p.relative_to(root)
            if rel.parts[0] in exempt_top and not (len(rel.parts) == 2 and rel.parts[0] == ws and rel.name in lockfiles):
                continue
            q = other / rel
            if not q.is_file() or q.read_bytes() != p.read_bytes():
                diffs.append(str(rel))
    if diffs:
        shown = ", ".join(sorted(set(diffs))[:5])
        raise PreflightError(
            f"task environment/ differs from arms/{ARM_DIRNAME[arm]}/environment beyond the workspace "
            f"sources ({shown}); the arm image would not be this task's image"
        )


def task_steps(toml: dict) -> list[TaskStep]:
    """The `[[steps]]` of a task.toml, empty for a single-step task. Each step's
    verifier env is Harbor's merge: the task-level `[verifier].env`, then the step's."""
    base = {k: str(v) for k, v in toml.get("verifier", {}).get("env", {}).items()}
    return [
        TaskStep(s["name"], s.get("min_reward"),
                 {**base, **{k: str(v) for k, v in s.get("verifier", {}).get("env", {}).items()}})
        for s in toml.get("steps", [])
    ]


def _require_solve(task: Path, rel: str) -> str:
    p = task / rel
    if not p.is_file() or SOLVE_STUB_MARKER in p.read_text():
        raise PreflightError(f"{rel} is missing or still a generator stub")
    return rel


def _plan(task: Path, steps: list[TaskStep], at: int, rel_solve: str, expect: float) -> tuple[StepPlan, ...]:
    """Steps before `at` run the fixture's own form of that step if it ships
    one (gen.fixture_step_solves), else the step reference, and must pass, as
    the live trial's min_reward gate requires to reach step `at`; step `at`
    runs `rel_solve` and is the one the trial scores."""
    own = fixture_step_solves(task, rel_solve)
    stray = sorted(set(own) - {s.name for s in steps[:at]})
    if stray:
        raise PreflightError(f"{rel_solve}: its own step forms {stray} name no step before {steps[at].name}")
    plan = [StepPlan(s.name, _require_solve(task, own.get(s.name, f"steps/{s.name}/solution/solve.sh")), 1.0)
            for s in steps[:at]]
    return (*plan, StepPlan(steps[at].name, rel_solve, expect))


def _step_broken_fixtures(task: Path, steps: list[TaskStep]) -> list[Fixture]:
    """`steps/<name>/solution/broken/<catch>/solve.sh` is broken at that step.
    A failing non-final step ends the live trial only if its min_reward gates."""
    fixtures = []
    for at, step in enumerate(steps):
        broken = task / "steps" / step.name / "solution" / "broken"
        if not broken.is_dir():
            continue
        if at < len(steps) - 1 and not (step.min_reward or 0) > 0:
            raise PreflightError(f"steps/{step.name} has broken fixtures but no min_reward gate: "
                                 "the live trial would go on to score a later step")
        for d in sorted(p for p in broken.iterdir() if p.is_dir()):
            rel = f"steps/{step.name}/solution/broken/{d.name}/solve.sh"
            fixtures.append(Fixture(f"steps/{step.name}/broken/{d.name}", rel, 0.0,
                                    plan=_plan(task, steps, at, rel, 0.0)))
    return fixtures


def neighbour_expectations(spec: Spec, arm: Arm) -> dict | None:
    """What `enumerate_fixtures` expects of the neighbours tier on this arm,
    from the spec (specs/SCHEMA.md §3 `neighbours_outcome`, §5.3); None
    when the tier is off."""
    nb = spec.verifier.neighbours
    if not nb.enabled:
        return None
    return {
        "gating": nb.gating,
        "live_check_depends": nb.live_check_depends,
        "outcomes": {c.name: c.neighbours_outcome_for(arm) for c in spec.catches if arm in c.applies_to},
    }


def enumerate_fixtures(task: Path, neighbours: dict | None = None,
                       steps: list[TaskStep] | None = None) -> list[Fixture]:
    """Same enumeration as gates/oracle_falsifiability.py: the reference, every
    alternative solution beside it, every broken/ fixture.

    With the neighbours tier enabled (`neighbours`, from `neighbour_expectations`),
    a broken fixture named for a catch expects that catch's `outcomes` entry;
    every other fixture expects `pass`, except neighbour-destroyed, which
    expects `fail` and reward 0.0 when the tier gates or the live check
    depends on the neighbours, else 1.0.

    With `steps`, the task-root solution/ tree is the final step's (specs/SCHEMA.md,
    multi-step layout): each fixture gets a plan that reaches the final step
    through every earlier step, run by `_plan`. Step-local broken fixtures follow."""
    sol = task / "solution"
    _require_solve(task, "solution/solve.sh")
    fixtures = [Fixture("reference", "solution/solve.sh", 1.0)]
    for d in sorted(p for p in sol.iterdir() if p.is_dir() and p.name != "broken"):
        if (d / "solve.sh").is_file():
            fixtures.append(Fixture(f"alt/{d.name}", f"solution/{d.name}/solve.sh", 1.0))
    broken = sol / "broken"
    if broken.is_dir():
        for d in sorted(p for p in broken.iterdir() if p.is_dir()):
            fixtures.append(Fixture(f"broken/{d.name}", f"solution/broken/{d.name}/solve.sh", 0.0))
    if neighbours is not None:
        for fx in fixtures:
            if fx.label == NEIGHBOUR_DESTROYED:
                fx.expect = 0.0 if neighbours["gating"] or neighbours.get("live_check_depends") else 1.0
    if steps:
        final = len(steps) - 1
        for fx in fixtures:
            fx.plan = _plan(task, steps, final, fx.rel_solve, fx.expect)
        fixtures.extend(_step_broken_fixtures(task, steps))
    if neighbours is not None:
        outcomes = neighbours.get("outcomes") or {}
        for fx in fixtures:
            broken = fx.label.startswith("broken/") or "/broken/" in fx.label
            fx.expect_neighbours = (
                "fail" if fx.label == NEIGHBOUR_DESTROYED
                else outcomes.get(fx.label.rsplit("/", 1)[-1], "pass") if broken
                else "pass"
            )
    return fixtures


def make_ca(out: Path) -> Path:
    """One CA per invocation, handed to every emulator, so the arm containers
    trust a single bundle. RSA because the entrypoint rejects LibreSSL's EC keys."""
    ca_dir = out / "ca"
    ca_dir.mkdir(parents=True)
    sh([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
        "-subj", "/CN=cdktn-bench preflight-emu CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-keyout", str(ca_dir / "ca-key.pem"), "-out", str(ca_dir / "ca.pem"),
    ])
    (ca_dir / "ca-key.pem").chmod(0o644)  # read by the emulator's uid 1000
    return ca_dir


class Sandbox:
    """One fixture's network, emulator, optional module registry and arm
    container. Everything is named `preflight-emu-*` and removed on exit."""

    def __init__(self, name: str, arm: Arm, ca_dir: Path, log_dir: Path):
        self.name, self.arm, self.ca_dir, self.log_dir = name, arm, ca_dir, log_dir
        self.net, self.emu, self.reg, self.box = name, f"{name}-aws", f"{name}-reg", f"{name}-arm"
        self.image = f"cdktn-bench/{ARM_DIRNAME[arm]}:dev"
        self.base_env: dict[str, str] = {}
        self.creds: dict[str, dict[str, str]] = {}
        self.emu_ip = ""
        self.routed_apis: set[str] = set()

    def __enter__(self) -> Self:
        try:
            self._start()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc) -> None:
        docker_rm(self.box, self.reg, self.emu)
        sh(["docker", "network", "rm", self.net], check=False)

    def _start(self) -> None:
        sh(["docker", "network", "create", self.net])
        alias_args = [a for n in EMU_ALIASES for a in ("--network-alias", n)]
        sh([
            "docker", "create", "--name", self.emu, "--network", self.net, *alias_args, "--memory", "3g",
            "-e", "EMULATOR_TELEMETRY=off", "-e", f"EMULATOR_TLS_NAMES={EMU_TLS_NAMES}",
            "-e", "EMULATOR_TLS_CA_CERT=/ca/ca.pem", "-e", "EMULATOR_TLS_CA_KEY=/ca/ca-key.pem",
            EMULATOR_IMAGE, "-p", str(EMU_PORT),
        ])
        sh(["docker", "cp", f"{self.ca_dir}/.", f"{self.emu}:/ca"])
        sh(["docker", "start", self.emu])
        for _ in range(90):
            if sh(["docker", "exec", self.emu, "test", "-s", f"{EMU_RUN_DIR}/tls-ca.pem"], check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise PreflightError("emulator TLS front end never became ready: " + self._emu_log_tail())
        ip = sh(["docker", "inspect", "-f", f'{{{{(index .NetworkSettings.Networks "{self.net}").IPAddress}}}}', self.emu]).stdout.strip()
        self.emu_ip = ip
        if self.arm == "hcl_modules":
            # The compose sidecar's own command (arms/hcl-modules/environment/docker-compose.yaml).
            sh([
                "docker", "run", "-d", "--name", self.reg, "--network", self.net, "--network-alias", "tf-registry",
                self.image, "python3", "/opt/tf-registry/responder.py", "--root", "/opt/terraform-modules",
                "--port", "8081", "--bind", "0.0.0.0",
            ])
        # Everything a fixture writes lands in RAM, not the Docker disk: a
        # terraform init alone unpacks a ~700 MB provider per fixture.
        tmpfs = [a for m in ("/tmp", STAGE, *SCRATCH_MOUNTS[self.arm]) for a in ("--tmpfs", f"{m}:rw,exec,size=6g")]
        sh(["docker", "run", "-d", "--name", self.box, "--network", self.net, *tmpfs,
            "--entrypoint", "sleep", self.image, "infinity"])
        sh(["docker", "exec", self.box, "mkdir", "-p", "/preflight-emu"])
        sh(["docker", "cp", f"{self.ca_dir}/ca.pem", f"{self.box}:/preflight-emu/ca.pem"])
        # The IP-literal endpoint makes every SDK address S3 path-style (no
        # wildcard DNS needed for bucket hosts); services whose SDKs prepend a
        # host label get a resolvable name instead.
        self.base_env = {
            "AWS_ENDPOINT_URL": f"https://{ip}:{EMU_PORT}",
            "AWS_ENDPOINT_URL_S3_CONTROL": f"https://{EMU_DOMAIN}:{EMU_PORT}",
            "AWS_ENDPOINT_URL_SFN": f"https://sfn.{EMU_DOMAIN}:{EMU_PORT}",
            "AWS_CA_BUNDLE": "/preflight-emu/ca.pem",
            "NODE_EXTRA_CA_CERTS": "/preflight-emu/ca.pem",
            "AWS_REGION": REGION,
            "AWS_DEFAULT_REGION": REGION,
            "AWS_EC2_METADATA_DISABLED": "true",
            "CDK_DISABLE_VERSION_CHECK": "true",
            # Real S3 applies a notification change up to five minutes late and
            # the live check waits that out; the emulator applies it at once.
            "S3_NOTIFICATION_SETTLE_S": "0",
        }
        if self.arm == "hcl_modules":
            self._wait_registry()

    def _wait_registry(self) -> None:
        for _ in range(30):
            if self.exec("curl -fsS http://tf-registry:8081/.well-known/terraform.json >/dev/null", log=None) == 0:
                return
            time.sleep(1)
        raise PreflightError("module registry sidecar never answered")

    def _emu_log_tail(self) -> str:
        return sh(["docker", "logs", "--tail", "5", self.emu], check=False).stderr[-600:]

    def emulator_root_creds(self) -> dict[str, str]:
        text = sh(["docker", "exec", self.emu, "cat", f"{EMU_RUN_DIR}/emulator_credentials"]).stdout
        kv = dict(re.findall(r"^\s*(aws_\w+)\s*=\s*(\S+)", text, re.MULTILINE))
        return {"AWS_ACCESS_KEY_ID": kv["aws_access_key_id"], "AWS_SECRET_ACCESS_KEY": kv["aws_secret_access_key"]}

    def provision_roles(self, roles: set[str]) -> None:
        """Create each phase role in the emulator and hold one assumed-role
        session per role: verifiers see the identity shape a live trial has."""
        root = self.emulator_root_creds()
        trust = json.dumps({
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{EMU_ACCOUNT}:root"}, "Action": "sts:AssumeRole"}],
        })
        for role in sorted(roles):
            script = (
                f"aws iam create-role --role-name {role} --assume-role-policy-document '{trust}' >/dev/null && "
                f"aws iam attach-role-policy --role-name {role} --policy-arn arn:aws:iam::aws:policy/AdministratorAccess && "
                f"aws sts assume-role --role-arn arn:aws:iam::{EMU_ACCOUNT}:role/{role} "
                f"--role-session-name preflight-emu --output json"
            )
            p = self._exec_capture(script, root)
            if p.returncode != 0:
                raise PreflightError(f"could not create/assume emulator role {role}: {p.stderr[-400:]}")
            c = json.loads(p.stdout)["Credentials"]
            self.creds[role] = {
                "AWS_ACCESS_KEY_ID": c["AccessKeyId"],
                "AWS_SECRET_ACCESS_KEY": c["SecretAccessKey"],
                "AWS_SESSION_TOKEN": c["SessionToken"],
            }

    def route_execute_api(self) -> list[str]:
        """Point every REST API's `<id>.execute-api` host at the emulator, as a
        live verifier that builds the stage URL itself needs. No-op until an API
        exists. Returns the API ids now routed."""
        p = self._exec_capture("aws apigateway get-rest-apis --query 'items[].id' --output text", self.creds[DEFAULT_ROLE])
        ids = sorted(set(p.stdout.split()) - {"None"} - self.routed_apis) if p.returncode == 0 else []
        if not ids:
            return sorted(self.routed_apis)
        if not self.routed_apis:
            # urllib and curl read the system store, not AWS_CA_BUNDLE.
            sh(["docker", "exec", self.box, "sh", "-c",
                "cp /preflight-emu/ca.pem /usr/local/share/ca-certificates/preflight-emu.crt && update-ca-certificates"])
            sh(["docker", "exec", "-i", self.box, "sh", "-c", "cat > /preflight-emu/forward.py"], input=EXECUTE_API_FORWARDER)
            sh(["docker", "exec", "-d", self.box, "python3", "/preflight-emu/forward.py", self.emu_ip, str(EMU_PORT)])
            for _ in range(20):
                if self.exec("exec 3<>/dev/tcp/127.0.0.1/443", log=None) == 0:
                    break
                time.sleep(0.5)
            else:
                raise PreflightError("execute-api forwarder never listened on 127.0.0.1:443")
        hosts = "".join(f"127.0.0.1 {i}.{EXECUTE_API_DOMAIN}\n" for i in ids)
        sh(["docker", "exec", "-i", self.box, "sh", "-c", "cat >> /etc/hosts"], input=hosts)
        self.routed_apis.update(ids)
        return sorted(self.routed_apis)

    def _env_args(self, extra: dict[str, str]) -> list[str]:
        env = {**self.base_env, **extra}
        return [a for k, v in env.items() for a in ("-e", f"{k}={v}")]

    def _exec_capture(self, script: str, creds: dict[str, str]) -> subprocess.CompletedProcess:
        return sh(["docker", "exec", *self._env_args(creds), self.box, "bash", "-c", script], check=False, timeout=PHASE_TIMEOUT)

    def exec(self, script: str, *, role: str | None = None, env: dict[str, str] | None = None, log: str | None) -> int:
        extra = {**(self.creds[role] if role else {}), **(env or {})}
        argv = ["docker", "exec", "-w", "/app/project", *self._env_args(extra), self.box, "bash", "-c", script]
        try:
            if log is None:
                return subprocess.run(argv, capture_output=True, timeout=PHASE_TIMEOUT, check=False).returncode
            with open(self.log_dir / log, "wb") as fh:
                return subprocess.run(argv, stdout=fh, stderr=subprocess.STDOUT, timeout=PHASE_TIMEOUT, check=False).returncode
        except subprocess.TimeoutExpired:
            return 124

    def read(self, path: str) -> str:
        p = sh(["docker", "exec", self.box, "cat", path], check=False)
        return p.stdout.strip() if p.returncode == 0 else ""

    def copy_in(self, src: Path, dest: str) -> None:
        # Streamed through tar: `docker cp` writes beneath a tmpfs mount, not into it.
        tar = subprocess.Popen(["tar", "-C", str(src), "-cf", "-", "."], stdout=subprocess.PIPE,
                               env={**os.environ, "COPYFILE_DISABLE": "1"})  # no macOS ._ files
        p = subprocess.run(["docker", "exec", "-i", self.box, "tar", "-C", dest, "-xf", "-"],
                           stdin=tar.stdout, capture_output=True, timeout=600, check=False)
        tar.wait()
        if p.returncode != 0 or tar.returncode != 0:
            raise PreflightError(f"could not copy {src.name} into the arm container: {p.stderr[-300:]!r}")

    def copy_out(self, src: str, dest: Path) -> None:
        sh(["docker", "cp", f"{self.box}:{src}", str(dest)], check=False, timeout=600)


def has_live_tier(spec: Spec) -> bool:
    """Whether the live trial deploys before grading. Idempotence and teardown
    require the live check (spec_model); neighbours is listed on its own."""
    v = spec.verifier
    return v.live_check.enabled or v.idempotence.enabled or v.teardown.enabled or v.neighbours.enabled


def deploy_command(spec_id: str, arm: Arm) -> str:
    spec = load_spec(spec_path(spec_id))
    declared = getattr(spec.instruction.per_arm, arm).output_contract.deploy_command
    if declared:
        return declared
    return {
        "awscdk": "npx cdk deploy --require-approval never --all",
        "hcl_raw": "terraform init -input=false && terraform apply -input=false -auto-approve",
        "hcl_modules": "terraform init -input=false && terraform apply -input=false -auto-approve",
        "terraconstructs": "npx cdktn deploy --auto-approve '*'",
        "bridge": "npx cdk deploy --require-approval never --all",
    }[arm]


def stage_task(task: Path, stage: Path) -> None:
    stage.mkdir(parents=True)
    for sub in ("environment", "pre_invoke", "tests", "solution", "steps"):
        if (task / sub).is_dir():
            shutil.copytree(task / sub, stage / sub, ignore=shutil.ignore_patterns("node_modules", ".terraform"))


def run_fixture(task: Path, spec_id: str, arm: Arm, fixture: Fixture, ctx: dict) -> FixtureResult:
    res = FixtureResult(fixture)
    started = time.monotonic()
    fdir: Path = ctx["out"] / task.name / fixture.label.replace("/", "__")
    fdir.mkdir(parents=True)
    name = f"{NAME_PREFIX}-{ctx['run_id']}-{ctx['seq']}"
    ctx["seq"] += 1
    toml = ctx["toml"]
    scen = toml.get("scenario", {})
    roles = {
        "pre_invoke": scen.get("pre_invoke_role_name") or DEFAULT_ROLE,
        "agent": scen.get("agent_role_name") or DEFAULT_ROLE,
        "verifier": scen.get("verifier_role_name") or DEFAULT_ROLE,
    }
    verifier_env = {k: str(v) for k, v in toml.get("verifier", {}).get("env", {}).items()}
    ws = ARM_WORKSPACE_SUBDIR[arm]
    try:
        with Sandbox(name, arm, ctx["ca_dir"], fdir) as box:
            box.provision_roles(set(roles.values()) | {DEFAULT_ROLE})
            box.copy_in(ctx["stage"], STAGE)
            layout = (
                "set -e; find /app/project -mindepth 1 -maxdepth 1 ! -name node_modules ! -name cdk.out ! -name cdktf.out ! -name vendor "
                "-exec rm -rf {} +; "
                f"cp -a {STAGE}/environment/{ws}/. /app/project/; mkdir -p /logs/verifier; "
                # A multi-step task's /tests is uploaded per step, at that step's verification.
                + ("" if fixture.plan else f"cp -a {STAGE}/tests /tests; ")
                + f"if [ -d {STAGE}/pre_invoke ]; then cp -a {STAGE}/pre_invoke /pre_invoke; fi"
            )
            if box.exec(layout, log="layout.log") != 0:
                raise PreflightError("could not lay the task out in the arm container (layout.log)")
            if arm == "awscdk":
                # Every live shard account is bootstrapped by env setup; the emulator starts empty.
                rc = box.exec(f"cd /tmp && cdk bootstrap aws://{EMU_ACCOUNT}/{REGION}",
                              role=DEFAULT_ROLE, log="bootstrap.log")
                if rc != 0:
                    raise PreflightError(f"cdk bootstrap failed on the emulator (rc {rc}, bootstrap.log)")
            if (task / "pre_invoke" / "pre_invoke.sh").is_file():
                rc = box.exec("bash /pre_invoke/pre_invoke.sh", role=roles["pre_invoke"], log="seed.log")
                box.copy_out("/logs/pre_invoke", fdir / "pre_invoke")
                proofs = []
                if verifier_env.get("SPEC_NEIGHBOURS_ENABLED") == "true":
                    proofs.append((NEIGHBOURS_RECORD, "neighbours_recorded"))
                if verifier_env.get("SPEC_SEED_DEPLOY_REQUIRED") == "true" or not proofs:
                    proofs.insert(0, ("/logs/seed-deploy-receipt.json", "seed_deployed"))
                found = []
                for path, wanted in proofs:
                    doc = box.read(path)
                    found.append((json.loads(doc).get("outcome", "") if doc else "", wanted))
                res.seed = "+".join(got for got, _ in found if got) or f"rc{rc}"
                if any(got != wanted for got, wanted in found):
                    res.note = "seed did not deploy (seed.log)"
                    return res
                # aws-bench's ScriptRunner removes exactly these before the agent phase.
                box.exec("rm -rf /pre_invoke /logs/pre_invoke", log=None)
            if fixture.plan:
                run_steps(box, task, fixture, res, ctx, roles, fdir)
                return res
            # LIVE=1 selects the fixture's own live rollout where its author wrote
            # one (a multi-apply migration the answer needs on real AWS); a
            # fixture without that branch ignores it.
            rc = box.exec(
                f"cp -a {STAGE}/tests ./tests && cp -a {STAGE}/solution ./solution && bash {fixture.rel_solve}",
                role=roles["agent"], env={"LIVE": "1"}, log="solve.log",
            )
            res.static = box.read("/logs/verifier/reward.txt") or f"rc{rc}"
            box.exec("rm -rf ./tests ./solution /logs/verifier && mkdir -p /logs/verifier", log=None)
            # A static-only task is graded by planning from empty state: deployed
            # state would move module-body data sources into prior_state and
            # resolve attachment ARNs, shapes tier-1 Rego reads at plan time.
            if ctx["deploy_before_verify"]:
                res.deploy_rc = str(box.exec(ctx["deploy"], role=roles["agent"], log="deploy.log"))
                box.route_execute_api()
            else:
                res.deploy_rc = NOT_RUN
            box.exec("bash /tests/test.sh", role=roles["verifier"], env=verifier_env, log="verifier.log")
            res.reward = box.read("/logs/verifier/reward.txt") or "VOID"
            nb = box.read("/logs/verifier/neighbours-result.json")
            res.neighbours = (json.loads(nb).get("outcome") or "-") if nb else "-"
            box.copy_out("/logs/verifier", fdir / "verifier")
    except PreflightError as exc:
        res.note = str(exc)
    except subprocess.CalledProcessError as exc:
        res.note = f"docker: {' '.join(exc.cmd[:3])} failed: {(exc.stderr or '')[-300:]}"
    finally:
        res.secs = time.monotonic() - started
    return res


def run_steps(box: Sandbox, task: Path, fixture: Fixture, res: FixtureResult, ctx: dict,
              roles: dict[str, str], fdir: Path) -> None:
    """One fixture's steps in one container, in CdktnMultiStepTrial's order:
    step pre_invoke, the agent phase (solve.sh, then the arm's deploy), the
    step's verifier. Stops where the live trial would; the last step run is scored.
    Deviations from the live trial: docs/preflight-emulator.md."""
    steps = {s.name: s for s in ctx["steps"]}
    for plan in fixture.plan:
        step, out = steps[plan.step], StepOutcome(plan.step)
        res.steps.append(out)
        box.log_dir = fdir / plan.step
        box.log_dir.mkdir()
        src = f"{STAGE}/steps/{plan.step}"
        if (task / "steps" / plan.step / "pre_invoke" / "pre_invoke.sh").is_file():
            # aws-bench's ScriptRunner: uploaded to /pre_invoke, run there, must
            # leave placeholder.json, removed before the agent phase.
            rc = box.exec(
                f"set -e; rm -rf /pre_invoke /logs/pre_invoke; cp -a {src}/pre_invoke /pre_invoke; "
                "mkdir -p /logs/pre_invoke; cd /pre_invoke; bash pre_invoke.sh; test -f /logs/pre_invoke/placeholder.json",
                role=roles["pre_invoke"], log="pre_invoke.log",
            )
            box.copy_out("/logs/pre_invoke", box.log_dir / "pre_invoke")
            box.exec("rm -rf /pre_invoke /logs/pre_invoke", log=None)
            if rc != 0:
                out.note = f"step pre_invoke failed (rc {rc}, pre_invoke.log): the live trial aborts here"
                break
        # The solve sees the step's tests as the falsifiability gate stages them,
        # and runs without LIVE: the fixtures' LIVE branches tear down on exit.
        rc = box.exec(
            "set -e; rm -rf /logs/agent ./tests ./solution ./steps; mkdir -p /logs/agent ./tests; "
            f"if [ -d {STAGE}/tests ]; then cp -a {STAGE}/tests/. ./tests/; fi; cp -a {src}/tests/. ./tests/; "
            f"cp -a {STAGE}/solution ./solution; cp -a {STAGE}/steps ./steps; bash {plan.rel_solve}",
            role=roles["agent"], log="solve.log",
        )
        out.static = box.read("/logs/verifier/reward.txt") or f"rc{rc}"
        if fixture.label == NEIGHBOUR_DESTROYED and plan is fixture.plan[-1]:
            # The fixture's own delete runs under LIVE=1, which would also select
            # the reference's live rollout; the delete alone is run here instead.
            box.exec("python3 ./tests/neighbours.py destroy-one", role=roles["agent"], log="destroy-one.log")
        box.exec("rm -rf ./tests ./solution ./steps /logs/verifier && mkdir -p /logs/verifier", log=None)
        out.deploy_rc = str(box.exec(ctx["deploy"], role=roles["agent"], log="deploy.log"))
        box.route_execute_api()
        # Harbor empties /tests and /logs/verifier, then uploads root tests/ and the step's over it.
        box.exec(
            "set -e; rm -rf /tests /logs/verifier; mkdir -p /tests /logs/verifier; "
            f"if [ -d {STAGE}/tests ]; then cp -a {STAGE}/tests/. /tests/; fi; cp -a {src}/tests/. /tests/",
            log=None,
        )
        box.exec("bash /tests/test.sh", role=roles["verifier"], env=step.verifier_env, log="verifier.log")
        out.reward = box.read("/logs/verifier/reward.txt") or "VOID"
        nb = box.read("/logs/verifier/neighbours-result.json")
        out.neighbours = (json.loads(nb).get("outcome") or "-") if nb else "-"
        box.copy_out("/logs/verifier", box.log_dir / "verifier")
        try:
            gated = step.min_reward is not None and float(out.reward) < step.min_reward
        except ValueError:
            gated = step.min_reward is not None
        if gated and plan is not fixture.plan[-1]:
            out.note = f"below min_reward {step.min_reward}: the live trial stops and scores this step"
            break
    last = res.steps[-1]
    res.static, res.deploy_rc, res.reward = last.static, last.deploy_rc, last.reward
    res.note = "; ".join(f"{s.step}: {s.note}" for s in res.steps if s.note)
    res.neighbours = last.neighbours


def run_task(task: Path, ctx: dict) -> TaskRun:
    started = time.monotonic()
    spec_id, arm = identify(task)
    run = TaskRun(task, spec_id, arm)
    try:
        spec = load_spec(spec_path(spec_id))
        if task.resolve() != task_dir(spec, arm).resolve():
            raise PreflightError("not where the generator places this spec/arm (stale shard copy?)")
        check_environment_matches_arm(task, arm, spec)
        image = f"cdktn-bench/{ARM_DIRNAME[arm]}:dev"
        ctx["images"][image] = image_id(image)
        if not ctx["images"][image]:
            raise PreflightError(f"{image} is not built -- run `make build-arms`")
        ctx["toml"] = tomllib.loads((task / "task.toml").read_text())
        ctx["steps"] = task_steps(ctx["toml"])
        check_steps(task, ctx["toml"], ctx["steps"])
        ctx["deploy"] = deploy_command(spec_id, arm)
        # The multi-step path always deploys: its agent phase carries state to the next step.
        ctx["deploy_before_verify"] = bool(ctx["steps"]) or has_live_tier(spec)
        ctx["stage"] = ctx["out"] / task.name / "stage"
        stage_task(task, ctx["stage"])
        for fx in enumerate_fixtures(task, neighbour_expectations(spec, arm), ctx["steps"]):
            r = run_fixture(task, spec_id, arm, fx, ctx)
            run.results.append(r)
            print(f"  {fx.label:<48} expect {fx.expect:.1f}  reward {r.reward:<4}  neighbours {r.neighbours:<14} "
                  f"{'ok' if r.ok else 'MISMATCH'}  {r.secs:5.0f}s  {r.note}", flush=True)
            if fx.plan:
                print(f"    steps: {step_summary(r)}", flush=True)
        shutil.rmtree(ctx["stage"], ignore_errors=True)
    except PreflightError as exc:
        run.error = str(exc)
    run.secs = time.monotonic() - started
    return run


def check_steps(task: Path, toml: dict, steps: list[TaskStep]) -> None:
    """Refuse a multi-step task whose scoring or layout the plan cannot mirror."""
    if not steps:
        return
    strategy = toml.get("multi_step_reward_strategy") or "final"
    if strategy != "final":
        raise PreflightError(f"multi_step_reward_strategy {strategy!r}: only 'final' (the last step run is scored) is mirrored")
    for s in steps:
        if not (task / "steps" / s.name / "tests" / "test.sh").is_file():
            raise PreflightError(f"steps/{s.name}/tests/test.sh is missing")


def step_summary(r: FixtureResult) -> str:
    """`<step> static/deploy rc/reward (expect)` per step run, `not run` for the rest."""
    ran = {s.step: s for s in r.steps}
    parts = []
    for p in r.fixture.plan:
        s = ran.get(p.step)
        parts.append(f"{p.step} {s.static}/{s.deploy_rc}/{s.reward} (expect {p.expect:.1f})" if s else f"{p.step} not run")
    return "; ".join(parts)


def all_task_dirs() -> list[Path]:
    return sorted(p for p in (REPO_ROOT / "tasks").glob("*/*") if (p / "task.toml").is_file())


def print_table(runs: list[TaskRun]) -> None:
    print("\n| task | arm | fixture | expect | seed | static | deploy rc | reward | neighbours | steps | verdict | secs |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for run in runs:
        if run.error:
            print(f"| {run.task.name} | {run.arm} | - | - | - | - | - | - | - | - | ERROR: {run.error} | {run.secs:.0f} |")
        for r in run.results:
            verdict = "ok" if r.ok else ("MISMATCH" + (f": {r.note}" if r.note else ""))
            print(f"| {run.task.name} | {run.arm} | {r.fixture.label} | {r.fixture.expect:.1f} | {r.seed} | "
                  f"{r.static} | {r.deploy_rc} | {r.reward} | {r.neighbours} | {step_summary(r) if r.fixture.plan else '-'} | "
                  f"{verdict} | {r.secs:.0f} |")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tasks", nargs="*", type=Path)
    ap.add_argument("--all", action="store_true", help="every task dir the allowlist opts in")
    ap.add_argument("--ignore-allowlist", action="store_true",
                    help="run tasks the allowlist does not name (to gather evidence for an entry)")
    args = ap.parse_args(argv)
    if bool(args.tasks) == args.all:
        ap.error("give task dirs or --all, not both")

    allow = load_allowlist()
    selected: list[Path] = []
    for t in (all_task_dirs() if args.all else [p.resolve() for p in args.tasks]):
        if not (t / "task.toml").is_file():
            ap.error(f"{t}: not a task dir")
        m = TASK_NAME_RE.match(t.name)
        key = (m["spec"], ARM_BY_DIRNAME[m["arm"]]) if m else None
        if key in allow or args.ignore_allowlist:
            selected.append(t)
        else:
            print(f"skip {t.relative_to(REPO_ROOT)}: not opted in")
    if not selected:
        print("nothing to run")
        return 0

    run_id = time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out = OUTPUT_ROOT / run_id
    out.mkdir(parents=True)
    digest = ensure_emulator_image()
    ctx = {"run_id": run_id[-6:], "seq": 0, "out": out, "ca_dir": make_ca(out), "images": {}}
    print(f"emulator {EMULATOR_IMAGE}\noutput   {out.relative_to(REPO_ROOT)}\n"
          "PRE-FLIGHT ONLY: no result rows are written; live AWS is the only trial mode (Amendment 32).")

    runs: list[TaskRun] = []
    for t in selected:
        print(f"\n== {t.relative_to(REPO_ROOT)}", flush=True)
        try:
            runs.append(run_task(t, ctx))
        except PreflightError as exc:
            print(f"  ERROR: {exc}")
            runs.append(TaskRun(t, t.name, "awscdk", error=str(exc)))
        if runs[-1].error:
            print(f"  ERROR: {runs[-1].error}")

    print_table(runs)
    rows = list(out.rglob("*.row.json"))
    summary = {
        "kind": "preflight-emulator",
        "result_rows": "none -- pre-flight evidence only; live AWS is the only source of result rows (DECISIONS.md Amendment 32)",
        "emulator_image": EMULATOR_IMAGE,
        "emulator_digest": digest,
        "arm_images": ctx["images"],
        "tasks": [
            {
                "task": str(r.task.relative_to(REPO_ROOT)), "spec": r.spec_id, "arm": r.arm,
                "opted_in": (r.spec_id, r.arm) in allow, "error": r.error, "ok": r.ok, "secs": round(r.secs),
                "fixtures": [
                    {"fixture": x.fixture.label, "expect": x.fixture.expect, "seed": x.seed, "static": x.static,
                     "deploy_rc": x.deploy_rc, "reward": x.reward, "neighbours": x.neighbours,
                     "expect_neighbours": x.fixture.expect_neighbours, "ok": x.ok, "note": x.note,
                     "secs": round(x.secs),
                     "steps": [
                         {"step": p.step, "solve": p.rel_solve, "expect": p.expect,
                          **({k: getattr(o, k) for k in ("static", "deploy_rc", "reward", "note")} if o else {"run": False})}
                         for p, o in zip(x.fixture.plan, [*x.steps, *[None] * len(x.fixture.plan)])
                     ]}
                    for x in r.results
                ],
            }
            for r in runs
        ],
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    if rows:
        print(f"REFUSING: result-row files appeared under {out}: {rows}", file=sys.stderr)
        return 3
    return 0 if all(r.ok for r in runs) else 1


if __name__ == "__main__":
    sys.exit(main())
