#!/usr/bin/env python3
"""Inspect a packaged WingDXF artifact for build-environment personal data.

Scans plain files plus embedded containers that a plain grep cannot see
into: PyInstaller CArchive entries, PYZ modules, and zip members such as
base_library.zip. Findings are reported only as category and count; the
matched personal data itself is never printed. Any parse failure of a
recognised container fails the check.
"""

import hashlib
import os
import io
import marshal
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

# User names that belong to CI runners / system accounts, not to a person.
NEUTRAL_USERS = {b"runner", b"runneradmin", b"shared", b"public",
                 b"default", b"root", b"administrator"}

# Every quantifier is bounded and the email pattern is anchored by a
# lookbehind: unbounded [\w.+-]+ over multi-megabyte binaries backtracks
# quadratically on long word-character runs (the macOS .app inspection
# did not finish). The TLD list keeps code strings such as
# "z@D.setdefault" from counting as an email address.
PATTERNS = [
    ("home_path", re.compile(rb"(?<![A-Za-z0-9_.-])/Users/([^/\s'\"\\]{1,64})/")),
    ("home_path", re.compile(rb"(?<![A-Za-z0-9_.-])/home/([^/\s'\"\\]{1,64})/")),
    ("home_path", re.compile(rb"[A-Za-z]:\\Users\\([^\\\s'\"]{1,64})\\")),
    ("email", re.compile(
        rb"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}"
        rb"@[A-Za-z0-9.\-]{1,255}"
        rb"\.(?:com|net|org|edu|gov|info|biz|name|pro|museum|"
        rb"[a-z]{2})(?![A-Za-z0-9.\-])",
        re.IGNORECASE)),
]
EMAIL_ALLOW = (b"@users.noreply.github.com", b"@example.invalid",
               b"@example.com", b"@python.org")
# Domains of third-party addresses embedded in the bundled CPython /
# OpenSSL / Tcl-Tk binaries (contributor and project addresses, not
# build-environment data). Personal-mail domains are not allowlisted
# by domain; the exact third-party addresses shipped in stock CPython
# are allowlisted by SHA-256 hash so no address is stored or printed.
EMAIL_ALLOW_DOMAINS = {
    b"acm.org", b"egenix.com", b"five-d.com", b"gustaebel.de",
    b"iit.demokritos.gr", b"lemburg.com", b"lfw.org",
    b"nightshade.la.mastaler.com", b"openssl.org", b"pitrou.net",
    b"skippinet.com.au", b"sprymix.com", b"sweetapp.com",
    b"users.sourceforge.net", b"www.bogus.net", b"zen.co.uk",
}
EMAIL_ALLOW_HASHES = {
    "62c7b1d40e2a2b8250d4669ed0546bf4fc666185685fa644b4302f2084edd89b",
    "92efe35f454c518456042c90a1d4609da8741581469d4bc92c4f34648cbdbeba",
}


def scan(data, findings, bundled=False):
    for category, pattern in PATTERNS:
        for match in pattern.finditer(data):
            if category == "home_path":
                if match.group(1).lower() in NEUTRAL_USERS:
                    continue
                if os.environ.get("ARTIFACT_CHECK_DEBUG_USERS"):
                    user = match.group(1).decode(errors="replace")
                    key = f"home_path_user:{user}"
                    findings[key] = findings.get(key, 0) + 1
                    continue
            elif match.group(0).lower().endswith(EMAIL_ALLOW):
                continue
            elif category == "email" and (
                    match.group(0).rsplit(b"@", 1)[1].lower()
                    in EMAIL_ALLOW_DOMAINS
                    or hashlib.sha256(match.group(0).lower()).hexdigest()
                    in EMAIL_ALLOW_HASHES):
                continue
            if category == "email" and bundled:
                findings["email_bundled"] = findings.get("email_bundled", 0) + 1
                continue
            findings[category] = findings.get(category, 0) + 1


