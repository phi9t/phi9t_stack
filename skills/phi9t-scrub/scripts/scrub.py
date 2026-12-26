#!/usr/bin/env python3
"""Policy-driven, non-leaking secret and internal-data scrubber. Python 3.9+, stdlib only."""

from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

POLICY_SCHEMA = "phi9t-scrub.policy/v1"
WAIVERS_SCHEMA = "phi9t-scrub.waivers/v1"
REPORT_SCHEMA = "phi9t-scrub.report/v1"

DEFAULT_POLICY_PATH = Path.home() / ".config" / "phi9t-scrub" / "policy.json"
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
EXCERPT_RADIUS = 16
MIN_PRINTABLE_RUN = 6
HIGH_ENTROPY_THRESHOLD = 3.5

_ARCHIVE_SUFFIXES = (
    ".tar",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tar.xz",
    ".zip",
)

_ALLOWED_POLICY_KEYS = frozenset(
    {
        "schema",
        "deny_literals",
        "deny_words",
        "deny_regexes",
        "deny_domains",
        "allowed_emails",
        "allowed_email_domains",
        "allowed_remote_hosts",
    }
)

_FORBIDDEN_EXACT_NAMES = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        ".netrc",
        ".pypirc",
        ".npmrc",
        "credentials.json",
    }
)
_ALLOWED_ENV_NAMES = frozenset({".env.example", ".env.sample", ".env.template"})
_FORBIDDEN_GLOBS = ("*.pem", "*.key", "*.p12", "*.pfx")
_VCS_DIRS = frozenset({".git", ".jj"})
_SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache"})


class ScrubError(Exception):
    """Refusal, policy, or usage error (exit code 2)."""


@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: str
    severity: str
    pattern: re.Pattern[str]
    entropy_group: int | None = None
    validate_rfc1918: bool = False


@dataclass(frozen=True)
class Policy:
    path: Path | None
    sha256: str | None
    rules: tuple[Rule, ...]
    deny_literal_count: int
    deny_word_count: int
    deny_regex_count: int
    deny_domain_count: int
    allowed_emails: frozenset[str]
    allowed_email_domains: frozenset[str]
    allowed_remote_hosts: frozenset[str]
    raw_deny_literals: tuple[str, ...] = ()
    raw_deny_words: tuple[str, ...] = ()
    raw_deny_domains: tuple[str, ...] = ()


@dataclass(frozen=True)
class Waiver:
    path: str
    rule_id: str
    file_sha256: str
    reason: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.path, self.rule_id, self.file_sha256)


@dataclass(frozen=True)
class Finding:
    path: str
    line: int | None
    rule_id: str
    category: str
    severity: str
    match_sha256_prefix: str
    redacted_excerpt: str
    file_sha256: str | None = None

    def to_dict(self, redact_rules: tuple[Rule, ...] = ()) -> dict[str, Any]:
        safe_path = (
            _redact_full_string(self.path, redact_rules) if redact_rules else self.path
        )
        return {
            "path": safe_path,
            "line": self.line,
            "rule_id": self.rule_id,
            "category": self.category,
            "severity": self.severity,
            "match_sha256_prefix": self.match_sha256_prefix,
            "redacted_excerpt": self.redacted_excerpt,
        }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_prefix(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:12]


def _shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts = Counter(text)
    total = float(len(text))
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def _build_builtin_rules() -> tuple[Rule, ...]:
    return (
        Rule(
            "private_key_header",
            "secret",
            "critical",
            re.compile(
                r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"
            ),
        ),
        Rule(
            "github_token",
            "secret",
            "critical",
            re.compile(
                r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{22,})\b"
            ),
        ),
        Rule(
            "aws_access_key",
            "secret",
            "critical",
            re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        ),
        Rule(
            "gcp_api_key",
            "secret",
            "critical",
            re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        ),
        Rule(
            "generic_api_key",
            "secret",
            "high",
            re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
        ),
        Rule(
            "slack_token",
            "secret",
            "critical",
            re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
        ),
        Rule(
            "jwt_token",
            "secret",
            "high",
            re.compile(
                r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
            ),
        ),
        Rule(
            "url_credentials",
            "secret",
            "high",
            re.compile(r"https?://[^/\s:@]+:[^/\s@]+@"),
        ),
        Rule(
            "high_entropy_assignment",
            "secret",
            "high",
            re.compile(
                r"(?:api_key|secret|token|password|passwd|private_key)"
                r"\s*[:=]\s*[\"']([A-Za-z0-9+/=_-]{20,})[\"']",
                re.IGNORECASE,
            ),
            entropy_group=1,
        ),
        Rule(
            "local_home_path",
            "environment",
            "medium",
            re.compile(
                r"(?:/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|"
                r"C:\\Users\\[A-Za-z0-9._-]+\\)"
            ),
        ),
        Rule(
            "rfc1918_ip",
            "network",
            "medium",
            re.compile(
                r"\b(?:10\.(?:\d{1,3}\.){2}\d{1,3}|"
                r"172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}|"
                r"192\.168\.\d{1,3}\.\d{1,3})\b"
            ),
            validate_rfc1918=True,
        ),
        Rule(
            "private_domain_tld",
            "network",
            "medium",
            re.compile(
                r"\b[A-Za-z0-9-]+\.(?:internal|corp|lan|localdomain)\b",
                re.IGNORECASE,
            ),
        ),
    )


_BUILTIN_RULES = _build_builtin_rules()
_BASE64_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/]{32,}={0,2}(?![A-Za-z0-9+/=_-])"
)
_PRINTABLE_RUN_RE = re.compile(rb"[\x20-\x7e]{6,}")


