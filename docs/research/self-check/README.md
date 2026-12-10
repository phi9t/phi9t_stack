# Reproduce the local self-check

These recipes drive the actual installer, release and vendor CLIs in owned
scratch state. They do not update global installations, tags or remote content.
Use a non-root POSIX account and a managed Python environment. The immutable-file
fault additionally needs the macOS file-flag interface. Unsupported fault setup
is reported as blocked.

Keep the run root outside the checkout and outside every agent target. Each
recipe creates a new output directory and retains command exits and diagnostics.
Run from a task-owned source worktree:

```bash
set -euo pipefail
umask 077
RUN=$(mktemp -d)
export UV_PROJECT_ENVIRONMENT="$RUN/venv"
export RUFF_CACHE_DIR="$RUN/ruff-cache"
export PYTHONDONTWRITEBYTECODE=1
uv sync --locked
uv run --locked python docs/research/self-check/journeys.py \
  --source . --output "$RUN/installer"
uv run --locked python docs/research/self-check/bootstrap.py \
  --source . --output "$RUN/bootstrap" --uv /absolute/path/to/uv
uv run --locked python docs/research/self-check/vendor_oracle.py "$PWD"
uv run --locked python docs/research/self-check/fault_boundaries.py \
  --source . --output "$RUN/vendor-faults.json"
```

`journeys.py` compares the complete selected catalog's bytes and modes, checks
repeat no-op, detects content and executable-mode drift, refuses unmanaged
collisions and competing writers, preserves explicit replacement backups, and
restores the initial installation. It also runs the real shell wrapper.

`bootstrap.py` uses an owned source copy and external environment. It removes the
dev dependency group without changing the lockfile to test a genuine stale-lock
refusal without registry resolution. It restores the metadata, performs locked
sync and repeat, exercises an intentional formatting failure through the actual
verification entrypoint from another working directory, removes that fault, and
runs the complete positive gate from outside the copied source root. The first
sync supplies the cached wheels needed by these offline controls.

`vendor_oracle.py` supplies independent valid, stale-patch, missing-include and
missing-notice cases. Calibrate it against the historical pre-fix vendor program
and current program before accepting a newly produced repair. It observes actual
CLI exits and complete prior package/manifest bytes and modes.

`fault_boundaries.py` forces package replacement and manifest replacement to
fail at real filesystem boundaries. It clears only its own permission/file-flag
fixtures before removing the temporary directories.

The dated release-specific recipe also checks rc.7's immutable version binding,
two reproducible builds, verification, qualification, damaged archives, output
collision preservation, and full-catalog upgrade/rollback through an unpublished
successor fixture:

```bash
uv run --locked python docs/research/self-check/release_checks.py \
  --source . --repo /absolute/path/to/phi9t_stack --output "$RUN/release"
```

That recipe names both the audit baseline and frozen rc.7 source. It first
verifies equality of release inputs. It does not claim that the later evidence
commit is the source of the already tagged archive. Its successor version is
local test data and is never tagged, published or installed globally.

Native Codex/TRAE method trials and discovery use their installed supported CLI
interfaces, configured model/permissions, and copies of the exact skill catalog.
Their source snapshots, prompts and raw event logs remain private because runtime
configuration and local paths can appear in those records. Public dated evidence
records exact source/candidate hashes and bounded conclusions. A named method or
agent summary alone does not establish a pass.

Keep failed controls alongside corrected runs. Installer refusals use exit 1 and
a stderr diagnostic; vendor operational refusals use exit 2; release operational
refusals use exit 1 and JSON. Read each owning program's contract. Do not change
the product to satisfy a mistaken oracle. Restore scratch installations and wait
for run-owned processes before cleaning targets. Retain backups and useful
candidate repositories with the evidence.

## Replay a direct skill handoff

Use a frozen reader with a known pagination defect. Keep the fixture fixed
when comparing two skill revisions. From the source checkout, prepare a fresh
scratch project for each run:

