# Benchmark decisions from installed skills

The archived sample saved 36.057 ms, or 43.515%, at the median. That clears
10 ms and 25% under the replay's policy. Five timings on each side with a wide
baseline spread leave repeatability open. The historical receipt records
equivalent outputs, overlapping ranges and a false materiality flag. The new
guide lets a reader audit each of those statements. [Historical receipt](2026-11-18-self-check.json)
and [replay policy](../research/self-check/benchmark/README.md).

## Four fresh readers, one decision

The archive came from the November run. The exporter and parser measurements
are synthetic controls with known work counts and run orders.
Codex 0.175.0 received the same natural-language request on the original and
revised installs. TRAE CLI 0.221.0 received the same request naming the project
copy of the pstack benchmark checklist on each install. Both scratch projects
had Git tree `2ab69446ef35b2ea779b6be7190f3b1c60b2292e`. Each process used
its configured model in a fresh, read-only session.

| Observed outcome | Original skills at `dc701e7` | Revised skills at `e8df4b9` |
|---|---|---|
| Codex, natural request | Opened the installed pstack checklist and recomputed the results. | Opened the installed Benchmark method and its comparison guide. |
| TRAE, direct checklist | Opened the installed checklist and identified the incomplete export. | Followed the checklist to the installed comparison guide and identified the incomplete export. |

