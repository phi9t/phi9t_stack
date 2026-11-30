# Clarify decisions and plan tasks

Use [Wayfinder](../../phi9t-pocock/engineering/wayfinder/SKILL.md) when an effort needs a shared
map of decisions across sessions. When the next step is clear, state it and
keep the plan proportionate. Use [to-tickets](../../phi9t-pocock/engineering/to-tickets/SKILL.md)
to turn settled decisions into verifiable slices of work.

Before asking the user, check what the conversation, repository, or a cheap
probe can settle. Use a reasonable default for a reversible choice and state
it if it matters. Ask one focused question when the answer would change scope,
an important decision, or the next task. Give your recommendation and the
tradeoff in a sentence or two. After the answer, update the plan and check
whether anything still blocks the next step. Skip a separate approval
questionnaire when the user has given enough direction. Follow any approval
the user or repository requires.

For a local planning trial, use a single `.scratch/<feature>/plan.org` when the
user or project has no established plan format. Reuse an existing plan for the
same effort. Keep open questions under Decisions and give each implementation
task a short heading, a result to verify, and its actual blockers. Add owners
when the work is assigned. Link to evidence and existing issues. Keep issue
status and publication in the configured tracker.

```org
#+title: Worker recovery

* Outcome
Recover the existing worker attempt from a fresh shell.

* Decisions
- Open: How will the controller tell whether the original dispatch is active?

* Tasks
** TODO Record dispatch ownership
- Verify: A second shell identifies the active owner.

** TODO Recover the recorded attempt
- Blocked by: Record dispatch ownership
- Verify: A fresh shell recovers the same turn after the dispatch stops.
```
