#!/usr/bin/env python3
"""Inspect a packaged WingDXF artifact for build-environment personal data.

Recursively scans plain files and every embedded container a plain grep
cannot see into: distribution ZIP members (including the executable
inside), PyInstaller CArchive entries, PYZ modules and packages, and zip
members such as base_library.zip. CArchive/PYZ parsing uses PyInstaller's
own CArchiveReader / open_embedded_archive when PyInstaller is available
(the workflows install it before inspecting, with the same Python that
built the artifact); a strict built-in parser is the fallback.

Findings are reported only as category and count; matched personal data
itself is never printed. Parse failures, a missing embedded PYZ in an
executable, and uninspected required modules all fail the check.
Entries confirmed to hold compiled code (CArchive s/m/M entries, PYZ
module/package entries, .pyc files) are inspected through their
decoded code-object strings and fail the check if they cannot be
restored; data entries and namespace packages are distinguished.
"""

import hashlib
import io
import os
import marshal
import re
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

# User names that belong to CI runners / system accounts, not to a person.
NEUTRAL_USERS = {b"runner", b"runneradmin", b"shared", b"public",
                 b"default", b"root", b"administrator",
                 # Build account embedded in the stock macOS CPython/Tk
                 # framework binaries, not the packaging environment.
                 b"nad"}

# Every quantifier is bounded and the email pattern is anchored by a
# lookbehind: unbounded [\w.+-]+ over multi-megabyte binaries backtracks
# quadratically on long word-character runs. The TLD list keeps code
# strings such as "z@D.setdefault" from counting as an email address.
# A user name may contain spaces ("John Doe"); allow up to three
# internal single spaces, bounded, still terminated by the separator.
_USER_POSIX = rb"([^/\s'\"\\]{1,32}(?: [^/\s'\"\\]{1,32}){0,3})"
_USER_WIN = rb"([^\\\s'\"]{1,32}(?: [^\\\s'\"]{1,32}){0,3})"
PATTERNS = [
    ("home_path", re.compile(rb"(?<![A-Za-z0-9_.-])/Users/" + _USER_POSIX + rb"/")),
    ("home_path", re.compile(rb"(?<![A-Za-z0-9_.-])/home/" + _USER_POSIX + rb"/")),
    ("home_path", re.compile(rb"[A-Za-z]:\\Users\\" + _USER_WIN + rb"\\")),
    ("email", re.compile(
        rb"(?<![A-Za-z0-9._%+\-])[A-Za-z0-9._%+\-]{1,64}"
        rb"@[A-Za-z0-9.\-]{1,255}"
        # Explicit TLD list: a generic [a-z]{2} matches binary garbage
        # inside compressed/compiled data as false email addresses.
        rb"\.(?:com|net|org|edu|gov|info|biz|name|pro|museum|io|dev|me|"
        rb"jp|uk|de|fr|au|ca|us|eu|cn|kr|tw|hk|sg|nz|ch|nl|se|no|fi|dk|"
        rb"es|it|be|at|pl|ru|br|in|za|mx|ar|cl|pe|il|ae|sa|tr|id|my|th|"
        rb"vn|ph)(?![A-Za-z0-9.\-])",
        re.IGNORECASE)),
]
# Limited allowlist for third-party addresses confirmed to ship inside
# the bundled CPython / OpenSSL / Tcl-Tk components (contributor and
# project addresses, not build-environment data). There is no blanket
# exemption for bundled content: anything not listed here, by exact
# domain or by SHA-256 of the exact address, fails the check.
EMAIL_ALLOW_SUFFIXES = (b"@users.noreply.github.com", b"@example.invalid",
                        b"@example.com", b"@example.org",
                        b"@example.net", b"@python.org")
