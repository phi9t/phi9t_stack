---
name: phi9t-benchmark
description: "Design or validate a performance comparison. Use for latency, throughput, memory, cost or optimization claims that need a matched baseline and repeatable measurements."
---

# Measure a decision

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people.

Select the measurement environment using the shared
[execution defaults](../phi9t/references/architecture.md#2-insula-execution).

Before running, state the decision, workload, metric, units and improvement large
enough to matter. Specify how to calculate it, including which direction is
better and which workload classes must pass. Identify a limiting resource or
physical bound to check.

Bind baseline and candidate to exact source, configuration, toolchain and relevant
hardware. Match workload, concurrency, production tuning, caching and startup
policy. State warmup and synchronization requirements. Confirm completed useful
work, error counts and output equivalence; early exit or dropped work is not a win.

Before optimizing, freeze the behavior and the original revision. Try a
deliberately fast wrong answer such as a partial batch. The comparison must
reject it. For a simplification claim count all production code that carries
the behavior, including moved helpers. Report tests and docs separately.

Use a warmup to check the setup. Where the same input or host forms a natural
pair, record its identity and vary which version goes first. Reset shared state
when one run can affect the next. Retain the order, timings and correctness
checks per run. Choose enough independent repeats for the decision. Label a
one-run ballpark. Profile separately when instrumentation changes the timing.

For GPU work, distinguish host enqueue time from completed device work and account
for synchronization, warmup and shared-device contention. For memory, distinguish
configured limits, sampled resident memory and allocations outside the measured
process. Report helper costs where relevant.

Report repeated medians and tail latency or throughput. Separate component
time from complete caller time including startup, waiting and verification.
Recompute the observed effect from paired raw samples and compare it to the
stated target. Keep fixture claims scoped to the fixture. Then judge how reliably it applies to the decision. Report which
workloads completed correctly, where the target was met and what the evidence
justifies doing. For matched runs, overlapping ranges or a disputed receipt,
use the [comparison guide](references/comparisons.md). Keep the harness and
raw observations with the result.
