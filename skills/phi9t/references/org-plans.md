# Git-tracked Org plans

Use the repository's `TASK.org` or existing tracker for substantial features,
decisions, dependencies and handoffs; no per-task scratch tracker. Mark
TODO, ACTIVE, BLOCKED, DONE or CANCELED with a reason or evidence. A task is
DONE only after its required checks and delivery.

Record the original intent, decisions (including unresolved ones) and verifiable
implementation slices under the same feature. Dependencies name accepted
results; a decision can block a slice without being an implementation task.
Keep plan revision distinct from dispatched mission and attempt state.

Keep each active task's owner, observable result, blockers, exact candidate/base,
evidence and next action current. Commit a checkpoint before changing owners
or machines; name the receiving revision and plan path. Account for dirty,
untracked and machine-local work separately. Keep credentials and private
runtime state out of Git. A receiver checks actual artifacts before claiming
ownership. Keep closed decisions in the existing record and history.
