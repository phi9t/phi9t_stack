# Phi9t explanation and pstack routing trial

On macOS, the package installer installed the changed skills into a scratch
project's `.agents` directory. Package verification passed. Codex CLI 0.172.0
found `phi9t`, `phi9t-explain`, and `phi9t-pstack` in that directory through
app-server `skills/list`.

A fresh read-only thread received only `phi9t` as an attached skill. The prompt
asked for an explanation of the Workbench worker incident for a new maintainer.
The command trace shows the thread reading the project's
`phi9t-explain/SKILL.md`, `phi9t-pstack/SKILL.md`, and the pstack
`poteto-mode/SKILL.md`.

The answer led with holding off on retry. It traced how the second app-server
reported an interruption while the original server was still running the
worker. It preserved the operator's check before reconciliation and the
verification gate before the next task could start. The answer stayed within
the requested 180 words.

The read-only turn completed and was read back through app-server. Thread
`01a22ac1-0849-7483-aaa7-f8e6676b52b5` contains turn
`01a22ac1-09d8-7153-aa98-d0af611ae6da`. The local recipe and readback are in
`/tmp/phi9t-explain-trial.wHPRvr`. This trial covers one explanation and its
routing in Codex.
