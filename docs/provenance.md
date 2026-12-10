# Provenance

The core packages were rewritten for this repository. Their methods draw on
prior engineering practice, Lauren Tan's public engineering essays and the
pstack source. The separately vendored `phi9t-pstack` package ships a pinned
selection of the upstream skills with the local patches described below.

- Vendored upstream pstack: `dc596cc050ee187d0a3d67360e764e4c8238f543`, version
  0.15.51, https://github.com/cursor/plugins/tree/dc596cc050ee187d0a3d67360e764e4c8238f543/pstack
- Vendored upstream Pocock subset: `3e16bfae7f8810fc16e49adce5e7fe0773c79762`,
  version 1.3.2, https://github.com/mattpocock/skills/tree/3e16bfae7f8810fc16e49adce5e7fe0773c79762

Upstream pstack and Matt Pocock's skills are MIT licensed. The relevant pstack
notice is retained below and each vendored package keeps its upstream `LICENSE`.

## Vendored skill trees

`phi9t-pstack` (poteto-mode, its sibling skills, formal-verification/statechart
tools, principles, and the poteto-agent definition) and `phi9t-pocock` (a curated
high-agency subset of Matt Pocock's `engineering` and `productivity` skills:
Wayfinder, spec/ticket/implement task graphs, domain/codebase vocabulary,
grilling, handoff and writing-for-agents) carry unmodified upstream bytes at the
commits pinned in `vendor.json`, apart from the listed patches and explicit
path excludes (such as `statechart/scripts/test`).

`scripts/vendor.py upstream-check` queries upstream HEAD commits on demand;
`scripts/vendor.py refresh <vendor>` performs a sparse shallow clone and atomic
sync; `scripts/vendor.py sync <vendor> <checkout>` imports a local checkout and
records file hashes, commit and version; `scripts/vendor.py check` runs in
`./scripts/verify.sh` offline and refuses edited vendored files.

Cursor-only or media-rendering `pstack` skills (`setup-pstack`, `poteto-help`,
`make-bot-ui`, `ketchup-video`) are omitted. Redundant or ceremony-heavy Pocock
skills (`ask-matt`, `code-review`, `diagnosing-bugs`, `grill-me`,
`grill-with-docs`, `improve-codebase-architecture`, `pr`, `prototype`,
`research`, `retro`, `tdd`, `teach`, `to-questionnaire`, `triage`, `wait-what`,
`wizard`) and the frozen `misc`, `deprecated` and `in-progress` buckets are not
vendored; `tdd` and `teach` come from `pstack` so each skill name appears once.
The two package routers belong to phi9t. Two pstack measurement leaves use the
local [comparison guide](../skills/phi9t-benchmark/references/comparisons.md)
for matched runs, run order and interpreting thresholds. Recorded patches point the Pocock
planning and implementation leaves to the [runtime adapter](../skills/phi9t/references/pocock-planning.md)
on direct entry. The handoff patch uses the same adapter to select a location
the next session can access.

## Upstream pstack notice

MIT License

Copyright (c) 2026 Lauren Tan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
