# Working on phi9t_stack

This repository owns the shared `phi9t` skill packages and their file installer.
Keep repository guidance agent-agnostic and focused on the `phi9t` skillset and
the tools those skills need.

Use this checkout's `skills/phi9t/SKILL.md` router for engineering work here,
and record dogfood runs in `docs/evidence/` against `docs/dogfooding.md`.
Follow `skills/phi9t/references/architecture.md` as the canonical owner of
program design, codebase organization and execution defaults; link to it rather
than copying its rules.

## Owners

- `pyproject.toml`, `uv.lock`, `VERSION`, `releases/`, `docs/releases.md`:
  development environment, pinned checks and release identity/notes.
- `skills/<name>/SKILL.md`: sole entrypoint for each method; conditional detail
  lives in linked relative resources.
- `scripts/stack.py`: package validation, installation profiles (`full`,
  `focused`, `minimal`), backups and recovery. Runtime discovery is verified
  separately.
- `scripts/release.py`: deterministic release bundles, inspection and artifact
  qualification (no automatic tags, publishing or global installs).
- `skills/phi9t-land/scripts/land.py` (`tests/test_landing.py`): cooperative
  local landing lane, queue records and recovery.
- `skills/phi9t-scrub/scripts/scrub.py` (`tests/test_scrub.py`): policy-driven,
  non-leaking secret and internal-data scrubber. Private policies stay outside
  this repository.
- `docs/verification.md`: behavior map. Run receipts belong in dated notes
  under `docs/evidence/`.
- `legacy.json`: exact pre-rebuild identities eligible for retirement.
- `cohort/oss.json`, `cohort/profiles/*.json`, `docs/automata-protocol.md`,
  `scripts/automata.py`, `scripts/automata_ops/`, `formal/`,
  `scripts/run-tlc.sh`: OSS cohort manifest, workspace profiles, estate/protocol
  tooling, formal hydration model and supervised delegation CLI for authorized
  workers. Private overlays never enter this repository.

## Changes

Follow trunk/mainline development per `skills/phi9t/references/workspaces.md`:
make changes in a task-owned colocated Jujutsu (`jj`) workspace (or short-lived
Git worktree on Git-only hosts), keep history linear, and land verified
increments via `phi9t-land`. Failed gates remain blockers; unlanded work stays
assigned with evidence and a next action.

Keep native nested skills as the source format, with plain `name` and
JSON-quoted YAML `description` frontmatter. Package every referenced local
resource. Rely on session capability discovery and model defaults instead of
model tables. Add a skill only for an independently useful method; baseline
rules belong here.

For package, installer or recovery changes, follow
`.agents/skills/verify-phi9t-stack/SKILL.md`: run `uv sync --locked` and
`./scripts/verify.sh`, check installer bytes/modes/side effects in an isolated
scratch target, and update `docs/verification.md` when behavior changes. Keep
network calls and global installation out of automated checks.

Rebuilds do not authorize replacing user-global customizations, changing
runtime permissions, publishing, or merging unrelated work. Report
implementation, verification and installation state separately.

## Agent skills

- **Issue tracker:** Track durable plans in `TASK.org` (not `.scratch/`). Read
  `docs/agents/issue-tracker.md` before creating, updating or handing off plans.
- **Triage labels:** Read `docs/agents/triage-labels.md` before assigning status.
- **Domain docs:** Single-context layout; read `docs/agents/domain.md` before
  exploring terminology or architectural decisions.
