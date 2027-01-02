# Local tools and runtime adapters

Discover and enter the task's [Insula](architecture.md#2-insula-execution)
before running engineering commands or using file-edit tools. Use the runtime
adapter only when needed: [Codex](codex.md) or
[TRAE CLI](traecli.md) for existing clients. Use the packaged [job.py](../scripts/job.py)
for work that outlives a tool call and [probe.py](../scripts/probe.py) for file
checks, searches and bounded reads. Run the linked script with the managed
Python interpreter. In the target project, set `skill_dir` to the directory
containing the [router](../SKILL.md) and `job_id` to a name unique to this logical run.
Reuse that ID when reconnecting. For a Python project:

```sh
python "$skill_dir/scripts/job.py" run "$job_id" -- python -m unittest discover
python "$skill_dir/scripts/job.py" wait "$job_id"
python "$skill_dir/scripts/probe.py" read README.md --lines 1:40
```

Follow a read's `next_line` until null. If a line exceeds the byte limit,
the error gives its line number and `required_bytes` for a larger read.
An absent file or empty search exits successfully. The optional
[guard.py](../scripts/guard.py) pre-execution hook checks default-branch pushes,
raw-address SSH and sleep polling.
