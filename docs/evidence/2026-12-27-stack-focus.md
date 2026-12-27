# Smaller catalog and interrupted-work trials

27 December 2026 · [Study](../research/stack-focus.md) · [Trial inputs and marking key](../research/self-check/decisions.md)

A focused project installation presents 19 entrypoint files. Following
ordinary links from the router still reached all 86 methods. Readers
working from that installation named the correct original attempt to
recheck and the one new task eligible to start. The old guides also led
to sound high-level judgments on most cases. The clearest gain was
knowing what to run next.

## Exact inputs and measurement

| Role | Revision |
|---|---|
| Original local main | `e22473b7b8a6df0c332b1e20be6c642efe1de327` |
| Initial implementation for the one-slot trial | `d9d1aa47375196f20ad9a09a6196f56edf519279` |
| Final implementation for both profiles | `c156a54d90ab871e1bb0a4a65fa870ddcedd1b21` |

The initial handoff pilot preceded the final edit to retry eligibility and
the correction for a shadowing skill. We repeated that prompt against the
final focused install. The later documentation commit adds the study, replay
tools and this evidence record. It does not change the measured packages.

| Quantity | Original | Revised full | Revised focused |
|---|---:|---:|---:|
| Installed files under skills | 243 | 245 | 245 |
| Paths ending in SKILL.md | 86 | 86 | 19 |
| Bytes in those relative paths | 3,324 | 3,324 | 405 |
| Methods reached by links | 86 | 86 | 86 |
| Router alone, bytes | 6,266 | 3,189 | 3,190 |
| Specified reading for a simple answer, bytes | 25,768 | 5,691 | 5,692 |

The reading calculation counts the full router and voice file on both
sides. The original router explicitly loaded the pstack adapter, which
directed readers to start at Poteto mode. Those two files add 5,762 and
11,238 bytes. The revised route can answer directly. This comparison gives
77.9% fewer bytes on the specified path. Counting only the router gives a
49.1% reduction. A reader skipping the old instructions might see much
less benefit. No token, cost or latency observation follows from file size.
The 67 nested methods remain on disk. This measures discovery and reading.
No equivalent reduction in implementation size follows.

Counting every physical line of the changed installer gives 502 before
and 543 after. The four new tests add 143 lines. The affected packaged
guidance grew from 472 to 572 lines across all changed files, including
the conditional references. The reading path fell while the total material
grew. We measured neither a 50% reduction in code nor a 100× speedup.

The [independent file audit](../research/self-check/profiles.py) read the
install trees, checked the projected set and modes and followed links.
In a disposable copy it rejected altered content, a changed file mode, an
extra nested entrypoint in place of its guide and a link to the old filename.
Restoring the copy recovered the original report. A reviewer proposed a
stronger counterexample. Deleting the same leaf and links from both new
profiles initially passed with 85 reachable methods. We bound the full
method inventory to the original installation. That mutation now fails
and both unmodified trees pass. The audit normalizes
method filenames when comparing Markdown. It cannot interpret every text
reference or establish that a runtime will invoke a guide.

## Decision trials

Fresh sessions used the configured model defaults, a common worker brief
and local read-only access to one install. The guided runs started at the
router. Identical request files were used across compared versions. We
read the returned decisions manually against the stated criteria. We did
not collect full runtime traces, so these are outcome observations. We
cannot establish the precise pages each session opened. There was one
reader per condition per prompt. Cases within a prompt share a context.

| Request | Observations |
|---|---|
| Five handoffs | Both original and final focused readers held the foreign receipt, rechecked the same frozen result, blocked the failed hard rule, rejected stale landing evidence and withheld a false performance claim. The final reader supplied the exact inspection and recovery commands. |
| One slot, original | The reader identified the right free slot and preserved accepted work. It described the recheck but did not give the command. |
| One slot, common worker brief only | The reader selected the same ready task but wanted verification of the current output after an edit. The scheduler actually rechecks the frozen snapshot. This control omitted the installed methods but retained the common worker brief. |
| One slot, initial full and focused | Both gave `resume parse` and held the uncertain upload. Both deferred the ready dispatch syntax to CLI help. |
| One slot, final full and focused | Both held the unknown attempt, observed the live writer, chose `resume parse`, kept the consumer blocked, reused accepted work and specified `run docs` after a board refresh. Both called for checking the actual attempt afterward. |

