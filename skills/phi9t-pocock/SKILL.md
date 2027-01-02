---
name: phi9t-pocock
description: "Use Matt Pocock's Wayfinder decision maps, tracer-bullet task graphs (to-spec, to-tickets, implement-spec, implement), domain/codebase vocabulary, grilling, handoffs or writing-for-agents."
---

# phi9t Pocock

For engineering commands and edits, follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution).

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people when working through this adapter.

Curated vendored subset of Matt Pocock's [skills](https://github.com/mattpocock/skills/tree/3e16bfae7f8810fc16e49adce5e7fe0773c79762)
1.3.2. The [MIT license](LICENSE) ships with the package. `vendor.json`
pins the source and the small patches that connect direct entrypoints to phi9t.

Use the [planning adapter](../phi9t/references/pocock-planning.md) for
Wayfinder, specs, tickets, implementation and handoffs. It resolves upstream
skill names to the installed methods and applies the repository's tracker,
delegation and landing policy. Open the linked leaf that produces the requested result. In a focused
installation, the links target `METHOD.md` instead of registered subskills. For example, a settled ticket can go straight to Implement.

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
