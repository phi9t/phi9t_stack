# Stack self-check, 2026-11-18

The exercised installer, release, vendor and landing behavior passed. The native
method trials produced two independently checked repairs in owned historical
fixtures. Full dogfood acceptance remains incomplete because most nested vendor
methods and helpers were not exercised, autonomous routing was not tested, and
an all-enabled TRAE discovery configuration was not established.

Audit baseline: `8e9b6e15ae5dcb0d085ac85dd54b0148828f0ddc`.
The product programs, method resources, dependency metadata and version were not
changed by this check. Added material consists of evidence and reusable scratch
recipes. The published rc.7 archive remains bound to
`3e82d90d6ed7992793451f8a1982b4ee760c4020`.

The [machine-readable receipt](2026-11-18-self-check.json) records all 19 behavior-map
rows and 11 product categories. The [entrypoint matrix](2026-11-18-self-check-methods.tsv)
accounts for all 86 current SKILL.md files. The [recipes](../research/self-check/README.md)
retain the executable local probes. Raw prompts, event logs, configuration copies,
source fixtures and command output remain private.

## Product and oracle results

**Fact F1.** A fresh external managed environment completed `uv sync --locked`
and the normal source gate. Format, lint, scoped types, shell lint, vendor pins,
package references and all 69 behavioral tests passed. A copied source also
passed all 69 tests when the actual verification script was launched from another
working directory. A genuine changed-dependency/stale-lock case refused without
rewriting the lockfile or an unrelated file. An intentional formatting fault
refused through the same entrypoint before the positive outside-cwd run.

**Fact F2.** Nineteen explicit installer operations used the complete development
catalog. All 196 selected files matched source bytes and modes. Repeat install
was a no-op with no extra backup. Content drift, executable-mode drift, an
unmanaged collision, a competing writer, and restoration over a later edit all
refused. Explicit replacement retained the actual customization in its backup.
Restore returned that customization and then removed the initial installation
while preserving an unrelated file's bytes and mode. The real shell wrapper was
installed, verified and restored separately.

**Fact F3.** An independent four-case vendor oracle was calibrated against the
actual historical program from public commit `89d1897`. It detected all three
destructive refusal cases there and passed success plus all three refusals on
the current implementation. Additional real filesystem probes made the live
package parent read-only and the manifest immutable. Both operations refused
and preserved the prior package and manifest. The probes cleared their own
permission/file-flag fixtures before temporary cleanup.

**Fact F4.** Eighteen release operations exercised immutable version binding,
two byte-identical exports, exact-digest verification, qualification of the
archived installer, wrong digests, truncated archives, preserved output
collisions, and a full-catalog upgrade followed by rollback. The unpublished
successor fixture changed a reference and distribution identity. Rollback
restored the entire previous package tree and manifest and preserved an
unrelated file. No successor was tagged, published or installed globally.

The frozen rc.7 release inputs were compared directly with the audit baseline
and were identical. Building the later baseline under rc.7's already frozen
version correctly refused. The two builds therefore named the frozen source,
not the later evidence commit. Their archive SHA-256 was:

`6b8e5f77c62b9ed89b6c22182fd61831b1af5881bd33bd9cd9b0f6d5fcedb689`.

A separate read-only external check freshly downloaded all six published rc.7
assets. Every asset matched its recorded hash. Existing shared and Claude
installations each read-verified 197 files against that exact release package.
No global installation or new publication occurred.

## Guided method trials in the native runtimes

Both runtimes received separate copies of the audit baseline with only the
historical vendor program substituted. Their task was to preserve accepted state
on refused imports while retaining valid imports. Each had its own code worktree,
mainline checkout, evidence directory and externally pinned acceptance oracle.
The source methods came from exact copies of the baseline catalog. Their repair
commits stayed in the owned control repositories; the production vendor program
remained unchanged.

| Runtime | Fixture base | Accepted fixture main | Independent parent cases |
| --- | --- | --- | --- |
| Codex | `1508c80e50df976a28804f53c43b349f1d4b0c20` | `39fe1959e36ed31a0bf219ddf9a051dc61821d7e` | All six passed |
| TRAE | `8560cf63c5b7d8e1109ec571076cda88d1cf4c3e` | `016cacd52d5355f1653a44f751308bf341617f87` | All six passed |

**Fact F5.** Both trials reproduced destructive refusals, rejected prevalidation
alone as an adequate repair, staged the proposed package and manifest, retained
positive and negative CLI evidence, and fast-forward landed through a local
phi9t-land lane. Codex's fixture passed 70 tests after adding a regression for
extra entries and modes. TRAE's fixture passed 69 tests and strengthened the
binary success assertion. The parent reviewed both patches and contributor
procedures and independently ran success, three preparation refusals, and two
real filesystem failure cases against their exact committed vendor programs.
Producer self-review was recorded as self-review; it was not accepted as
independent review or publication authority.

Their useful outputs included owner maps, source-backed facts and derivations,
reproductions, a choice between preflight and staging, real CLI checks, domain
glossaries, and procedures distinguishing vendor refusal from installer pending
transaction recovery. The pstack `why` trials correctly said that the bounded
fixture history did not establish the original author's motivation. Pocock's
domain-modeling trials resolved actual terms in a small glossary.

