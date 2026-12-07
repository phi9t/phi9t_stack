---
name: phi9t-pocock
description: "Use Matt Pocock's Wayfinder decision maps, tracer-bullet task graphs (to-spec, to-tickets, implement-spec, implement), domain/codebase vocabulary, grilling, handoffs or writing-for-agents."
---

# phi9t Pocock

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people when working through this adapter.

Curated vendored subset of Matt Pocock's [skills](https://github.com/mattpocock/skills/tree/3e16bfae7f8810fc16e49adce5e7fe0773c79762)
1.3.2 (MIT; see [LICENSE](LICENSE)), pinned in `vendor.json`. The selected leaves
are unmodified upstream bytes; refresh them with `scripts/vendor.py`, never by
editing. Skills that duplicate native `phi9t` or `phi9t-pstack` methods (`tdd`,
`teach`, `code-review`, `diagnosing-bugs`, `prototype`, `research`, `retro`, `pr`)
or add heavy standalone ceremony (`ask-matt`, `triage`, `grill-me`,
`grill-with-docs`, `improve-codebase-architecture`, `wizard`, `to-questionnaire`,
`wait-what`) are intentionally omitted. Matt's `setup-matt-pocock-skills` writes
the `docs/agents/*` files this repository's AGENTS.md reads.

Repository instructions, permissions and landing policy outrank any skill here.
For phi9t_stack work, [phi9t](../phi9t/SKILL.md) owns workspaces and landing.

For Wayfinder and task planning, read [planning](../phi9t/references/pocock-planning.md)
before following the upstream method. The adapter governs agency, questions,
landing, and local planning files. Use the upstream method for the rest of the
workflow.

## Skills

### engineering

- [codebase-design](engineering/codebase-design/SKILL.md)
- [domain-modeling](engineering/domain-modeling/SKILL.md)
- [implement](engineering/implement/SKILL.md)
- [implement-spec](engineering/implement-spec/SKILL.md)
- [setup-matt-pocock-skills](engineering/setup-matt-pocock-skills/SKILL.md)
- [to-spec](engineering/to-spec/SKILL.md)
- [to-tickets](engineering/to-tickets/SKILL.md)
- [wayfinder](engineering/wayfinder/SKILL.md)

### productivity

- [grilling](productivity/grilling/SKILL.md)
- [handoff](productivity/handoff/SKILL.md)
- [writing-for-agents](productivity/writing-for-agents/SKILL.md)
