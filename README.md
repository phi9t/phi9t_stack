# phi9t_stack

A small engineering toolkit for Codex and TRAE CLI. One shared core supplies
focused methods; the active runtime supplies tools, model choices and execution
policy. Project instructions remain authoritative.

## Use

Ask `$phi9t` to explain a behavior or carry out an engineering task. All
phi9t entrypoints use the [default voice](skills/phi9t-explain/SKILL.md#default-voice)
for prose people will read. It combines ASD-STE100-inspired precision with a
light Hemingway rhythm. Ask directly for a particular voice or format when
you need one. Give it the request you would give an engineer. A simple
answer can stop there. For a change, identify the first missing fact, select
one method and verify a user-visible slice. Open the pstack adapter for a
named practice. Resume existing work through its original controller.

| Try asking | What you get |
|---|---|
| “Why can a worker finish before a task is accepted?” | A traced example showing who runs the check and which state changes. |
| “My worker timed out. Can I start another one?” | Recover the exact attempt, receipt and effects before deciding whether a retry is safe. |
| “The new exporter claims a 100× speedup. Is it real?” | Check per-input work and failures, then compare matched runs through the caller. |
| “Review the retry patch. Can an old caller get stuck?” | A read-only finding with the caller, input and consequence, or a clean review of that path. |
| “Fix the retry bug in this ticket.” | A repair exercised with the original failing input and delivered under the project's landing policy. |

| Skill | Use it for |
|---|---|
| `phi9t` | Choose the method and carry a task through to evidence |
| `phi9t-explain` | Explain what happens, why it happens, and when the answer changes |
| `phi9t-scout` | Explore unfamiliar ground and identify promising leads |
| `phi9t-codify` | Turn exploratory recipes into maintained production code |
| `phi9t-execute` | Run an opt-in planner/executor/worker mission and reconcile Codex attempts |
| `phi9t-land` | Salvage code and land through one guarded direct/queued lane |
| `phi9t-understand` | Trace behavior, ownership and recorded rationale |
| `phi9t-research` | Investigate a question and retain primary-source evidence |
| `phi9t-design` | Choose interfaces, data structures and module boundaries |
| `phi9t-debug` | Reproduce, isolate and repair a failure |
| `phi9t-review` | Review requirements and prove safety assumptions |
| `phi9t-verify` | Check facts and derivations, exercise results and maintain a behavior map |
| `phi9t-bootstrap` | Leave a repository usable by the next agent |
| `phi9t-correct` | Turn recurring mistakes into enforced constraints |
| `phi9t-benchmark` | Establish or challenge a performance claim |
| `phi9t-prototype` | Answer a bounded design or runtime question |
| `phi9t-pocock` | Turn a decision into a spec, tickets and reviewed implementation |
| `phi9t-pstack` | Apply a pstack engineering practice or playbook |

The [Pocock adapter](skills/phi9t/references/pocock-planning.md) gives the
installed paths for calls such as `code-review` in Implement and `research` in
Wayfinder. The planning leaves also link there when invoked directly.

For an unfamiliar area, `$phi9t-scout` returns a map, supported leads and the next
questions worth investigating. Scout and prototype can call research as a scoped
subroutine while retaining ownership of their missions.

For an open question, `$phi9t-research` returns a cited finding, its limits and
the decision it supports. When the answer needs execution, `$phi9t-prototype`
builds and runs a bounded probe with retained inputs, outputs and a verdict.
Measured findings return to the canonical research or design note. Use either
method directly; a small task does not need a mandatory research phase.

For supervised work across Automata repos, [define a task, run the ledger
and recover an attempt](docs/automata-tasks.md). The [working examples](examples/automata-tasks/README.md)
cover interrupted workers and a pinned audit of two OSS repositories.

The [engineering task ledger report](skills/phi9t/references/task-ledgers.md)
examines how to recover uncertain work and verify completion. Its
[annotated sources](skills/phi9t/references/task-ledger-sources.md) cover
18 OpenAI and Anthropic publications. The
[Harp comparison](skills/phi9t/references/harp-collaboration.md) traces
Corenius into Harp and identifies where the controllers overlap.
[Long-horizon engineering](skills/phi9t/references/long-horizon.md) covers
task design, recovery and adversarial evaluation. The [Codex Persistent mode study](skills/phi9t/references/codex-persistent.md) traces the client and API and tests the local executor.

For mainline integration, `phi9t-land` includes an optional
[local landing CLI](skills/phi9t-land/references/local-lane.md). Both direct and
queued work share a repository lock, pinned candidate/check identities and
recoverable operation records. Use the repository's existing qualified landing
service where available. The bundled fallback never pushes or installs a daemon.

Skills load only the references relevant to their branch. There are no fixed
model tables, required agent quotas, personas or automatically installed hooks.

The shared [architectural defaults](skills/phi9t/references/architecture.md)
define semantic ownership, Insula execution, program/data contracts, MTS
legibility, and Unix composition with durable coordination where needed.

## Check and install

Download published bundles and checksums from
[GitHub Releases](https://github.com/phi9t/phi9t_stack/releases). Select an explicit
version, including its prerelease label, and follow the bundled instructions.
Codex and TRAE can share `~/.agents`; install the same bundle separately into
`~/.claude` for Claude Code. Verify each target, retain its backup identity and
start a fresh session to check discovery. Existing skill enablement is preserved.

For the qualification and rollback procedure, see [releases](docs/releases.md).
Releases identify the
exact source commit, include file hashes and modes, and exercise the actual
bundled installer before promotion. Local checkout installation remains supported.

### Automata supervisor launch

Launch the supervisor CLI with the bundled `scripts/automata` entrypoint. It selects a uv-managed Python 3.13+ interpreter explicitly, so pdx worker discovery and execution use the same managed runtime instead of whatever `python3` is first on PATH, and it refuses before dispatch when uv or the selected runtime is unavailable. The base library in `scripts/automata.py` remains Python 3.9 compatible for direct use. The launcher resolves its own repository root, uses no absolute host paths, and never downloads a toolchain. Provision the managed runtime before invoking it.

For direct delegation, generate a unique `RUN_ID` using `dispatch-` followed by
32 lowercase hex digits. Save it with the assignment before running
`automata delegate --agent "$AGENT" --run-id "$RUN_ID" -- "$PROMPT"`.
If you lose the reply, inspect the same ID with `automata inspect "$RUN_ID" --json`. Do not replay the request while
its effects are uncertain. A direct worker receipt cannot authorize promotion.
To advance local mainline, confirm the accepted task matches the repository,
exact base and candidate, then run
`automata land "$REPO" "$COMMIT" --apply --db "$DB" --task "$TASK"`.
Audit the result with the read-only command `automata land "$REPO" "$COMMIT"`.
Local landing does not push.

The installer requires Python 3.9+ in a managed uv environment and a POSIX
filesystem. It has no third-party Python runtime dependencies. For source
development, use uv 0.7.8+ and the committed `pyproject.toml` and `uv.lock`:

```bash
uv sync --locked
./scripts/verify.sh
uv run --locked python scripts/stack.py install --target "$HOME/.agents"
uv run --locked python scripts/stack.py verify --target "$HOME/.agents"
```

`uv sync --locked` creates `.venv` with the pinned development tools. Activation
is optional. The verification script selects the repository root and runs Ruff
format/lint checks, ty on the typed release and landing programs, ShellCheck,
package validation and the isolated behavior suite. It refuses a stale lockfile.
Run `uv run --locked ruff format scripts tests skills` to apply formatting.
Exploratory recipes under `docs/research/` retain their freedom of form; they
are excluded from release bundles.
For an intentional tool update, change its dev dependency, run `uv lock`, then
review the lockfile and rerun the gate. `VERSION` remains the release version;
the non-package project's `0.0.0` is development workspace metadata.

### Choose a discovery profile

The default `full` installation preserves direct invocation of individual
pstack and Pocock skills. Use `focused` for a shorter skill list. It exposes
the same 19 top-level methods and keeps all 67 nested methods as linked
`METHOD.md` guides. Ask `$phi9t` for a named practice or use the two
adapters. Follow links when a host has no skill invocation tool. Use full
if your workflow invokes a nested skill by name.

Try this in a new project root you own. Use the same profile to verify.

```sh
uv run --locked python scripts/stack.py install --profile focused --target "$PROJECT/.agents"
uv run --locked python scripts/stack.py verify --profile focused --target "$PROJECT/.agents"
```

A subsequent install without the option selects full. Keep the printed
backup ID for restore. Both profiles protect local edits. An unmanaged
nested entry at a relocated path blocks a focused install. The installer
does not scan unrelated packages or change host settings. Verify discovery
in a fresh session. See the [design study](docs/research/stack-focus.md)
and [operator trials](docs/research/self-check/decisions.md).

Choose a target root the active runtime discovers. Installation copies complete
native skill directories into `<target>/skills/`. It does not edit runtime
settings, credentials, AGENTS.md or hooks. Restart or refresh skill discovery,
then confirm `phi9t` is visible before retiring the previous stack. Codex and
TRAE integration notes live with the entrypoint's runtime references.

`install.sh` is a thin wrapper for the install subcommand. Every target must be
explicit. Unmanaged collisions refuse installation. Updates also refuse missing
or edited owned files; inspect the changes before choosing `--replace-modified`.
That flag backs up the observed prior state. It never overrides an unmanaged
collision or a modified legacy file.

## Restore and recover

Every changed installation prints a backup identity. Repeating an identical
installation returns `unchanged` without producing another backup. File content
and permission modes are checked, including executable resources.

```bash
uv run --locked python scripts/stack.py restore --target "$HOME/.agents" --backup BACKUP_ID
uv run --locked python scripts/stack.py recover --target "$HOME/.agents"
```

Restore reinstates the files and manifest from before that transaction. It
refuses to overwrite later edits. Restore itself produces an undo backup.
Recover is for an interrupted transaction; it refuses unexpected file state and
leaves the pending record intact for inspection. Backups live under
`<target>/.phi9t/backups/`; keep them while a rollback may be needed. Empty package
directories may remain after restoring a first installation.

The manifest records owned files only. Unrelated files are preserved. A lock
serializes this tool's writers. Recovery covers interrupted local processes;
this is not a guarantee against power loss or hostile concurrent filesystem edits.

## Maintenance

[Verification](docs/verification.md) maps the supported journeys and their proof.
[Landing lane](docs/design/2026-10-29-landing-lane.md) records the local landing design.
[RFC 001](docs/rfc/0001-evidence-driven-agent-engineering.md) proposes the evidence-driven Automata engineering workflow.
[Provenance](docs/provenance.md) distinguishes adapted methods and retained tools.
[Release procedure](docs/releases.md) covers versioning, artifacts, promotion and rollback.

```text
skills/         native phi9t method packages plus the vendored phi9t-pstack and phi9t-pocock
                skill trees (pinned in vendor.json), with conditional references
scripts/        source validation and reversible installation
legacy.json     exact identities of retired files (empty by default)
tests/          isolated behavioral checks
docs/           current design and verification
```