EMAIL_ALLOW_DOMAINS = {
    b"acm.org", b"egenix.com", b"five-d.com", b"gustaebel.de",
    b"iit.demokritos.gr", b"lemburg.com", b"lfw.org",
    b"nightshade.la.mastaler.com", b"openssl.org", b"pitrou.net",
    b"skippinet.com.au", b"sprymix.com", b"sweetapp.com",
    b"users.sourceforge.net", b"www.bogus.net", b"zen.co.uk",
}
# SHA-256 of exact third-party addresses in the stock CPython standard
# library, so no address itself is stored in this file or printed.
EMAIL_ALLOW_HASHES = {
    # Tk library contributors (scaling.tcl / icons.tcl copyright
    # notices in the bundled Tcl/Tk), confirmed third-party.
    "235709528f69ac75fe27f43b3f5b7fce3da52b6425ed71f7c48fddd238deb261",
    "bbcb314dc735ce64b0aa4cc874067783c266f74c6a905984a3558378163afc85",
    "0b84fb44c13177475e625312dec2e51184be1b2d849e127f3fa345f0fce0babf",
    "0ea5e84a8d854b468580f3a1a44472eaf26fe278dae0bb82d72085904bbd6662",
    "109727c97def23b79ffc4bc8e781cea59cada195906c8e4c53a5c7869bd69a62",
    "12864d26cacec3e7edd87a7bc953442398a4e757b7f62dcc5e8c54b33315890b",
    "12bd096736a8f16cf48c60e07fd645fa62a0b8cf5c6811f7de98c528d0f775a3",
    "27c16834e99fcbbbd95451e671215825ee520892768fff8fc27b5ad4c7f878a5",
    "35437ccc5b4f87f41bb3785e2ed7276bfdc1c8ffe9179a8371da19ceeff09341",
    "35e423c6d3410924e2168240072f2deee54965efe9ce0790f049f2a2ac64a963",
    "399817cef839f08a04abcc84db161de67ba8d6594addcfc384918ff6d8ef323d",
    "4eca063c8e9edb985c95f69d2ab8b30a2dcc57f985cd1c69e41aa6ceb2bdb391",
    "55ab4cb5bb18af47b75e4039af2efd6b64a861f10e1804abde4253ede55bdf25",
    "5c15278ec9813492a956b578cdced1b6f27209b6b7e37e0456b465be32ecd9e4",
    "5ed13b4750654e5832084ed5842898b31a48adb484e821cd9b824accc04185b0",
    "5f715f225d14aa3bb0f8086f909b5f2443962c496b4b8a9890375e15dac6d213",
    "603f12c91a59b33f914f19159c0ef79087f6ea6dd3ac4daafd99f92880294e3e",
    "633c869dfeddba620fc37d10b4fda45133e38bcce994ea58b0b85a770c7c476a",
    "67837a138ef05085bd4f88497c100e14b2ef560508e41d0ef2ee0f0932824c46",
    "692412c5204b9d178b962e1d6de8ab2eff0d39f127f127bc8271f7e008a72787",
    "62c7b1d40e2a2b8250d4669ed0546bf4fc666185685fa644b4302f2084edd89b",
    "714c237f9ba76cb5dcae7d8eca4f0f8b1c80d4a10384a646b8104a7cacd8b968",
    "73e3c1941106d2b6725106af750789d07134e7ac41806f1622806dc497a3dae1",
    "761b64f4b1ce7e9e265cda9d8543026441c0430a0ddd28084f3992f8291d5090",
    "76665564ff96c20768863401574446842d6f1faa27a701f00f540c13c8baee3b",
    "79527bd90d4cbee1a94174159981fd107dc144cf5a12a1990c838ddc2b965107",
    "7e8244c7f002b91d898dbf390ef46a9d8a899dda8e6396f64a9b8a0015c239d7",
    "84092f957e9c1e14ceb6fa0caa7969e2516d4610e784ed2187bce3b9ad5b69b0",
    "865e04c2b4ad9e55ed8b0a152123d5af7a23e4e8cb60dc6176f61f74f72a9b71",
    "8aebd71a42a31f63c91a51649f97aa100f4f521d8269c6de4eeaef242acb4a6a",
    "91be0b64f8a56d0e4de0039be6d0c8d93e33ff533f70ada8e07a9f9fafeb7ccf",
    "92efe35f454c518456042c90a1d4609da8741581469d4bc92c4f34648cbdbeba",
    "9d1d1371667de1c641b7c6c3ab7b6e78b97c927345f2e39038c0f0016e384387",
    "a203460c884c4ca203617cf2b373ae6de0082c7143b373e5b502c67678ccc77c",
    "a2e661f1ae12ea8f606fe23cb35f001c9bbcffc48dc05b1a34660590ceedf34b",
    "b0983d2332ff7e2b19d66922987905f9b714d9a1f64b2839255b35fd246e5a25",
    "baae62610cdad55e95ed195166a4039759424dae4fa1c89498e673cca66b1908",
    "bc82175b1e2e5cab7650273c9d9d7548032544c3be71130310b00a94f651c537",
    "bd208aafb7b23652ecb387a003daa66552cd7309ec5fad4789198716a4c0bb0b",
    "c4bda6a4039dbdfcd4db84cf2fb56b39ff0036cb17a33a85f2d8204c86af9a89",
    "c8db6082078b39a36fc7ba578121770a7e80752ae84f9333c0b547ca9fe8b6ed",
    "ccda4c1b316a6ee9c04aa12ea5477e27c5f5e65b1c86632848bb99c14f3279b7",
    "d1b6a703ea89b35a7ca7b5ccdcc373bacb308f4518c621feb6f0916e694e4692",
    "d62088ad3554ca0f7cdc0965dc37f11929fa3b53a3f4172c5e3f2efc6595d04b",
    "d909ddbe44fa43bda473dc584ec501b6b3016fd418fc39c78d5836c7419376b0",
    "db3832f5f2229ed5d55e887bc5182b640c987c75d8464b6f250825d558dc4fdd",
    "e05a973519497e4a1e850e224b31ae5aa2471494a4d3786d5e2ff4a2b9604b0d",
    "e880d75c37b05a676d801c372bd001596c5b98cea89166ea4c77e711383f6326",
    "f12d63b81504382bafbf21916a122202effd116fcf39881fc75276b33804b98f",
    "f55940e859becf0a4e4639295917c6db13eae71099196343eff3a7c31bce887c",
    "f98715f0226e76a4b8d821b14e6d0c5ed8022d406e711772ed4f161ad96407d6",
    # Remaining candidates in the Python 3.13.18 / PyInstaller 6.22.3
    # bundle (icons.tcl and libpython3.13.dylib), confirmed identical
    # in the installed Python/Tk source files: third-party, exact
    # address hashes only.
    "947175908f09fab269dbd3955706ef9c2b4f8fc2b5c61bee21912bad0f3ade93",
    "ec2242ef9080bddd1203af919f5345bf947000f011133549bde608ca921c5742",
}

