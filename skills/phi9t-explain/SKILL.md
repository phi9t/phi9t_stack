---
name: phi9t-explain
description: "Trace a system, understand a design or explain technical behavior, findings and decisions. Use for unfamiliar code, walkthroughs and clear technical reports."
---

# Explain

Follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution)
for engineering commands. Keep a read-only request read-only.

## Establish the facts

- Identify the reader's question and the system boundary. Use the
  [architectural defaults](../phi9t/references/architecture.md) to map programs,
  services, exchanged data and execution boundaries.
- Trace a representative input from the actual entrypoint to its observable
  output. Identify the owner, state transitions, failure paths and checks.
  Inspect callers to distinguish the interface contract from implementation
  details. Test the model with a safe observation when useful.
- For design rationale, inspect history, tests and maintained decisions.
  Consult the issue, document or conversation the question references.
  Separate recorded rationale from inference. For an existing finding or
  draft, preserve its evidence and meaning.

## Default voice

Use [ASD-STE100](https://www.asd-ste100.org/about.html)-inspired precision
and a light Hemingway rhythm. Follow the reader's requested voice and format.

- Lead with the point. Name the actor and use concrete verbs and consistent
  terms. Prefer short sentences with one main idea; vary their length.
- Explain cause and effect in prose, procedures in steps and comparisons
  in tables. Define unfamiliar terms and keep conditions next to actions.
- Preserve exact commands, identifiers, error text, units, formulas,
  quotations, requirements, uncertainty and exceptions.

## Answer

Use one concrete traced example when mechanism matters. Name what changes,
what the reader can observe and the condition that changes the result.
Link supporting evidence beside claims and flag the unresolved fact that
matters. A list of filenames is not a runtime explanation.

Read once for accuracy and once for clarity. Remove words that add no meaning.
