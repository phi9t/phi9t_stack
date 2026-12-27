# Checking worker Estates against Vignette

The starting CLI returned success when a synthetic worker renamed its
artifact directory and created a new directory with the same mode. The
finished-only view omitted a recorded start after an interrupted append.
Both observations are preserved in the CLI regression suite.

With Vignette `36a46bb0` on macOS, the [verification command](../automata-protocol.md#verify-the-execution-contract)
explored 45 states and 44 transitions for one worker, then 23 states and
30 transitions for two attempts. Both graphs terminated. A negative
control accepting replaced directories produced a counterexample at
publication. Another that showed an unrelated thread's start failed on
the second transition. These controls ran on disposable model copies.

The offline comparison checked 48 prefixes across 12 histories. It also
ran the CLI with refused admission, success, nonzero exit, timeout, failed
verification, directory replacement and changed permissions. Removing
the last finish from each admitted fixture preserved the exact receipt
while the ledger showed unknown.

A live paimodex probe checked the working directory, run ID, temporary
directory and both XDG paths. It wrote a private artifact and the
supervisor accepted the result. No other live transport or Traj ingestion
was exercised. The finite checks do not prove OS isolation or termination
of a real process.