COOKIE_MAGIC = b"MEI\x0c\x0b\x0a\x0b\x0e"
MAX_DEPTH = 6


class InspectionError(ValueError):
    """A container could not be parsed, or required content is missing.

    Carries only a fixed error code: raw exception messages, file
    names, paths, and addresses must never reach the log.
    """

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _stats():
    return {"files": 0, "zips": 0, "carchives": 0, "pyz": 0, "modules": 0,
            "code_objects": 0, "sysconfigdata_modules": 0,
            "parse_failures": 0}


def scan(data, findings):
    for category, pattern in PATTERNS:
        for match in pattern.finditer(data):
            if category == "home_path":
                if match.group(1).lower() in NEUTRAL_USERS:
                    continue
            else:
                # Require a plausible delimiter around the address, so
                # email-shaped byte sequences inside compressed or
                # encoded binary data are not counted. Real addresses
                # in text and in string tables are delimited.
                start, end = match.span()
                before = data[start - 1:start]
                after = data[end:end + 1]
                if before and before not in b"\x00\t\n\r <([{\'\"=:;,":
                    continue
                if after and after not in b"\x00\t\n\r >)]}\'\".,:;":
                    continue
                address = match.group(0).lower()
                if address.endswith(EMAIL_ALLOW_SUFFIXES):
                    continue
                if address.rsplit(b"@", 1)[1] in EMAIL_ALLOW_DOMAINS:
                    continue
                if hashlib.sha256(address).hexdigest() in EMAIL_ALLOW_HASHES:
                    continue
            findings[category] = findings.get(category, 0) + 1


