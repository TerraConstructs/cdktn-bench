#!/usr/bin/env python3
"""The bridge arm's vendored npm tarballs: place, check, stage, compare.

The arm installs six packages that are on no registry. Their bytes are not in
git; arms/bridge/tarballs.manifest.json records where each comes from and its
digests, and every image build checks them. Generation and tests never need the
files.

    bridge_tarballs.py fetch --from DIR    copy them from DIR into the arm
    bridge_tarballs.py verify              check the arm's copies
    bridge_tarballs.py stage [--if-present]  put them into every bridge task
    bridge_tarballs.py stage --for-run ARGS  only into the bridge tasks a
                                             `cdktn-bench run ARGS` would run
    bridge_tarballs.py compare --from DIR  compare a rebuild by content
    bridge_tarballs.py adopt --from DIR    repin manifest, checksums and lock

A missing or different file exits 1 and names the file and the command to run.
Rebuilding from source: arms/bridge/build-tarballs.sh.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import shutil
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARM = ROOT / "arms" / "bridge"
MANIFEST = ARM / "tarballs.manifest.json"
CHECKSUMS = ARM / "environment" / "vendor.sha256"
WORKSPACE = ARM / "environment" / "workspace"
VENDOR = WORKSPACE / "vendor"
FETCH_HINT = "run: scripts/bridge_tarballs.py fetch --from <directory holding the tarballs>"


def load() -> dict:
    return json.loads(MANIFEST.read_text())


def digests(path: Path) -> tuple[str, str]:
    """(sha256 hex, npm integrity string)."""
    data = path.read_bytes()
    sri = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()
    return hashlib.sha256(data).hexdigest(), sri


def content_sha256(path: Path) -> str:
    """Digest of the packed files alone. A rebuild from the same commit gives new
    archive bytes (timestamps, compression) and the same value here."""
    rows = []
    with tarfile.open(path) as tar:
        for member in tar:
            if member.isfile():
                body = tar.extractfile(member).read()
                rows.append(f"{hashlib.sha256(body).hexdigest()}  {member.name}\n")
    return hashlib.sha256("".join(sorted(rows)).encode()).hexdigest()


def map_sha256(path: Path) -> str:
    """The property map's digest, as tests/bridge_projection.py::map_digest
    computes it over the installed directory."""
    h = hashlib.sha256()
    with tarfile.open(path) as tar:
        members = {
            m.name.rsplit("/", 1)[1]: m
            for m in tar
            if m.isfile() and m.name.startswith("package/bridge-data/") and m.name.endswith(".json")
        }
        for name in sorted(members):
            body = tar.extractfile(members[name]).read()
            h.update(name.encode() + b"\0" + hashlib.sha256(body).digest())
    return h.hexdigest()


def problems(directory: Path) -> list[str]:
    out = []
    for entry in load()["tarballs"]:
        path = directory / entry["file"]
        if not path.is_file():
            out.append(f"{path}: missing")
        elif digests(path)[0] != entry["sha256"]:
            out.append(f"{path}: sha256 differs from {MANIFEST.relative_to(ROOT)}")
    return out


def refuse(found: list[str]) -> int:
    for line in found:
        print(f"bridge tarballs: {line}", file=sys.stderr)
    print(f"bridge tarballs: {FETCH_HINT}", file=sys.stderr)
    return 1


def place(src: Path, dest: Path) -> None:
    """Hard link where the filesystem allows it: the set is about 62 MB.

    Another run may be building from this directory, so a file that is already
    right is left alone and any other is swapped in whole. The temporary name is
    in the task directory, outside the build context."""
    if dest.is_file() and (dest.samefile(src) or digests(dest) == digests(src)):
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.parents[3] / f".{dest.stem}.{os.getpid()}.tmp"
    temporary.unlink(missing_ok=True)
    try:
        try:
            os.link(src, temporary)
        except OSError:
            shutil.copyfile(src, temporary)
        os.replace(temporary, dest)
    finally:
        temporary.unlink(missing_ok=True)


def cmd_fetch(args: argparse.Namespace) -> int:
    source = args.source.resolve()
    if found := problems(source):
        return refuse(found)
    for entry in load()["tarballs"]:
        dest = VENDOR / entry["file"]
        dest.unlink(missing_ok=True)
        shutil.copyfile(source / entry["file"], dest)
        print(f"placed {dest.relative_to(ROOT)}")
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    if found := problems(VENDOR):
        return refuse(found)
    print(f"bridge tarballs: {len(load()['tarballs'])} files match the manifest")
    return 0


def task_vendor_dirs() -> list[Path]:
    return sorted(ROOT.glob("tasks/*/*-bridge/environment/workspace/vendor"))


def run_vendor_dirs(argv: list[str]) -> list[Path]:
    """The vendor directories of the bridge tasks `cdktn-bench run` would select.

    The runner's own dataset class resolves the paths, globs, excludes and limit,
    so a task it would run cannot be missed here."""
    from aws_bench.dataset.config import AwsBenchDatasetConfig

    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-c", "--config", type=Path)
    parser.add_argument("-p", "--path", type=Path)
    parser.add_argument("-d", "--dataset")
    parser.add_argument("--scenario-path", type=Path)
    parser.add_argument("--registry-url")
    parser.add_argument("--registry-path", type=Path)
    parser.add_argument("-i", "--include-task-name", dest="include_task_names", action="append")
    parser.add_argument("-x", "--exclude-task-name", dest="exclude_task_names", action="append")
    parser.add_argument("-l", "--n-tasks", type=int)
    selection = vars(parser.parse_known_args(argv)[0])
    config = selection.pop("config")
    if any(value is not None for value in selection.values()):
        dataset = AwsBenchDatasetConfig.from_cli_args(**selection)
    elif config is not None:
        import yaml

        dataset = AwsBenchDatasetConfig.model_validate(yaml.safe_load(config.read_text())["dataset"])
    else:
        return []
    paths = [task.path for task in asyncio.run(dataset.get_task_configs())]
    return [p / "environment/workspace/vendor" for p in paths if p.name.endswith("-bridge")]


def cmd_stage(args: argparse.Namespace) -> int:
    """Regeneration rewrites a task's environment/, so every build path stages."""
    if args.if_present and not any(VENDOR.glob("*.tgz")):
        return 0
    if args.for_run is None:
        dirs = task_vendor_dirs()
    else:
        try:
            dirs = run_vendor_dirs(args.for_run)
        except Exception as exc:  # noqa: BLE001 -- the runner refuses the same selection itself
            print(f"bridge tarballs: nothing staged, no task set: {exc}", file=sys.stderr)
            return 0
        if not dirs:
            return 0
    if found := problems(VENDOR):
        return refuse(found)
    for directory in dirs:
        for entry in load()["tarballs"]:
            place(VENDOR / entry["file"], directory / entry["file"])
    print(f"bridge tarballs: staged into {len(dirs)} task(s)")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    rc = 0
    for entry in load()["tarballs"]:
        path = args.source / entry["file"]
        if not path.is_file():
            print(f"{entry['file']}: missing")
            rc = 1
            continue
        same_bytes = digests(path)[0] == entry["sha256"]
        same = same_bytes or content_sha256(path) == entry["content_sha256"]
        print(f"{entry['file']}: {'same bytes' if same_bytes else 'same content' if same else 'DIFFERENT CONTENT'}")
        rc = rc if same else 1
    return rc