The worker-only reader had no access to the installation explicitly
mentioned in the prompt. Treat this as a missing-information example.
It cannot estimate added capability. Both final profiles supplied
the dispatch command. The trial cannot attribute that outcome to catalog
size.

The one-slot task became a development case when we added the named
dispatch instruction. Improvement on this task is not held-out evidence.
We also gave fresh readers the relative names from each catalog without a
forced router on a new policy review. Both original and focused readers
rejected releasing work without a hard verdict, recognized that 0.80 meets
a 0.80 floor and held a possibly committed timeout. Only the focused
answer specified the separate retirement step before retry. One separate
one-sentence editing request returned one sentence without operational
instructions. These are simulated catalogs. Live host discovery remains
unmeasured.

## Checks against actual behavior

- The [reader replay](../research/self-check/README.md#replay-a-direct-skill-handoff)
  used the historical implementation at `880ad15361d944816563a71bfd9918f2d714ffef`
  in an offline fixture. A reader entering through the focused Pocock adapter
  identified line 2. Independent replay got cursor 2 twice with empty success
  at 12 bytes. At 24 bytes the same line advanced to 3, then EOF. The input
  files were unchanged.
- The [benchmark replay](../research/self-check/README.md#replay-a-benchmark-decision)
  used the archived measurements and synthetic cases. The reader correctly
  disputed the stored threshold flag. Independent arithmetic gave 36.057 ms
  saved, or 43.515% for the archive. Interactive saved exactly 12%. Batch
  had a nominal 20% reduction but lost 10 of 2,000 records in block 5. The
  parser's apparent 10% benefit was confounded by fixed run order. The
  reader withheld rollout. Neither exercise measures this stack's speed.
  Both used the first focused implementation. Subsequent changes were to
  mission instructions, outside the exercised methods.
- Initial CLI tests failed on the original installer because the profile
  option was absent. Independent review then identified an unmanaged
  nested entry that could survive a profile change. The new regression
  reproduced an incorrect exit 0 before the repair. Focused install and
  verification now reject the shadow path, while a manifest-owned full
  installation can switch profiles and restore.
- Native macOS arm64, managed Python 3.13.15, offline locked uv setup.
  The focused installer, original installer, task and contract subset passed
  52 tests on the first implementation. The final revision passed all four
  process tests in `tests/qualify_automata_tasks.py`. These cover altered
  receipts after interruption, six competing claimants, an invalid Estate
  and a missing executable. Only local synthetic workers were involved.
- The final full-profile installer journey passed all 19 CLI operations.
  It checked the contents and modes of all 245 files, repeated installation, drift,
  replacement, locking, collisions, the shell wrapper and restoration.
  Temporary journey installs were restored. Project trial copies, logs
  and backups remain in the private task directory on the originating host.
- We stopped the initial source run after the dispatch finding changed the
  implementation. Its cancellation is excluded from pass counts. The final run of
  `./scripts/verify.sh` passed all 267 tests and the format, lint, type,
  shell, vendor and package checks. The standard landing tests exercise
  disposable Git fixtures. All project version control used Jujutsu.

The integration owner confirmed the original bookmark, the verified
candidate and its linear ancestry before advancing local main to
`c156a54d90ab871e1bb0a4a65fa870ddcedd1b21`. The shared checkout and
user-global packages were left alone.

## Coverage limits

This is a scoped qualification. Neither a generalized productivity gain
nor a production speedup was tested. Other methods and leaves did not get
individual behavioral trials. Native Codex and TRAE discovery, live model
worker dispatch, Temporal, remote services, global replacement, live hook
activation, Linux portability, a new release, remote promotion and
unrelated workspace salvage were not exercised. Source-suite fixture
coverage and local fast-forward integration are separate observations.