def _scan_code_object(code, findings, stats):
    """Recursively scan a code object's strings without executing it.

    Marshal-encoded string constants are length-prefixed, so a plain
    byte scan misses addresses and paths inside compiled modules (the
    surrounding bytes are not delimiters). Walk string/bytes constants,
    nested code objects, and filename/name metadata explicitly. Only
    applied to PYZ/.pyc content from our own trusted build; the code
    object is inspected, never executed.
    """
    stack = [(code, 0)]
    seen = set()
    while stack:
        obj, depth = stack.pop()
        if depth > 100 or id(obj) in seen:
            continue
        seen.add(id(obj))
        if hasattr(obj, "co_consts"):  # code object
            stats["code_objects"] += 1
            for text in (obj.co_filename, obj.co_name,
                         getattr(obj, "co_qualname", ""),
                         *obj.co_varnames, *obj.co_names,
                         *obj.co_freevars, *obj.co_cellvars):
                stack.append((text, depth + 1))
            for const in obj.co_consts:
                stack.append((const, depth + 1))
        elif isinstance(obj, str):
            scan(b"'" + obj.encode("utf-8", "backslashreplace") + b"'",
                 findings)
        elif isinstance(obj, (bytes, bytearray)):
            scan(b"'" + bytes(obj) + b"'", findings)
        elif isinstance(obj, (tuple, frozenset, list)):
            for item in obj:
                stack.append((item, depth + 1))


def _scan_marshalled_code(data, findings, stats):
    """Scan data if it is a marshalled code object; return success."""
    try:
        code = marshal.loads(data)
    except Exception:
        return False
    if not hasattr(code, "co_consts"):
        return False
    _scan_code_object(code, findings, stats)
    return True


def _scan_compiled_code(data, findings, stats):
    """Scan an entry known to hold compiled code; fail if unreadable.

    CArchive script/module/package entries (typecodes s/m/M, including
    the gui entry point), PYZ module/package entries, and .pyc files
    are confirmed compiled code. If such an entry cannot be restored
    as a code object, a plain byte scan must not let it pass: record
    a parse failure and stop. Data entries and namespace packages
    (no data blob) are handled elsewhere and never reach here.
    """
    if not _scan_marshalled_code(data, findings, stats):
        stats["parse_failures"] += 1
        raise InspectionError("compiled_code_unparseable")


def _scan_module_payload(data, findings, stats, kind=0):
    """Scan one PYZ entry according to its TOC kind.

    Kind 0 (module) and 1 (package) hold marshalled code objects and
    are inspected strictly through their decoded strings, so findings
    are not double-counted with the raw bytes. Kind 2 is data and is
    plain-scanned. Kind 3 (namespace package) has no data blob and is
    skipped by the caller. Anything else is unparseable.
    """
    if kind in (0, 1):
        _scan_compiled_code(data, findings, stats)
    elif kind == 2:
        scan(data, findings)
    else:
        stats["parse_failures"] += 1
        raise InspectionError("pyz_entry_kind_unknown")


def _pyinstaller_readers():
    try:
        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader
    except Exception:
        return None, None
    return CArchiveReader, ZlibArchiveReader


def _scan_pyz_reader(reader, findings, stats):
    """Scan every module and package in an opened PYZ reader."""
    stats["pyz"] += 1
    for name, entry in reader.toc.items():
        kind = entry[0]
        if kind == 3:  # namespace package: no data blob
            continue
        try:
            data = reader.extract(name, raw=True)
        except Exception as error:
            stats["parse_failures"] += 1
            raise InspectionError("pyz_module_extract_failed")
        if data is None:
            stats["parse_failures"] += 1
            raise InspectionError("pyz_module_no_data")
        stats["modules"] += 1
        if name.startswith("_sysconfigdata"):
            stats["sysconfigdata_modules"] += 1
        _scan_module_payload(data, findings, stats, kind)