def cmd_adopt(args: argparse.Namespace) -> int:
    """Pin another set. This changes what the arm measures: rows under two
    manifests are never pooled."""
    doc = load()
    lock_path = WORKSPACE / "package-lock.json"
    lock = json.loads(lock_path.read_text())
    for entry in doc["tarballs"]:
        path = args.source / entry["file"]
        if not path.is_file():
            return refuse([f"{path}: missing"])
        entry["bytes"] = path.stat().st_size
        entry["sha256"], entry["integrity"] = digests(path)
        entry["content_sha256"] = content_sha256(path)
        lock["packages"]["node_modules/" + entry["name"]]["integrity"] = entry["integrity"]
        if entry["name"] == "@cdktn/awscc":
            doc["bridge_map_sha256"] = map_sha256(path)
    MANIFEST.write_text(json.dumps(doc, indent=2) + "\n")
    CHECKSUMS.write_text("".join(f"{e['sha256']}  {e['file']}\n" for e in doc["tarballs"]))
    lock_path.write_text(json.dumps(lock, indent=2) + "\n")
    print("bridge tarballs: repinned. Now set repo, commit and version of each changed")
    print("entry in the manifest, run fetch --from the same directory, `make gen-all`")
    print("and gates/bridge_projection_parity.py.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, fn in (("fetch", cmd_fetch), ("compare", cmd_compare), ("adopt", cmd_adopt)):
        p = sub.add_parser(name)
        p.add_argument("--from", dest="source", type=Path, required=True)
        p.set_defaults(fn=fn)
    sub.add_parser("verify").set_defaults(fn=cmd_verify)
    p = sub.add_parser("stage")
    p.add_argument("--if-present", action="store_true")
    p.add_argument("--for-run", nargs=argparse.REMAINDER, metavar="ARGS")
    p.set_defaults(fn=cmd_stage)
    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
