# `job`: durable background work with receipts

Status: ready-for-agent

Spec: `../spec.md`, Unit 2.

Implement `skills/phi9t/scripts/job.py` (`run`, `wait`, `status`, `log`,
`cancel`) with a detached supervisor, atomic receipts, deadline enforcement,
`lost` detection without process listing, and bounded reaping under denied
signals. Point the `phi9t` router at it for long commands and waits, and
switch R3's replacement text to `job wait <id>`.

Done when every acceptance case in Unit 2 passes, including the
`sandbox-exec` denied-signal case on macOS.
