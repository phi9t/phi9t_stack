# Git-tracked Org plans

Use the repository's `TASK.org` (or its existing tracker path) for durable
feature plans and handoffs. Do not create `.scratch/<feature>/plan.org` files.
Keep the outcome, decisions, tasks, and resume instructions in the same
file. Follow the repository's tracker and publication policy.

Use these states on the plan heading and on tasks as needed.

| State | Meaning |
| --- | --- |
| TODO | Defined and waiting to start |
| ACTIVE | Claimed and underway |
| BLOCKED | Waiting on a named dependency, decision, or capability |
| DONE | The required checks and delivery steps passed |
| CANCELED | Closed with a reason |

1. Create the plan on the task branch. Commit it when the outcome and next
   step are clear. Give tasks a verifiable result and list their actual
   blockers. Record the owner when work starts.
2. Update the plan when a decision, owner, blocker, or next step changes.
   Checkpoint before handing off or changing machines. Commit the plan and
   any necessary work in Git. Record which evidence and work the receiving
   checkout can recover. List anything still missing or machine-local and
   how to reproduce it. Keep credentials and private runtime state out
   of Git.
3. Transfer the checkpoint by an authorized Git route. Give the next
   operator the branch or bundle, full checkpoint SHA, and plan path.
   The receiver opens that commit, reads the resume section, and checks
   the recorded evidence before taking ownership. Record the next action
   and its owner in the plan. For a shared branch, coordinate updates
   through one owner and follow the project's Git policy.
4. When the work closes, keep the plan at the same path. Record the
   accepted code revision and verification evidence for `DONE`, or the
   reason for `CANCELED`. Keep the final record in Git. Use history for
   prior checkpoints.

```org
#+title: Worker recovery
#+TODO: TODO ACTIVE BLOCKED | DONE CANCELED

* ACTIVE Worker recovery
:PROPERTIES:
:OWNER: recovery owner
:END:
** Outcome
Recover the existing attempt from a fresh shell on the same host.

** Decisions
- Keep the pilot on one host.

** Tasks
*** ACTIVE Record dispatch ownership
- Verify: A second shell identifies the active owner.

*** BLOCKED Recover the recorded attempt
- Blocked by: Record dispatch ownership
- Verify: A fresh shell recovers the same turn after the dispatch stops.

** Resume
- Next: Run the ownership check. Owner: recovery owner.
- Evidence: The owner check still needs a receipt.
```