def _validate_str_list(data: dict[str, Any], key: str) -> list[str]:
    val = data.get(key, [])
    if not isinstance(val, list) or not all(
        isinstance(item, str) and item.strip() for item in val
    ):
        raise ScrubError(f"policy field '{key}' must be a list of non-empty strings")
    return [item.strip() for item in val]


def _resolve_policy_path(explicit: str | None) -> Path | None:
    if explicit:
        path = Path(explicit).expanduser()
        if not path.is_file():
            raise ScrubError("policy file not found")
        return path
    env_val = os.environ.get("PHI9T_SCRUB_POLICY")
    if env_val:
        path = Path(env_val).expanduser()
        if not path.is_file():
            raise ScrubError("policy file from PHI9T_SCRUB_POLICY not found")
        return path
    if DEFAULT_POLICY_PATH.is_file():
        return DEFAULT_POLICY_PATH
    return None


def load_policy(
    explicit: str | None,
    *,
    require_policy: bool = False,
    allow_loose_perms: bool = False,
) -> Policy:
    path = _resolve_policy_path(explicit)
    if path is None:
        if require_policy:
            raise ScrubError("required policy file was not provided or found")
        return Policy(
            path=None,
            sha256=None,
            rules=_BUILTIN_RULES,
            deny_literal_count=0,
            deny_word_count=0,
            deny_regex_count=0,
            deny_domain_count=0,
            allowed_emails=frozenset(),
            allowed_email_domains=frozenset(),
            allowed_remote_hosts=frozenset(),
        )
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise ScrubError("policy path must be a regular non-symlink file")
    if os.name == "posix" and not allow_loose_perms and (st.st_mode & 0o077) != 0:
        raise ScrubError("policy_permissions_too_open: expected mode 0600 or stricter")
    raw_bytes = path.read_bytes()
    digest = _sha256_bytes(raw_bytes)
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ScrubError("policy file is not valid UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise ScrubError("policy file must be a JSON object")
    extra_keys = set(data) - _ALLOWED_POLICY_KEYS
    if extra_keys:
        raise ScrubError(
            "policy file contains unknown keys: " + ", ".join(sorted(extra_keys))
        )
    if data.get("schema") != POLICY_SCHEMA:
        raise ScrubError(f"policy schema must be '{POLICY_SCHEMA}'")

    deny_literals = _validate_str_list(data, "deny_literals")
    deny_words = _validate_str_list(data, "deny_words")
    deny_domains = _validate_str_list(data, "deny_domains")
    allowed_emails = frozenset(
        s.lower() for s in _validate_str_list(data, "allowed_emails")
    )
    allowed_email_domains = frozenset(
        s.lower().lstrip(".") for s in _validate_str_list(data, "allowed_email_domains")
    )
    allowed_remote_hosts = frozenset(
        s.lower() for s in _validate_str_list(data, "allowed_remote_hosts")
    )

    rules: list[Rule] = list(_BUILTIN_RULES)
    for idx, lit in enumerate(deny_literals):
        rules.append(
            Rule(
                f"policy_literal_{idx}",
                "policy",
                "critical",
                re.compile(re.escape(lit), re.IGNORECASE),
            )
        )
    for idx, word in enumerate(deny_words):
        rules.append(
            Rule(
                f"policy_word_{idx}",
                "policy",
                "critical",
                re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE),
            )
        )
    for idx, domain in enumerate(deny_domains):
        escaped = re.escape(domain.lstrip("."))
        rules.append(
            Rule(
                f"policy_domain_{idx}",
                "policy",
                "critical",
                re.compile(
                    rf"(?<![A-Za-z0-9-])(?:[A-Za-z0-9-]+\.)*{escaped}(?![A-Za-z0-9-])",
                    re.IGNORECASE,
                ),
            )
        )

    raw_regexes = data.get("deny_regexes", [])
    if not isinstance(raw_regexes, list):
        raise ScrubError("policy field 'deny_regexes' must be a list")
    seen_regex_ids: set[str] = set()
    for entry in raw_regexes:
        if not isinstance(entry, dict):
            raise ScrubError("each deny_regexes entry must be an object")
        rid = entry.get("id")
        pat = entry.get("pattern")
        cs = entry.get("case_sensitive", False)
        if (
            not isinstance(rid, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", rid)
            or rid in seen_regex_ids
            or not isinstance(pat, str)
            or not pat
            or not isinstance(cs, bool)
        ):
            raise ScrubError("invalid deny_regexes entry")
        seen_regex_ids.add(rid)
        flags = 0 if cs else re.IGNORECASE
        try:
            compiled = re.compile(str(pat), flags)
        except re.error:
            raise ScrubError(f"invalid regex pattern for rule '{rid}'") from None
        rules.append(Rule(f"policy_regex_{rid}", "policy", "critical", compiled))

    return Policy(
        path=path,
        sha256=digest,
        rules=tuple(rules),
        deny_literal_count=len(deny_literals),
        deny_word_count=len(deny_words),
        deny_regex_count=len(raw_regexes),
        deny_domain_count=len(deny_domains),
        allowed_emails=allowed_emails,
        allowed_email_domains=allowed_email_domains,
        allowed_remote_hosts=allowed_remote_hosts,
        raw_deny_literals=tuple(deny_literals),
        raw_deny_words=tuple(deny_words),
        raw_deny_domains=tuple(deny_domains),
    )


def load_waivers(explicit: str | None) -> list[Waiver]:
    if not explicit:
        return []
    path = Path(explicit).expanduser()
    if not path.is_file():
        raise ScrubError("waivers file not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ScrubError("waivers file is not valid UTF-8 JSON") from None
    if not isinstance(data, dict) or data.get("schema") != WAIVERS_SCHEMA:
        raise ScrubError(f"waivers schema must be '{WAIVERS_SCHEMA}'")
    raw_items = data.get("waivers")
    if not isinstance(raw_items, list):
        raise ScrubError("waivers field 'waivers' must be a list")
    waivers: list[Waiver] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ScrubError("each waiver entry must be an object")
        wpath = item.get("path")
        rule_id = item.get("rule_id")
        file_sha = item.get("file_sha256")
        reason = item.get("reason")
        if (
            not isinstance(wpath, str)
            or not wpath
            or not isinstance(rule_id, str)
            or not rule_id
            or not isinstance(file_sha, str)
            or not re.fullmatch(r"[a-f0-9]{64}", file_sha)
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            raise ScrubError("invalid waiver entry")
        waivers.append(Waiver(wpath, rule_id, file_sha, reason.strip()))
    return waivers


def _is_valid_rfc1918(text: str) -> bool:
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return False
    return isinstance(addr, ipaddress.IPv4Address) and addr.is_private


def _iter_rule_matches(
    text: str, rules: tuple[Rule, ...]
) -> list[tuple[Rule, int, int, str]]:
    hits: list[tuple[Rule, int, int, str]] = []
    for rule in rules:
        for match in rule.pattern.finditer(text):
            matched_text = match.group(0)
            if rule.entropy_group is not None:
                secret_part = match.group(rule.entropy_group)
                if _shannon_entropy(secret_part) < HIGH_ENTROPY_THRESHOLD:
                    continue
            if rule.validate_rfc1918 and not _is_valid_rfc1918(matched_text):
                continue
            hits.append((rule, match.start(), match.end(), matched_text))
    return hits


def _redact_full_string(text: str, rules: tuple[Rule, ...]) -> str:
    """Redact every matching span in text (used for finding paths in reports)."""
    if not rules:
        return text
    spans = [
        (start, end, rule.rule_id)
        for rule, start, end, _ in _iter_rule_matches(text, rules)
    ]
    if not spans:
        return text
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    merged: list[tuple[int, int, str]] = []
    for start, end, rid in spans:
        if not merged or start >= merged[-1][1]:
            merged.append((start, end, rid))
        else:
            prev_s, prev_e, prev_r = merged[-1]
            if end > prev_e:
                merged[-1] = (prev_s, end, prev_r)
    out: list[str] = []
    cursor = 0
    for start, end, rid in merged:
        if start > cursor:
            out.append(text[cursor:start])
        out.append(f"[REDACTED:{rid}]")
        cursor = end
    if cursor < len(text):
        out.append(text[cursor:])
    return "".join(out)


def _safe_redacted_excerpt(
    line_text: str,
    primary_rule_id: str,
    primary_start: int,
    primary_end: int,
    rules: tuple[Rule, ...],
) -> str:
    """Build a short context excerpt with EVERY matching span on the line redacted."""
    spans: list[tuple[int, int, str]] = [(primary_start, primary_end, primary_rule_id)]
    for rule, start, end, _ in _iter_rule_matches(line_text, rules):
        spans.append((start, end, rule.rule_id))
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))

    merged: list[tuple[int, int, str]] = []
    for start, end, rid in spans:
        if not merged or start >= merged[-1][1]:
            merged.append((start, end, rid))
        else:
            prev_s, prev_e, prev_r = merged[-1]
            if end > prev_e:
                merged[-1] = (prev_s, end, prev_r)

    win_start = max(0, primary_start - EXCERPT_RADIUS)
    win_end = min(len(line_text), primary_end + EXCERPT_RADIUS)

    out: list[str] = []
    cursor = win_start
    for start, end, rid in merged:
        if end <= win_start:
            continue
        if start >= win_end:
            break
        if start > cursor:
            out.append(line_text[cursor:start])
        out.append(f"[REDACTED:{rid}]")
        cursor = min(end, win_end)
    if cursor < win_end:
        out.append(line_text[cursor:win_end])
    prefix = "..." if win_start > 0 else ""
    suffix = "..." if win_end < len(line_text) else ""
    return prefix + "".join(out).replace("\r", "") + suffix


def _scan_text_lines(
    rel_path: str,
    text: str,
    policy: Policy,
    *,
    file_sha256: str | None = None,
    line_offset: int = 0,
    scan_encoded: bool = True,
) -> list[Finding]:
    findings: list[Finding] = []
    for idx, line in enumerate(text.splitlines(), start=1 + line_offset):
        for rule, start, end, matched in _iter_rule_matches(line, policy.rules):
            findings.append(
                Finding(
                    path=rel_path,
                    line=idx,
                    rule_id=rule.rule_id,
                    category=rule.category,
                    severity=rule.severity,
                    match_sha256_prefix=_sha256_prefix(matched),
                    redacted_excerpt=_safe_redacted_excerpt(
                        line, rule.rule_id, start, end, policy.rules
                    ),
                    file_sha256=file_sha256,
                )
            )
        if scan_encoded:
            for b64_match in _BASE64_TOKEN_RE.finditer(line):
                tok = b64_match.group(0)
                if len(tok) % 4 != 0:
                    continue
                try:
                    decoded = base64.b64decode(tok, validate=True)
                except ValueError:
                    continue
                if not decoded:
                    continue
                try:
                    decoded_text = decoded.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                printable = sum(
                    1 for ch in decoded_text if ch.isprintable() or ch in "\n\r\t"
                )
                if printable / len(decoded_text) < 0.90:
                    continue
                if _iter_rule_matches(decoded_text, policy.rules):
                    findings.append(
                        Finding(
                            path=rel_path,
                            line=idx,
                            rule_id="encoded_leak",
                            category="encoded",
                            severity="high",
                            match_sha256_prefix=_sha256_prefix(tok),
                            redacted_excerpt=_safe_redacted_excerpt(
                                line,
                                "encoded_leak",
                                b64_match.start(),
                                b64_match.end(),
                                policy.rules,
                            ),
                            file_sha256=file_sha256,
                        )
                    )
    return findings


def _check_path_name(
    rel_path: str, policy: Policy, *, file_sha256: str | None = None
) -> list[Finding]:
    findings: list[Finding] = []
    name = Path(rel_path).name
    name_lower = name.lower()
    forbidden = False
    if name_lower not in _ALLOWED_ENV_NAMES:
        if name_lower in _FORBIDDEN_EXACT_NAMES or name_lower.startswith(".env."):
            forbidden = True
        elif any(fnmatch.fnmatch(name_lower, pat) for pat in _FORBIDDEN_GLOBS):
            forbidden = True
    if forbidden:
        findings.append(
            Finding(
                path=rel_path,
                line=None,
                rule_id="forbidden_filename",
                category="filename",
                severity="high",
                match_sha256_prefix=_sha256_prefix(name),
                redacted_excerpt="[REDACTED:forbidden_filename]",
                file_sha256=file_sha256,
            )
        )
    policy_rules = tuple(r for r in policy.rules if r.category == "policy")
    for rule, start, end, matched in _iter_rule_matches(rel_path, policy_rules):
        findings.append(
            Finding(
                path=rel_path,
                line=None,
                rule_id=f"path_{rule.rule_id}",
                category="policy_path",
                severity=rule.severity,
                match_sha256_prefix=_sha256_prefix(matched),
                redacted_excerpt=_safe_redacted_excerpt(
                    rel_path, rule.rule_id, start, end, policy_rules
                ),
                file_sha256=file_sha256,
            )
        )
    return findings


def _is_archive_path(name: str) -> bool:
    lower = name.lower()
    return any(lower.endswith(suffix) for suffix in _ARCHIVE_SUFFIXES)


def _scan_bytes(
    rel_path: str,
    data: bytes,
    policy: Policy,
    *,
    allow_binary: bool,
    outer_sha256: str | None = None,
) -> list[Finding]:
    file_sha = outer_sha256 or _sha256_bytes(data)
    findings: list[Finding] = []
    if b"\x00" in data:
        is_binary = True
        text = ""
    else:
        try:
            text = data.decode("utf-8")
            is_binary = False
        except UnicodeDecodeError:
            is_binary = True
            text = ""
    if not is_binary:
        findings.extend(_scan_text_lines(rel_path, text, policy, file_sha256=file_sha))
        return findings

    for match in _PRINTABLE_RUN_RE.finditer(data):
        run = match.group(0).decode("ascii", errors="ignore")
        findings.extend(
            _scan_text_lines(
                rel_path,
                run,
                policy,
                file_sha256=file_sha,
                scan_encoded=True,
            )
        )
    if not allow_binary:
        findings.append(
            Finding(
                path=rel_path,
                line=None,
                rule_id="binary_unreviewed",
                category="binary",
                severity="medium",
                match_sha256_prefix=file_sha[:12],
                redacted_excerpt="[REDACTED:binary_unreviewed]",
                file_sha256=file_sha,
            )
        )
    return findings


def _scan_archive(
    rel_path: str,
    data: bytes,
    policy: Policy,
    *,
    allow_binary: bool,
) -> list[Finding]:
    file_sha = _sha256_bytes(data)
    findings: list[Finding] = []
    total = 0
    lower = rel_path.lower()
    if lower.endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                for info in zf.infolist():
                    member_path = f"{rel_path}::{info.filename}"
                    findings.extend(
                        _check_path_name(member_path, policy, file_sha256=file_sha)
                    )
                    if info.is_dir():
                        continue
                    if info.file_size > MAX_MEMBER_BYTES:
                        findings.append(
                            Finding(
                                path=member_path,
                                line=None,
                                rule_id="archive_limit_exceeded",
                                category="archive",
                                severity="high",
                                match_sha256_prefix=_sha256_prefix(info.filename),
                                redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                                file_sha256=file_sha,
                            )
                        )
                        continue
                    total += info.file_size
                    if total > MAX_ARCHIVE_BYTES:
                        findings.append(
                            Finding(
                                path=rel_path,
                                line=None,
                                rule_id="archive_limit_exceeded",
                                category="archive",
                                severity="high",
                                match_sha256_prefix=file_sha[:12],
                                redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                                file_sha256=file_sha,
                            )
                        )
                        return findings
                    payload = zf.read(info)
                    if len(payload) > MAX_MEMBER_BYTES:
                        findings.append(
                            Finding(
                                path=member_path,
                                line=None,
                                rule_id="archive_limit_exceeded",
                                category="archive",
                                severity="high",
                                match_sha256_prefix=_sha256_prefix(info.filename),
                                redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                                file_sha256=file_sha,
                            )
                        )
                        continue
                    findings.extend(
                        _scan_bytes(
                            member_path,
                            payload,
                            policy,
                            allow_binary=allow_binary,
                            outer_sha256=file_sha,
                        )
                    )
        except (zipfile.BadZipFile, OSError, RuntimeError, ValueError):
            findings.append(
                Finding(
                    path=rel_path,
                    line=None,
                    rule_id="archive_corrupt",
                    category="archive",
                    severity="high",
                    match_sha256_prefix=file_sha[:12],
                    redacted_excerpt="[REDACTED:archive_corrupt]",
                    file_sha256=file_sha,
                )
            )
        return findings

    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
            for member in tf.getmembers():
                member_path = f"{rel_path}::{member.name}"
                findings.extend(
                    _check_path_name(member_path, policy, file_sha256=file_sha)
                )
                if member.issym() or member.islnk():
                    findings.extend(
                        _scan_text_lines(
                            member_path,
                            member.linkname,
                            policy,
                            file_sha256=file_sha,
                        )
                    )
                    continue
                if not member.isfile():
                    continue
                if member.size > MAX_MEMBER_BYTES:
                    findings.append(
                        Finding(
                            path=member_path,
                            line=None,
                            rule_id="archive_limit_exceeded",
                            category="archive",
                            severity="high",
                            match_sha256_prefix=_sha256_prefix(member.name),
                            redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                            file_sha256=file_sha,
                        )
                    )
                    continue
                total += member.size
                if total > MAX_ARCHIVE_BYTES:
                    findings.append(
                        Finding(
                            path=rel_path,
                            line=None,
                            rule_id="archive_limit_exceeded",
                            category="archive",
                            severity="high",
                            match_sha256_prefix=file_sha[:12],
                            redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                            file_sha256=file_sha,
                        )
                    )
                    return findings
                stream = tf.extractfile(member)
                if stream is None:
                    continue
                with stream:
                    payload = stream.read(MAX_MEMBER_BYTES + 1)
                if len(payload) > MAX_MEMBER_BYTES:
                    findings.append(
                        Finding(
                            path=member_path,
                            line=None,
                            rule_id="archive_limit_exceeded",
                            category="archive",
                            severity="high",
                            match_sha256_prefix=_sha256_prefix(member.name),
                            redacted_excerpt="[REDACTED:archive_limit_exceeded]",
                            file_sha256=file_sha,
                        )
                    )
                    continue
                findings.extend(
                    _scan_bytes(
                        member_path,
                        payload,
                        policy,
                        allow_binary=allow_binary,
                        outer_sha256=file_sha,
                    )
                )
    except (tarfile.TarError, OSError, EOFError, ValueError):
        findings.append(
            Finding(
                path=rel_path,
                line=None,
                rule_id="archive_corrupt",
                category="archive",
                severity="high",
                match_sha256_prefix=file_sha[:12],
                redacted_excerpt="[REDACTED:archive_corrupt]",
                file_sha256=file_sha,
            )
        )
    return findings


def _scan_single_file(
    file_path: Path,
    rel_path: str,
    scan_root: Path,
    policy: Policy,
    *,
    allow_binary: bool,
) -> list[Finding]:
    findings: list[Finding] = []
    st = file_path.lstat()
    if stat.S_ISLNK(st.st_mode):
        raw_target = os.readlink(file_path)
        target_sha = _sha256_bytes(raw_target.encode("utf-8", errors="replace"))
        findings.extend(_check_path_name(rel_path, policy, file_sha256=target_sha))
        findings.extend(
            _scan_text_lines(
                rel_path,
                raw_target,
                policy,
                file_sha256=target_sha,
                scan_encoded=True,
            )
        )
        resolved = (file_path.parent / raw_target).resolve()
        if not resolved.is_relative_to(scan_root):
            findings.append(
                Finding(
                    path=rel_path,
                    line=None,
                    rule_id="symlink_escape",
                    category="symlink",
                    severity="high",
                    match_sha256_prefix=_sha256_prefix(raw_target),
                    redacted_excerpt="[REDACTED:symlink_escape]",
                    file_sha256=target_sha,
                )
            )
        return findings

    if not stat.S_ISREG(st.st_mode):
        return findings

    data = file_path.read_bytes()
    file_sha = _sha256_bytes(data)
    findings.extend(_check_path_name(rel_path, policy, file_sha256=file_sha))
    if _is_archive_path(rel_path):
        findings.extend(
            _scan_archive(rel_path, data, policy, allow_binary=allow_binary)
        )
    else:
        findings.extend(
            _scan_bytes(
                rel_path,
                data,
                policy,
                allow_binary=allow_binary,
                outer_sha256=file_sha,
            )
        )
    return findings


def _walk_directory(root: Path, *, include_vcs: bool) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            full = Path(dirpath) / dname
            if not include_vcs and dname in _VCS_DIRS:
                continue
            if dname in _SKIP_DIRS:
                continue
            if full.is_symlink():
                items.append((full, full.relative_to(root).as_posix()))
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs
        for fname in sorted(filenames):
            full = Path(dirpath) / fname
            items.append((full, full.relative_to(root).as_posix()))
    return items


def _apply_waivers(
    findings: list[Finding], waivers: list[Waiver]
) -> tuple[list[Finding], list[Finding], list[dict[str, str]]]:
    if not waivers:
        return findings, [], []
    by_key = {w.key: w for w in waivers}
    used: set[tuple[str, str, str]] = set()
    active: list[Finding] = []
    waived: list[Finding] = []
    for finding in findings:
        key = (finding.path, finding.rule_id, finding.file_sha256 or "")
        if key in by_key:
            used.add(key)
            waived.append(finding)
        else:
            active.append(finding)
    unused = [
        {"path": w.path, "rule_id": w.rule_id, "file_sha256": w.file_sha256}
        for w in waivers
        if w.key not in used
    ]
    return active, waived, unused


def _scan_paths(
    paths: list[str],
    policy: Policy,
    *,
    waivers: list[Waiver],
    allow_binary: bool,
    include_vcs: bool,
) -> tuple[int, list[Finding], list[Finding], list[dict[str, str]]]:
    raw_findings: list[Finding] = []
    files_scanned = 0
    for raw in paths:
        target = Path(raw)
        if not target.exists() and not target.is_symlink():
            raise ScrubError(f"path not found: {raw}")
        if target.is_dir() and not target.is_symlink():
            scan_root = target.resolve()
            for full, rel in _walk_directory(target, include_vcs=include_vcs):
                files_scanned += 1
                raw_findings.extend(
                    _scan_single_file(
                        full, rel, scan_root, policy, allow_binary=allow_binary
                    )
                )
        else:
            files_scanned += 1
            scan_root = target.parent.resolve()
            raw_findings.extend(
                _scan_single_file(
                    target, target.name, scan_root, policy, allow_binary=allow_binary
                )
            )
    active, waived, unused = _apply_waivers(raw_findings, waivers)
    return files_scanned, active, waived, unused


def _parse_unified_diff_added(diff_text: str, policy: Policy) -> list[Finding]:
    findings: list[Finding] = []
    current_path = "<diff>"
    current_line = 0
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target.startswith("b/"):
                current_path = target[2:]
            elif target == "/dev/null":
                current_path = "<deleted>"
            else:
                current_path = target
            current_line = 0
            continue
        if line.startswith("@@ "):
            match = re.search(r"\+(\d+)", line)
            if match:
                current_line = int(match.group(1))
            continue
        if line.startswith("+") and not line.startswith("+++"):
            added = line[1:]
            findings.extend(
                _scan_text_lines(
                    current_path,
                    added,
                    policy,
                    line_offset=max(current_line - 1, 0),
                )
            )
            current_line += 1
        elif line.startswith(" ") or line == "":
            current_line += 1
    return findings


def _run_vcs(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _find_jj() -> str | None:
    found = shutil.which("jj")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "jj"
    return str(candidate) if candidate.is_file() else None


def _extract_remote_host(url: str) -> str | None:
    if "://" in url:
        return (urlsplit(url).hostname or "").lower() or None
    scp_match = re.match(r"^(?:[^@\s]+@)?([^:\s/]+):.+$", url)
    if scp_match:
        return scp_match.group(1).lower()
    return None


def _check_email_metadata(
    label: str,
    email: str,
    commit_ref: str,
    policy: Policy,
) -> list[Finding]:
    findings: list[Finding] = []
    lower = email.strip().lower()
    findings.extend(_scan_text_lines(f"history:{commit_ref}:{label}", email, policy))
    if policy.allowed_emails or policy.allowed_email_domains:
        domain = lower.split("@", 1)[1] if "@" in lower else ""
        allowed = lower in policy.allowed_emails or (
            domain
            and any(
                domain == d or domain.endswith("." + d)
                for d in policy.allowed_email_domains
            )
        )
        if not allowed:
            findings.append(
                Finding(
                    path=f"history:{commit_ref}:{label}",
                    line=None,
                    rule_id="disallowed_author_email",
                    category="metadata",
                    severity="high",
                    match_sha256_prefix=_sha256_prefix(email),
                    redacted_excerpt="[REDACTED:disallowed_author_email]",
                )
            )
    return findings


def _scan_diff(
    repo: Path,
    base: str | None,
    policy: Policy,
    waivers: list[Waiver],
) -> tuple[int, list[Finding], list[Finding], list[dict[str, str]]]:
    if not repo.is_dir():
        raise ScrubError(f"repository directory not found: {repo}")
    findings: list[Finding] = []
    files_scanned = 0
    if (repo / ".jj").is_dir() and base is None:
        jj_bin = _find_jj()
        if not jj_bin:
            raise ScrubError("jj binary not found for Jujutsu diff")
        proc = _run_vcs([jj_bin, "--no-pager", "diff", "--git"], repo)
        if proc.returncode != 0:
            raise ScrubError("jj diff failed")
        findings.extend(_parse_unified_diff_added(proc.stdout, policy))
        files_scanned = 1
    else:
        cmd = ["git", "diff", "--unified=0"]
        if base:
            cmd.append(base)
        proc = _run_vcs(cmd, repo)
        if proc.returncode != 0:
            raise ScrubError("git diff failed")
        findings.extend(_parse_unified_diff_added(proc.stdout, policy))
        untracked = _run_vcs(
            ["git", "ls-files", "--others", "--exclude-standard"], repo
        )
        if untracked.returncode == 0:
            scan_root = repo.resolve()
            for rel in untracked.stdout.splitlines():
                if not rel:
                    continue
                full = repo / rel
                if full.exists() or full.is_symlink():
                    files_scanned += 1
                    findings.extend(
                        _scan_single_file(
                            full, rel, scan_root, policy, allow_binary=False
                        )
                    )
    active, waived, unused = _apply_waivers(findings, waivers)
    return files_scanned, active, waived, unused


def _scan_history(
    repo: Path,
    rev: str | None,
    policy: Policy,
    waivers: list[Waiver],
) -> tuple[int, list[Finding], list[Finding], list[dict[str, str]]]:
    if not repo.is_dir():
        raise ScrubError(f"repository directory not found: {repo}")
    findings: list[Finding] = []
    fmt = "%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%s%x1f%b%x1e"
    meta_cmd = ["git", "log", f"--format={fmt}"]
    if rev:
        meta_cmd.append(rev)
    meta_proc = _run_vcs(meta_cmd, repo)
    if meta_proc.returncode != 0:
        raise ScrubError("git log failed")

    commits = 0
    for record in meta_proc.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        fields = record.split("\x1f")
        if len(fields) != 7:
            continue
        commits += 1
        oid, aname, aemail, cname, cemail, subject, body = fields
        short = oid[:12]
        findings.extend(_scan_text_lines(f"history:{short}:author_name", aname, policy))
        findings.extend(_check_email_metadata("author_email", aemail, short, policy))
        findings.extend(
            _scan_text_lines(f"history:{short}:committer_name", cname, policy)
        )
        findings.extend(_check_email_metadata("committer_email", cemail, short, policy))
        findings.extend(_scan_text_lines(f"history:{short}:subject", subject, policy))
        if body:
            findings.extend(_scan_text_lines(f"history:{short}:body", body, policy))

    patch_cmd = ["git", "log", "-p", "--unified=0", "--format="]
    if rev:
        patch_cmd.append(rev)
    patch_proc = _run_vcs(patch_cmd, repo)
    if patch_proc.returncode != 0:
        raise ScrubError("git log -p failed")
    findings.extend(_parse_unified_diff_added(patch_proc.stdout, policy))

    refs_proc = _run_vcs(["git", "for-each-ref", "--format=%(refname)"], repo)
    if refs_proc.returncode == 0:
        for ref in refs_proc.stdout.splitlines():
            if ref:
                findings.extend(_scan_text_lines("history:refs", ref, policy))

    rem_proc = _run_vcs(["git", "remote", "-v"], repo)
    if rem_proc.returncode == 0:
        seen_remotes: set[tuple[str, str]] = set()
        for line in rem_proc.stdout.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            rname, rurl = parts[0], parts[1]
            if (rname, rurl) in seen_remotes:
                continue
            seen_remotes.add((rname, rurl))
            findings.extend(_scan_text_lines(f"history:remote:{rname}", rurl, policy))
            if policy.allowed_remote_hosts:
                host = _extract_remote_host(rurl)
                if host and host not in policy.allowed_remote_hosts:
                    findings.append(
                        Finding(
                            path=f"history:remote:{rname}",
                            line=None,
                            rule_id="disallowed_remote_host",
                            category="metadata",
                            severity="high",
                            match_sha256_prefix=_sha256_prefix(host),
                            redacted_excerpt="[REDACTED:disallowed_remote_host]",
                        )
                    )

    active, waived, unused = _apply_waivers(findings, waivers)
    return commits, active, waived, unused


def _build_report(
    mode: str,
    policy: Policy,
    items_scanned: int,
    findings: list[Finding],
    waived: list[Finding],
    unused_waivers: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "schema": REPORT_SCHEMA,
        "mode": mode,
        "ok": len(findings) == 0,
        "policy_loaded": policy.path is not None,
        "policy_sha256": policy.sha256,
        "policy_rule_counts": {
            "builtin": len(_BUILTIN_RULES),
            "deny_literals": policy.deny_literal_count,
            "deny_words": policy.deny_word_count,
            "deny_regexes": policy.deny_regex_count,
            "deny_domains": policy.deny_domain_count,
        },
        "items_scanned": items_scanned,
        "findings_count": len(findings),
        "waived_count": len(waived),
        "unused_waivers": unused_waivers,
        "findings": [f.to_dict(policy.rules) for f in findings],
    }


def _print_report(report: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2))
        return
    status = "OK" if report["ok"] else "FAIL"
    print(
        f"{status} mode={report['mode']} scanned={report['items_scanned']} "
        f"findings={report['findings_count']} waived={report['waived_count']} "
        f"policy={'yes' if report['policy_loaded'] else 'no'}"
    )
    for finding in report["findings"]:
        loc = f":{finding['line']}" if finding["line"] is not None else ""
        print(
            f"  [{finding['severity']}] {finding['rule_id']} "
            f"{finding['path']}{loc} sha={finding['match_sha256_prefix']} "
            f"{finding['redacted_excerpt']}"
        )


def _run_selftest(policy: Policy) -> dict[str, Any]:
    secret_values: list[str] = []
    expected_rules: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="phi9t-scrub-selftest-") as td:
        root = Path(td)
        (root / ".env").write_text("SAMPLE=1\n", encoding="utf-8")
        expected_rules.add("forbidden_filename")

        pem = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n"
        secret_values.append(pem.splitlines()[0])
        (root / "k.txt").write_text(pem, encoding="utf-8")
        expected_rules.add("private_key_header")

        gh_tok = "ghp_" + "Z9a8B7c6" * 3
        secret_values.append(gh_tok)
        (root / "t.txt").write_text(f"token={gh_tok}\n", encoding="utf-8")
        expected_rules.add("github_token")

        aws_tok = "AKIA" + "1234567890ABCDEF"
        secret_values.append(aws_tok)
        (root / "a.txt").write_text(f"key={aws_tok}\n", encoding="utf-8")
        expected_rules.add("aws_access_key")

        home_path = "/" + "Users" + "/sampleuser/notes.txt"
        secret_values.append("/" + "Users" + "/sampleuser/")
        (root / "p.txt").write_text(f"path={home_path}\n", encoding="utf-8")
        expected_rules.add("local_home_path")

        priv_ip = ".".join(("10", "20", "30", "40"))
        secret_values.append(priv_ip)
        (root / "n.txt").write_text(f"host={priv_ip}\n", encoding="utf-8")
        expected_rules.add("rfc1918_ip")

        encoded_src = "ghp_" + "X1y2Z3w4" * 3 + "ABCD"
        encoded_b64 = base64.b64encode(encoded_src.encode("utf-8")).decode("ascii")
        secret_values.extend([encoded_src, encoded_b64])
        (root / "b64.txt").write_text(f"blob={encoded_b64}\n", encoding="utf-8")
        expected_rules.add("encoded_leak")

        arc_secret = "ghp_" + "Q5r6S7t8" * 3
        secret_values.append(arc_secret)
        with zipfile.ZipFile(root / "bundle.zip", "w") as zf:
            zf.writestr("inner/secret.txt", f"v={arc_secret}\n")

        link_target = "/etc/hosts"
        (root / "escape.link").symlink_to(link_target)
        expected_rules.add("symlink_escape")

        bin_secret = "ghp_" + "M1n2O3p4" * 3
        secret_values.append(bin_secret)
        (root / "blob.bin").write_bytes(
            b"\x00\x01" + bin_secret.encode("ascii") + b"\x00"
        )
        expected_rules.add("binary_unreviewed")

        for idx, lit in enumerate(policy.raw_deny_literals):
            secret_values.append(lit)
            (root / f"plit_{idx}.txt").write_text(f"val={lit}\n", encoding="utf-8")
            expected_rules.add(f"policy_literal_{idx}")
        for idx, word in enumerate(policy.raw_deny_words):
            secret_values.append(word)
            (root / f"pword_{idx}.txt").write_text(
                f"val {word} end\n", encoding="utf-8"
            )
            expected_rules.add(f"policy_word_{idx}")
        for idx, domain in enumerate(policy.raw_deny_domains):
            secret_values.append(domain)
            (root / f"pdom_{idx}.txt").write_text(
                f"https://sub.{domain.lstrip('.')}/x\n", encoding="utf-8"
            )
            expected_rules.add(f"policy_domain_{idx}")

        scanned, findings, _, _ = _scan_paths(
            [str(root)],
            policy,
            waivers=[],
            allow_binary=False,
            include_vcs=False,
        )

    caught = {f.rule_id for f in findings}
    missing = sorted(expected_rules - caught)
    archive_caught = any(f.path.startswith("bundle.zip::") for f in findings)
    serialized = json.dumps([f.to_dict(policy.rules) for f in findings])
    leaked_count = sum(1 for val in secret_values if val and val in serialized)
    ok = not missing and archive_caught and leaked_count == 0
    return {
        "schema": REPORT_SCHEMA,
        "mode": "selftest",
        "ok": ok,
        "policy_loaded": policy.path is not None,
        "policy_sha256": policy.sha256,
        "policy_rule_counts": {
            "builtin": len(_BUILTIN_RULES),
            "deny_literals": policy.deny_literal_count,
            "deny_words": policy.deny_word_count,
            "deny_regexes": policy.deny_regex_count,
            "deny_domains": policy.deny_domain_count,
        },
        "items_scanned": scanned,
        "findings_count": len(findings),
        "expected_rules_count": len(expected_rules),
        "missing_rules": missing,
        "archive_member_caught": archive_caught,
        "leaked_specimens_in_report": leaked_count,
    }


