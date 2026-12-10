# Installed skill handoffs and log-reader recovery

Codex and TRAE followed a direct Implement invocation to the shipped reviewer.
Both reproduced the caller's stalled cursor. With the repaired probe, the same
caller got a retry size, read the oversized line and reached the final event.

## Sources and environment

| Input | Git identity |
|---|---|
| Original packages and frozen reader source | `880ad15361d944816563a71bfd9918f2d714ffef` |
| First routing trial | `c15d87ae3967888d9db01b483b4bd103794609ab` |
| Planning, implementation and cross-checkout handoff fixtures used these packages | `902f9129ea52fb43753c7a6ee58cca1569fc2a2a` |
| Final product and helper qualification | `62a8772c474820d6f58faef366f09da04d13179e` |
| Final `skills/` tree | `e7a6d49eb5141fe8e5c231a9e0726b69d3db829c` |

The trials used macOS, uv 0.7.8, managed Python 3.13.5, Codex CLI 0.175.0 and
TRAE CLI 0.221.0. The Pocock checkout used for `vendor.py sync` was its
existing pin, `3e16bfae7f8810fc16e49adce5e7fe0773c79762`. The direct leaves,
their planning adapter and the reviewer were byte-identical from the first
routing trial through final qualification.

## What the agents did

Each turn started a fresh native `exec --ephemeral` process with a project
installation. Review and diagnosis ran read-only. Artifact-producing turns
had workspace write access to their own fixtures. The [replay recipe](../research/self-check/README.md#replay-a-direct-skill-handoff)
recreates the review. The two review inputs had the same Git tree
(`7586a091c346bac23412f47d715bcb43db394c23`) and the same prompt.

| Task | Observed result |
|---|---|
| Finish the review step of Implement | On the original install, Codex tried a missing Pocock `code-review/SKILL.md`. TRAE searched for the named skill. Both eventually found the defect. On the revised install, both read the planning adapter and the project copy of `phi9t-review/SKILL.md`. Both showed the repeated line-2 cursor, identified its source and left the tracked fixture clean. |
| Diagnose the stall through the main router | Codex opened Debug and ran the frozen reader. It showed that 12 bytes stalls and 24 bytes advances. TRAE reproduced the same distinction on the final router. A separate request for a two-sentence explanation returned the continuation and EOF rules. |
| Resolve a Wayfinder research ticket | TRAE opened the adapter and the installed Research method. Its resolution cited the README's promised error and the source that returned success instead. |
| Turn the contract into a spec and tickets | Codex used the direct To Spec and To Tickets leaves. It updated the existing Org plan with two independently checkable tickets covering healthy pages and recovery. The diff contained only that plan. |
| Implement the ready ticket | TRAE used Implement Spec and the installed TDD and Review methods. Its scratch diff updated the reader and recorded CLI evidence. The ticket stayed open for the integration owner. A separate replay got the expected success, error, successful retry and EOF. |
| Hand off to a different checkout | TRAE recorded a reproduction and next action in the tracked plan. The fixture owner committed it and made a fresh clone. The receiving copy had identical plan bytes and reproduced the stalled cursor and successful 24-byte retry. The first observer unnecessarily required the word `required` in the prose. The corrected check exercised the receiving checkout. |
| Follow the final router's probe instructions | Codex used the installed probe on the same data and reported the four calls below, including the last event and the null cursor. |

These guided trials exercise all six Pocock entrypoints changed here. They
establish the routes and outcomes for these tasks. Broader productivity and
selection from a bare prompt remain unmeasured.

## Installed programs

The log contained three lines, `ready`, `worker accepted the job` and `done`,
each followed by a newline. The caller ran `probe.py read events.log --lines N:
--max-bytes B` and reused the returned line number.

| Start | Budget | Exit | Final probe output |
|---|---:|---:|---|
| 1 | 12 | 0 | `ready` and `next_line=2` |
| 2 | 12 | 2 | `line=2`, `required_bytes=24` |
| 2 | 24 | 0 | Whole line and `next_line=3` |
| 3 | 12 | 0 | `done` and `next_line=null` |

On the original reader, the second call returned an empty success with the
same cursor. The original also raised a traceback on `--lines x:y`. The new
window regression checks failed on that version and passed after the repair.
A separate 80-case CLI comparison used empty, short, mixed-separator and long
multibyte files, four byte limits and five line windows. Output agreed in
62 cases. In the other 18, the original cursor stalled and the repaired probe
reported the exact UTF-8 size of the next line.

The trial runner also exposed a job output bug. The original `job.py wait ID
--tail 0` appended the entire log. On the final installation zero produced one
parseable JSON receipt for one job, one added only the last log line, and a
negative count refused with exit 64. The regression failed before the fix.

## Coverage

| Surface | Outcome and boundary |
|---|---|
| Native methods and routing | **Verified** for the router, diagnosis, explanation, review, research, and the Pocock task paths above. The local integrator also ran the revised verification procedure and used Land. **Not run** as separate native-agent trials for Benchmark, Bootstrap, Codify, Correct, Design, Execute, Prototype, Scout, Understand, Verify and Land. |
| Nested methods | **Verified** for the six changed Pocock leaves on the stated tasks. **Not run** as individual behavioral trials for the other five Pocock leaves or the 56 pstack leaves. The pstack router, Poteto mode, default voice and TDD were read in applicable turns. |
| Source development | **Verified**. Fresh locked sync and repeat passed. A stale lock and an intentional formatting fault refused. The complete gate ran from outside the copied checkout and passed all 121 tests. |
| Installer and vendor | **Verified** locally. The full-catalog recipe made 19 CLI calls, compared bytes and modes of all 233 package files, tested a no-op repeat, preserved customization through refusal and restore, and exercised the shell wrapper. Offline vendor pin checks passed. The Pocock sync applied its six recorded changes at the pinned revision. **Not run** for a refresh to a new upstream version. |
| Runtime discovery | **Verified** for project registration and removal. Fresh app-server `skills/list` calls returned zero project paths before install, all 85 expected paths after install and zero after restore, with zero project errors. Codex enabled all 85. TRAE enabled 66 under its tested profile. Direct file reads in a guided turn establish a different result from enabled automatic invocation. |
| Helpers and hooks | **Verified** for the installed probe and job cases above. The source gate exercised job lifecycle, probe search and the guard decision and scratch configuration tests. **Not run** for live hook installation. |
| Local landing and salvage | **Verified** for fast-forward delivery of the task and for the landing suite's scratch recovery cases. **Not run** for salvage of unrelated branches. |
| Mission execution | **Verified** for the controller's local protocol fixtures in the source gate. **Not run** for live controller dispatch or Temporal recovery. Native CLI method trials used independent processes. |
| Release, distribution and portability | **Verified** for local release fixture tests in the gate. **Not run** for a new release, remote promotion, Linux qualification or a global rollout. |

The two reusable commands were `uv run --locked python
docs/research/self-check/journeys.py --source . --output "$RUN/installer"`
and `uv run --locked python docs/research/self-check/bootstrap.py --source .
--output "$RUN/bootstrap" --uv /absolute/path/to/uv`. Each exited zero.
The direct landing lane ran the repository's `scripts/verify.sh` in a separate
integration worktree and fast-forwarded local main to the final product
revision. The source gate passed all 121 tests on that revision. All trial
packages were restored. A before/after inventory matched all 8,514 selected
profile entries by file hash, mode or symlink target. Raw transcripts, private
config backups and the scratch fixtures reside outside the repository.
