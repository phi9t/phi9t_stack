"""Drive the probe CLI: expected absence is data, not a failure."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(
    os.environ.get(
        "PHI9T_PROBE_CLI",
        str(Path(__file__).resolve().parents[1] / "skills/phi9t/scripts/probe.py"),
    )
)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="phi9t-probe-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "src").mkdir()
        (self.root / "src/a.py").write_text("import os\nTODO = 1\nprint('x')\n")
        (self.root / "src/b.rs").write_text("fn main() {}\n// TODO later\n")
        (self.root / "blob.bin").write_bytes(b"TODO\x00\x01\x02")

    def probe(self, *args, path=None):
        env = dict(os.environ)
        if path is not None:
            env["PATH"] = path
        result = subprocess.run(
            [sys.executable, str(CLI), *args],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=self.root,
            env=env,
        )
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        return result.returncode, rows


class ProbeTests(Fixture):
    def test_exists_reports_each_path_and_absence_is_success(self):
        code, rows = self.probe("exists", "src", "src/a.py", "missing", "src/a.py/x")
        self.assertEqual(code, 0)
        self.assertEqual(
            [row["state"] for row in rows], ["dir", "file", "absent", "absent"]
        )
        self.assertEqual(rows[1]["size"], len("import os\nTODO = 1\nprint('x')\n"))

    def test_exists_error_exits_two(self):
        code, rows = self.probe("exists", "x" * 5000)
        self.assertEqual(code, 2)
        self.assertEqual(rows[0]["state"], "error")

    def test_search_finds_matches_with_lines(self):
        for path in (None, "/nonexistent"):
            with self.subTest(rg=path is None):
                code, rows = self.probe("search", "TODO", "src", path=path)
                self.assertEqual(code, 0)
                matches = [row for row in rows if row["state"] == "match"]
                self.assertEqual(
                    sorted((m["path"], m["line"]) for m in matches),
                    [("src/a.py", 2), ("src/b.rs", 2)],
                )
                self.assertEqual(rows[-1]["matches"], 2)
                self.assertFalse(rows[-1]["truncated"])

    def test_search_without_matches_is_success(self):
        for path in (None, "/nonexistent"):
            with self.subTest(rg=path is None):
                code, rows = self.probe("search", "NOPE_NOT_HERE", "src", path=path)
                self.assertEqual(code, 0)
                self.assertEqual(
                    rows, [{"state": "none", "matches": 0, "truncated": False}]
                )

    def test_search_reports_missing_roots_and_skips_binary_files(self):
        code, rows = self.probe("search", "TODO", ".", "gone")
        self.assertEqual(code, 0)
        self.assertIn({"state": "absent", "path": "gone"}, rows)
        self.assertNotIn("blob.bin", {row.get("path") for row in rows})

    def test_search_caps_matches_and_flags_truncation(self):
        code, rows = self.probe("search", "TODO", "src", "--max", "1")
        self.assertEqual(code, 0)
        self.assertEqual(len([r for r in rows if r["state"] == "match"]), 1)
        self.assertTrue(rows[-1]["truncated"])

    def test_search_glob_and_fixed_strings(self):
        code, rows = self.probe("search", "print('x')", "--fixed", "--glob", "*.py")
        self.assertEqual(code, 0)
        self.assertEqual(
            [r["path"] for r in rows if r["state"] == "match"], ["src/a.py"]
        )

    def test_invalid_regex_is_an_error(self):
        code, rows = self.probe("search", "(", "src", path="/nonexistent")
        self.assertEqual(code, 2)
        self.assertEqual(rows[-1]["state"], "error")

    def test_read_returns_a_line_window_with_continuation(self):
        code, rows = self.probe("read", "src/a.py", "--lines", "2:2")
        self.assertEqual(code, 0)
        self.assertEqual(rows[0]["text"], "TODO = 1\n")
        self.assertEqual(rows[0]["next_line"], 3)

    def test_read_byte_cap_never_truncates_silently(self):
        code, rows = self.probe("read", "src/a.py", "--max-bytes", "12")
        self.assertEqual(code, 0)
        self.assertEqual(rows[0]["text"], "import os\n")
        self.assertEqual(rows[0]["next_line"], 2)

    def test_read_can_recover_when_the_next_whole_line_exceeds_the_budget(self):
        log = self.root / "events.log"
        log.write_bytes(b"ok\r\n" + ("é" * 9000 + "\u2028done").encode())
        code, [page] = self.probe("read", log, "--max-bytes", "4")
        self.assertEqual((code, page["text"], page["next_line"]), (0, "ok\n", 2))

        cursor = str(page["next_line"]) + ":"
        code, [error] = self.probe("read", log, "--lines", cursor, "--max-bytes", "4")
        self.assertEqual((code, error["state"]), (2, "error"))
        self.assertEqual(error["line"], 2)
        self.assertEqual(error["required_bytes"], 18003)

        code, [page] = self.probe(
            "read", log, "--lines", cursor, "--max-bytes", str(error["required_bytes"])
        )
        self.assertEqual(
            (code, page["text"], page["next_line"]), (0, "é" * 9000 + "\u2028", 3)
        )
        code, [page] = self.probe("read", log, "--lines", str(page["next_line"]))
        self.assertEqual((code, page["text"], page["next_line"]), (0, "done", None))

    def test_read_rejects_unusable_windows_with_a_json_error(self):
        for option, value in [
            ("--lines", "x:y"),
            ("--lines", "1:2:3"),
            ("--lines", "3:2"),
            ("--max-bytes", "0"),
            ("--max-bytes", "-1"),
        ]:
            with self.subTest(option=option, value=value):
                code, rows = self.probe("read", "src/a.py", option, value)
                self.assertEqual(code, 2)
                self.assertEqual(
                    (rows[0]["state"], rows[0]["path"]), ("error", "src/a.py")
                )

    def test_read_absent_and_binary(self):
        code, rows = self.probe("read", "missing.txt")
        self.assertEqual((code, rows[0]["state"]), (0, "absent"))
        code, rows = self.probe("read", "blob.bin")
        self.assertEqual((code, rows[0]["state"]), (0, "binary"))

    @unittest.skipUnless(shutil.which("rg"), "ripgrep not installed")
    def test_rg_and_fallback_agree(self):
        _, with_rg = self.probe("search", "TODO", ".")
        _, without = self.probe("search", "TODO", ".", path="/nonexistent")
        key = lambda rows: sorted(  # noqa: E731
            (r["path"], r["line"]) for r in rows if r["state"] == "match"
        )
        self.assertEqual(key(with_rg), key(without))


if __name__ == "__main__":
    unittest.main()


class MinedShellShapes(Fixture):
    """Shapes from mined negative-probe failures: shell exits nonzero, probe does not."""

    def shell(self, script):
        return subprocess.run(
            ["/bin/sh", "-c", script], cwd=self.root, capture_output=True, timeout=30
        ).returncode

    def assert_shape(self, script, *probe_args):
        self.assertNotEqual(self.shell(script), 0, script)
        code, rows = self.probe(*probe_args)
        self.assertEqual(code, 0, rows)
        return rows

    def test_empty_search(self):
        rows = self.assert_shape(
            "grep -rn NOPE_NOT_HERE src", "search", "NOPE_NOT_HERE", "src"
        )
        self.assertEqual(rows[-1]["state"], "none")

    def test_search_with_a_guessed_missing_operand(self):
        rows = self.assert_shape(
            "grep -rn TODO src tests mise.toml",
            "search",
            "TODO",
            "src",
            "tests",
            "mise.toml",
        )
        states = [row["state"] for row in rows]
        self.assertEqual(states.count("absent"), 2)
        self.assertEqual(states.count("match"), 2)

    def test_batch_ending_in_a_missing_file(self):
        rows = self.assert_shape("ls src && ls final.txt", "exists", "src", "final.txt")
        self.assertEqual([row["state"] for row in rows], ["dir", "absent"])

    def test_negative_predicate(self):
        rows = self.assert_shape("test -f done.txt", "exists", "done.txt")
        self.assertEqual(rows[0]["state"], "absent")
