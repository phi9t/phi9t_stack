"""Supervised worker discovery, delegation, handoff validation, and run inspection."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import agents, protocol, tasks
from .blobstore import _absolute_root, _store_directory
from .cohort import _PROVIDERS, _VERIFICATION, _print_table, _restricted_boundaries
from .runtime import (
    LEGACY_BOUNDARY,
    SCRIPT_DIR,
    Runtime,
    _atomic_write,
    _base_env,
    _checked_child,
    _jj_exe,
    _load_runtime_config,
    _sanitize_text,
    _utc_now,
)


class UnsupportedWorkerLauncher(ValueError):
    """An env-based Python shim requires a declared managed runtime."""


def _worker_launcher(executable: str) -> list[str]:
    """Keep Python worker shims on the runtime that started Automata."""
    try:
        with open(executable, "rb") as stream:
            shebang = stream.readline(128).strip()
    except OSError:
        return [executable]
    parts = shebang[2:].split() if shebang.startswith(b"#!") else []
    if parts == [b"/usr/bin/env", b"python3"]:
        return [sys.executable, executable]
    if parts[:1] == [b"/usr/bin/env"] and any(
        re.fullmatch(rb"python(?:[0-9]+(?:\.[0-9]+)*)?", part) for part in parts[1:]
    ):
        raise UnsupportedWorkerLauncher(
            "unsupported Python worker launcher; install the managed env-python3 shim"
        )
    return [executable]


def _find_executable(
    executable: str,
    *,
    which_fn: Callable[[str], str | None] | None = None,
) -> str | None:
    if Path(executable).is_absolute():
        return executable if os.access(executable, os.X_OK) else None
    return (which_fn or shutil.which)(executable)


def _probe_status_command(
    exe: str,
    args: tuple[str, ...],
    known_workers: set[str],
    *,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> tuple[dict[str, tuple[str, str]], tuple[str, str]]:
    reported: dict[str, tuple[str, str]] = {}
    fallback = ("-", "unavailable")
    runner = run_fn or subprocess.run
    try:
        proc = runner(
            [*_worker_launcher(exe), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
    except UnsupportedWorkerLauncher:
        return {}, ("-", "unsupported_launcher")
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return {}, fallback
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1] in known_workers:
                reported[parts[1]] = (parts[0], parts[-1])
    return reported, fallback


def _discover_workers(
    profiles: Mapping[str, agents.AgentProfile],
    *,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[dict[str, Any]]:
    status_cache: dict[
        tuple[str, tuple[str, ...]], tuple[dict[str, tuple[str, str]], tuple[str, str]]
    ] = {}
    known_status_keys = {
        prof.status_key
        for prof in profiles.values()
        if prof.discovery.mode == "status_command"
    }
    workers: list[dict[str, Any]] = []
    for name in sorted(profiles):
        prof = profiles[name]
        exe = _find_executable(prof.executable, which_fn=which_fn)
        if prof.discovery.mode == "executable":
            if not exe:
                status = "missing"
            else:
                try:
                    _worker_launcher(exe)
                    status = "live"
                except UnsupportedWorkerLauncher:
                    status = "unsupported_launcher"
            workers.append(
                {
                    "worker": name,
                    "backend": prof.backend_name or prof.transport,
                    "transport": prof.transport,
                    "discovery_mode": prof.discovery.mode,
                    "model": prof.default_model,
                    "status": status,
                    "path": exe or "",
                }
            )
            continue

        if not exe:
            model, status = "-", f"missing_{prof.transport}"
        else:
            key = (exe, prof.discovery.args)
            if key not in status_cache:
                status_cache[key] = _probe_status_command(
                    exe, prof.discovery.args, known_status_keys, run_fn=run_fn
                )
            reported, fallback = status_cache[key]
            model, status = reported.get(prof.status_key, fallback)
        workers.append(
            {
                "worker": name,
                "backend": prof.backend_name or prof.transport,
                "transport": prof.transport,
                "discovery_mode": prof.discovery.mode,
                "model": model,
                "status": status,
                "path": exe or "",
            }
        )
    return workers


def _append_ledger(runs_dir: Path, event: dict[str, Any]) -> None:
    runs_dir.mkdir(parents=True, exist_ok=True)
    ledger = runs_dir / "ledger.jsonl"
    line = json.dumps(event, sort_keys=True) + "\n"
    fd = os.open(
        str(ledger), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()


def _extract_final_output(stdout_text: str) -> str:
    """Extract the final worker message from codex exec output when markers exist."""
    text = stdout_text.strip()
    if not text:
        return ""
    marker = re.findall(r"(?:^|\n)codex\n", text)
    if marker:
        idx = text.rfind("\ncodex\n")
        body = text[idx + len("\ncodex\n") :] if idx != -1 else text[len("codex\n") :]
        body = re.sub(r"\ntokens used\n[0-9,]+\s*$", "", body).strip()
        return body
    return text


def _resolve_worker_executable(
    profile: agents.AgentProfile,
    *,
    which_fn: Callable[[str], str | None] | None = None,
) -> tuple[list[str] | None, str | None]:
    exe = _find_executable(profile.executable, which_fn=which_fn)
    if not exe:
        return None, f"{profile.executable} not found on PATH"
    try:
        return _worker_launcher(exe), None
    except UnsupportedWorkerLauncher as exc:
        return None, str(exc)


def _live_status_model(
    profile: agents.AgentProfile,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str | None:
    if not profile.requires_live_model:
        return None
    rows = _discover_workers(
        {profile.worker: profile}, which_fn=which_fn, run_fn=run_fn
    )
    return next(
        (
            w["model"]
            for w in rows
            if w["worker"] == profile.worker and w["status"] == "live"
        ),
        None,
    )


def _build_worker_cmd(
    profile: agents.AgentProfile,
    prompt: str,
    model: str | None = None,
    *,
    launch: agents.ResolvedLaunch | None = None,
    run_dir: Path | None = None,
    estate_root: Path | None = None,
    worker_env: dict[str, str] | None = None,
    bundle: agents.MaterializedBundle | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> tuple[list[str] | None, str | None, str | None]:
    launcher, err = _resolve_worker_executable(profile, which_fn=which_fn)
    if err is not None or launcher is None:
        return None, None, err

    effective_launch = launch
    if effective_launch is None:
        live_model = _live_status_model(profile, which_fn=which_fn, run_fn=run_fn)
        effective_launch, err = agents.resolve_launch(
            agents.ExecutionRequest(
                worker=profile.worker,
                scope="ad-hoc",
                prompt=prompt,
                model=model,
            ),
            profile=profile,
            live_model=live_model,
            requested_boundaries=(),
        )
        if err is not None or effective_launch is None:
            return None, None, err or "worker launch refused"

    cmd = [
        *launcher,
        *effective_launch.exec_args,
        *agents.build_codex_exec_args(
            effective_launch,
            prompt=prompt,
            run_dir=run_dir,
            estate_root=estate_root,
            worker_env=worker_env,
            bundle=bundle,
        ),
    ]
    return cmd, effective_launch.model, None


def _write_receipt_artifacts(run_dir: Path, receipt: dict[str, Any]) -> None:
    _atomic_write(run_dir / "receipt.json", json.dumps(receipt, indent=2) + "\n")
    _atomic_write(
        run_dir / "summary.md",
        f"# Run {receipt['run_id']}\n\n"
        f"- **Worker:** `{receipt['worker']}` (`{receipt.get('model')}`)\n"
        f"- **Scope:** `{receipt['scope']}`\n"
        f"- **Verdict:** `{receipt['verdict']}` (exit `{receipt['exit_code']}`, `{receipt['duration_s']}s`)\n"
        f"- **Leak flags:** `{', '.join(receipt['leak_flags']) or 'none'}`\n\n"
        f"{receipt['sanitized_summary']}\n",
    )


_ESTATE_CHILDREN = ("tmp", "cache", "state", "artifacts")


def _pin_estate(root: Path, stack: ExitStack) -> dict[Path, int]:
    # Open handles keep deleted directory identities from being recycled.
    handles = {}
    for path in (root, *(root / name for name in _ESTATE_CHILDREN)):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        handles[path] = fd
    return handles


def _estate_intact(handles: dict[Path, int]) -> bool:
    try:
        for path, fd in handles.items():
            current = path.lstat()
            if (
                not os.path.samestat(current, os.fstat(fd))
                or stat.S_IMODE(current.st_mode) != 0o700
            ):
                return False
    except OSError:
        return False
    return True


def _worker_estate(
    run_dir: Path, *, env_grants: frozenset[str] = frozenset()
) -> tuple[Path, dict[str, str], dict[str, str]]:
    root = run_dir / "estate"
    root.mkdir(mode=0o700)
    for name in _ESTATE_CHILDREN:
        (root / name).mkdir(mode=0o700)
    # The authorized wrapper selects its own identity and credential home.
    keys = (
        "HOME",
        "PATH",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "SSH_AUTH_SOCK",
        "KRB5CCNAME",
        "JJ_CONFIG",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "AUTOMATA_INSTANCE_ROOT",
        "AUTOMATA_AGENTS_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
    )
    excluded = set(agents.excluded_env_keys(env_grants))
    env = {k: os.environ[k] for k in keys if k in os.environ and k not in excluded}
    env.update(
        AUTOMATA_RUN_ID=run_dir.name,
        AUTOMATA_ESTATE_ROOT=str(root),
        PWD=str(root),
        TMPDIR=str(root / "tmp"),
        TEMP=str(root / "tmp"),
        TMP=str(root / "tmp"),
        XDG_CACHE_HOME=str(root / "cache"),
        XDG_STATE_HOME=str(root / "state"),
        TZ=env.get("TZ", "UTC"),
        LC_ALL=env.get("LC_ALL", "C.UTF-8"),
        NO_COLOR="1",
        GIT_TERMINAL_PROMPT="0",
    )
    trace = {"estate": "estate"}
    for field, key in (
        ("thread", "CODEX_THREAD_ID"),
        ("call", "CODEX_TOOL_CALL_ID"),
        ("parent_run", "AUTOMATA_RUN_ID"),
    ):
        if value := os.environ.get(key):
            trace[field + "_sha256"] = hashlib.sha256(value.encode()).hexdigest()
    return root, env, trace


def _run_supervised_delegation(
    cfg: Runtime,
    worker: str,
    prompt: str,
    scope: str,
    timeout: int = 300,
    model: str | None = None,
    verify_cmd: str | None = None,
    prompt_builder: Callable[[Path], str] | None = None,
    accept_result: Callable[[Path, dict[str, Any]], None] | None = None,
    task: tasks.Attempt | None = None,
    grants: set[str] | None = None,
    caller_run_id: str | None = None,
    effort: str | None = None,
    sandbox: str | None = None,
    workdir: Path | None = None,
    add_dirs: tuple[Path, ...] = (),
    output_schema: Path | None = None,
    env_grants: frozenset[str] = frozenset(),
    *,
    append_ledger_fn: Callable[[Path, dict[str, Any]], None] | None = None,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    ledger_writer = append_ledger_fn or _append_ledger
    scope, scope_flags = _sanitize_text(scope)

    def refusal(message: str) -> dict[str, Any]:
        return {
            "schema": "automata.delegation/v1",
            "ok": False,
            "verdict": "refused",
            "worker": _sanitize_text(worker)[0],
            "scope": scope,
            "error": message,
        }

    try:
        cfg.require_worker(worker, grants=grants)
        profile = cfg.agent_profiles[worker]
    except (protocol.ProtocolError, KeyError) as exc:
        msg = (
            exc.message
            if isinstance(exc, protocol.ProtocolError)
            else "unauthorized worker"
        )
        return refusal(msg)

    launcher, err = _resolve_worker_executable(profile, which_fn=which_fn)
    if err is not None or launcher is None:
        return refusal(err or "worker command unavailable")

    live_model = _live_status_model(profile, which_fn=which_fn, run_fn=run_fn)
    request = agents.ExecutionRequest(
        worker=worker,
        scope=scope,
        prompt=prompt,
        model=model,
        effort=effort,
        sandbox=sandbox,
        workdir=workdir,
        add_dirs=add_dirs,
        output_schema=output_schema,
        grants=env_grants,
        timeout=timeout,
        verify_cmd=verify_cmd,
    )
    oss_roots: tuple[Path, ...] = ()
    if profile.transport == agents.NATIVE_CODEX:
        try:
            oss_roots = agents.native_sources(
                profile,
                request,
                manifest=cfg.inventory[0],
                task_repo=task.task["repo"] if task else None,
                work=cfg.config.work_dir,
                jj=_jj_exe(),
            )
        except protocol.ProtocolError as exc:
            return refusal(exc.message)
    launch, err = agents.resolve_launch(
        request,
        profile=profile,
        live_model=live_model,
        requested_boundaries=grants if grants is not None else cfg.allowed,
        repos_root=cfg.config.repos_root,
    )
    if err is not None or launch is None:
        return refusal(err or "worker launch refused")
    launch = replace(launch, oss_roots=oss_roots)

    runs_dir = cfg.config.runs_dir
    if caller_run_id is not None and not re.fullmatch(
        r"dispatch-[0-9a-f]{32}", caller_run_id
    ):
        return refusal("expected dispatch- followed by 32 lowercase hexadecimal digits")
    run_id = (
        caller_run_id
        or f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{worker}-{uuid.uuid4().hex[:6]}"
    )
    run_dir = _checked_child(runs_dir, run_id, "run_id")
    effective_prompt = prompt_builder(run_dir) if prompt_builder is not None else prompt
    if launch.prompt_text:
        effective_prompt = f"{launch.prompt_text}\n\n{effective_prompt}"

    # The directory is the reservation. A dropped caller may inspect its own
    # key, but no caller may start another process under an existing identity.
    try:
        run_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    except FileExistsError:
        if caller_run_id is None:
            raise
        return {
            **refusal("run already reserved; inspect the original attempt"),
            "run_id": run_id,
        }
    run_identity = run_dir.lstat()
    root, worker_env, trace = _worker_estate(run_dir, env_grants=launch.grants)
    bundle = agents.materialize_agent_bundle(launch, run_dir)
    if (
        bundle is not None
        and bundle.codex_home_dir is not None
        and launch.codex_home_env
    ):
        worker_env[launch.codex_home_env] = str(bundle.codex_home_dir)
    cmd, resolved_model, err = _build_worker_cmd(
        profile,
        effective_prompt,
        model=launch.model,
        launch=launch,
        run_dir=run_dir,
        estate_root=root,
        worker_env=worker_env,
        bundle=bundle,
        which_fn=which_fn,
        run_fn=run_fn,
    )
    if err is not None or cmd is None:
        return refusal(err or "worker command unavailable")
    if cmd[0] == sys.executable:
        trace["launcher_mode"] = "managed_python"
        trace["launcher_python_version"] = ".".join(map(str, sys.version_info[:3]))
    else:
        trace["launcher_mode"] = "executable"
    resolved_model, model_flags = _sanitize_text(resolved_model or "default")

    policy_meta: dict[str, Any] = {
        "agent": worker,
        "backend": launch.backend_name or launch.transport,
        "sandbox": launch.sandbox,
        "effort": launch.effort,
        "grants": sorted(launch.grants),
        "hermetic": launch.hermetic.as_dict(),
        "skills": [s.name for s in launch.skills],
        "context_files": [c.name for c in launch.context_files],
        "agent_digest": launch.agent_digest or launch.profile_sha256,
    }
    if launch.profile_sha256 is not None:
        policy_meta["profile_sha256"] = launch.profile_sha256

    started_at = _utc_now()
    prompt_sanitized, prompt_flags = _sanitize_text(effective_prompt)
    run_meta = {
        "schema": "automata.run/v1",
        "run_id": run_id,
        **trace,
        "worker": worker,
        "model": resolved_model,
        **policy_meta,
        "scope": scope,
        "status": "running",
        "started_at": started_at,
        "timeout_s": timeout,
        "prompt_leak_flags": prompt_flags,
        "prompt_preview": prompt_sanitized[:240],
    }
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2) + "\n")
    ledger_writer(
        runs_dir,
        {
            "event": "started",
            "run_id": run_id,
            **trace,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "at": started_at,
        },
    )

    with ExitStack() as stack:
        handles = _pin_estate(root, stack)
        if task is not None:
            inputs = {k: json.loads(data) for k, data in task.inputs.items()}
            _atomic_write(root / "artifacts/inputs.json", tasks.encode(inputs))
        t0 = time.monotonic()
        timed_out = False
        raw_out = ""
        raw_err = ""
        exit_code = -1
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                cwd=root,
                env=worker_env,
                umask=0o077,
                start_new_session=True,
            )
            try:
                raw_out, raw_err = proc.communicate(timeout=timeout)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        pass
                    try:
                        raw_out, raw_err = proc.communicate(timeout=5)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                exit_code = 124
        except OSError:
            raw_err = "worker launch failed"

        duration_s = round(time.monotonic() - t0, 2)
        if not os.path.samestat(run_identity, run_dir.lstat()):
            raise protocol.ContainmentError("run_id", "run directory was replaced")
        _atomic_write(run_dir / "raw.out", raw_out, mode=0o600)
        _atomic_write(run_dir / "raw.err", raw_err, mode=0o600)

        sanitized, leak_flags = _sanitize_text(raw_out)
        last_message = agents.read_last_message(run_dir)
        if last_message is not None:
            sanitized_summary, msg_flags = _sanitize_text(last_message)
            leak_flags.extend(msg_flags)
        else:
            sanitized_summary = _extract_final_output(sanitized)
        leak_flags.extend(scope_flags + model_flags)
        verify_exit: int | None = None
        verify_output = ""
        session = agents.codex_session(raw_err)
        matched = agents.session_agrees(launch, session)
        if session is not None:
            policy_meta["native_session"] = {
                key: _sanitize_text(value)[0] for key, value in session.items()
            }
        if (
            verify_cmd
            and matched
            and not timed_out
            and exit_code == 0
            and _estate_intact(handles)
        ):
            try:
                vp = subprocess.run(
                    verify_cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=120,
                    env=_base_env(),
                )
                verify_exit = vp.returncode
                sanitized, vflags = _sanitize_text(
                    (vp.stdout + "\n" + vp.stderr).strip()
                )
                verify_output = sanitized[:1000]
                leak_flags.extend(vflags)
            except (subprocess.TimeoutExpired, OSError):
                verify_exit = 124
                verify_output = "verifier did not complete"

        intact = _estate_intact(handles)

    if not intact:
        verdict = "estate_invalid"
        sanitized_summary = "Worker Estate changed during execution"
    elif timed_out:
        verdict = "timeout"
    elif exit_code != 0:
        verdict = "failed"
    elif not matched:
        verdict = "verify_failed"
        sanitized_summary = "Missing or mismatched native CLI session configuration"
    elif verify_exit is not None and verify_exit != 0:
        verdict = "verify_failed"
    else:
        verdict = "ok"

    finished_at = _utc_now()
    receipt: dict[str, Any] = {
        "schema": "automata.delegation/v1",
        "run_id": run_id,
        **trace,
        "worker": worker,
        "model": resolved_model,
        **policy_meta,
        "scope": scope,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_s": duration_s,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "verify_exit": verify_exit,
        "verify_output": verify_output,
        "verdict": verdict,
        "ok": verdict == "ok",
        "leak_flags": sorted(set(leak_flags)),
        "run_dir": str(run_dir),
        "sanitized_summary": sanitized_summary,
    }
    if accept_result is not None and intact:
        try:
            accept_result(run_dir, receipt)
        except (OSError, ValueError, RecursionError):
            receipt["error"] = "invalid delegated result"
            receipt["sanitized_summary"] = "Rejected worker response"
        if receipt.get("error"):
            # Do not retain an unverified handoff. Unlinking never follows a final symlink.
            try:
                (run_dir / "delegated_result.json").unlink(missing_ok=True)
            except OSError:
                pass
        if receipt.get("error") or receipt.get("inner_exit_code") != 0:
            if verdict == "ok":
                verdict = "failed"
            receipt.update(ok=False, verdict=verdict)
    if task is not None:
        task.capture(run_dir, receipt)
    _write_receipt_artifacts(run_dir, receipt)
    run_meta["status"] = verdict
    run_meta["finished_at"] = finished_at
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2) + "\n")
    ledger_writer(
        runs_dir,
        {
            "event": "finished",
            "run_id": run_id,
            **trace,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "verdict": verdict,
            "exit_code": exit_code,
            "inner_exit_code": receipt.get("inner_exit_code"),
            "duration_s": duration_s,
            "leak_flags": receipt["leak_flags"],
            "at": finished_at,
        },
    )
    return receipt


_RESULT_LIMIT = 16 * 1024 * 1024


def _require(condition: object) -> None:
    if not condition:
        raise ValueError("invalid worker response")


def _read_handoff(run_dir: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    path = run_dir / "delegated_result.json"
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= _RESULT_LIMIT)
        raw = stream.read(info.st_size + 1)
        _require(len(raw) == info.st_size == os.fstat(fd).st_size)
    flags = set(receipt["leak_flags"])

    def sanitize(value: Any) -> Any:
        if isinstance(value, dict):
            return {sanitize(k): sanitize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if isinstance(value, str):
            cleaned, found = _sanitize_text(value)
            flags.update(found)
            return cleaned
        return value

    data = sanitize(json.loads(raw.decode("utf-8")))
    receipt["leak_flags"] = sorted(flags)
    _require(isinstance(data, dict))
    return data


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(s, str) for s in value)


def _project(row: dict[str, Any], *fields: str) -> dict[str, Any]:
    return {key: row[key] for key in fields if key in row}


def _repo_result(row: dict[str, Any], subcmd: str) -> dict[str, Any]:
    common = ("name", "boundary", "group", "ok")
    _require(type(row.get("ok")) is bool)
    _require("group" not in row or isinstance(row["group"], str))
    if subcmd == "exec":
        _require(
            type(row.get("exit_code")) is int and row["ok"] == (row["exit_code"] == 0)
        )
        _require(
            isinstance(row.get("stdout"), str) and isinstance(row.get("stderr"), str)
        )
        return _project(row, *common, "exit_code", "stdout", "stderr")
    _require(isinstance(row.get("group"), str) and _strings(row.get("errors", [])))
    if subcmd in ("audit", "status"):
        checks = row.get("checks")
        if not isinstance(checks, dict):
            raise ValueError("missing checks")
        _require(
            type(checks.get("colocated")) is bool
            and type(checks.get("jj_clean")) is bool
            and isinstance(checks.get("bookmark_state"), str)
            and "head" in checks
            and (checks["head"] is None or isinstance(checks["head"], str))
        )
        _require(isinstance(row.get("default_bookmark", ""), str))
        result = _project(row, *common, "default_bookmark", "errors")
        flags = (
            "exists",
            "jj_dir",
            "git_dir",
            "git_is_file",
            "colocated",
            "jj_clean",
            "local_ok",
            "bookmark_tracked",
            f"ssh_ok_for_{LEGACY_BOUNDARY}",
        )
        text_fields = ("bookmark_state", "origin_scheme", "origin_host")
        _require(all(type(checks[key]) is bool for key in flags if key in checks))
        _require(
            all(isinstance(checks[key], str) for key in text_fields if key in checks)
        )
        _require(type(checks.get("linked_worktrees", 0)) is int)
        _require(
            checks.get("remote_head") is None or isinstance(checks["remote_head"], str)
        )
        result["checks"] = _project(
            checks, *flags, *text_fields, "linked_worktrees", "head", "remote_head"
        )
        return result
    _require(
        isinstance(row.get("action"), str) and isinstance(row.get("error", ""), str)
    )
    _require("local_ok" not in row or type(row["local_ok"]) is bool)
    details = ("head", "remote_head", "bookmark_state", "origin_scheme", "origin_host")
    for key in details:
        _require(row.get(key) is None or isinstance(row[key], str))
    return _project(row, *common, "action", "error", "errors", "local_ok", *details)


def _validate_provider_rows(
    rows: list[dict[str, Any]],
    cfg: Runtime,
    worker: str,
    verify: bool,
    name: str | None,
    probe: str | None,
) -> bool:
    expected = {
        (r.name, r.boundary) for r in cfg.config.providers if not name or r.name == name
    }
    actual = {(row["name"], row.get("boundary")) for row in rows}
    _require(expected <= actual)
    if name:
        _require(len(rows) == 1 and rows[0]["name"] == name)
    if actual != expected:
        if cfg.override is None or len(actual - expected) != 1:
            raise ValueError("unexpected provider")
        _require(next(iter(actual - expected))[1] == cfg.override.boundary)
    elif cfg.override and not name:
        _require(any(b == cfg.override.boundary for _, b in actual))
    passed = True
    probed = 0
    for index, row in enumerate(rows):
        _require(row.get("boundary") != "all")
        loaded = None
        if protocol.boundary_allowed(row["boundary"], cfg.allowed):
            loaded = cfg.catalog.providers.get(row["name"])
            _require(loaded is not None and loaded.boundary == row["boundary"])
        if not verify:
            _require(row.get("status") == "loaded")
            _require(
                type(row.get("manifest_count")) is int and row["manifest_count"] >= 0
            )
            for key in ("profiles", "blobstores", "authorized_workers"):
                _require(_strings(row.get(key)))
                for identifier in row[key]:
                    protocol.validate_identifier(identifier)
            _require(
                not row["authorized_workers"] or worker in row["authorized_workers"]
            )
            rows[index] = _project(
                row,
                "name",
                "boundary",
                "status",
                "manifest_count",
                "profiles",
                "blobstores",
                "authorized_workers",
            )
            continue
        checks = row.get("checks")
        if not isinstance(checks, list) or not checks:
            raise ValueError("missing checks")
        statuses = {}
        for check in checks:
            _require(isinstance(check, dict) and isinstance(check.get("name"), str))
            _require(check["name"] and check["name"] not in statuses)
            for key in ("code", "detail"):
                _require(key not in check or isinstance(check[key], str))
            _require(check.get("status") in ("pass", "fail", "skipped"))
            statuses[check["name"]] = check["status"]
        required = {"provider", "manifest", "collisions", "profiles", "worker"}
        _require(required <= statuses.keys())
        adapters = {key for key in statuses if key.startswith("adapter.")}
        for adapter in adapters:
            protocol.validate_identifier(
                adapter.removeprefix("adapter."), "blobstore.name"
            )
        _require(adapters or "adapter" in statuses)
        if loaded is not None:
            _require(adapters == {f"adapter.{key}" for key in loaded.spec.blobstores})
        success = "fail" not in statuses.values()
        _require(row.get("status") == ("verified" if success else "failed"))
        if success:
            _require(
                all(
                    statuses[k] == "pass"
                    for k in ("provider", "collisions", "worker", *adapters)
                )
            )
        if statuses.get("blobstore_probe") == "pass":
            _require(probe is not None and statuses.get(f"adapter.{probe}") == "pass")
            probed += 1
        rows[index] = _project(row, "name", "boundary", "status")
        rows[index]["checks"] = [
            _project(check, "name", "status", "code", "detail") for check in checks
        ]
        passed &= success
    if verify and passed:
        _require(probed == int(probe is not None))
    return passed


def _validate_response(
    data: dict[str, Any],
    *,
    cfg: Runtime,
    worker: str,
    subcmd: str,
    schema: str,
    boundary: str,
    group: str | None,
    names: list[str] | None,
    provider_name: str | None,
    probe: str | None,
    inner: int,
) -> None:
    _require(data.get("schema") == schema)
    _require(data.get("worker") == worker)
    _require("delegated_via" not in data or data["delegated_via"] == worker)
    providers = subcmd == "providers"
    field = {"providers": "providers", "doctor": "checks"}.get(subcmd, "results")
    rows = data.get(field)
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing rows")
    _require(type(data.get("count")) is int and data["count"] == len(rows))
    if subcmd == "doctor":
        _require(data.get("boundary") == boundary)
        for index, row in enumerate(rows):
            _require(
                isinstance(row, dict)
                and isinstance(row.get("check"), str)
                and type(row.get("ok")) is bool
                and isinstance(row.get("detail"), str)
            )
            rows[index] = _project(row, "check", "ok", "detail")
        passed = all(row["ok"] for row in rows)
    else:
        seen = set()
        for index, row in enumerate(rows):
            _require(isinstance(row, dict))
            _require("worker" not in row or row["worker"] == worker)
            name = protocol.validate_identifier(row.get("name"))
            _require(name not in seen)
            seen.add(name)
            protocol.validate_identifier(row.get("boundary"), "boundary")
            if not providers:
                if boundary == "all":
                    _require(row["boundary"] in _restricted_boundaries(cfg) | {"oss"})
                else:
                    _require(row["boundary"] == boundary)
                known = cfg.catalog.repos.get(name)
                if known:
                    _require(known.boundary == row["boundary"])
                    _require(not group or known.group == group)
                elif protocol.boundary_allowed(row["boundary"], cfg.allowed):
                    raise ValueError("worker returned an unknown repository")
                _require(not group or row.get("group") == group)
                rows[index] = _repo_result(row, subcmd)
        if providers:
            if "boundary" in data:
                _require(all(r["boundary"] == data["boundary"] for r in rows))
            passed = _validate_provider_rows(
                rows, cfg, worker, schema == _VERIFICATION, provider_name, probe
            )
        else:
            _require(data.get("boundary") == boundary)
            if names:
                _require(seen == set(names))
            else:
                expected = {
                    r.name
                    for r in cfg.catalog.repos.values()
                    if boundary in ("all", r.boundary)
                    and (not group or r.group == group)
                }
                _require(expected <= seen)
            passed = all(row["ok"] for row in rows)
    if schema != _PROVIDERS or "ok" in data:
        _require(data.get("ok") is passed)
    _require(inner == (0 if passed else 1))


def _delegate_byted_subcommand(
    cfg: Runtime,
    worker: str,
    subcmd: str,
    schema: str,
    boundary: str,
    group: str | None = None,
    names: list[str] | None = None,
    jobs: int = 6,
    extra_args: list[str] | None = None,
    provider_name: str | None = None,
    probe: str | None = None,
    timeout: int = 600,
    *,
    run_delegation_fn: Callable[..., dict[str, Any]] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cmd_parts = [sys.executable, str((SCRIPT_DIR / "automata.py").resolve())]
    if cfg.config_path is not None:
        cmd_parts.extend(["--config", str(cfg.config_path.absolute())])
    cmd_parts.extend(["--supervised-worker", worker])
    if cfg.manifest_override:
        cmd_parts.extend(["--manifest", str(Path(cfg.manifest_override).absolute())])
    if cfg.override:
        cmd_parts.extend(
            [
                "--provider",
                str(cfg.override.provider_manifest.absolute()),
                "--provider-boundary",
                cfg.override.boundary,
            ]
        )
    cmd_parts.extend([subcmd, "--json"])
    grants = set(cfg.allowed)
    if subcmd == "providers":
        grants.update(
            ref.boundary
            for ref in cfg.refs
            if not provider_name or ref.name == provider_name or ref is cfg.override
        )
        if schema == _VERIFICATION:
            cmd_parts.append("--verify")
        if provider_name:
            cmd_parts.extend(["--name", provider_name])
        if probe:
            cmd_parts.extend(["--probe-blobstore", probe])
    else:
        cmd_parts.extend(["--boundary", boundary])
        if boundary == "all":
            grants.update(_restricted_boundaries(cfg) or {LEGACY_BOUNDARY})
        else:
            grants.add(boundary)
    for grant in sorted(grants - {"oss", "all"}):
        cmd_parts.extend(["--allow-boundary", grant])
    if subcmd not in ("providers", "doctor"):
        cmd_parts.extend(["-j", str(jobs)])
    if group:
        cmd_parts.append(f"--group={group}")
    for name in names or ():
        cmd_parts.append(protocol.validate_identifier(name, "repo.name"))
    cmd_parts.extend(extra_args or [])
    shell_cmd = " ".join(sh_quote(p) for p in cmd_parts)

    def build_prompt(run_dir: Path) -> str:
        result_path = run_dir / "delegated_result.json"
        wrapped = (
            f"{shell_cmd} > {sh_quote(str(result_path))}; "
            'rc=$?; printf \'{"exit_code":%d}\\n\' "$rc"'
        )
        return (
            f"Supervised `--via {worker}` delegation. "
            f"Verify your own runtime identity via your shell environment "
            f"(for example `$HOME`) if needed, then execute this exact shell command "
            f"and return ONLY its final "
            f'{{"exit_code": ...}} JSON line (never print the file contents, '
            f"no extra commentary, no private URLs, no secrets):\n\n{wrapped}\n"
        )

    accepted = None

    def accept(run_dir: Path, receipt: dict[str, Any]) -> None:
        nonlocal accepted
        summary = json.loads(receipt["sanitized_summary"])
        _require(isinstance(summary, dict) and set(summary) == {"exit_code"})
        inner = summary["exit_code"]
        _require(type(inner) is int)
        receipt["inner_exit_code"] = inner
        if not receipt["ok"] or inner not in (0, 1):
            receipt["error"] = (
                "worker process failed" if not receipt["ok"] else "inner command failed"
            )
            return
        data = _read_handoff(run_dir, receipt)
        _validate_response(
            data,
            cfg=cfg,
            worker=worker,
            subcmd=subcmd,
            schema=schema,
            boundary=boundary,
            group=group,
            names=names,
            provider_name=provider_name,
            probe=probe,
            inner=inner,
        )
        _atomic_write(
            run_dir / "delegated_result.json", json.dumps(data, allow_nan=False) + "\n"
        )
        accepted = data

    runner = run_delegation_fn or _run_supervised_delegation
    receipt = runner(
        cfg=cfg,
        worker=worker,
        prompt="",
        scope=f"automata:{subcmd}:{boundary}",
        timeout=timeout,
        prompt_builder=build_prompt,
        accept_result=accept,
        grants=grants,
    )
    return accepted, receipt


def _delegation_error(receipt: dict[str, Any]) -> int:
    print(
        json.dumps(
            {
                "schema": "automata.error/v1",
                "error": "delegation_failed",
                "worker": receipt["worker"],
                "supervision_run_id": receipt.get("run_id"),
                "verdict": receipt["verdict"],
                "detail": receipt.get("error", "worker failed"),
            },
            indent=2,
        ),
        file=sys.stderr,
    )
    if receipt["verdict"] == "refused":
        return 2
    if receipt.get("exit_code") != 0 or receipt.get("timed_out"):
        return 1
    return 2 if receipt.get("inner_exit_code") == 2 else 1


def sh_quote(arg: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:=+-]+", arg):
        return arg
    return "'" + arg.replace("'", "'\"'\"'") + "'"


def cmd_agents(
    args: argparse.Namespace,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> int:
    cfg = _load_runtime_config(args)
    profiles = cfg.agent_profiles
    live_rows = {
        row["worker"]: row
        for row in _discover_workers(profiles, which_fn=which_fn, run_fn=run_fn)
    }

    def project(prof: agents.AgentProfile) -> dict[str, Any]:
        live = live_rows.get(prof.worker, {})
        return {
            "name": prof.worker,
            "focus": prof.focus,
            "backend": prof.backend_name or prof.transport,
            "provider_worker": prof.status_key,
            "default_model": prof.default_model,
            "allowed_models": list(prof.allowed_models),
            "default_effort": prof.default_effort,
            "default_sandbox": prof.default_sandbox,
            "allowed_sandboxes": list(prof.allowed_sandboxes),
            "boundaries": sorted(prof.boundaries),
            "capabilities": list(prof.capabilities),
            "repos": list(prof.repos),
            "skills": [
                {"name": s.name, "origin": s.origin, "sha256": s.sha256}
                for s in prof.skills
            ],
            "context_files": [
                {"name": c.name, "sha256": c.sha256} for c in prof.context_files
            ],
            "status": live.get("status", "unknown"),
            "live_model": live.get("model", prof.default_model),
            "agent_digest": prof.agent_digest or prof.profile_sha256,
        }

    if (
        getattr(args, "agents_action", None) == "show"
        or getattr(args, "agent_action", None) == "show"
    ):
        name = protocol.validate_identifier(args.name, "agent.name")
        if name not in profiles:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "unknown_agent",
                        "message": f"unknown agent '{name}'",
                    }
                ),
                file=sys.stderr,
            )
            return 2
        item = project(profiles[name])
        if args.json:
            print(json.dumps({"schema": "automata.agent/v1", "agent": item}, indent=2))
        else:
            print(f"{item['name']} ({item['backend']}, status={item['status']})")
            if item["focus"]:
                print(f"  focus: {item['focus']}")
            print(
                f"  model: {item['default_model']}  sandbox: {item['default_sandbox']}"
            )
            print(f"  boundaries: {', '.join(item['boundaries'])}")
            print(f"  skills: {', '.join(s['name'] for s in item['skills']) or 'none'}")
            print(f"  digest: {item['agent_digest']}")
        return 0

    selected = []
    for name in sorted(profiles):
        prof = profiles[name]
        if args.boundary and args.boundary not in prof.boundaries:
            continue
        if (
            args.repo
            and prof.repos
            and "*" not in prof.repos
            and args.repo not in prof.repos
        ):
            continue
        if args.capability and args.capability not in prof.capabilities:
            continue
        selected.append(project(prof))

    if args.json:
        print(
            json.dumps({"schema": "automata.agents/v1", "agents": selected}, indent=2)
        )
    else:
        _print_table(
            ["AGENT", "BACKEND", "MODEL", "SANDBOX", "STATUS", "SKILLS", "FOCUS"],
            [
                [
                    a["name"],
                    a["backend"],
                    a["default_model"],
                    a["default_sandbox"],
                    a["status"],
                    ",".join(s["name"] for s in a["skills"]) or "-",
                    a["focus"][:60] or "-",
                ]
                for a in selected
            ],
        )
    return 0


def cmd_workers(
    args: argparse.Namespace,
    *,
    which_fn: Callable[[str], str | None] | None = None,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> int:
    cfg = _load_runtime_config(args)
    workers = _discover_workers(cfg.agent_profiles, which_fn=which_fn, run_fn=run_fn)
    if args.json:
        public = [
            {k: v for k, v in row.items() if k != "discovery_mode"} for row in workers
        ]
        print(
            json.dumps({"schema": "automata.workers/v1", "workers": public}, indent=2)
        )
    else:
        # workers/v1 uses "live" for an executable PATH match. No health probe ran.
        rows = []
        for row in workers:
            display_status = (
                "installed"
                if row.get("discovery_mode") == "executable" and row["status"] == "live"
                else row["status"]
            )
            rows.append([row["worker"], row["transport"], row["model"], display_status])
        _print_table(["WORKER", "TRANSPORT", "MODEL", "STATUS"], rows)
    return 0


def cmd_delegate(
    args: argparse.Namespace,
    *,
    run_delegation_fn: Callable[..., dict[str, Any]] | None = None,
) -> int:
    cfg = _load_runtime_config(args)
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "empty_prompt",
                    "message": "provide a task prompt after --",
                }
            ),
            file=sys.stderr,
        )
        return 2
    runner = run_delegation_fn or _run_supervised_delegation
    receipt = runner(
        cfg=cfg,
        worker=args.worker,
        prompt=prompt,
        scope=args.scope,
        caller_run_id=args.run_id,
        timeout=args.timeout,
        model=args.model,
        verify_cmd=args.verify_cmd,
        effort=args.effort,
        sandbox=args.sandbox,
        workdir=Path(args.workdir) if args.workdir else None,
        add_dirs=tuple(Path(p) for p in (args.add_dir or ())),
        output_schema=Path(args.output_schema) if args.output_schema else None,
        env_grants=frozenset(args.grant or ()),
    )
    if args.json:
        print(json.dumps(receipt, indent=2))
    else:
        if receipt.get("verdict") == "refused":
            print(f"REFUSED: {receipt.get('error')}", file=sys.stderr)
            return 2
        print(
            f"{receipt['verdict'].upper()} run={receipt['run_id']} "
            f"worker={receipt['worker']} ({receipt.get('model')}) "
            f"duration={receipt['duration_s']}s "
            f"leaks={','.join(receipt['leak_flags']) or 'none'}"
        )
        if receipt.get("sanitized_summary"):
            print(receipt["sanitized_summary"])
    if receipt.get("verdict") == "refused":
        return 2
    return 0 if receipt.get("ok") else 1


def _read_runs(
    ledger: Path, thread: str | None, include_incomplete: bool
) -> tuple[list[dict[str, Any]], str | None]:
    rows: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    diagnostic = None
    with ledger.open("rb") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                ev = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                if line.endswith(b"\n"):
                    raise
                diagnostic = "incomplete_tail"
                break
            if not isinstance(ev, dict) or not isinstance(ev.get("run_id"), str):
                raise ValueError("invalid ledger event")
            if thread is not None and ev.get("thread_sha256") != thread:
                continue
            key = (ev["run_id"], ev.get("thread_sha256"), ev.get("call_sha256"))
            if ev.get("event") == "finished":
                # Move this entry to its completion position in the ledger.
                rows.pop(key, None)
                rows[key] = ev
            elif include_incomplete and ev.get("event") == "started":
                rows.setdefault(key, dict(ev, verdict="unknown"))
    return list(rows.values()), diagnostic


def cmd_runs(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    thread = None
    if args.current_thread:
        identifier = os.environ.get("CODEX_THREAD_ID")
        if not identifier:
            print("--current-thread requires CODEX_THREAD_ID", file=sys.stderr)
            return 2
        thread = hashlib.sha256(identifier.encode()).hexdigest()
    ledger = _checked_child(cfg.config.runs_dir, "ledger.jsonl", "ledger")
    if not ledger.is_file():
        if args.json:
            print(json.dumps({"schema": "automata.runs/v1", "runs": []}, indent=2))
        else:
            print("no supervised runs recorded yet")
        return 0
    items, diagnostic = _read_runs(ledger, thread, args.include_incomplete)
    if args.worker:
        # Match final ledger labels, including workers no longer configured.
        items = [row for row in items if row.get("worker") in args.worker]
    if args.last > 0:
        items = items[-args.last :]
    if args.json:
        result: dict[str, Any] = {"schema": "automata.runs/v1", "runs": items}
        if diagnostic:
            result["diagnostic"] = diagnostic
        print(json.dumps(result, indent=2))
    else:
        if diagnostic:
            print(
                f"{diagnostic}: showing complete ledger records only", file=sys.stderr
            )
        _print_table(
            ["RUN_ID", "WORKER", "SCOPE", "VERDICT", "DURATION", "LEAKS"],
            [
                [
                    r["run_id"],
                    r["worker"],
                    r.get("scope", "-"),
                    r.get("verdict", "-"),
                    f"{r.get('duration_s', '-')}s",
                    ",".join(r.get("leak_flags") or []) or "none",
                ]
                for r in items
            ],
        )
    return 0


def _read_inspect_record(directory: int, name: str, field: str) -> object:
    try:
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise protocol.ConformanceError(field, "expected a regular file")
            return json.load(stream)
    except (FileNotFoundError, protocol.ProtocolError):
        raise
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise protocol.ContainmentError(field, "unexpected symlink") from None
        raise protocol.ConformanceError(field, "cannot read run record") from None
    except (ValueError, RecursionError):
        raise protocol.SchemaError(field, "invalid JSON document") from None


def _inspect_without_receipt(run_id: str, *, pending: bool = False) -> int:
    error = {"schema": "automata.error/v1", "error": "run_not_found", "run_id": run_id}
    if pending:
        error.update(error="receipt_pending", state="unknown")
    print(json.dumps(error), file=sys.stderr)
    return 1


def _read_inspect_observation(
    directory: int,
    run_id: str,
    *,
    read_record_fn: Callable[[int, str, str], object] | None = None,
) -> tuple[str, object]:
    reader = read_record_fn or _read_inspect_record
    try:
        return "receipt", reader(directory, "receipt.json", "receipt")
    except FileNotFoundError:
        pass
    try:
        metadata = reader(directory, "run.json", "run.json")
    except FileNotFoundError:
        return "missing", None
    if (
        not isinstance(metadata, dict)
        or metadata.get("schema") != "automata.run/v1"
        or metadata.get("run_id") != run_id
    ):
        raise protocol.SchemaError("run.json", "invalid running start record")
    status = metadata.get("status")
    if status == "running":
        protocol.validate_identifier(metadata.get("worker"), "worker")
        return "pending", None
    if status in ("ok", "failed", "timeout", "verify_failed", "estate_invalid"):
        # Terminal metadata is written after the receipt, which may have just appeared.
        try:
            return "receipt", reader(directory, "receipt.json", "receipt")
        except FileNotFoundError:
            pass
    raise protocol.SchemaError("run.json", "invalid running start record")


def cmd_inspect(
    args: argparse.Namespace,
    *,
    read_record_fn: Callable[[int, str, str], object] | None = None,
) -> int:
    cfg = _load_runtime_config(args)
    run_id = protocol.validate_identifier(args.run_id, "run_id")
    root = _absolute_root(cfg.config.runs_dir)
    if ".." in root.parts:
        raise protocol.ContainmentError("run_id", "root contains a redirect")
    with ExitStack() as stack:
        try:
            directory = stack.enter_context(
                _store_directory(root / run_id, create=False)
            )
        except FileNotFoundError:
            return _inspect_without_receipt(run_id)
        except ValueError:
            raise protocol.ContainmentError("run_id", "unsafe run directory") from None
        observation, data = _read_inspect_observation(
            directory, run_id, read_record_fn=read_record_fn
        )
    if observation != "receipt":
        return _inspect_without_receipt(run_id, pending=observation == "pending")
    if (
        not isinstance(data, dict)
        or data.get("run_id") != run_id
        or not all(key in data for key in ("worker", "verdict"))
    ):
        raise protocol.SchemaError("run_id", "receipt identity mismatch")
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(f"run_id:     {data['run_id']}")
        print(f"worker:     {data['worker']} ({data.get('model')})")
        print(f"scope:      {data.get('scope')}")
        print(f"verdict:    {data.get('verdict')} (exit {data.get('exit_code')})")
        if "inner_exit_code" in data:
            print(f"inner_exit: {data['inner_exit_code']}")
        print(f"duration_s: {data.get('duration_s')}")
        print(f"leak_flags: {', '.join(data.get('leak_flags') or []) or 'none'}")
        print(f"run_dir:    {data.get('run_dir')}")
        if data.get("sanitized_summary"):
            print("\n--- sanitized summary ---")
            print(data["sanitized_summary"])
    return 0
