# Prove the safety assumption

Name the fact that must be true for this change to be safe. Examples: a callback
cannot outlive its owner, all wire-format consumers accept the new representation,
a dependency interprets a flag as expected, or a rejected input writes nothing.

Trace indirect consumers, persisted data, lifecycle order, pinned dependency
implementations and failure cleanup. Grep finds direct references; it cannot
establish the whole contract. Run the smallest real caller or dependency probe
that could disprove the fact. Compare expected and observed output and effects.

When an output becomes the caller's next input, follow it for a second
operation. For pagination, feed the returned cursor into the next call.
For a retry, reuse the actual operation identity. Check that the caller
can finish, advance, or act on a reported failure. Two successful exits can
still leave the caller stuck in the same state.

Bind evidence to the candidate and dependency version. Check a meaningful bad
case as well as the valid path where rejection matters. Report exactly which
boundary remains untested. A hypothetical concern is a research question until
source or execution shows a concrete consequence.
