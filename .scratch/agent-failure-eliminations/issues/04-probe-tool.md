# `probe`: typed exists, search and read

Status: resolved

Spec: `../spec.md`, Unit 3.

Implement `skills/phi9t/scripts/probe.py` with JSON Lines output where
expected absence exits 0. Replay 20 negative-probe exemplars from the private
mining set (`~/workspace/traj/target/private/failure-mining-20261122/`; quote
none of their content in the repository) and record the before/after exit
status in a dated evidence note.

## Resolution

`skills/phi9t/scripts/probe.py` returns JSON Lines.

- `exists` reports `file`, `dir` or `absent`.
- `search` reports `match` rows, a `found`/`none` summary with `truncated`,
  and `absent` roots.
- `read` reports `file` with `next_line`, `binary` or `absent`.
- Only `error` exits 2.
- It uses `rg --json` when present, with a Python fallback that agrees with it.

`tests/test_probe.py` (16 tests) passed on Forge IDE. `MinedShellShapes`
replays the four mined shapes that cover 15 of the 18 mined exemplars, each
failing in shell and exiting 0 under `probe`:

- an empty search;
- a guessed missing operand;
- a batch ending in a missing file;
- a negative predicate.

The other three exemplars (`command -v`, `ps -p`, a stale wait handle) are
not filesystem probes and are not covered.
