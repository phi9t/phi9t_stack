"""Drive the job CLI through real detached processes."""

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CLI = Path(
    os.environ.get(
        "PHI9T_JOB_CLI",
        str(Path(__file__).resolve().parents[1] / "skills/phi9t/scripts/job.py"),
    )
)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class JobTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="phi9t-job-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.env = {**os.environ, "PHI9T_JOB_HOME": str(self.root / "jobs")}
        self.addCleanup(self.cancel_all)

    def cancel_all(self):
        jobs = self.root / "jobs"
        if jobs.exists():
            for job in jobs.iterdir():
                self.job("cancel", job.name, "--grace", "1s")

    def job(self, *args, sandbox=None, timeout=60):
        argv = [sys.executable, str(CLI), *args]
        if sandbox:
            argv = ["/usr/bin/sandbox-exec", "-f", str(sandbox), *argv]
        return subprocess.run(
            argv, env=self.env, capture_output=True, text=True, timeout=timeout
        )

    def receipt(self, job_id):
        result = self.job("status", job_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[0])

    def run_job(self, job_id, script, *options):
        result = self.job("run", job_id, *options, "--", "/bin/sh", "-c", script)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_run_then_wait_reports_success_and_output(self):
        started = self.run_job("ok", "echo hello; echo done")
        self.assertIn(started["state"], ("running", "exited"))
        waited = self.job("wait", "ok", "--timeout", "30s")
        self.assertEqual(waited.returncode, 0, waited.stderr)
        self.assertIn("done", waited.stdout)
        receipt = self.receipt("ok")
        self.assertEqual((receipt["state"], receipt["exit_code"]), ("exited", 0))

    def test_wait_can_return_only_receipts_or_the_requested_tail(self):
        self.run_job("lines", "printf 'first\\nsecond\\n'")
        receipts = self.job("wait", "lines", "--tail", "0")
        self.assertEqual(receipts.returncode, 0, receipts.stderr)
        self.assertEqual(json.loads(receipts.stdout)["state"], "exited")

        tail = self.job("wait", "lines", "--tail", "1")
        self.assertEqual(tail.returncode, 0, tail.stderr)
        self.assertEqual(tail.stdout.splitlines()[1:], ["second"])

        invalid = self.job("wait", "lines", "--tail", "-1")
        self.assertEqual(invalid.returncode, 64)
        self.assertEqual(invalid.stdout, "")

    def test_failure_is_reported_with_exit_code(self):
        self.run_job("bad", "echo broken >&2; exit 3")
        waited = self.job("wait", "bad", "--timeout", "30s")
        self.assertEqual(waited.returncode, 1)
        self.assertIn("broken", waited.stdout)
        receipt = self.receipt("bad")
        self.assertEqual((receipt["state"], receipt["exit_code"]), ("failed", 3))

    def test_duplicate_id_attaches_without_starting_again(self):
        marker = self.root / "starts"
        script = f"echo start >> {marker}; sleep 30"
        self.run_job("once", script)
        again = self.job("run", "once", "--", "/bin/sh", "-c", script)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("attached", again.stderr)
        time.sleep(0.5)
        self.assertEqual(marker.read_text().count("start"), 1)

    def test_finished_id_is_refused_unless_replaced(self):
        self.run_job("done", "true")
        self.job("wait", "done", "--timeout", "30s")
        refused = self.job("run", "done", "--", "/bin/sh", "-c", "true")
        self.assertEqual(refused.returncode, 3)
        replaced = self.job("run", "done", "--replace", "--", "/bin/sh", "-c", "true")
        self.assertEqual(replaced.returncode, 0, replaced.stderr)

    def test_spawn_failure_is_a_failed_receipt(self):
        result = self.job("run", "missing", "--", "/nonexistent/tool")
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["state"], "failed")
        self.assertIn("/nonexistent/tool", receipt["error"])
        self.assertEqual(self.job("wait", "missing", "--timeout", "5s").returncode, 1)

    def test_wait_timeout_leaves_the_job_running(self):
        self.run_job("slow", "sleep 30")
        waited = self.job("wait", "slow", "--timeout", "1s")
        self.assertEqual(waited.returncode, 124)
        self.assertEqual(self.receipt("slow")["state"], "running")

    def test_deadline_kills_the_whole_group(self):
        child = self.root / "grandchild.pid"
        self.run_job("late", f"sleep 60 & echo $! > {child}; wait", "--deadline", "2s")
        waited = self.job("wait", "late", "--timeout", "30s")
        self.assertEqual(waited.returncode, 1)
        self.assertEqual(self.receipt("late")["state"], "timeout")
        grandchild = int(child.read_text())
        deadline = time.monotonic() + 10
        while alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(grandchild), "deadline left a group member running")

    def test_cancel_kills_a_child_that_ignores_term(self):
        self.run_job("stubborn", "trap '' TERM; while :; do sleep 1; done")
        time.sleep(0.5)
        cancelled = self.job("cancel", "stubborn", "--grace", "1s")
        self.assertEqual(cancelled.returncode, 0, cancelled.stderr)
        self.assertEqual(self.receipt("stubborn")["state"], "killed")

    def test_killed_supervisor_is_reported_lost(self):
        started = self.run_job("orphan", "sleep 30")
        os.kill(started["supervisor_pid"], signal.SIGKILL)
        deadline = time.monotonic() + 10
        while alive(started["supervisor_pid"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        waited = self.job("wait", "orphan", "--timeout", "10s")
        self.assertEqual(waited.returncode, 1)
        self.assertEqual(self.receipt("orphan")["state"], "lost")
        os.killpg(started["pgid"], signal.SIGKILL)

    def test_log_cursor_returns_only_new_bytes(self):
        self.run_job("chatty", "echo one; sleep 1; echo two")
        self.job("wait", "chatty", "--timeout", "30s")
        first = self.job("log", "chatty", "--max-bytes", "4")
        self.assertEqual(first.stdout, "one\n")
        cursor = first.stderr.strip().rsplit(" ", 1)[-1]
        rest = self.job("log", "chatty", "--since", cursor)
        self.assertEqual(rest.stdout, "two\n")

    def test_invalid_ids_are_rejected(self):
        for job_id in ["../escape", "", "a b"]:
            with self.subTest(job_id):
                result = self.job("run", job_id, "--", "/bin/sh", "-c", "true")
                self.assertEqual(result.returncode, 64)

    @unittest.skipUnless(sys.platform == "darwin", "sandbox-exec is macOS only")
    def test_cancel_returns_when_the_sandbox_denies_signals(self):
        self.run_job("pinned", "sleep 60")
        profile = self.root / "deny-signal.sb"
        profile.write_text("(version 1)\n(allow default)\n(deny signal)\n")
        started = time.monotonic()
        result = self.job("cancel", "pinned", "--grace", "1s", sandbox=profile)
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(result.returncode, 1)
        self.assertIn("still running", result.stderr)


if __name__ == "__main__":
    unittest.main()
