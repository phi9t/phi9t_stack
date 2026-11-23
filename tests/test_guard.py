"""Drive the guard CLI with the commands agents actually ran."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

CLI = Path(
    os.environ.get(
        "PHI9T_GUARD_CLI",
        str(Path(__file__).resolve().parents[1] / "skills/phi9t/scripts/guard.py"),
    )
)
SHA = "3e725b4216a3f0c1d2e3f4a5b6c7d8e9f0a1b2c3"

DENY = {
    # The two incidents: a refused fast-forward did not stop the push.
    "incident: ff-only piped to tail, then push main": (
        "git merge --ff-only abc123 | tail -1 && git push origin main 2>&1 | tail -1",
        "R1",
    ),
    "incident: set -e that the harness disabled": (
        "set -euo pipefail; cd /repo; git fetch -q\n"
        'test "$(git rev-parse main)" = "$(git rev-parse 5348079b)"\n'
        "git merge --ff-only a12f28b1 | tail -1; git push origin main 2>&1 | tail -1",
        "R1",
    ),
    "push HEAD to main": ("git push origin HEAD:main", "R1"),
    "push HEAD to refs/heads/main": ("git push origin HEAD:refs/heads/main", "R1"),
    "push branch name to master": ("git push origin feature:master", "R1"),
    "push @ to main": ("git push origin @:main", "R1"),
    "push abbreviated sha to main": ("git push origin 3e725b42:main", "R1"),
    "force push sha": (f"git push --force origin {SHA}:refs/heads/main", "R1"),
    "force flag short": ("git push -f origin feature", "R1"),
    "plus refspec": (f"git push origin +{SHA}:main", "R1"),
    "mirror": ("git push --mirror origin", "R1"),
    "all": ("git push --all origin", "R1"),
    "nested in zsh -lc": ('/bin/zsh -lc "cd /repo && git push origin main"', "R1"),
    "nested in bash -c": ("bash -c 'git push origin main'", "R1"),
    "git -C path push": ("git -C /repo push origin main", "R1"),
    "env prefix": ("GIT_TRACE=1 git push origin main", "R1"),
    "unparsable quoting": ("git push origin 'main", "G0"),
    "quoted command substitution": ('echo "$(git push origin main)"', "R1"),
    "backtick substitution": ("x=`git push origin main`", "R1"),
    "ssh to an IPv4 literal": ("ssh tiger@10.37.0.12 hostname", "R2"),
    "ssh to an IPv6 literal": ("ssh -p 22 tiger@[2605:340:cd51::1] true", "R2"),
    "ssh jump hop": ("ssh -J jumper_general_us_proxy gpu-box", "R2"),
    "ssh ProxyJump option": ("ssh -o ProxyJump=bastion gpu-box", "R2"),
    "ssh ProxyCommand option attached": ("ssh -oProxyCommand='nc %h %p' gpu-box", "R2"),
    "ssh ProxyCommand option spaced": ("ssh -o 'ProxyCommand nc %h %p' gpu-box", "R2"),
    "ssh url with IP": ("ssh ssh://tiger@10.0.0.9:2222", "R2"),
    "scp to an IP": ("scp ./wheel.whl tiger@10.37.0.12:/tmp/", "R2"),
    "sftp to an IP": ("sftp 192.0.2.7", "R2"),
    "rsync to an IP": ("rsync -av ./build/ tiger@10.37.0.12:/data/", "R2"),
    "rsync with jumping rsh": ("rsync -e 'ssh -J bastion' -av ./x gpu-box:/x", "R2"),
    "sleep polling loop": ("while ! test -f done.txt; do sleep 2; done", "R3"),
    "until loop": ("until grep -q READY log; do sleep 1; done", "R3"),
    "long sleep then read": ("sleep 45 && tail -5 run.log", "R3"),
    "standalone long sleep": ("sleep 30", "R3"),
    "minute sleep": ("sleep 1m", "R3"),
    "unquoted heredoc substitution runs": (
        "cat > notes.md <<EOF\n$(git push origin main)\nEOF",
        "R1",
    ),
    "command after a heredoc": (
        "cat > notes.md <<'EOF'\nplain text\nEOF\ngit push origin main",
        "R1",
    ),
}

ALLOW = {
    "push reviewed sha to main": f"git push origin {SHA}:refs/heads/main",
    "push reviewed sha to short main": f"git push origin {SHA}:main",
    "push feature branch": "git push origin fix/bounded-cleanup",
    "push feature branch with upstream": "git push -u origin spec/agent-failures",
    "push with lease to feature": "git push --force-with-lease origin feature",
    "fetch": "git fetch -q origin",
    "status": "git status --short",
    "merge only": "git merge --ff-only abc123",
    "echo mentioning push": "echo 'git push origin main'",
    "grep for push": "grep -rn 'git push' docs",
    "ssh to a managed alias": "ssh devx_b200_tiger hostname",
    "ssh to a dns name": "ssh -T git@github.com",
    "ssh with its own profile": "ssh -F /tmp/profile -o BatchMode=yes cell-1 true",
    "armada ssh": "armada ssh forge-ide-cn-57948 -- nvidia-smi",
    "scp to an alias": "scp ./x gpu-box:/tmp/",
    "rsync local": "rsync -av ./a/ ./b/",
    "short sleep": "sleep 1",
    "fractional sleep": "sleep 0.5 && echo ok",
    "echo the word while": "echo while sleep 30",
    "ip in a curl url": "curl -s http://10.0.0.1:8080/health",
    "quoted heredoc with markdown backticks": (
        "python3 - <<'EOF'\nnote = 'was blocked: `git push origin main` (R1)'\nEOF"
    ),
    "unquoted heredoc body text": "cat > notes.md <<EOF\ngit push origin main\nsleep 60\nEOF",
    "dash heredoc with tabs": "cat <<-'END'\n\tssh 10.0.0.1\n\tEND",
}


def check(command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CLI), "check"],
        input=json.dumps({"tool": "Bash", "command": command, "cwd": "/repo"}),
        capture_output=True,
        text=True,
        timeout=30,
    )


class GuardTests(unittest.TestCase):
    def test_denies_with_rule_reason_and_replacement(self):
        for name, (command, rule) in DENY.items():
            with self.subTest(name):
                result = check(command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertTrue(result.stderr.startswith(f"{rule}:"), result.stderr)
                self.assertEqual(result.stdout, "")

    def test_allows_lookalikes(self):
        for name, command in ALLOW.items():
            with self.subTest(name):
                result = check(command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_replacement_names_the_reviewed_sha_form(self):
        result = check("git push origin main")
        self.assertIn("<sha>:refs/heads/main", result.stderr)

    def test_reads_claude_code_hook_payload(self):
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "git push origin main"},
            "cwd": "/repo",
        }
        result = subprocess.run(
            [sys.executable, str(CLI), "check"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("R1:"), result.stderr)

    def hook(self, payload):
        return subprocess.run(
            [sys.executable, str(CLI), "check"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_hook_payload_for_another_tool_is_allowed(self):
        result = self.hook({"tool_name": "Read", "tool_input": {"file_path": "/x"}})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_hook_payload_with_argv_list_is_checked(self):
        payload = {
            "tool_name": "shell",
            "tool_input": {"command": ["bash", "-lc", "git push origin main"]},
        }
        result = self.hook(payload)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("R1:"), result.stderr)

    def test_rejects_malformed_input(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "check"],
            input="not json",
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("G0:"), result.stderr)


if __name__ == "__main__":
    unittest.main()
