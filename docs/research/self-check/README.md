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