Eighteen entrypoints received a guided trial in Codex and nineteen in TRAE. These
include the native methods, both wrappers and the selected `why` and
domain-modeling leaves. Codex left benchmarking unrun because the workload did
not justify a performance claim. TRAE defined thresholds before collecting five
alternating samples per implementation, checked equivalent outputs, and reported
an inconclusive result because ranges overlapped. The parent reproduced the
arithmetic and verified that the benchmark source hash matched the landed
vendor program. No speedup or material-regression claim was accepted.

**Inference I1.** The tested guidance is usable for this bounded engineering
mission. **Derivation:** F5 supplies inspectable outputs and independently
executed repair behavior under both native runtimes. This qualifies execution
of the selected instructions on this problem. The prompts explicitly selected
methods, so the result does not establish autonomous trigger selection, general
agent effectiveness, or a productivity improvement over an unskilled baseline.

## Discovery and live-profile preservation

Fresh Codex and TRAE app-server processes exercised project packages absent,
install, registration at exact project paths, restore, and absence again. Both
registered all 86 entrypoints without discovery errors. Codex enabled all 86 in
the scratch project. TRAE enabled 61 under its loaded configuration. A separate
discovery-only process supplied `skills.config=[]`; it still reported 61 enabled,
so that attempt did not establish an all-enabled TRAE configuration. Persistent
configuration was not edited to force that outcome. The extra scratch
installation was restored and a fresh process confirmed absence.

A supplemental fresh Claude Code initialization listed all 17 package command
names. That was an initialization/catalog check with inference tools and MCP
servers disabled, not a Claude method trial or nested-path registration proof.

Before launching runtimes, the controller retained private configuration copies
and an inventory of 7,920 selected configuration, skill, command and agent files
or symlinks. The final check caught one persistent TRAE change: a three-line
trusted-project entry for the owned trial directory. Parsed and raw diffs showed
that it was the only change in that configuration. After all trial processes
exited, cleanup removed only that attributed insertion, with a current-byte
precondition and private before/after copies. Exact original bytes and mode
were then confirmed. All 7,920 selected entries matched their initial state.
Claude's separate runtime cache/experiment/usage metadata changed and was
retained. No unrelated state was reset.

## Coverage accounting

| Product category | Result |
| --- | --- |
| Engineering methods | Guided cases verified as listed in the matrix. Complete cross-runtime acceptance **not run**: 67 other nested vendor methods remain unrun; Codex benchmark remains unrun. |
| Routing and composition | **Verified** guided handoffs through actual outputs. Autonomous selection quality **not run**. |
| Installer | **Verified** source CLI suite, full-catalog operations, wrapper, refusal, backup and restore cases. |
| Release | **Verified** reproducibility, qualification, malformed/refused inputs and full-catalog upgrade/rollback. |
| Local landing | **Verified** direct/queued/refusal/recovery source cases and actual guarded fixture delivery. |
| Salvage and actual integration | **Verified** repair and fixture-mainline delivery; unrelated real-repository research preserved. This evidence uses the configured real-repository lane. |
| Source development | **Verified** fresh locked setup, repeat, negative controls, both launch contexts and extra recipe lint/format checks. |
| Codex discovery | **Verified** full 86-entrypoint registration/enabled lifecycle in owned project state. |
| TRAE discovery | Registration lifecycle **verified**. All-enabled configuration variant **blocked** under the loaded profile; the transient override was ineffective. |
| Execution and portability | Local macOS native checks **verified**. Linux/Windows, remote execution, and vendored Bun/shell/template helper execution **not run**. |
| Distribution and promotion | Existing publication/download integrity **verified**. No new publication was attempted. |

The program inventory additionally identifies vendored watcher, logging, audit,
interactive-template, dependency-bootstrap and Bun test/typecheck commands. Those
are explicitly unrun. Source-package hashes do not qualify their execution.

**Inference I2.** The executable release and local delivery results support a
bounded pass, while full dogfood acceptance remains open. **Derivation:** F1–F5
and the discovery lifecycle establish the exercised local cases. The unrun and
blocked rows above prevent an exhaustive method/runtime/platform conclusion.

## Corrections, retention and delivery

Failed controller attempts remain in private evidence. The first installer
oracle used the wrong CLI exit/diagnostic convention. The first stale-lock
fixture triggered an offline registry prerequisite instead of the intended
lock check. The first successor source omitted a source-required note path
because a curated bundle renames that file. Each fixture/oracle was corrected
before a pass was accepted; product behavior was not weakened. The suspicion
that pstack's prototype playbook was missing was disproved against the actual
package and public upstream tree.

All scratch package installations, including interrupted controller attempts,
were restored. Native trial and discovery processes exited. Private candidate
repositories, source snapshots, archives, caches, raw logs and closed local
landing records are retained for inspection and reproduction. These are owned
scratch artifacts, not live installations.

The receipt is an evidence-only increment for the established cooperative local
landing lane. Its accepted identity and exact-candidate checks belong to the
lane's immutable records. Published rc.7 bytes, installed files, runtime
permissions and user enablement preferences remain unchanged.