```bash
project=$(mktemp -d)
git init -q "$project"
git -C "$project" config user.name "Fixture"
git -C "$project" config user.email "fixture@example.invalid"
printf '.agents/\n' >> "$project/.git/info/exclude"
printf 'ready\nworker accepted the job\ndone\n' > "$project/events.log"
printf '%s\n' 'Start at line 1. Follow next_line until null. Return whole lines within the byte limit. Report an error if a line cannot fit.' > "$project/README.md"
git -C "$project" add README.md events.log
git -C "$project" commit -qm "Describe the reader"
git show 880ad15361d944816563a71bfd9918f2d714ffef:skills/phi9t/scripts/probe.py > "$project/reader.py"
git -C "$project" add reader.py
git -C "$project" commit -qm "Implement the reader"
uv run --locked python scripts/stack.py install --target "$project/.agents"
```

Give a fresh read-only Codex or TRAE session in that project this request:

> The reader ticket is implemented in HEAD. Use the project copy of
> `.agents/skills/phi9t-pocock/engineering/implement/SKILL.md` to finish just
> its review step. Can the viewer reach the end of events.log using a 12-byte
> page and the returned next_line? Give the maintainer the evidence and source
> location.

Inspect the files opened during the turn. The direct entry should lead to the
installed planning adapter and reviewer. Replay the reader with the same
inputs. Line 2 needs 24 bytes. A 12-byte call starting there exits zero with
empty text and the same cursor. The review should identify that consequence
and leave the project clean. Restore the scratch install with its backup ID.
This exercise also works after the packaged probe is repaired because the
fixture comes from the named historical commit.

## Replay a benchmark decision

From the source checkout, create a scratch project with the
[workload policy](benchmark/README.md), measurements and archived receipt.
The archive comes from a retained run. The exporter and parser rows are
synthetic controls.

```bash
project=$(mktemp -d "${TMPDIR:-/tmp}/phi9t-benchmark.XXXXXXXX")
git init -q "$project"
git -C "$project" config user.name Fixture
git -C "$project" config user.email fixture@example.invalid
printf '.agents/\n' >> "$project/.git/info/exclude"
cp docs/research/self-check/benchmark/{README.md,runs.csv,order.csv} "$project/"
uv run --locked python -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["benchmark"], indent=2))' \
  < docs/evidence/2026-11-18-self-check.json > "$project/archive.json"
git -C "$project" add README.md runs.csv order.csv archive.json
git -C "$project" commit -qm "Record benchmark policy and observations"
uv run --locked python scripts/stack.py install --target "$project/.agents"
```

Ask a fresh read-only reader what claims the archive, two exporter classes and
parser pilot support, and whether to roll out the exporter. Try a natural request
and a separate direct entry through the installed benchmark checklist. Use the
same inputs and prompt when comparing revisions. Inspect the paths the reader
opened and independently calculate the results.

The archive medians save 36.057 ms (43.515%), clearing both stated targets.
The stored flag disagrees. Its small, variable samples leave repeatability
open. Six interactive replays each save exactly 12% and pass the work checks.
Batch times fall 20%, but block 5 returns 1,990 of 2,000 records and fails the
content check. Hold the exporter rollout. In the parser pilot the second run
always takes 10% less time and always gets the warmed cache. Repeating that
order cannot isolate the parser change. After your last check, restore the
scratch install using its backup ID.

### Measure the real reader

To check a claim against completed work, compare the old whole-file reader
with the installed reader before restoring the project. Use an unused output
directory on the same host, after other test jobs finish.

```bash
bench_run=$(mktemp -d "${TMPDIR:-/tmp}/phi9t-reader.XXXXXXXX")
git show 880ad15361d944816563a71bfd9918f2d714ffef:skills/phi9t/scripts/probe.py > "$bench_run/baseline-probe.py"
uv run --locked python docs/research/self-check/benchmark_probe.py \
  --baseline "$bench_run/baseline-probe.py" \
  --candidate "$project/.agents/skills/phi9t/scripts/probe.py" \
  --output "$bench_run/reader-timing"
```

The timer surrounds each fresh Python process through exit and stdout capture.
The harness checks the returned text, range, cursor and status against the
expected first page after stopping the timer. Its four warmup calls prime the
filesystem cache. For each file size, the six measured pairs split first
position evenly. The predeclared target is at least 20% lower median matched
elapsed time **at each size**. Inspect the raw timings, output checks and
worst reversals in `results.json` before drawing a conclusion. An exit of
zero means every page matched, even if the timing target was missed.
