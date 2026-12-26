"""Unit tests for skills/phi9t-scrub/scripts/scrub.py."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import pwd
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRUB_CLI = REPO_ROOT / "skills" / "phi9t-scrub" / "scripts" / "scrub.py"
SCRUB_DIR = SCRUB_CLI.parent
if str(SCRUB_DIR) not in sys.path:
    sys.path.insert(0, str(SCRUB_DIR))

import scrub  # noqa: E402


def _find_jj() -> Path | None:
    found = shutil.which("jj")
    if found:
        return Path(found)
    candidate = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "bin" / "jj"
    return candidate if candidate.is_file() else None


def _run(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ScrubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="phi9t-scrub-test-")
        self.tmp = Path(self.td.name)
        self.env = dict(os.environ)
        self.env.pop("PHI9T_SCRUB_POLICY", None)
        empty_home = self.tmp / "home"
        empty_home.mkdir()
        self.env["HOME"] = str(empty_home)
        self.env["XDG_CONFIG_HOME"] = str(empty_home / ".config")
        self.env["GIT_CONFIG_NOSYSTEM"] = "1"
        self.env["GIT_TERMINAL_PROMPT"] = "0"
        self.policy_path = self.tmp / "policy.json"
        self.policy_data = {
            "schema": "phi9t-scrub.policy/v1",
            "deny_literals": ["secretproj_xyz"],
            "deny_words": ["internalcodename"],
            "deny_regexes": [
                {
                    "id": "ticket_ref",
                    "pattern": r"\bPRJ-[0-9]{4,}\b",
                    "case_sensitive": True,
                }
            ],
            "deny_domains": ["acmecorp.invalid"],
            "allowed_emails": ["maintainer@example.invalid"],
            "allowed_email_domains": ["oss.example.invalid"],
            "allowed_remote_hosts": ["github.com"],
        }
        self._write_policy(self.policy_data, mode=0o600)

    def tearDown(self) -> None:
        self.td.cleanup()

    def _write_policy(self, data: dict[str, object], mode: int = 0o600) -> None:
        self.policy_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        self.policy_path.chmod(mode)

    def _cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _run([sys.executable, str(SCRUB_CLI), *args], env=self.env)

    def test_builtin_detectors_and_non_leaking_report(self) -> None:
        target = self.tmp / "src"
        target.mkdir()
        pem = "-----BEGIN " + "RSA PRIVATE KEY-----\nbody\n"
        gh = "ghp_" + "A1b2C3d4" * 3
        aws = "AKIA" + "0123456789ABCDEF"
        gcp = "AIza" + "B" * 35
        slack = "xoxb-" + "1234567890-abcdef"
        jwt = "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12
        cred_url = "https://" + "user" + ":" + "passw0rd" + "@example.invalid/x"
        high_ent = "api_key = '" + "Qp9Lz2Vx8Km4Rt6Nw1Yc" + "'"
        home_p = "/" + "Users" + "/alice/private.txt"
        priv_ip = "192.168." + "1.42"
        priv_dom = "db.service." + "internal"
        encoded_raw = "ghp_" + "E5f6G7h8" * 3 + "1234"
        encoded_b64 = base64.b64encode(encoded_raw.encode("utf-8")).decode("ascii")

        (target / ".env").write_text("FOO=bar\n", encoding="utf-8")
        (target / ".env.example").write_text("FOO=example\n", encoding="utf-8")
        (target / "secrets.txt").write_text(
            "\n".join(
                [
                    pem.strip(),
                    f"g={gh} a={aws}",
                    f"gcp={gcp}",
                    f"sl={slack}",
                    f"jwt={jwt}",
                    f"u={cred_url}",
                    high_ent,
                    f"p={home_p}",
                    f"ip={priv_ip}",
                    f"d={priv_dom}",
                    f"enc={encoded_b64}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        # Symlink outside root + target containing local path
        (target / "bad.link").symlink_to(home_p)
        # Binary file with printable embedded secret
        (target / "blob.bin").write_bytes(
            b"\x00\x02" + ("ghp_" + "M9n8O7p6" * 3).encode("ascii") + b"\x00"
        )
        # Zip archive with forbidden filename and secret
        with zipfile.ZipFile(target / "pack.zip", "w") as zf:
            zf.writestr("nested/id_rsa", "placeholder\n")
            zf.writestr("nested/data.txt", f"k={gh}\n")
        # Tar.gz archive with secret
        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
            payload = f"d={priv_dom}\n".encode()
            info = tarfile.TarInfo("sub/info.txt")
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        (target / "pack.tar.gz").write_bytes(tar_buf.getvalue())
        # Corrupt archive fails closed
        (target / "broken.zip").write_bytes(b"not a zip archive")

        res = self._cli(
            "scan", str(target), "--policy", str(self.policy_path), "--json"
        )
        self.assertEqual(res.returncode, 1)
        report = json.loads(res.stdout)
        self.assertFalse(report["ok"])
        rule_ids = {f["rule_id"] for f in report["findings"]}
        for expected in (
            "forbidden_filename",
            "private_key_header",
            "github_token",
            "aws_access_key",
            "gcp_api_key",
            "slack_token",
            "jwt_token",
            "url_credentials",
            "high_entropy_assignment",
            "local_home_path",
            "rfc1918_ip",
            "private_domain_tld",
            "encoded_leak",
            "symlink_escape",
            "binary_unreviewed",
            "archive_corrupt",
        ):
            self.assertIn(expected, rule_ids)

        # Ensure .env.example was NOT flagged as forbidden_filename
        env_ex = [
            f
            for f in report["findings"]
            if f["path"] == ".env.example" and f["rule_id"] == "forbidden_filename"
        ]
        self.assertEqual(env_ex, [])

        # Critical non-leaking check: zero raw secrets appear anywhere in JSON report
        raw_json = res.stdout
        for needle in (
            gh,
            aws,
            gcp,
            slack,
            jwt,
            cred_url,
            "Qp9Lz2Vx8Km4Rt6Nw1Yc",
            home_p,
            priv_ip,
            priv_dom,
            encoded_raw,
            encoded_b64,
        ):
            self.assertNotIn(needle, raw_json)

    def test_archive_size_limit_fails_closed(self) -> None:
        target = self.tmp / "bigzip"
        target.mkdir()
        zpath = target / "huge.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("big.txt", "clean text\n")
        policy = scrub.load_policy(str(self.policy_path))
        with mock.patch.object(scrub, "MAX_MEMBER_BYTES", 4):
            _, findings, _, _ = scrub._scan_paths(
                [str(target)],
                policy,
                waivers=[],
                allow_binary=False,
                include_vcs=False,
            )
        self.assertIn("archive_limit_exceeded", {f.rule_id for f in findings})

    def test_policy_permissions_and_require_policy(self) -> None:
        target = self.tmp / "clean"
        target.mkdir()
        (target / "ok.txt").write_text("hello world\n", encoding="utf-8")

        missing = self._cli("scan", str(target), "--require-policy", "--json")
        self.assertEqual(missing.returncode, 2)

        self.policy_path.chmod(0o644)
        loose = self._cli(
            "scan", str(target), "--policy", str(self.policy_path), "--json"
        )
        self.assertEqual(loose.returncode, 2)
        self.assertIn("policy_permissions_too_open", loose.stderr)

        allowed = self._cli(
            "scan",
            str(target),
            "--policy",
            str(self.policy_path),
            "--allow-loose-policy-perms",
            "--json",
        )
        self.assertEqual(allowed.returncode, 0, allowed.stderr)

    def test_policy_rules_and_no_policy_term_leak(self) -> None:
        target = self.tmp / "pol"
        target.mkdir()
        (target / "secretproj_xyz.txt").write_text(
            "internalcodename PRJ-1234 https://sub.acmecorp.invalid/a\n",
            encoding="utf-8",
        )
        res = self._cli(
            "scan", str(target), "--policy", str(self.policy_path), "--json"
        )
        self.assertEqual(res.returncode, 1)
        report = json.loads(res.stdout)
        ids = {f["rule_id"] for f in report["findings"]}
        self.assertIn("path_policy_literal_0", ids)
        self.assertIn("policy_word_0", ids)
        self.assertIn("policy_regex_ticket_ref", ids)
        self.assertIn("policy_domain_0", ids)
        for term in (
            "secretproj_xyz",
            "internalcodename",
            "PRJ-1234",
            "acmecorp.invalid",
        ):
            self.assertNotIn(term, res.stdout)

    def test_waivers_pin_sha256_and_report_unused(self) -> None:
        target = self.tmp / "waive"
        target.mkdir()
        asset = target / "fixture.bin"
        asset.write_bytes(b"\x00\x01clean-bytes\x00")
        waivers_file = self.tmp / "waivers.json"
        waivers_file.write_text(
            json.dumps(
                {
                    "schema": "phi9t-scrub.waivers/v1",
                    "waivers": [
                        {
                            "path": "fixture.bin",
                            "rule_id": "binary_unreviewed",
                            "file_sha256": _sha256_file(asset),
                            "reason": "Checked fixture",
                        },
                        {
                            "path": "missing.bin",
                            "rule_id": "binary_unreviewed",
                            "file_sha256": "0" * 64,
                            "reason": "Stale entry",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        ok_res = self._cli(
            "scan",
            str(target),
            "--policy",
            str(self.policy_path),
            "--waivers",
            str(waivers_file),
            "--json",
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stdout)
        ok_report = json.loads(ok_res.stdout)
        self.assertEqual(ok_report["waived_count"], 1)
        self.assertEqual(len(ok_report["unused_waivers"]), 1)

        # Changing 1 byte invalidates the SHA-256-pinned waiver immediately
        asset.write_bytes(b"\x00\x02clean-bytes\x00")
        fail_res = self._cli(
            "scan",
            str(target),
            "--policy",
            str(self.policy_path),
            "--waivers",
            str(waivers_file),
            "--json",
        )
        self.assertEqual(fail_res.returncode, 1)
        self.assertEqual(json.loads(fail_res.stdout)["findings_count"], 1)

    def test_git_diff_and_history_metadata_checks(self) -> None:
        repo = self.tmp / "repo"
        repo.mkdir()
        _run(["git", "init", "-b", "main"], cwd=repo, env=self.env)
        _run(["git", "config", "user.name", "Bad Author"], cwd=repo, env=self.env)
        _run(
            ["git", "config", "user.email", "alice@acmecorp.invalid"],
            cwd=repo,
            env=self.env,
        )
        _run(
            [
                "git",
                "remote",
                "add",
                "origin",
                "https://git.acmecorp.invalid/org/repo.git",
            ],
            cwd=repo,
            env=self.env,
        )
        (repo / "README.md").write_text("clean\n", encoding="utf-8")
        _run(["git", "add", "README.md"], cwd=repo, env=self.env)
        _run(["git", "commit", "-m", "Add secretproj_xyz note"], cwd=repo, env=self.env)
        # Pending unstaged change with a token + untracked file
        (repo / "README.md").write_text(
            "clean\n" + "ghp_" + "R1s2T3u4" * 3 + "\n", encoding="utf-8"
        )
        (repo / "extra.txt").write_text("internalcodename\n", encoding="utf-8")

        diff_res = self._cli(
            "diff", str(repo), "--policy", str(self.policy_path), "--json"
        )
        self.assertEqual(diff_res.returncode, 1)
        diff_ids = {f["rule_id"] for f in json.loads(diff_res.stdout)["findings"]}
        self.assertIn("github_token", diff_ids)
        self.assertIn("policy_word_0", diff_ids)

        hist_res = self._cli(
            "history", str(repo), "--policy", str(self.policy_path), "--json"
        )
        self.assertEqual(hist_res.returncode, 1)
        hist_ids = {f["rule_id"] for f in json.loads(hist_res.stdout)["findings"]}
        self.assertIn("disallowed_author_email", hist_ids)
        self.assertIn("disallowed_remote_host", hist_ids)
        self.assertIn("policy_literal_0", hist_ids)
        self.assertIn("policy_domain_0", hist_ids)

    def test_colocated_jj_diff(self) -> None:
        jj = _find_jj()
        if jj is None:
            self.skipTest("jj binary unavailable")
        repo = self.tmp / "jj-repo"
        repo.mkdir()
        jj_cfg = self.tmp / "jj-cfg.toml"
        jj_cfg.write_text(
            '[user]\nname = "Test"\nemail = "maintainer@example.invalid"\n\n[git]\ncolocate = true\n',
            encoding="utf-8",
        )
        env = dict(self.env)
        env["JJ_CONFIG"] = str(jj_cfg)
        env["PATH"] = str(jj.parent) + os.pathsep + env.get("PATH", "")
        _run([str(jj), "--no-pager", "git", "init", "--colocate"], cwd=repo, env=env)
        (repo / "a.txt").write_text("ok\n", encoding="utf-8")
        _run([str(jj), "--no-pager", "commit", "-m", "init"], cwd=repo, env=env)
        (repo / "b.txt").write_text("ref=PRJ-9999\n", encoding="utf-8")
        res = _run(
            [
                sys.executable,
                str(SCRUB_CLI),
                "diff",
                str(repo),
                "--policy",
                str(self.policy_path),
                "--json",
            ],
            env=env,
        )
        self.assertEqual(res.returncode, 1)
        ids = {f["rule_id"] for f in json.loads(res.stdout)["findings"]}
        self.assertIn("policy_regex_ticket_ref", ids)

    def test_selftest_with_and_without_policy(self) -> None:
        bare = self._cli("selftest", "--json")
        self.assertEqual(bare.returncode, 0, bare.stdout + bare.stderr)
        bare_data = json.loads(bare.stdout)
        self.assertTrue(bare_data["ok"])
        self.assertEqual(bare_data["leaked_specimens_in_report"], 0)

        with_pol = self._cli(
            "selftest",
            "--require-policy",
            "--policy",
            str(self.policy_path),
            "--json",
        )
        self.assertEqual(with_pol.returncode, 0, with_pol.stdout + with_pol.stderr)
        pol_data = json.loads(with_pol.stdout)
        self.assertTrue(pol_data["ok"])
        self.assertEqual(pol_data["leaked_specimens_in_report"], 0)
        self.assertEqual(pol_data["policy_rule_counts"]["deny_literals"], 1)
        self.assertEqual(pol_data["policy_rule_counts"]["deny_words"], 1)
        self.assertEqual(pol_data["policy_rule_counts"]["deny_domains"], 1)
        self.assertNotIn("secretproj_xyz", with_pol.stdout)
        self.assertNotIn("acmecorp.invalid", with_pol.stdout)


if __name__ == "__main__":
    unittest.main()