def _scan_pyz_manual(data, findings, stats):
    if len(data) < 12:
        raise InspectionError("pyz_too_short")
    toc_offset = struct.unpack("!i", data[8:12])[0]
    if not 12 <= toc_offset < len(data):
        raise InspectionError("pyz_toc_out_of_range")
    try:
        toc = marshal.loads(data[toc_offset:])
    except Exception as error:
        raise InspectionError("pyz_toc_unparseable")
    stats["pyz"] += 1
    for name, (kind, offset, length) in toc:
        if kind == 3:  # namespace package: no data blob
            continue
        entry = data[offset:offset + length]
        if len(entry) != length:
            stats["parse_failures"] += 1
            raise InspectionError("pyz_module_out_of_range")
        try:
            entry = zlib.decompress(entry)
        except Exception as error:
            stats["parse_failures"] += 1
            raise InspectionError("pyz_module_decompress_failed")
        stats["modules"] += 1
        if str(name).startswith("_sysconfigdata"):
            stats["sysconfigdata_modules"] += 1
        _scan_module_payload(entry, findings, stats, kind)


def scan_pyz_bytes(data, findings, stats):
    """Scan a standalone PYZ archive held in memory."""
    _carchive_reader, zlib_reader = _pyinstaller_readers()
    if zlib_reader is None:
        _scan_pyz_manual(data, findings, stats)
        return
    # delete=False: on Windows a still-open temporary file cannot be
    # reopened by the PyInstaller reader.
    with tempfile.NamedTemporaryFile(suffix=".pyz", delete=False) as handle:
        handle.write(data)
        name = handle.name
    try:
        try:
            reader = zlib_reader(name, 0)
        except Exception as error:
            stats["parse_failures"] += 1
            raise InspectionError("pyz_unparseable")
        _scan_pyz_reader(reader, findings, stats)
    finally:
        os.unlink(name)


def _cookie_plausible(data):
    """True if a trailing MEI cookie looks like a real CArchive cookie."""
    pos = data.rfind(COOKIE_MAGIC)
    if pos < 0 or pos + 88 > len(data):
        return False
    pkg_len, toc_offset, toc_len = struct.unpack("!III", data[pos + 8:pos + 20])
    pylib = data[pos + 24:pos + 88].split(b"\x00")[0]
    return (0 < pkg_len <= pos + 88 and toc_offset + toc_len <= pkg_len
            and bool(pylib) and all(32 <= byte < 127 for byte in pylib))


def _scan_carchive_manual(data, findings, stats, depth):
    pos = data.rfind(COOKIE_MAGIC)
    pkg_len, toc_offset, toc_len = struct.unpack("!III", data[pos + 8:pos + 20])
    start = pos + 88 - pkg_len
    toc = data[start + toc_offset:start + toc_offset + toc_len]
    if len(toc) != toc_len:
        raise InspectionError("carchive_toc_out_of_range")
    stats["carchives"] += 1
    pyz_seen = 0
    offset = 0
    while offset + 18 <= len(toc):
        entry_len, entry_pos, comp_len, _raw_len, flag, kind = struct.unpack(
            "!IIiiBc", toc[offset:offset + 18])
        if entry_len < 18 or offset + entry_len > len(toc) or comp_len < 0:
            stats["parse_failures"] += 1
            raise InspectionError("carchive_entry_out_of_range")
        name = toc[offset + 18:offset + entry_len].split(b"\x00")[0]
        entry = data[start + entry_pos:start + entry_pos + comp_len]
        if len(entry) != comp_len:
            stats["parse_failures"] += 1
            raise InspectionError("carchive_entry_truncated")
        if flag:
            try:
                entry = zlib.decompress(entry)
            except Exception as error:
                stats["parse_failures"] += 1
                raise InspectionError("carchive_entry_decompress_failed")
        if kind == b"z" or name.lower().endswith(b".pyz"):
            if entry[:4] != b"PYZ\x00":
                stats["parse_failures"] += 1
                raise InspectionError("embedded_pyz_unparseable")
            scan_pyz_bytes(entry, findings, stats)
            pyz_seen += 1
        elif kind in (b"s", b"m", b"M"):
            # Script/module/package entries at the CArchive top level
            # (including the gui entry point) are marshalled code
            # objects: inspect decoded strings, never plain bytes.
            stats["modules"] += 1
            _scan_compiled_code(entry, findings, stats)
        else:
            scan_bytes(entry, name.decode("utf-8", "replace"),
                       findings, stats, depth + 1)
        offset += entry_len
    if offset != len(toc):
        stats["parse_failures"] += 1
        raise InspectionError("carchive_toc_malformed")
    return pyz_seen


