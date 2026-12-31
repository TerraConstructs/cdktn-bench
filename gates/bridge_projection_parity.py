#!/usr/bin/env python3
"""Does the bridge arm's projection say what CloudFormation would have been told?

The bridge arm is graded on its Terraform JSON projected back to a template
(generator/bridge_projection_py.py). For every reference and broken fixture of
every enabled spec this gate synthesizes the same source twice, on the bridge
arm and on the awscdk arm's stock toolchain, and requires:

1. both documents equal the committed pair under generator/tests/fixtures/bridge;
2. the projection equals the stock template, up to `normalise` below;
3. the forked library without its backend emits the stock template exactly, so a
   difference between the arms is not a difference between two aws-cdk-libs.

    uv run python -m gates.bridge_projection_parity [--write] [SPEC_ID ...]

`--write` rewrites the committed pairs. Needs node, npm and the vendored packages
(`scripts/bridge_tarballs.py stage`); exits 3, a SKIP, without them. The projection
itself is tested offline from the committed pairs by
generator/tests/test_bridge_projection.py.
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
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "generator"))
from bridge_projection_py import BRIDGE_PROJECTION_PY  # noqa: E402
from gen import (  # noqa: E402
    BRIDGE_STACK_DIR,
    NEIGHBOUR_DESTROYED_FIXTURE,
    SEED_UNCHANGED_FIXTURE,
    awscdk_bin_app_ts,
    bridge_vendor_missing,
    task_dir,
)
from spec_model import Spec, load_spec  # noqa: E402

GOLDENS = REPO_ROOT / "generator" / "tests" / "fixtures" / "bridge"
MAP_EXCERPT = GOLDENS / "map"
TERRAFORM = "cdk.tf.json"
TEMPLATE = "template.json"
STATE_PATH = "/app/project/terraform.ScenarioStack.tfstate"
# Order carries no meaning in these IAM policy keys, and one element may be bare.
_IAM_SETS = {"Action", "NotAction", "Resource", "NotResource"}


def projection_module() -> dict:
    """The projector as the emitted file defines it, without running its CLI."""
    module: dict = {"__name__": "bridge_projection"}
    exec(compile(BRIDGE_PROJECTION_PY, "bridge_projection.py", "exec"), module)  # noqa: S102
    return module


def enabled_specs() -> list[Spec]:
    paths = sorted(p for p in (REPO_ROOT / "specs").glob("*.yaml") if p.name != "split.yaml")
    return [s for s in map(load_spec, paths) if s.arms.bridge.enabled]


def fixtures(spec: Spec) -> dict[str, tuple[Path, Path]]:
    """`{fixture: (bridge solve.sh, awscdk solve.sh)}`. A fixture that exists on
    the bridge arm alone, and the reference, pair with the awscdk reference: both
    describe the same resources in CloudFormation terms."""
    ours, theirs = task_dir(spec, "bridge"), task_dir(spec, "awscdk")
    out = {"reference": (ours / "solution/solve.sh", theirs / "solution/solve.sh")}
    for step in (spec.steps or [])[:-1]:
        rel = f"steps/{step.name}/solution/solve.sh"
        out[step.name] = (ours / rel, theirs / rel)
    for solve in sorted(ours.glob("solution/broken/*/solve.sh")):
        name = solve.parent.name
        if name in (NEIGHBOUR_DESTROYED_FIXTURE, SEED_UNCHANGED_FIXTURE):
            continue
        twin = theirs / solve.relative_to(ours)
        out[name] = (solve, twin if twin.is_file() else theirs / "solution/solve.sh")
    return out


def normalise(template: dict) -> dict:
    """The resources, without the differences that change no graded meaning:
    construct metadata, explicit defaults, set order, a property the map names
    twice, and the string form custom resources receive scalars in."""

    def walk(node, key=None, custom=False):
        if isinstance(node, dict):
            if "SSEAlgorithm" in node and "SseAlgorithm" in node:
                node = {k: v for k, v in node.items() if k != "SseAlgorithm"}
            return {k: walk(v, k, custom) for k, v in node.items()}
        if isinstance(node, list):
            items = [walk(v, None, custom) for v in node]
            if key in _IAM_SETS:
                return sorted(items, key=lambda v: json.dumps(v, sort_keys=True))
            return items
        if custom and isinstance(node, (bool, int, float)):
            return json.dumps(node)
        return [node] if key in _IAM_SETS else node

    out = {}
    for name, resource in template["Resources"].items():
        custom = resource["Type"].startswith(("Custom::", "AWS::CloudFormation::CustomResource"))
        entry = {"Type": resource["Type"], "Properties": walk(resource.get("Properties", {}), None, custom)}
        for policy in ("DeletionPolicy", "UpdateReplacePolicy"):
            if resource.get(policy, "Delete") != "Delete":
                entry[policy] = resource[policy]
        depends = resource.get("DependsOn")
        if depends:
            entry["DependsOn"] = sorted([depends] if isinstance(depends, str) else depends)
        out[name] = entry
    return out


def differences(a, b, path: str = "$") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                out.append(f"{path}.{key}: only in the {'second' if key in b else 'first'}")
            else:
                out += differences(a[key], b[key], f"{path}.{key}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {json.dumps(a)[:160]} != {json.dumps(b)[:160]}"]


class Workspace:
    """One arm's installed workspace, reused for every fixture of a spec."""

    def __init__(self, spec: Spec, arm: str, root: Path) -> None:
        self.spec, self.project = spec, root / arm
        shutil.copytree(task_dir(spec, arm) / "environment" / "workspace", self.project)
        self.run(["npm", "ci", "--no-audit", "--no-fund"])
        self.app = self.project / "bin" / "app.ts"
        self.own_app = self.app.read_text()
        (self.project / "tests").mkdir(exist_ok=True)
        # Every solve.sh writes the source and then runs this; only the write is wanted.
        (self.project / "tests" / "static_tiers.sh").write_text("exit 0\n")

    def run(self, argv: list[str], check: bool = True) -> None:
        env = {k: v for k, v in os.environ.items() if k not in ("NODE_OPTIONS", "LIVE")}
        env["CDK_DISABLE_CLI_TELEMETRY"] = "true"
        proc = subprocess.run(argv, cwd=self.project, env=env, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise RuntimeError(f"{' '.join(argv)} exited {proc.returncode}\n{(proc.stdout + proc.stderr)[-3000:]}")

    def write_source(self, solve: Path) -> str:
        entry = self.project / "lib" / "scenario-stack.ts"
        entry.unlink(missing_ok=True)
        self.run(["bash", str(solve)], check=False)
        return entry.read_text()

    def synth(self, artifact: str, app: str | None = None) -> dict:
        self.app.write_text(app or self.own_app)
        shutil.rmtree(self.project / "cdk.out", ignore_errors=True)
        self.run(["npm", "run", "build"])
        self.run(["npx", "cdk", "synth", "--no-lookups", "--quiet", "-o", "cdk.out"])
        text = (self.project / artifact).read_text()
        # The state path is absolute; a trial's is the container's.
        doc = json.loads(re.sub(r'"path": "[^"]*/terraform\.ScenarioStack\.tfstate"', f'"path": "{STATE_PATH}"', text))
        # The library's usage fingerprint: compressed bytes that name its version.
        doc.get("Resources", {}).pop("CDKMetadata", None)
        return doc


def excerpt_map(source: Path, documents: list[dict]) -> dict[str, dict]:
    """The property-map entries the committed pairs use, per map file."""
    used = {t for doc in documents for t in doc.get("resource", {})}
    out: dict[str, dict] = {}
    for path in sorted(source.glob("*.json")):
        if path.name == "index.json":
            continue
        doc = json.loads(path.read_text())
        resources = {k: v for k, v in (doc.get("resources") or {}).items() if v["tfType"] in used}
        overrides = {
            k: v for k, v in (doc.get("overrides") or {}).items()
            if any(t["tfType"] in used for t in v["targets"])
        }
        if resources or overrides:
            out[path.name] = {"resources": resources, "overrides": overrides}
    return out


def dump(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1) + "\n")


