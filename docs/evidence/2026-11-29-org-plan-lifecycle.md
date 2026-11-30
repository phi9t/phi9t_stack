# Git handoff of an Org plan

The trial committed an Org plan in a disposable sender repository. A second
commit recorded the active plan and a blocked task. The sender created a Git
bundle from that branch. A fresh clone recovered checkpoint
`01f4f1a567f5d463b8f3ef0c61081617e9292508`, the exact plan bytes, and both
commits at `.scratch/worker-recovery/plan.org`.

A fresh, read-only Codex thread used the isolated `phi9t-pocock` installation
to inspect the receiving checkout. It returned the full checkpoint, the
active state, the owner and next action, the blocked task, and the missing
receipt. Emacs Org 9.7.11 recognized the active plan, active task, and blocked
task.

A separate fixture clone tested closure. It committed the closed plan at
the same path, kept the accepted fixture checkpoint and verification
result, and retained the open version in Git history. Emacs recognized
the three closed headings as `DONE`.

The isolated package verified, and the vendored files passed their check.
The bundle, fixture repositories, and Codex readback are in
`/tmp/phi9t-org-lifecycle.a0LSux`. This local trial checks Git handoff and
the plan lifecycle using a simulated engineering effort.