def _add_policy_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--policy", help="Path to external phi9t-scrub.policy/v1 JSON file")
    p.add_argument(
        "--require-policy",
        action="store_true",
        help="Fail closed (exit 2) if no policy file is resolved",
    )
    p.add_argument(
        "--allow-loose-policy-perms",
        action="store_true",
        help="Allow policy files with group/other permission bits",
    )
    p.add_argument("--json", action="store_true", help="Emit JSON output")


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="scrub.py",
        description="Policy-driven, non-leaking secret and internal-data scrubber",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="Scan files, directories, symlinks, archives")
    p_scan.add_argument("paths", nargs="+")
    _add_policy_args(p_scan)
    p_scan.add_argument("--waivers", help="Path to SHA-256-pinned waivers JSON")
    p_scan.add_argument("--allow-binary", action="store_true")
    p_scan.add_argument("--include-vcs", action="store_true")

    p_diff = sub.add_parser("diff", help="Scan added diff lines and untracked files")
    p_diff.add_argument("repo")
    p_diff.add_argument("--base", default=None)
    _add_policy_args(p_diff)
    p_diff.add_argument("--waivers", help="Path to SHA-256-pinned waivers JSON")

    p_hist = sub.add_parser(
        "history", help="Scan commit metadata, messages, diffs, refs, and remotes"
    )
    p_hist.add_argument("repo")
    p_hist.add_argument("--rev", default=None)
    _add_policy_args(p_hist)
    p_hist.add_argument("--waivers", help="Path to SHA-256-pinned waivers JSON")

    p_pol = sub.add_parser("policy-check", help="Validate an external policy file")
    _add_policy_args(p_pol)

    p_self = sub.add_parser("selftest", help="Run synthetic negative-control self-test")
    _add_policy_args(p_self)

    args = parser.parse_args()
    try:
        policy = load_policy(
            args.policy,
            require_policy=args.require_policy or args.command == "policy-check",
            allow_loose_perms=args.allow_loose_policy_perms,
        )
        if args.command == "policy-check":
            report = {
                "schema": REPORT_SCHEMA,
                "mode": "policy-check",
                "ok": True,
                "policy_loaded": True,
                "policy_sha256": policy.sha256,
                "policy_rule_counts": {
                    "builtin": len(_BUILTIN_RULES),
                    "deny_literals": policy.deny_literal_count,
                    "deny_words": policy.deny_word_count,
                    "deny_regexes": policy.deny_regex_count,
                    "deny_domains": policy.deny_domain_count,
                },
            }
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print(f"OK policy sha256={policy.sha256}")
            return 0
        if args.command == "selftest":
            report = _run_selftest(policy)
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                tag = "OK" if report["ok"] else "FAIL"
                print(
                    f"{tag} selftest expected={report['expected_rules_count']} "
                    f"missing={len(report['missing_rules'])} "
                    f"archive={report['archive_member_caught']} "
                    f"leaked={report['leaked_specimens_in_report']}"
                )
            return 0 if report["ok"] else 1

        waivers = load_waivers(args.waivers)
        if args.command == "scan":
            scanned, active, waived, unused = _scan_paths(
                args.paths,
                policy,
                waivers=waivers,
                allow_binary=args.allow_binary,
                include_vcs=args.include_vcs,
            )
        elif args.command == "diff":
            scanned, active, waived, unused = _scan_diff(
                Path(args.repo), args.base, policy, waivers
            )
        elif args.command == "history":
            scanned, active, waived, unused = _scan_history(
                Path(args.repo), args.rev, policy, waivers
            )
        else:
            raise ScrubError(f"unknown command: {args.command}")
        report = _build_report(args.command, policy, scanned, active, waived, unused)
        _print_report(report, args.json)
        return 0 if report["ok"] else 1
    except ScrubError as exc:
        err_payload = {
            "schema": "phi9t-scrub.error/v1",
            "ok": False,
            "error": str(exc),
        }
        if getattr(args, "json", False):
            print(json.dumps(err_payload, indent=2), file=sys.stderr)
        else:
            print(f"phi9t-scrub: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
