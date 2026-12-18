#!/usr/bin/env bash
# prebuild-scenarios.sh — build each scenario's setup image on this host before
# a run, with the exact command and tag aws-bench's post-trial reset uses
# (aws_bench/scenario/container.py: `docker build --rm --force-rm --pull=false
# -t awsbench-<scenario name> <scenario dir>/scenario`).
#
# WHY: the reset is the first thing that builds this image, after the first
# mutating trial. A host that cannot build it (an arm64 host without amd64
# emulation fails the `FROM --platform=linux/amd64` stage with `exec format
# error`) fails every reset of the run, and each failed reset voids its trial.
# Building first turns that into one refusal before any trial starts.
#
# Usage:
#   scripts/prebuild-scenarios.sh <scenario-dir> [...]
#
# A scenario dir holds scenario.toml and scenario/Dockerfile. Every dir is
# attempted, so one run reports every image that does not build. Exit 1 if any
# failed, 2 on a usage error.
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: scripts/prebuild-scenarios.sh <scenario-dir> [...]" >&2
  exit 2
fi

# aws_bench/scenario/container.py::sanitize_image_tag.
image_tag() {
  local name
  name="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  case "$name" in
    [a-z0-9]*) ;;
    *) name="0$name" ;;
  esac
  printf 'awsbench-%s' "$(printf '%s' "$name" | sed 's/[^a-z0-9._-]/-/g')"
}

failed=()
for dir in "$@"; do
  dir="${dir%/}"
  manifest="$dir/scenario.toml"
  if [ ! -f "$manifest" ] || [ ! -f "$dir/scenario/Dockerfile" ]; then
    echo "==> ERROR: $dir has no scenario.toml or scenario/Dockerfile" >&2
    failed+=("$dir")
    continue
  fi
  # The runner tags the image with the manifest's [scenario] name, not the
  # directory name.
  name="$(sed -n 's/^name[[:space:]]*=[[:space:]]*"\(.*\)"[[:space:]]*$/\1/p' "$manifest" | head -n 1)"
  if [ -z "$name" ]; then
    echo "==> ERROR: $manifest declares no [scenario] name" >&2
    failed+=("$dir")
    continue
  fi
  tag="$(image_tag "$name")"
  echo "==> building scenario image $tag  (context: $dir/scenario)"
  started=$(date +%s)
  if docker build --rm --force-rm --pull=false -t "$tag" "$dir/scenario"; then
    echo "==> $tag built in $(( $(date +%s) - started ))s"
  else
    echo "==> ERROR: scenario image $tag failed to build" >&2
    failed+=("$dir")
  fi
done

if [ "${#failed[@]}" -gt 0 ]; then
  {
    echo "REFUSED: ${#failed[@]} scenario image(s) did not build on this host: ${failed[*]}"
    echo "aws-bench rebuilds this image for the post-trial account reset, so every"
    echo "mutating trial would fail its reset and be voided. An 'exec format error'"
    echo "means the host cannot run linux/amd64 images: enable amd64 emulation in"
    echo "the docker VM (colima: start with --vm-type vz --vz-rosetta; otherwise"
    echo "register qemu binfmt handlers) and rerun."
  } >&2
  exit 1
fi
