# Runtime tools

Use the current session's authorized tools in the admitted
[Insula](architecture.md#2-insula-execution). Prefer native coordination,
managed workspaces and file operations. Discover actual CLI capabilities,
model choices and skill roots; do not invent flags, switch models or change
permissions. Install complete skill packages only into discovered roots and
verify discovery in a fresh session. Package integrity alone does not prove
host discovery.

Use [job.py](../scripts/job.py) for work that outlives a tool call and
[probe.py](../scripts/probe.py) for bounded reads and searches; use the managed
Python interpreter. Set `skill_dir` to the installed [router](../SKILL.md)'s
directory and reuse the logical job ID when reconnecting:

```sh
python "$skill_dir/scripts/job.py" run "$job_id" -- python -m unittest discover
python "$skill_dir/scripts/job.py" wait "$job_id"
python "$skill_dir/scripts/probe.py" read README.md --lines 1:40
```

Follow `next_line` until null; an oversized line reports its required byte
budget. Absent files and empty searches are successful observations, not errors.
[guard.py](../scripts/guard.py) provides optional pre-execution checks.
