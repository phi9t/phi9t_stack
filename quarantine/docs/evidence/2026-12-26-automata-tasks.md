# Automata task execution on two OSS revisions

We tested the command on macOS at
`de837d1508a87d5d32a57d4242465534557b23d5`. The local integration
checkout advanced after the source gate. No remote publication or global
installation was part of this trial.

## Offline controls

- `./scripts/verify.sh` exited zero with 255 tests. These include 21 task
  contract and CLI tests. A producer returned 16 and its Estate file was
  changed to 17 after acceptance. The consumer still received 16.
  Interrupted verification also resumed against 16. A lost supervisor
  before receipt publication left a held attempt. A failed hard check
  defeated a perfect evaluator score.
- `uv run --locked python tests/qualify_automata_tasks.py` exited zero with
  four process tests. Six competing schedulers started one fixture worker.
  A missing executable produced a refusal. A changed Estate could not
  release work. A process exited between publishing the receipt and
  appending the finish event. Five altered receipts and a missing receipt
  held the attempt. Restoring the exact original recovered its saved
  result with one worker launch in total.
- `./scripts/verify-worker-estates.sh` with the trusted Vignette tree
  exited zero with four CLI comparisons. TaskAcceptance explored 13 states
  and 12 edges. All four combinations of hard pass and evaluator pass
  agreed with the CLI. This model covers a bounded decision.
- `uv run --locked python examples/automata-tasks/check.py` exited zero.
  The synthetic graph caught mismatched calls and a false clean result.
  Its graded check rejected two correct counts out of three. In the
  [repository audit](../../examples/automata-tasks/README.md), adding one
  dev-only dependency passed the shape check but scored 13/14. The
  evaluator rejected it. A wrong revision, a substituted upstream object
  and numeric zero in place of a Boolean also failed.

## Supervised read-only trial

The audit pinned the stack revision above and traj at
`d33d2d559766ee9404d1221a3da5ba7f7f5adbe0`. A private copy of the checker
came from the pinned stack tree. The host ran `task init`, `task board`,
`task run catalog`, `task run package` and `task show` on one local ledger.
The catalog worker identified the OSS entry. Its accepted result unlocked
the package worker, which matched the declared binary, publication setting
and 13 of 13 normal dependencies. Both paimodex receipts matched the
recorded attempts. Worker durations were 28.9 and 355.0 seconds with a
360-second trial limit. The latter had little margin. The default task
timeout is 600 seconds. A separate readback compared the prerequisite run ID,
digest and actual delivered JSON with the stored catalog snapshot.

The two live tasks inspected source. They did not build or edit a target,
run a private provider or test another transport. The process kills and
receipt substitutions used disposable workers. Private mission state and
supervisor evidence remain on the host for recovery. Test directories were
temporary. The older Codex executor is separate from this command.