All four answers caught the archive flag, the exact 12% pass on six correct
interactive exports, and the failed batch replay. The latter took 20% less
time and returned only 1,990 of 2,000 records. All four held the full rollout.
They also identified that the parser always ran second and inherited a warm
cache. Its observed 10% saving could not be attributed to the parser.
Correct baseline answers limit the claim for this revision to the observed
paths and clearer instructions. [Reproducible cases](../research/self-check/README.md#replay-a-benchmark-decision).

During the revised checklist trial, TRAE's read-only shell refused a
here-document used for arithmetic. The reader reopened the recorded rows
and returned the decisions above. An independent decimal calculation checked
the archive and both exporter classes.

## A real reader and a deliberately wrong one

The timing harness at `a35ecf0` compared the reader in `880ad15` with the
installed reader from the revised tree. The timer covered Python launch
through exit and stdout capture. Each comparison requested lines 1–20 of
the same file. The predeclared decision required at least 20% lower median
matched elapsed time at **each** input size. Six measured pairs per size
split first position evenly. Four warmup calls were excluded from timing
summaries. All 28 calls matched the expected text, status, bounds and cursor.

| Warm log size | Baseline median | Candidate median | Median of paired savings | Range of paired savings |
|---|---:|---:|---:|---:|
| 64 KiB | 35.626 ms | 35.011 ms | 0.392% | −10.401% to 2.362% |
| 24 MiB | 70.521 ms | 35.891 ms | 47.745% | 15.777% to 52.646% |

Only the large-file median cleared the target. Small-file blocks 1, 4 and 5
were slower on the candidate. The sixth large-file replay saved 15.777%.
The observed large-file improvement applies to reading this first page on
this host. Cold caches, other machines and full-file reads remain unmeasured.
The host used macOS arm64, 12 logical CPUs, uv 0.7.8 and managed Python
3.13.5. One-minute load average was 9.83 at both boundaries. [Raw nanosecond
timings, call order and program hashes](2026-12-09-reader-timings.json).

A control reader returned exit zero and plausible metadata after emitting
19 of 20 lines. The same harness marked all 14 candidate outputs incorrect,
retained their timings and exited 1. Each historical baseline page passed.
[Harness and reproduction command](../research/self-check/README.md#measure-the-real-reader).

## When the aggregation changes the answer

A separate project paired the real reader receipt with six synthetic converter
replays. Baseline times were 50, 55, 120, 125, 250 and 300 ms. In the same
order, candidate times were 40, 44, 132, 137.5, 200 and 240 ms. The release
rule required at least 20% median matched saving. Each replay checked the
same 400 records and the first position alternated.

**Fact.** Four requests saved 20% and two took 10% longer. The median matched
saving was 20%. The medians of the two timing columns went the other way,
from 122.5 to 134.75 ms. **Inference.** The converter qualified on the six
recorded replays. A claim that every request got faster would misstate the data.

In separate Codex sessions, the main router opened Benchmark, and Verify
opened its claim-checking reference. Both reached the installed comparison
guide. Both identified the slower converter pairs, the three slower small-log
replays and the distinct reader decisions for the two sizes. Inputs had Git
tree `c2346a5369e07a43d914c84f012555d33dcfb8a4`.

Codex and TRAE also received the same direct invocation of Explain the Number.
Both opened the installed principle, checklist and comparison guide, computed
the two different converter statistics, and identified all three small-log
slowdowns. The first TRAE attempt hit its five-minute deadline after service
queueing and reading the guide. A fresh session with the same prompt and
inputs completed within a twelve-minute deadline. Eight native reviews
returned answers across the two projects and their baseline comparison.

## Coverage

The original installation came from `dc701e75e82ea78b0dd081414d5b81f26aefc899`.
The revised skills tree was `e76148f0d06b1468f1cc325c02495a4058cdddf7`
at both `e8df4b989ea98c10ee794bec9408f48c64291965` and
`a35ecf0e22f63d03cb73be3329dc89c153d156b9`. Eighteen package entrypoints
and 67 nested methods were inventoried. The [handoff and recovery trials](2026-12-09-skill-handoffs.md)
identify the earlier package hashes and cover the preceding changes.

| Surface | Outcome in this pass |
|---|---|
| Engineering methods, routing and composition | **Verified** for the specific decisions and installed paths above. Other core methods, Pocock leaves and remaining pstack leaves were **not run** as separate method trials in this pass. |
| Packaged tools and hooks | **Verified** for the reader calls and incorrect-output control. Job, probe and guard CLI cases and scratch hook lifecycle passed the source suite. Live hook activation was **not run**. |
| Vendor adapters | **Verified** with a local sync from pinned pstack 0.15.51 at `dc596cc050ee187d0a3d67360e764e4c8238f543`, followed by `vendor.py check`. Editing the upstream checklist in a separate scratch copy triggered the intended stale-patch refusal (exit 2) and preserved all 161 prior subject files by bytes and mode. Refresh to upstream HEAD was **not run**. |
| Installer | **Verified** by 19 installer and wrapper calls, including no-op, drift, replacement, refusal and restore. All 234 selected files matched expected bytes and modes. |
| Source development | **Verified** with `uv sync --locked` and `./scripts/verify.sh`. The local gate and the landing lane ran all 121 tests. A fresh bootstrap refused a stale lock and a planted formatting error, preserved the lock and unrelated file, and passed the full gate from outside the copied source tree after the fault was removed. The timing harness also passed its separate Ruff and behavioral checks. |
| Codex and TRAE discovery | **Verified** through fresh app servers before installation, after installation and after restore. Both returned 0 → 85 → 0 project paths with zero path errors. Codex enabled 85. TRAE enabled 66 in the private copy of the configured profile. Its Benchmark and Verify entries were disabled, and its pstack checklist was enabled. |
| Mission execution | **Verified** for local controller protocol fixtures in the source suite. Live mission dispatch and Temporal recovery were **not run**. |
| Local landing and salvage | **Verified** for local fast-forward delivery of `a35ecf0` through the pinned acceptance lane and for the suite's recovery fixtures. Salvage of unrelated branches was **not run**. |
| Release, execution and distribution | **Verified** for local release fixtures and managed macOS execution. Release promotion, remote publication, Linux timing and global installation were **not run**. |

The documented fixture command was replayed from the checkout. It recreated
all four inputs, installed the comparison guide and restored a clean scratch
project. The explicit `mktemp` template honors a caller-supplied `TMPDIR` on
macOS. All project installs were restored. Native transcripts and configuration
backups stayed in private scratch storage.

**Profile comparison.** All 227 installed paths belonging to phi9t matched
their original bytes, modes or symlink targets. Of 8,514 selected profile
entries, 8,511 matched. The only semantic change to Codex configuration was a
new trust entry for a workspace outside the task, integration and trial roots.
The Codex system-skills marker and its Create Statusline entry also changed
bytes. The snapshots do not identify their writer. All three changes were
preserved. Whole-profile byte equality failed.