def check_spec(spec: Spec, module: dict, write: bool) -> tuple[int, list[dict], dict]:
    failures, documents, excerpt = 0, [], {}
    with tempfile.TemporaryDirectory(prefix="bridge-parity-") as tmp:
        ours, stock = Workspace(spec, "bridge", Path(tmp)), Workspace(spec, "awscdk", Path(tmp))
        map_dir = ours.project / "node_modules/@cdktn/awscc/bridge-data"
        bridge_map = module["BridgeMap"].from_dir(map_dir)
        for name, (solve, twin) in fixtures(spec).items():
            ours.write_source(solve)
            document = ours.synth(f"{BRIDGE_STACK_DIR}/cdk.tf.json")
            source = stock.write_source(twin)
            template = stock.synth("cdk.out/ScenarioStack.template.json")
            (ours.project / "lib" / "scenario-stack.ts").write_text(source)
            forked = ours.synth("cdk.out/ScenarioStack.template.json", app=awscdk_bin_app_ts(spec))
            projected, _ = module["project"](document, bridge_map)
            found = [f"projection: {d}" for d in differences(normalise(projected), normalise(template))]
            found += [f"forked library: {d}" for d in differences(forked, template)]
            golden = GOLDENS / spec.id / name
            if write:
                dump(golden / TERRAFORM, document)
                dump(golden / TEMPLATE, template)
            else:
                for file, doc in ((TERRAFORM, document), (TEMPLATE, template)):
                    committed = json.loads((golden / file).read_text()) if (golden / file).is_file() else None
                    found += [f"committed {file}: {d}" for d in differences(doc, committed)]
            documents.append(document)
            print(f"[{'FAIL' if found else 'PASS'}] {spec.id}/{name}")
            for line in found[:20]:
                print(f"    {line}")
            failures += bool(found)
        excerpt = excerpt_map(map_dir, documents)
    return failures, documents, excerpt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("spec_ids", nargs="*")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    specs = [s for s in enabled_specs() if not args.spec_ids or s.id in args.spec_ids]
    missing = [s.id for s in specs if bridge_vendor_missing(task_dir(s, "bridge") / "environment")]
    if missing:
        print(f"[SKIP] vendored packages not staged for {', '.join(missing)}; run "
              "`uv run python scripts/bridge_tarballs.py stage`")
        return 3
    module, failures, excerpt = projection_module(), 0, {}
    for spec in specs:
        failed, _, part = check_spec(spec, module, args.write)
        failures += failed
        for name, doc in part.items():
            merged = excerpt.setdefault(name, {"resources": {}, "overrides": {}})
            for section, entries in doc.items():
                merged[section].update(entries)
    if args.write and not args.spec_ids:
        shutil.rmtree(MAP_EXCERPT, ignore_errors=True)
        for name, doc in excerpt.items():
            dump(MAP_EXCERPT / name, doc)
    elif not args.write:
        for name, doc in excerpt.items():
            committed = json.loads((MAP_EXCERPT / name).read_text())
            for section, entries in doc.items():
                if any(committed[section].get(k) != v for k, v in entries.items()):
                    print(f"[FAIL] committed map excerpt {name}/{section} differs from the installed map")
                    failures += 1
    print(f"bridge projection parity: {'FAILED' if failures else 'OK'}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
