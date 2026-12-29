# Automata acceptance and dispatch trials on 2026-12-28

Source baseline 7346ff701f39 ran on macOS arm64. These are focused trials of the
supervisor and task ledger. They establish local behavior only.

## Reproductions and controls

- The first reproduction replaced a checker at its original pathname after
  interruption. Resuming could approve 17 instead of the required 16. At
  53da312f7463 the frozen attempt stays in check_error on a changed checker.
  Restoring the exact bytes permits verification of that same attempt.
  Run tests.test_checker_identity for scripts, executables, named inputs,
  evaluator drift, legacy ledgers and mutation during a check. Declare any
  extra files read indirectly. This is a drift check on a trusted host.
- On the baseline a rejected candidate still moved local main. At 455fc3c1c85c
  the public landing CLI refuses the rejected change, a stale or mismatched
  candidate, incomplete evidence and an altered supervisor receipt. The positive
  control advances main once and checks it again. Run tests.test_verified_land
  with jj available. The ledger and instance owner remain trusted.
- At 7919aa42ecb9 three clients raced for a retained dispatch ID. One worker
  launched. The other two clients and a later repeat were refused. Inspection
  returned the original receipt after discarding the successful response.
  See tests.test_dispatch_key and the DispatchClaim comparison in model_tests.
  Deleting the retained run directory ends this guarantee.
- At 1fec8c46bd0c a stopped instance with its original directories and ledger
  could move as a whole on one filesystem. Copies, partial moves and changed
  receipt evidence failed closed. See tests.test_mission_move.

## Live execution

The candidate reviews used supervised native Codex CLI workers. Independent
controller-side checks compared the exact revision, parent, changed files and
source digest, ran the selected tests in fresh jj workspaces and rechecked the
revision. A reviewer observation is useful context. The executable checks are
the acceptance gate. The CLI startup report establishes the requested session
configuration only to the extent that the local CLI reports it.

A separate two-step mission used the installed embedded Temporal engine and
native CLI 0.180.0. One worker listed the four substrate entries in the public
manifest. A second counted three SSH entries and one HTTPS entry. Its verifier
checked that the first result had been accepted, remained unchanged and
preceded the second launch. Submissions during and after execution attached
to the original workflow. There were two starts and two finishes. Offline
verification and replay of the 17-event history passed. The first teardown
assertion expected a normal wrapper exit after a termination signal. Independent
readback verified that the engine stopped and the state lock was released.

This installed-engine result predates exact-ID reconciliation in the Rust
activity. It does not qualify Linux, remote execution, migration between
hosts, or an entire cohort deployment. The public source checks do not
exercise private providers. Per-run identities and receipts stay in the
instance's private evidence directory.
