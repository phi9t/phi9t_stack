# Use Pocock methods

Follow [Insula execution](architecture.md#2-insula-execution), including for
direct leaf invocation and delegated workers.
Apply the target repository's tracker, worktree and landing policy when using a
Pocock method. An agent can enter through the package router or open a leaf
directly. In either case, resolve the leaf's calls to other skills from the
same installation. Open the linked instructions when the host has no Skill tool. For a
read-only request return the proposed plan; do not create trackers, publish
issues, or initiate setup unless authorized. Managed Automata uses TASK.org
for high-level features and the existing execution ledger for individual
work. Never create an extra tracker or per-ticket scratch directory.

| Call in a Pocock leaf | Installed method | Result for the calling task |
|---|---|---|
| `research` | [phi9t-research](../../phi9t-research/SKILL.md) | Record the source-backed answer under the decision it resolves |
| `prototype` | [phi9t-prototype](../../phi9t-prototype/SKILL.md) | Return the observation that distinguishes the options |
| `grilling` and `domain-modeling` | [Grilling](../../phi9t-pocock/productivity/grilling/SKILL.md) and [Domain modeling](../../phi9t-pocock/engineering/domain-modeling/SKILL.md) | Settle the material question and use the project's terms |
| `tdd` | [pstack TDD](../../phi9t-pstack/tdd/SKILL.md) | Exercise the agreed behavior at a practical test seam |
| `code-review` | [phi9t-review](../../phi9t-review/SKILL.md) | Review the committed change against its ticket and return supported findings |

## From a decision to a ticket

[Design](../../phi9t-design/SKILL.md) owns intent-to-task transformation.
Use decision items and vertical slices in the existing tracker, not vendor issue
labels or a second ticket hierarchy. Preserve the caller's read-only boundary.

Use [Wayfinder](../../phi9t-pocock/engineering/wayfinder/SKILL.md) when an effort
needs a shared map of open decisions. Resolve independent questions together
when the context permits. Check the conversation, repository or a cheap probe
first. Choose a reasonable reversible default. Ask one focused question when
the answer materially changes the scope, design or next task. Include your
recommendation and its tradeoff.

Once the contract is settled, [to-spec](../../phi9t-pocock/engineering/to-spec/SKILL.md)
captures the behavior and how to check it. Include user stories when they
clarify the contract. Use [to-tickets](../../phi9t-pocock/engineering/to-tickets/SKILL.md)
for independently verifiable slices and their dependencies.

## From a ticket to delivery

Use [implement](../../phi9t-pocock/engineering/implement/SKILL.md) for one
piece of work and [implement-spec](../../phi9t-pocock/engineering/implement-spec/SKILL.md)
for the task graph. Preserve the caller's scope. If asked only for the final
review, inspect the candidate and return findings. For an implementation,
verify the change, review the committed diff, address confirmed defects and
land through [phi9t-land](../../phi9t-land/SKILL.md) under repository policy.
Use task-owned worktrees and rebase followed by fast-forward integration.
If delegation is unavailable, work ready tickets in dependency order.

A ticket is ready when the next owner can identify its input, permitted
effects, observable result and a counterexample without guessing. A
dependency names the accepted result consumed by the next ticket. Avoid
ordering unrelated work. A tracker entry alone grants no permission to
publish, dispatch or land. For a supervised graph, turn that contract into
[Automata checks](../../phi9t-execute/references/automata.md#define-new-work).

For local plans and Git-backed handoffs, use the project's existing tracker
and the [Org plan lifecycle](org-plans.md). Put decisions, research findings,
ticket dependencies and resume instructions in that record. A handoff to a
different checkout needs a recoverable revision and path. Use a temporary
recap for a same-host handoff when it meets the caller's needs. Sharing work
externally uses the project's publication policy and the user's authority.
