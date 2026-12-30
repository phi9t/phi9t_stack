# Verifying phi9t_stack

The supported behavior is preparing complete method packages for an agent,
updating them without silent data loss, checking their identity and restoring
prior state. The installer is the control tool. The table below is the behavior
map; dated receipts in `docs/evidence/` describe actual runs.

The full dogfood contract and surface inventory live in
[dogfooding](dogfooding.md); source-gate coverage is one part of that contract.
Instruction behavior is checked separately from package integrity: a realistic
task trial qualifies that task and handoff, not every domain or a general
improvement in agent quality.

## Readiness

Use a clean or understood checkout, Python 3.9+, uv 0.7.8+, Bash and a POSIX
filesystem. Run `uv sync --locked` to create the repository's managed `.venv`
from the committed development dependencies. Activation is optional. The native Python path is the
exception used for this stack's local package checks; runtime workloads follow
the shared [execution defaults](../skills/phi9t/references/architecture.md#2-insula-execution).
Inspect `git status --short` before a change. Run `./scripts/verify.sh` for source
validation and the isolated behavior suite. The gate also enforces Ruff
formatting/lint, ty on the installer, release and landing programs, and ShellCheck on
the shell entrypoints. Existing untyped test fixtures are outside the type-check
scope. All maintained Python is covered by Ruff;
exploratory recipes are outside this source gate. The gate uses `uv run --locked`,
so stale dependency metadata refuses instead of rewriting the lockfile.
Development tools may download during setup. Tests do not contact a network service or
modify the user's agent root. A standalone installation bundle still needs only
managed Python; its users do not need the source development tools.

### Portable Automata qualification

On an approved fresh checkout, provision the selected managed Python 3.13+
and pinned development tools before running the portability checks. For example,
from the checkout root, with a locally available locked dependency cache:

```sh
uv sync --offline --locked --managed-python --python '>=3.13' --no-python-downloads
./scripts/automata workers --json
AUTOMATA_REQUIRE_MANAGED_TEST=1 .venv/bin/python -m unittest -v tests.test_automata tests.test_worker_discovery tests.test_worker_portability tests.test_automata_launch tests.test_stack tests.test_focused tests.test_automata_task tests.test_task_contract tests.test_protocol tests.test_job tests.test_probe
```

The worker listing proves discovery, not actual model execution. The isolated
fixture suite covers the managed launcher, timeout with and without inner
outcome, task-ledger recovery, packaging and protocol checks; a skipped real-uv
fixture must be reported separately in an ordinary development run; this explicit qualification command requires it to pass. This scoped gate is not the full repository
source gate, a Linux deployment, or a live fleet qualification. Run the
existing `scripts/verify-worker-estates.sh` with a trusted Vignette checkout for
the separate formal model and executable observation gate.

Run module-level fault tests from their source owner root. The normal source
gate already selects the repository root. The copied bundled-installer corpus
also selects its own root and asserts that the imported `scripts.stack` is the
actual copied driver, rather than loading a file through an import workaround.
Ruff enforces top-level imports for maintained Python; exploratory recipes stay
outside the normal source gate.

## Behavior map

| Journey | Starting state and action | Observable proof and refusal | Automated exercise |
|---|---|---|---|
| Check staging identity | Use an ordinary placeholder, a dangling .jj link and a redirected checkout. | The placeholder passes. Redirects fail before staging inspection. | `AutomataCliTests.test_reject_redirected_staging` |
| Audit registered workspace tips | Commit in a linked staging workspace while leaving the default bookmark unchanged. | Audit fails and lists the detached revision. Pending canonical task revisions are reported separately and a clean empty checkout passes. | `AutomataCliTests.test_audit_workspace_tips_without_moving_main`, `AutomataCliTests.test_audit_reports_active_task_separately` |
| Admit repository tasks | Import a cyclic graph, ambiguous JSON, invalid rules and a valid forward reference. | Reject malformed plans before dispatch. Every task requires an independent hard check. | `tests/test_task_contract.py` |
| Launch managed Automata runtime | Invoke `scripts/automata` from a foreign directory with an unrelated Python first on PATH. | Explicit pre-provisioned managed Python 3.13+; no implicit downloads; missing uv or runtime refuses before dispatch. Real uv fixture distinguishes availability from model inference. | `tests/test_automata_launch.py` |
| Discover workers | List isolated missing and installed executables with successful and failed transport reports. | Distinguish PATH presence, preserve workers/v1 and never launch a model inference. Check Python shim interpreter selection, timeout refusal and sandboxed worker argv. | `tests/test_worker_discovery.py`, `tests/test_worker_portability.py` |
| Inspect and claim repository tasks | Compare board and history on indexed and legacy ledgers; inspect through a read-only connection and bound SQLite work with unrelated history present. | Keep ordered attempts, events and reports unchanged. Do not migrate legacy ledgers or scan unrelated attempts for an explicit claim. | `tests/test_automata_task.py` |
| Recover repository work | Race owners, interrupt dispatch and verification, change saved worker files and retry a rejected attempt. | Keep uncertain runs on hold. Restore verification on frozen bytes. A perfect score cannot override a hard failure. Release only accepted inputs. | `tests/test_automata_task.py`, `uv run --locked python tests/qualify_automata_tasks.py`, `Observations.test_task_acceptance`, [examples](../examples/automata-tasks/README.md), [host trial](evidence/2026-12-26-automata-tasks.md) |
| Read a torn ledger | Interrupt a finish during JSON or UTF-8 output, inspect the retained receipt, then complete the line. | JSON and table views report `incomplete_tail`, preserve unknown starts and show one finish after recovery. Invalid terminated records fail. Neither view writes the ledger. | `AutomataCliTests.test_torn_ledger_tail_preserves_read_only_recovery` |
| Inspect before receipt publication | Inspect an absent run, a matching start, invalid or redirected metadata, and published success and failure receipts beside stale starts. | Missing runs report `run_not_found`. Valid starts without a receipt report `receipt_pending` with `state: unknown`, not a liveness claim. Invalid records refuse and published receipts take precedence. Inspect leaves files unchanged and does not expose previews or raw output. | `AutomataCliTests.test_inspect_distinguishes_missing_pending_and_published_receipts`, `AutomataCliTests.test_inspect_refuses_invalid_and_redirected_metadata` |
| Inspect during receipt publication | Publish a failed receipt and replace the start with terminal metadata immediately after the first receipt miss. | Inspect checks the same directory once more and returns the failed receipt, not `invalid_schema`. | `AutomataCliTests.test_inspect_observes_receipt_published_after_initial_miss` |
| Recover worker observations | Run `scripts/verify-worker-estates.sh` with a trusted Vignette checkout. | Missing finishes remain unknown even if a receipt exists. Replaced directories invalidate success. Overlapping attempts retain the correct thread and order. | `model_tests/test_worker_estate.py` and [execution contract](automata-protocol.md#verify-the-execution-contract) |
| Check a cohort handoff | Run the worker Estate checks with synthetic audit responses. | With outer exit zero, both malformed output and a valid failed audit produce failed receipts. A valid successful audit passes. | `model_tests/test_cohort_handoff.py` |
| Admit an estate extraction | `estate resume` or `fork` with `--disk-budget-bytes PEAK RESERVE`. | Atomically check and reserve per-device (`st_dev`) headroom under `store/.headroom-dev-<dev>.{lock,json}` before staging, accounting for active unspent reservations without auto-reaping vanished PIDs. Refuse below `peak + reserve` without staging, admit at equality, and release after staging/publication completes; omission preserves existing behavior. | `EstateTest.test_output_volume_budget`, `EstateTest.test_concurrent_two_writer_headroom_admits_one_and_refuses_second`, `EstateTest.test_headroom_release_allows_subsequent_writer`, `EstateTest.test_unreleased_reservation_blocks_without_auto_reaping`, `EstateTest.test_invalid_disk_budget_values_rejected`, `AutomataCliTests.test_estate_disk_budget_is_opt_in` |
| Launch a supervised worker | Delegate twice from one thread, then change or remove its identity. | Each process creates a private artifact with the same relative name. The ledger and receipts agree on ancestry. Thread filtering separates runs and refuses a missing ID. | `AutomataCliTests.test_private_worker_estates` |
| Compose Vignette model sources | Resolve the bundled `vignette-models` profile with the complete authorized inventory, then omit each owner in turn. | Select six checkouts including the language. Reject every incomplete selection before hydration. The profile selects sources. It does not install the verifier or authorize provider access. | `ProtocolTest.test_distributed_models_require_the_complete_owner_set` |
| Select OSS checkouts | Run `automata path` and render a mixed profile with a private provider configured. | Only OSS names resolve. Unauthorized or mixed profiles refuse before modifying the previous workspace. | `AutomataCliTests.test_oss_selection_ignores_legacy_overlay_and_unlisted_directories`, `AutomataCliTests.test_named_profiles_use_visible_repos_before_assembly` |
| Bootstrap source checks | Start from a fresh source copy without `.venv`; run `uv sync --locked`, then `./scripts/verify.sh`, including from another working directory. | Pinned tools and the actual behavior suite pass. Changed dependency metadata refuses with the lockfile and unrelated files preserved. | Fresh-environment qualification in dated bootstrap evidence |
| Vendored skills stay pinned | Run `vendor.py check`; then edit a vendored file. | Unedited trees match `vendor.json` hashes and ship with their MIT notice. An edited file is named and refuses with exit 1. | `VendorTests.test_sync_then_check_passes_and_keeps_the_local_router`, `VendorTests.test_edited_vendored_file_is_refused` |
| Vendor sync is all or nothing | Sync from an upstream whose patch target changed, whose included path or notice is missing. | Sync refuses with exit 2; the vendored package and `vendor.json` are byte-identical to before and `check` still passes. | `VendorTests.test_recorded_patch_applies_and_a_stale_patch_refuses`, `VendorTests.test_missing_upstream_path_refuses_without_changing_the_package`, `VendorTests.test_missing_upstream_notice_refuses_without_changing_the_package` |
| Follow an installed method | Enter through the router and directly through a Pocock planning or implementation leaf in a scratch project. Give the reader a task with a checkable result. | Inspect the project paths opened and replay the result. For a review-only ticket, verify the trace reaches the installed reviewer and leaves project work intact. | [Direct handoff replay](research/self-check/README.md#replay-a-direct-skill-handoff) and dated runtime trials |
| Audit a performance claim | Give an installed benchmark reader the archived receipt, matched exports and parser pilot. | Recompute both historical targets, the equality boundary per workload and the missing records. Check what the pilot's run order permits the reader to conclude. | [Benchmark decision replay](research/self-check/README.md#replay-a-benchmark-decision) and dated runtime trials |
| Choose a discovery profile | Install full, switch to focused, verify both ways and restore. Exercise a shadow entry, modified guide and filename clash. | Full links still work. Focused keeps nested material as linked guides. Profile mismatches and conflicts refuse without losing user files. | `tests/test_focused.py` |
| Resume through the router | Give a fresh reader the [handoffs](research/self-check/decisions.md) and an isolated install. | Hold foreign receipts, recheck the original attempt, reject stale evidence and incomplete work. Inspect consumer eligibility independently. | `tests/test_automata_task.py` and the reader trial |
| Install and repeat | Run `stack.py install --target SCRATCH/agent`, then repeat with identical source. | All selected package bytes and modes match. Repeat reports `unchanged` and creates no backup. A missing reference or unmanaged collision refuses before any package write. | `StackTests.test_install_runs_packaged_driver_and_repeat_is_noop`, missing-reference and collision tests |
| Update and verify | Install, edit owned scratch content or a driver's executable bit, run verify and install. | Verification detects drift and ordinary update refuses it. Explicit replacement backs up the actual customization. | Drift and executable-mode tests |
| Retire previously owned tools | Update a manifest containing an omitted package. | Modified owned content refuses; unchanged files are removed with a backup. Restore returns the prior files and manifest. Unmanaged content remains untouched. | `StackTests.test_removed_owned_package_is_backed_up_and_restorable` |
| Restore | Use the backup identity from a changed installation. | Prior bytes, modes and manifest return; unrelated files remain. A later edit refuses restoration. Restore generates its own undo backup. | First-install restore and later-edit tests |
| Preserve persisted installer contracts | Read a saved schema-2 manifest and restore a saved schema-1 backup emitted before the data-model conversion. | Manifest bytes and private permissions stay exact. Absent, empty and binary files remain distinct; prior user permission bits return. | Baseline fixture and binary/empty restoration tests |
| Refuse malformed recovery records | Restore or recover with a wrong target, mismatched path sets, unsafe late path or malformed late snapshot. | Every entry is validated before managed writes. Existing bytes, modes and pending state remain intact. | Invalid transaction metadata/path and malformed late-snapshot tests |
| Preserve backup wire matching | Restore/recover records with equivalent noncanonical base64 spellings. | A noncanonical recorded after-state still refuses; an allowed canonical recovery alternative and noncanonical before-state remain accepted. | Noncanonical after/before and canonical-alternative tests |
| Recover interruption | Use an interrupted transaction's pending record. | Only before/after states can be recovered. Unexpected user edits are preserved with the pending record. Retry restores prior state. A real write fault fails the install and keeps the pending record; once the fault clears, `recover` restores the exact prior tree. | `StackTests.test_interrupted_install_recovers_original_state_and_preserves_new_edits`, `StackTests.test_failed_write_leaves_a_recoverable_transaction` |
| Coordinate writers | Another invocation owns the target's installer lock. | Second writer refuses without package writes. It succeeds after release. | Writer-lock test |
| Retire legacy files | Known old assets match `legacy.json`; select `--migrate-legacy`. | Matching files retire and can be restored. Modified legacy files stop the entire operation and remain unchanged. | Exact-identity legacy test |
| Wait for a job receipt | Run a command with two log lines. Wait with `--tail 0`, then with `--tail 1`. | Zero returns only the JSON receipt. One adds the final line. A negative count refuses with exit 64. | `JobTests.test_wait_can_return_only_receipts_or_the_requested_tail` |
| Page through log text with the packaged probe | Follow `next_line` from a small page to a line larger than the byte budget. Retry that line with the reported `required_bytes` and continue to EOF. | A successful page advances or ends at null. An oversized starting line returns a JSON error and exit 2. A malformed or reversed line range returns an error. Whole lines and the UTF-8 byte budget hold across multibyte text and normalized newlines. | `ProbeTests.test_read_can_recover_when_the_next_whole_line_exceeds_the_budget` and window tests |
| Reconcile a scoped Codex task graph | Initialize a scratch DAG, dispatch via a protocol fixture, verify and recover a lost completion. | Dependencies require accepted attempts; duplicate and uncertain dispatch refuse; failed verification blocks dependents. Live authentication is a separate check. | `ExecutorTests` |
| Audit one worker in a busy ledger | Add more than 20 unrelated completions, interleaved starts, a changed worker label and a torn final record. | Repeated `--worker` selects exact historical names after pairing and before the limit. Thread scope, completion order and diagnostics survive. | `test_worker_history_filters_reconciled_runs_before_last` and `test_worker_filter_projects_completion_order` |
| Reconcile a durable Automata dispatch | Persist an attempt ID, lose the reply or kill the runner after publication, then offer a second success under the same scope. | Only the original run ID, worker and scope with a successful supervisor receipt advance. Missing IDs and mismatched receipts block. An explicit retry starts a fresh attempt. | Run the locked `durable_agent` integration tests in `durable/automata-temporal` after preparing the engine. |
| Resume a Temporal-backed Codex mission | Start a private persisted Temporal server, then kill the server and worker after SQLite accepts a task while Temporal has yet to receive its result. | The same run consumes the recorded acceptance and launches the dependent task once. Lost thread identity and corrupt output block the graph. An empty server store refuses an already bound run. | Opt-in `uv run --locked python tests/qualify_temporal_executor.py /absolute/unused/path` after warming the adapter's locked uv environment. Requires the Temporal CLI. |
| Land direct/queued work | Initialize a scratch repository lane with external acceptance scripts; submit immutable commits and run the direct or queued path. | Actual output files and linear mainline history match accepted candidates. Both paths share a lock. Failed candidates do not land; unrelated eligible work can continue. | `LandingTests` real CLI/Git journeys |
| Refuse unsafe/stale landing | Move a source branch, checker target, destination or verification HEAD; create dirty/ignored state, conflicts or hidden index changes. | Pins preserve the original subject. Stale or altered evidence refuses/blocks; source worktrees and destination work remain intact. | `LandingTests` drift, preservation, conflict and version cases |
| Retire successful landing checkouts | Preview, explicitly retire a landed detached attempt, repeat the request, and attempt retirement with dirty/locked/tampered or blocked state. | Mainline, original worktree, candidate pin, logs and receipts survive. Unsafe attempts refuse. | `LandingTests` retirement cases |
| Recover interrupted landing | SIGKILL the CLI during submission, checking and before/after real Git landing. | Identical interrupted submission can resume. Surviving checks retain the lane lock. Attributed landing reconciles without duplicate commits; uncertain effects block until explicit operator resolution. | `LandingTests` interruption and contention cases |
| Build a versioned release | Export a committed mainline source twice with explicit version/notes. | Archive bytes and SHA-256 match across builds; dirty/replacement objects and private research cannot alter the export. Existing output and conflicting tags refuse. | `ReleaseTests` reproducibility, source and collision cases |
| Inspect and unpack releases | Verify expected checksum, manifest, paths and file types before writing a new directory. | Changed bytes, duplicate/unsafe members, links, malformed manifests and oversized payloads refuse; existing destinations remain intact. Truncated/corrupt gzip returns a JSON refusal for verify, unpack and qualify before output creation. | `ReleaseTests` archive rejection and damaged-gzip cases |
| Qualify and roll back a bundle | Run the actual archived installer in owned scratch targets for the complete skill catalog. Upgrade between two releases and restore. | Installed bytes/modes and helper launch work; repeat is a no-op; rollback restores the former distribution identity and preserves unrelated files. | `ReleaseTests` qualification and upgrade cases |

The suite drives the real Python CLI, writes real temporary files and executes
a packaged shell driver. The full-catalog test installs this checkout's actual
skill catalog, checks installed bytes and modes, runs the packaged landing
helper and restores the installation.
Landing tests invoke the real packaged Python CLI and Git on macOS. Git wrappers
only hold execution at an observed boundary; they still call real Git. These
tests do not qualify Linux execution, detached descendants, power loss,
network filesystems or a hosted/distributed merge queue.
The interruption test reconstructs a partial on-disk transaction; the write-fault
test injects a failing filesystem boundary. They do not simulate a power loss.

Canonical manifests and backups emitted by the prior installer are the persisted
compatibility contract. Manually edited noncanonical before-snapshot encodings
are decoded and serialized canonically by the new records. Byte-identical writes
may be omitted, and changed-file counts or subsequent undo behavior may differ
for those edited states. The exact recorded after-state comparison remains at
the persistence boundary; it is not replaced by decoded-byte equality.

Legacy SQLite task modules (`scripts/automata_ops/tasks.py`,
`scripts/automata_ops/task_contract.py`, and `scripts/automata_ops/acceptance.py`)
remain live for `automata land --db/--task`, `scripts/automata_ops/supervise.py`,
Vignette `model_tests/test_worker_estate.py`, `tests/test_agents.py`,
`tests/test_verified_land.py`, `tests/test_automata_task.py`,
`tests/test_task_contract.py`, and `tests/test_checker_identity.py`. Their
`automata workflow task` CLI entrypoint is fenced (hidden from `workflow -h`,
kept callable only for backwards compatibility); new durable mission
orchestration belongs on Temporal-backed `automata workflow` (`prepare`, `run`,
`promote`, `retire`, `gc`, `engine`). Separately, `scripts/automata_ops/estate.py`
owns profile, hydration, and snapshot assembly, while
`scripts/automata_ops/landing.py` orchestrates repo staging via
`scripts/automata_ops/estate.py` and `scripts/automata_ops/workspace.py`.

## Follow one journey directly

Use an owned temporary root. From the checkout:

```bash
trial=$(mktemp -d)
python3 scripts/stack.py install --target "$trial/agent"
python3 scripts/stack.py verify --target "$trial/agent"
python3 scripts/stack.py install --target "$trial/agent"
```

Retain the install output and its `backup` identity. Inspect a documented
reference under `$trial/agent/skills/`. Add a line to an installed reference,
rerun verify and observe failure. Ordinary install must refuse the edit too.
Restore that line to its prior bytes before restoring the first installation,
or use explicit replacement and inspect its backup. Run:

```bash
python3 scripts/stack.py restore --target "$trial/agent" --backup BACKUP_ID
```

Check first-install files are absent and unrelated fixture files remain. Keep
logs outside the restored agent root so cleanup cannot erase the proof. Remove
only the trial root when its evidence is retained.

## Maintaining the packet

After behavior changes, source-trace and rerun affected journeys. A complete
audit covers every declared row and the required gate. Classify discrepancies
as documentation drift, harness defect, prerequisite gap or product regression.
Keep expected behavior intact when implementation fails. Record the candidate,
commands, exits, observations, skipped coverage and cleanup in the dated receipt.

File-package verification does not prove runtime discovery. Confirm `phi9t`
appears in a freshly refreshed Codex or TRAE session at the chosen target before
retiring the old installation. Windows and remote or
GPU execution are not qualified by this packet. Independent task trials test
whether the guidance is usable; they do not establish a controlled productivity
improvement over the old stack.
