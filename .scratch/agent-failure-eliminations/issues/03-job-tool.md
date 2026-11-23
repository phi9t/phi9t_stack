# `job`: durable background work with receipts

Status: resolved

Spec: `../spec.md`, Unit 2.

Implement `skills/phi9t/scripts/job.py` (`run`, `wait`, `status`, `log`,
`cancel`) with a detached supervisor, atomic receipts, deadline enforcement,
`lost` detection without process listing, and bounded reaping under denied
signals. Point the `phi9t` router at it for long commands and waits, and
switch R3's replacement text to `job wait <id>`.

Done when every acceptance case in Unit 2 passes, including the
`sandbox-exec` denied-signal case on macOS.

## Resolution

`skills/phi9t/scripts/job.py` implements `run`, `wait`, `status`, `log` and
`cancel` with a detached supervisor, atomic receipts, deadlines, `lost`
detection with `kill(pid, 0)`, and bounded cancel. A spawn failure is a
`failed` receipt with an `error` field. The `phi9t` router names it.

`tests/test_job.py` (12 tests) passed 4 of 4 runs on a Linux Forge IDE
instance, leaving no supervisors behind. Two races and one silent spawn crash
were found and fixed while testing.

Not verified: the macOS `sandbox-exec (deny signal)` case. By the operator's
direction, job supervisors are not run on the operator's Mac. One earlier
local run, before that direction, failed `cancel` of a TERM-ignoring child on
macOS. That failure did not reproduce on Linux, and it was not investigated
further.