def scan_carchive_bytes(data, findings, stats, depth=0):
    """Scan a PyInstaller executable; return the embedded PYZ count."""
    carchive_reader, _zlib_reader = _pyinstaller_readers()
    if carchive_reader is None:
        return _scan_carchive_manual(data, findings, stats, depth)
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as handle:
        handle.write(data)
        temp_name = handle.name
    try:
        try:
            reader = carchive_reader(temp_name)
        except Exception as error:
            stats["parse_failures"] += 1
            raise InspectionError("carchive_unparseable")
        stats["carchives"] += 1
        pyz_seen = 0
        for name, entry in reader.toc.items():
            typecode = entry[4]
            if typecode == "z" or name.lower().endswith(".pyz"):
                try:
                    embedded = reader.open_embedded_archive(name)
                except Exception as error:
                    stats["parse_failures"] += 1
                    raise InspectionError("embedded_pyz_open_failed")
                _scan_pyz_reader(embedded, findings, stats)
                pyz_seen += 1
                continue
            try:
                payload = reader.extract(name)
            except Exception as error:
                stats["parse_failures"] += 1
                raise InspectionError("carchive_entry_extract_failed")
            if typecode in ("s", "m", "M"):
                # Top-level script/module/package entries (including
                # the gui entry point) are marshalled code objects.
                stats["modules"] += 1
                _scan_compiled_code(payload, findings, stats)
                continue
            scan_bytes(payload, name, findings, stats, depth + 1)
        return pyz_seen
    finally:
        os.unlink(temp_name)


def _is_appledouble(name):
    parts = name.replace("\\", "/").split("/")
    return "__MACOSX" in parts or parts[-1].startswith("._")


# AppleDouble (0x00051607) / AppleSingle (0x00051600) magic values.
APPLEDOUBLE_MAGICS = (b"\x00\x05\x16\x07", b"\x00\x05\x16\x00")


def _is_appledouble_metadata(name, data):
    """True only for AppleDouble-named data with the AppleDouble magic.

    A file merely named like metadata (e.g. ._base_library.zip) whose
    content is really a container must still be parsed as one; only
    genuine metadata is kept out of container parsing, and it is
    still plain-scanned.
    """
    return _is_appledouble(name) and data[:4] in APPLEDOUBLE_MAGICS


def _is_executable(name, data):
    if _is_appledouble(name):
        # AppleDouble resource-fork metadata in a macOS ZIP is not an
        # executable; it is still plain-scanned. The real executable
        # must still be present and inspected (require_frozen).
        return False
    # Only the frozen entry executable must carry a CArchive/PYZ: the
    # Windows .exe and the macOS bundle's Contents/MacOS binary. Other
    # Mach-O/PE binaries in the bundle are shared libraries and are
    # plain-scanned.
    lowered = name.lower()
    if lowered.endswith(".exe"):
        return True
    return "/contents/macos/" in "/" + lowered.replace("\\", "/")


