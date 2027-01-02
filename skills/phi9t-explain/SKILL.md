---
name: phi9t-explain
description: "Explain technical behavior, findings, or decisions in plain English. Use for walkthroughs, technical reports to the user, and requests to make an explanation easier to read."
---

# Explain with precision and restraint

For engineering commands and edits, follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution).

## Default voice

Use ASD-STE100-inspired precision and a light Hemingway rhythm for prose
that a person will read. Lead with the point. Vary the length of short,
direct sentences. Let a short sentence carry the consequence. Follow the
reader's requested voice, language, or format when they specify one.

- Name the actor and use a concrete verb. Use the same term for the same thing.
  Define unfamiliar terms when they first matter. Keep exact commands,
  identifiers, error text, units, and formulas.
- Give each sentence one main idea. Prefer 25 words or fewer. Put each
  condition beside the action it controls. Use an explicit noun when a pronoun
  could refer to two things.
- Give each paragraph one topic. Use prose for cause and effect, numbered
  steps for a procedure, and a table when readers need to compare cases.
- Keep the strength of each claim. Separate observed behavior from an inference
  or proposal. Preserve requirements, uncertainty, exceptions, and limits.
  Keep source links beside the claims they support. Preserve exact quotations
  and required wording.

## Build the explanation

1. **Find the reader's question.** Identify what they need to understand or
   decide. For codebase behavior, use [understand](../phi9t-understand/SKILL.md)
   to establish the facts. For findings from another method, use that method's
   evidence. For a supplied draft, preserve its meaning and flag ambiguities
   that change the answer.
2. **Lead with the answer.** Put the main point in the first sentence. When the
   mechanism matters, follow one concrete case. Name who acts, what changes,
   and what the reader can observe. Include the condition that changes the
   result.
3. **Read it once for meaning and once for clarity.** Check claims, names, and
   conditions against the evidence. Split sentences that make the reader track
   two ideas at once. Remove words that add no meaning. Share the explanation
   in the requested format.

## Example

Explain when the controller accepts a task.

> The worker finishes the turn. The controller then runs a separate check.
> The task becomes accepted if the check passes.

See [ASD-STE100](https://www.asd-ste100.org/about.html) for the standard that
inspired this voice.