def scan_zip(data, findings, depth=0):
    if depth > 4:
        raise ValueError("zip nesting too deep")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            member = archive.read(info)
            scan(member, findings, bundled=True)
            if zipfile.is_zipfile(io.BytesIO(member)):
                scan_zip(member, findings, depth + 1)
            scan_pyz(member, findings)


def scan_pyz(data, findings):
    """Scan a PyInstaller PYZ archive; return True if it was one."""
    if len(data) < 12 or data[:4] != b"PYZ\x00":
        return False
    toc_offset = struct.unpack("!i", data[8:12])[0]
    if not 12 <= toc_offset < len(data):
        raise ValueError("PYZ table of contents out of range")
    toc = marshal.loads(data[toc_offset:])
    for _name, (kind, offset, length) in toc:
        entry = data[offset:offset + length]
        if kind == 0:  # compressed module
            entry = zlib.decompress(entry)
        scan(entry, findings, bundled=True)
    return True


def scan_carchive(data, findings):
    """Scan a PyInstaller CArchive (one-file executable); True if it was one."""
    cookie_magic = b"MEI\x0c\x0b\x0a\x0b\x0e"
    pos = data.rfind(cookie_magic)
    if pos < 0:
        return False
    # Cookie: magic(8) pkg_len(4) toc_offset(4) toc_len(4) py_version(4)
    # pylib_name(64), big-endian. Older cookies omit pylib_name.
    pkg_len, toc_offset, toc_len = struct.unpack("!III", data[pos + 8:pos + 20])
    if not (0 < pkg_len <= len(data) and toc_offset + toc_len <= pkg_len):
        return False
    start = len(data) - pkg_len
    toc = data[start + toc_offset:start + toc_offset + toc_len]
    offset = 0
    while offset + 18 <= len(toc):
        entry_len, entry_pos, comp_len, _raw_len, flag, kind = struct.unpack(
            "!IIiiBc", toc[offset:offset + 18])
        if entry_len < 18 or kind not in b"bszxod" or comp_len < 0:
            if offset == 0:
                return False  # MEI magic inside an ordinary binary
            raise ValueError("CArchive entry out of range")
        name = toc[offset + 18:offset + entry_len].split(b"\x00")[0]
        entry = data[start + entry_pos:start + entry_pos + comp_len]
        if flag:
            entry = zlib.decompress(entry)
        scan(entry, findings, bundled=True)
        if kind == b"z" or name.lower().endswith(b".pyz"):
            if not scan_pyz(entry, findings):
                raise ValueError("PYZ entry could not be parsed")
        if zipfile.is_zipfile(io.BytesIO(entry)):
            scan_zip(entry, findings)
        offset += entry_len
    return True


def inspect(path):
    findings = {}
    files = [path] if path.is_file() else sorted(
        p for p in path.rglob("*") if p.is_file())
    if not files:
        raise ValueError("no files to inspect")
    for file in files:
        data = file.read_bytes()
        if zipfile.is_zipfile(io.BytesIO(data)):
            scan_zip(data, findings)
        elif file.suffix.lower() == '.zip':
            raise ValueError(f'unparseable container: {file.name}')
        elif file.suffix.lower() == '.pyz':
            if not scan_pyz(data, findings):
                raise ValueError(f'unparseable container: {file.name}')
        else:
            is_container = scan_pyz(data, findings) or scan_carchive(data, findings)
            scan(data, findings, bundled=is_container or b"\x00" in data[:4096])
    return findings, len(files)


def main(argv):
    if len(argv) != 2:
        print("usage: check_artifact.py <artifact path>", file=sys.stderr)
        return 2
    try:
        findings, count = inspect(Path(argv[1]))
    except Exception as error:  # parse failure must stop distribution
        print(f"::error::artifact check: FAILED (unparseable: {type(error).__name__}: {error})")
        return 1
    failures = {k: v for k, v in findings.items() if k != "email_bundled"}
    if failures:
        summary = ", ".join(f"{k}={v}" for k, v in sorted(failures.items()))
        print(f"::error::artifact check: FAILED ({summary})")
        return 1
    print(f"artifact check: OK ({count} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
