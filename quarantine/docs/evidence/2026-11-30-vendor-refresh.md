# November 30 vendor refresh

The fetched default branches supplied pstack 0.15.50 at
`eb55343ae3a4756eb49fee9367d1e870992414b4` and Pocock 1.3.2 at
`fe3b143d813e0d9f0b22531e4e4c5f239745d643`. Both were imported through
`scripts/vendor.py sync` using the existing selection plus pstack's new
`reframe` skill. The pstack directory-link patch still applies.

On macOS, `scripts/stack.py verify` checked all 205 managed files in a new
project installation. A separate comparison matched 91 pstack and 76 Pocock
files, including licenses, against the selected upstream bytes and executable
bits after applying the recorded patch. Each package's top-level router belongs
to phi9t and is counted separately from those upstream files.

A fresh Codex app-server discovered both project routers and the nested
`reframe` and `implement` entrypoints at their installed paths. In a read-only
handoff exercise, the updated Pocock `implement` method directed the worker
to commit the implementation, run code review, and commit review fixes on top.
The trial covered discovery for `reframe` and the changed review order for
`implement`. The scratch installation and trial output are in
`/tmp/phi9t-vendor.4Ctvok` on the Mac.
