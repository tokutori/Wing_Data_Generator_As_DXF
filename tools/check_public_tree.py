#!/usr/bin/env python3
"""Fail if the public tree contains secrets or local-only data.

Generic patterns only: no team-specific values are embedded here.
Team-specific comparison values, if ever needed, belong in a
non-public environment, never in this file.  Findings are reported
as category and count only, so CI logs never reproduce a match.
"""

import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Files that must never be tracked in the public tree.
FORBIDDEN_NAMES = {"settings.json", "manifest.json"}
FORBIDDEN_SUFFIXES = (".dxf", ".local.json", ".local.svg", ".pem", ".key")
FORBIDDEN_DIRS = {"local", "results", "build", "dist", "__pycache__"}

PATTERNS = {
    "private_key": re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY"),
    "github_token": re.compile(
        r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
    "aws_access_key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "secret_assignment": re.compile(
        r"(?i)(api[_-]?key|password|passwd|secret|access[_-]?token)"
        r"\s*[:=]\s*['\"][^'\"]{6,}['\"]"),
    "email_address": re.compile(
        r"[A-Za-z0-9._%+-]+@(?!(?:example\.(?:com|org|net|invalid)|"
        r"users\.noreply\.github\.com)\b)"
        r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "absolute_home_path": re.compile(r"/(?:Users|home)/[^\s'\"\)\]]+"),
    "absolute_windows_user_path": re.compile(
        r"[A-Za-z]:\\\\?(?:Users|Documents and Settings)\\\\?[^\s'\"]*"),
}


def tracked_files():
    try:
        output = subprocess.check_output(
            ["git", "ls-files"], cwd=ROOT, text=True)
        names = [line for line in output.splitlines() if line]
        if names:
            return [ROOT / name for name in names]
    except (OSError, subprocess.CalledProcessError):
        pass
    return [path for path in ROOT.rglob("*")
            if path.is_file() and ".git" not in path.parts]


def main():
    findings = Counter()
    for path in tracked_files():
        relative = path.relative_to(ROOT)
        if (path.name in FORBIDDEN_NAMES
                or path.name.endswith(FORBIDDEN_SUFFIXES)
                or FORBIDDEN_DIRS & set(relative.parts[:-1])):
            findings["forbidden_tracked_file"] += 1
            continue
        if path in (Path(__file__).resolve(),
                    ROOT / 'tools' / 'check_artifact.py'):
            continue  # the patterns themselves
        try:
            text = path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            findings["unreadable_file"] += 1
            continue
        for category, pattern in PATTERNS.items():
            findings[category] += len(pattern.findall(text))
    findings = {k: v for k, v in findings.items() if v}
    if findings:
        for category in sorted(findings):
            print(f"public-tree check: {category}: {findings[category]}")
        print("public-tree check: FAILED (values are not printed)")
        return 1
    print("public-tree check: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