def scan_bytes(data, name, findings, stats, depth=0):
    """Recursively scan one file or container member."""
    if depth > MAX_DEPTH:
        stats["parse_failures"] += 1
        raise InspectionError("container_nesting_too_deep")
    lowered = name.lower()
    if _is_appledouble_metadata(name, data):
        # Resource-fork metadata (e.g. ._base_library.zip): never a
        # container or executable, but its content is plain-scanned.
        # The real base_library.zip is parsed normally below.
        scan(data, findings)
        return
    if zipfile.is_zipfile(io.BytesIO(data)):
        stats["zips"] += 1
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    if info.is_dir():
                        continue
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        scan(archive.read(info), findings)
                        continue
                    try:
                        member = archive.read(info)
                    except Exception as error:
                        stats["parse_failures"] += 1
                        raise InspectionError("zip_member_unreadable")
                    scan_bytes(member, info.filename, findings, stats,
                               depth + 1)
        except InspectionError:
            raise
        except Exception as error:
            stats["parse_failures"] += 1
            raise InspectionError("zip_unparseable")
        return
    if lowered.endswith(".zip"):
        stats["parse_failures"] += 1
        raise InspectionError("zip_unparseable")
    if data[:4] == b"PYZ\x00" or lowered.endswith(".pyz"):
        if data[:4] != b"PYZ\x00":
            stats["parse_failures"] += 1
            raise InspectionError("pyz_unparseable")
        scan_pyz_bytes(data, findings, stats)
        return
    if _cookie_plausible(data):
        pyz_seen = scan_carchive_bytes(data, findings, stats, depth)
        scan(data, findings)
        if _is_executable(name, data) and pyz_seen == 0:
            stats["parse_failures"] += 1
            raise InspectionError("executable_no_pyz")
        return
    if _is_executable(name, data):
        # A frozen executable without a readable CArchive/PYZ cannot be
        # verified; never let it pass on a plain scan alone. Shared
        # libraries (.dylib/.so/.dll) are not executables here and are
        # plain-scanned below.
        stats["parse_failures"] += 1
        raise InspectionError("executable_no_carchive")
    if lowered.endswith(".pyc"):
        # Compiled module (e.g. in base_library.zip): 16-byte header,
        # then a marshalled code object. Inspect its decoded strings
        # instead of the raw bytes to avoid double-counting. A .pyc
        # that cannot be restored is a parse failure, not a plain
        # scan pass.
        if len(data) <= 16:
            stats["parse_failures"] += 1
            raise InspectionError("compiled_code_unparseable")
        _scan_compiled_code(data[16:], findings, stats)
        return
    scan(data, findings)


def inspect(path, require_frozen=False):
    findings = {}
    stats = _stats()
    files = [path] if path.is_file() else sorted(
        p for p in path.rglob("*") if p.is_file())
    if not files:
        raise InspectionError("no_files")
    try:
        for file in files:
            stats["files"] += 1
            scan_bytes(file.read_bytes(), str(file), findings, stats)
    except InspectionError as error:
        error.findings = findings
        error.stats = stats
        raise
    if require_frozen:
        missing = []
        if stats["carchives"] == 0:
            missing.append("carchive")
        if stats["pyz"] == 0:
            missing.append("pyz")
        if stats["modules"] == 0:
            missing.append("modules")
        if missing:
            stats["parse_failures"] += 1
            raise InspectionError("required_frozen_missing")
    return findings, stats


def _summary(findings, stats):
    parts = [f"{key}={stats[key]}" for key in
             ("files", "zips", "carchives", "pyz", "modules",
              "code_objects", "sysconfigdata_modules", "parse_failures")]
    parts += [f"{key}={value}" for key, value in sorted(findings.items())]
    return ", ".join(parts)


def main(argv):
    if len(argv) != 2:
        print("usage: check_artifact.py <artifact path>", file=sys.stderr)
        return 2
    findings, stats = {}, _stats()
    try:
        findings, stats = inspect(Path(argv[1]), require_frozen=True)
    except Exception as error:  # parse failure must stop distribution
        findings = getattr(error, "findings", findings)
        stats = getattr(error, "stats", stats)
        code = getattr(error, "code", "internal_error")
        print(f"::error::artifact check: FAILED "
              f"(code={code}; {_summary(findings, stats)})")
        return 1
    if findings:
        print(f"::error::artifact check: FAILED ({_summary(findings, stats)})")
        return 1
    print(f"artifact check: OK ({_summary(findings, stats)})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
