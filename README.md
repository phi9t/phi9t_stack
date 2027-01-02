# phi9t_stack

Shared engineering skills for coding agents. Start with [`$phi9t`](skills/phi9t/SKILL.md).

## Install

Use a versioned bundle from [Releases](https://github.com/phi9t/phi9t_stack/releases), or install from source with uv:

```sh
uv sync --locked
uv run --locked python scripts/stack.py install --target "$HOME/.agents"
uv run --locked python scripts/stack.py verify --target "$HOME/.agents"
```

In an unpacked bundle, use `python scripts/stack.py install --target "$HOME/.agents"` with the admitted Insula's managed Python.

Restart the agent to discover the skills. Automata is maintained [separately](https://github.com/phi9t/automata).
