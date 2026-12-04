# Emulator pre-flight: a task's seed, reference and broken fixtures graded by
# its real tests/test.sh against a local AWS emulator. Opt-in per spec and arm
# (gates/preflight_emulator_allowlist.toml); never writes result rows. Not part
# of `make check`: it needs Docker and the arm images (`make build-arms`).
# Design and rules: docs/preflight-emulator.md.
#
#   make preflight-emu TASK=tasks/anchor-4/lambda-alias-tracks-unpublished-latest-awscdk
#   make preflight-emu-all
#   make preflight-emu TASK=... PREFLIGHT_EMU_FLAGS=--ignore-allowlist   # gather evidence for an entry

.PHONY: preflight-emu preflight-emu-all

preflight-emu:
	@if [ -z "$(TASK)" ]; then echo "usage: make preflight-emu TASK=tasks/<shard>/<task>" >&2; exit 2; fi
	env -u NODE_OPTIONS uv run python gates/preflight_emulator.py $(PREFLIGHT_EMU_FLAGS) $(TASK)

preflight-emu-all:
	env -u NODE_OPTIONS uv run python gates/preflight_emulator.py $(PREFLIGHT_EMU_FLAGS) --all
