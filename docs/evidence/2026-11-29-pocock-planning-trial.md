# Pocock short Q&A and Org planning trial

A scratch project on the Mac loaded the installed `phi9t-pocock` candidate in
Codex 0.172.0. The prompt asked for a Wayfinder plan and left one material
choice open. The scope could cover recovery after shell loss on the same host
or failover after losing the host. The turn read the phi9t adapter and asked
one question. It recommended same-host recovery and explained the tradeoff.

The trial supplied same-host recovery as the answer. The next turn updated
the decision and wrote three tasks with verification steps and dependencies
to `.scratch/worker-recovery/plan.org`. It asked no follow-up questions.
Emacs Org 9.7.11 recognized all three tasks as `TODO` headings.

The package installer verified the isolated install. The vendor check passed
with the upstream files intact. The runner, readback, and Org file are in
`/tmp/phi9t-planning.8UtORN`. This trial covers a local plan with one scope
decision and an established answer before task breakdown.
