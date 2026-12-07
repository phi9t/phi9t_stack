# Clarify decisions and plan tasks

Use [Wayfinder](../../phi9t-pocock/engineering/wayfinder/SKILL.md) when an effort needs a shared
map of decisions across sessions. When the next step is clear, state it and
keep the plan proportionate. Use [to-tickets](../../phi9t-pocock/engineering/to-tickets/SKILL.md)
to turn settled decisions into verifiable slices of work.

## Preserve agent agency

Treat Pocock's decision-map and ticket mechanics as lightweight scaffolding for
real ambiguity or multi-session coordination, not mandatory ritual:

- **Questions:** Before asking the user, check what the conversation,
  repository, or a cheap probe can settle. Use a reasonable default for a
  reversible choice and state it if it matters. Ask one focused question only
  when the answer would change scope, an important decision, or the next task.
  Give your recommendation and tradeoff in a sentence or two. Skip approval
  quizzes when the user already gave enough direction or asked for autonomous
  execution.
- **Wayfinder pacing:** You may resolve multiple small independent decision
  tickets in one session when context remains clear; do not stop artificially
  at one ticket per session. Record research findings in the local plan or
  evidence directory rather than pushing throwaway `research/*` branches.
- **Spec shape:** Keep `to-spec` concise and contract-driven. Skip boilerplate
  user-story lists unless user-facing stories genuinely clarify behavior.
- **Integration:** When running `implement` or `implement-spec`, land verified
  work linearly onto mainline through [phi9t-land](../../phi9t-land/SKILL.md)
  (rebase and fast-forward) rather than creating merge commits, and apply `tdd`
  or review proportionately to risk.

## Local planning files

For a Git-backed local plan, use the
[Org plan lifecycle](org-plans.md). Follow the repository's tracker policy
when it requires a different record or external publication. Use one
authoritative record for the effort.
