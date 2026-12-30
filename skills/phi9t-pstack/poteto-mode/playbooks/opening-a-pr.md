### Opening a PR

Invoke only when the caller authorizes opening a PR. Use the owning repository’s workspace and review policy; keep unrelated work out, preserve draft-only or local-only requests, and verify the exact candidate.

Title: `type(scope): subject`, naming a real symbol when one carries the change. Body: a one-minute briefing under 40 lines with these `##` headings in order, dropping empty ones: `## Why`, `## What changed`, `## Scope`, `## Tradeoffs` (only rejected alternatives a reviewer would otherwise ask about), `## Blast Radius`, `## Verification`.

Stack follow-ups by base branch. Use the requested draft or ready-for-review status; if the caller requests local-only work, do not open a PR. Opening a PR does not start a babysit.
