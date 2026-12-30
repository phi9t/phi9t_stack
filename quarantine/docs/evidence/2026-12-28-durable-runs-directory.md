# Durable runner follows the instance's configured runs directory

On macOS ARM64, based on rc.10 main at `9c6bfda5`, the public CLI rejected a valid durable state under a renamed, explicitly configured runs directory. The new regression failed on the original revision and passed after using the same resolved runs-root convention as run inspection.

- `python -m unittest tests.test_durable tests.test_agents tests.test_protocol -v`: 31/31 passed.
- Ruff format/lint and scoped ty check passed.
- A separate isolated instance using the actual installed rc.10 embedded Temporal binary initialized a SQLite state and verified it under the configured alternate records directory. The default-named sibling was refused before any state was created.
- The existing tests refused outside and redirected paths. No model or remote provider was contacted; this was an actual local engine state check, not a live agent turn or Linux qualification.

The skill release archive is intentionally an installer bundle, not a complete portable Automata runtime. Keep the full pinned source, engine binary, and instance configuration separate from skill-bundle qualification. STACK-001 remains open for Linux and real worker execution.
