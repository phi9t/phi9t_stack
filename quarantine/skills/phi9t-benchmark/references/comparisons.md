# Read a performance comparison

Start with what a caller receives. For an export, check the expected records
and their contents on each timed run. A candidate that returns early can make
the median look better. Keep failed runs visible. If every supported workload
must be correct, a failure in one can block rollout even when another qualifies.

## Recompute the target

Use the metric and aggregation the decision names. For lower elapsed time,
time saved is `baseline - candidate`. Divide by a positive baseline for the
percentage saved. At fixed work, 100 ms down to 80 ms is 20% less time and
25% higher throughput. If the baseline is zero, report the absolute change
and leave the percentage undefined. Apply the decision rule before rounding.
For a target of *at least* 20%, equality qualifies.

If the target uses the two medians, calculate each median first. If it uses
the median percentage saved per matched request, calculate each request's
percentage first. If it concerns p95 across requests, use request observations
or a harness that can combine their distributions. A median across workloads
can conceal a regression in a class that must pass on its own.

For example, three matched requests take 100 → 80, 200 → 220 and 1,000 →
800 ms. Their percentage savings are 20%, −10% and 20%. The median request
saves 20%, while the two sample medians are 200 and 220 ms. The choice of
aggregation changes even the direction of the result.

## Find what the runs can establish

- **Matched runs.** A pair needs a recorded reason the two runs belong
  together, such as replaying the same request on the same host. Inspect the
  changes within pairs and across first-run orders. For example, 100 → 90 ms
  and 200 → 180 ms both save 10% even though the raw timing ranges overlap.
  Two pairs describe those replays and give little evidence about other inputs.
- **Independent samples.** When only two arrays survive, report the summary
  the data support. Array position alone cannot establish pairing. The
  endpoints of two raw ranges do not estimate uncertainty in their median
  difference. Use the harness's uncertainty estimate if it fits the design,
  or collect representative independent repeats when the decision needs them.
- **Run order.** If the baseline always goes first and fills a shared cache,
  the candidate's time includes the benefit of running second. Start both
  versions in the intended cache state and vary first position across replays.
  More repetitions of the same biased order cannot isolate the version effect.

An audit can find that the sample meets both numerical targets while the
deployment decision remains open. Show the arithmetic, the outcome of the
work checks and the specific evidence that could change the decision. Keep
the original receipt available when you correct an interpretation.

For the experimental design behind matched comparisons, see the NIST/SEMATECH
handbook on [blocking](https://www.itl.nist.gov/div898/handbook/pri/section3/pri332.htm).
