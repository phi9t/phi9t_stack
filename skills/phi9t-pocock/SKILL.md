---
name: phi9t-pocock
description: "Use Matt Pocock's skills for Wayfinder decision maps, clarifying a plan, writing a spec or tickets, triage, TDD-style implementation, codebase design, diagnosing bugs, domain modeling, handoffs or his setup flow."
---

# phi9t Pocock

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people when working through this adapter.

Vendored copy of Matt Pocock's [skills](https://github.com/mattpocock/skills/tree/fe3b143d813e0d9f0b22531e4e4c5f239745d643)
1.3.2 (MIT; see [LICENSE](LICENSE)), pinned in `vendor.json`. The `engineering` and
`productivity` buckets are unmodified upstream bytes; refresh them with
`scripts/vendor.py`, never by editing. The frozen `misc`, `deprecated` and
`in-progress` buckets are left out, and `tdd` comes from [pstack](../phi9t-pstack/tdd/SKILL.md)
to keep one skill per name. Matt's `setup-matt-pocock-skills` writes the
`docs/agents/*` files this repository's AGENTS.md reads.

Repository instructions, permissions and landing policy outrank any skill here.
For phi9t_stack work, [phi9t](../phi9t/SKILL.md) owns workspaces and landing.

For Wayfinder and task planning, read [planning](../phi9t/references/pocock-planning.md)
before following the upstream method. The adapter governs questions and local
planning files. Use the upstream method for the rest of the workflow.

## Skills


### engineering

- [ask-matt](engineering/ask-matt/SKILL.md)
- [code-review](engineering/code-review/SKILL.md)
- [codebase-design](engineering/codebase-design/SKILL.md)
- [diagnosing-bugs](engineering/diagnosing-bugs/SKILL.md)
- [domain-modeling](engineering/domain-modeling/SKILL.md)
- [grill-with-docs](engineering/grill-with-docs/SKILL.md)
- [implement](engineering/implement/SKILL.md)
- [implement-spec](engineering/implement-spec/SKILL.md)
- [improve-codebase-architecture](engineering/improve-codebase-architecture/SKILL.md)
- [pr](engineering/pr/SKILL.md)
- [prototype](engineering/prototype/SKILL.md)
- [research](engineering/research/SKILL.md)
- [retro](engineering/retro/SKILL.md)
- [setup-matt-pocock-skills](engineering/setup-matt-pocock-skills/SKILL.md)
- [to-spec](engineering/to-spec/SKILL.md)
- [to-tickets](engineering/to-tickets/SKILL.md)
- [triage](engineering/triage/SKILL.md)
- [wayfinder](engineering/wayfinder/SKILL.md)
- [wizard](engineering/wizard/SKILL.md)

### productivity

- [grill-me](productivity/grill-me/SKILL.md)
- [grilling](productivity/grilling/SKILL.md)
- [handoff](productivity/handoff/SKILL.md)
- [teach](productivity/teach/SKILL.md)
- [to-questionnaire](productivity/to-questionnaire/SKILL.md)
- [wait-what](productivity/wait-what/SKILL.md)
- [writing-for-agents](productivity/writing-for-agents/SKILL.md)
