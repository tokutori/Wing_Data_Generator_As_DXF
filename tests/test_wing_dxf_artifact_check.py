"""Tests for tools/check_artifact.py (packaged-artifact inspection)."""

import contextlib
import io
import marshal
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import check_artifact  # noqa: E402


def make_pyz(modules):
    # modules: name -> payload, or name -> (kind, payload).
    # kind 0 = module, 1 = package, 2 = data, 3 = namespace package.
    body = bytearray(b'PYZ\x00' + b'\x00' * 8)
    toc = []
    for name, payload in modules.items():
        kind, payload = payload if isinstance(payload, tuple) else (0, payload)
        if kind == 3:
            toc.append((name, (3, len(body), 0)))
            continue
        compressed = zlib.compress(payload)
        toc.append((name, (kind, len(body), len(compressed))))
        body += compressed
    toc_offset = len(body)
    body += marshal.dumps(toc)
    body[8:12] = struct.pack('!i', toc_offset)
    return bytes(body)


def compiled(source, filename='fictional_mod.py'):
    if isinstance(source, bytes):
        source = source.decode()
    return marshal.dumps(compile(source, filename, 'exec'))


def make_carchive(entries):
    # entries: name -> (typecode, payload); builds a minimal PyInstaller
    # CArchive appended to a fake executable header.
    body = bytearray()
    toc = bytearray()
    for name, (typecode, payload) in entries.items():
        # PyInstaller stores the embedded PYZ uncompressed so that
        # open_embedded_archive can seek into it directly.
        compressed = payload if typecode == 'z' else zlib.compress(payload)
        entry_len = 18 + len(name) + 1
        entry_len += (-entry_len) % 16
        toc += struct.pack('!IIiiBc', entry_len, len(body), len(compressed),
                           len(payload), 0 if typecode == 'z' else 1,
                           typecode.encode())
        toc += name.encode() + b'\x00' * (entry_len - 18 - len(name))
        body += compressed
    pkg_len = len(body) + len(toc) + 88
    cookie = struct.pack('!8sIIII64s', b'MEI\x0c\x0b\x0a\x0b\x0e',
                         pkg_len, len(body), len(toc), 313,
                         b'libpython3.13.dylib')
    return b'FAKE-EXECUTABLE-HEADER' + bytes(body) + bytes(toc) + cookie


class ArtifactCheckTests(unittest.TestCase):
    def inspect_bytes(self, name, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(data)
            return check_artifact.inspect(path)[0]

    def test_clean_zip_passes(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('mod.py', 'x = 1\n')
        self.assertEqual(self.inspect_bytes('base_library.zip', buf.getvalue()), {})

    def test_home_path_inside_zip_member_is_found(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('_sysconfigdata.py', "prefix = '" + '/' + "Users/someone/.local'\n")
        findings = self.inspect_bytes('base_library.zip', buf.getvalue())
        self.assertEqual(findings.get('home_path'), 1)

    def test_home_path_inside_pyz_module_is_found(self):
        pyz = make_pyz({'_sysconfigdata': compiled("p = '" + '/' + "home/someone/python'\n")})
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('home_path'), 1)

    def test_runner_paths_are_neutral(self):
        data = b'/' + b'Users/runner/work /' + b'home/runner/work C:' + b'\\Users\\runneradmin\\work'
        self.assertEqual(self.inspect_bytes('x.bin', data), {})

    def test_unparseable_zip_fails(self):
        with self.assertRaises(Exception):
            self.inspect_bytes('bad.zip', b'PK\x03\x04broken')

    def test_home_path_in_sysconfigdata_inside_zip_executable_is_found(self):
        # Real-build equivalent: distribution ZIP -> .app executable ->
        # CArchive -> PYZ -> _sysconfigdata module with a home path.
        pyz = make_pyz({
            '_sysconfigdata__darwin_darwin': compiled(
                "p = '" + '/' + "Users/fictional-builder/.local/python'\n"),
            'wing_dxf.gui': compiled('x = 1\n'),
        })
        exe = make_carchive({'PYZ.pyz': ('z', pyz)})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('WingDXF.app/Contents/MacOS/WingDXF', exe)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'WingDXF-macos-arm64.zip'
            path.write_bytes(buf.getvalue())
            findings, stats = check_artifact.inspect(path, require_frozen=True)
        self.assertEqual(findings.get('home_path'), 1)
        self.assertEqual(stats['carchives'], 1)
        self.assertEqual(stats['pyz'], 1)
        self.assertEqual(stats['sysconfigdata_modules'], 1)
        self.assertGreaterEqual(stats['modules'], 2)

    def test_embedded_email_in_pyz_package_is_found(self):
        pyz = make_pyz({
            'some_package': (1, compiled(
                "contact = 'fictional-person@"
                + "fictional-mail.invalid-domain.com'\n")),
            'some_package.sub': compiled('x = 1\n'),
            'namespace_pkg': (3, b''),
        })
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('email'), 1)

    def test_unparseable_pyz_fails(self):
        with self.assertRaises(Exception):
            self.inspect_bytes('PYZ.pyz', b'PYZ\x00' + b'\x00' * 4
                               + struct.pack('!i', 9999) + b'junk')

    def test_executable_without_pyz_fails(self):
        exe = make_carchive({'data.txt': ('x', b'hello\n')})
        with self.assertRaises(Exception):
            self.inspect_bytes('WingDXF.exe', exe)

    def test_executable_without_carchive_fails(self):
        with self.assertRaises(Exception):
            self.inspect_bytes('WingDXF.exe', b'MZ' + b'\x00' * 128)

    def test_require_frozen_rejects_plain_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('mod.py', 'x = 1\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'plain.zip'
            path.write_bytes(buf.getvalue())
            with self.assertRaises(Exception):
                check_artifact.inspect(path, require_frozen=True)

    def test_spaced_user_names_are_found(self):
        cases = [
            b"p = '" + b'/' + b"Users/Fictional Builder/.local/python'\n",
            b"p = '" + b'/' + b"home/fictional builder/python'\n",
            b"p = 'C:" + b'\\' + b"Users" + b'\\' + b"Fictional Builder"
            + b'\\' + b"AppData'\n",
        ]
        for data in cases:
            findings = self.inspect_bytes('x.bin', data)
            self.assertEqual(findings.get('home_path'), 1, data)

    def test_spaced_user_name_in_pyz_sysconfigdata_is_found(self):
        pyz = make_pyz({
            '_sysconfigdata__darwin_darwin': compiled(
                "p = '" + '/' + "Users/Fictional Builder/.local'\n"),
        })
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('home_path'), 1)

    def test_sanitize_removes_spaced_user_names(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from wing_dxf import build_app
        for value in ('/' + 'Users/Fictional Builder/.local/python',
                      '/' + 'home/fictional builder/python',
                      'C:' + '\\' + 'Users' + '\\' + 'Fictional Builder'
                      + '\\' + 'AppData'):
            cleaned = build_app._sanitize_value(value)
            self.assertNotIn('Fictional', cleaned)
            self.assertNotIn('fictional', cleaned)

    def test_appledouble_is_not_an_executable(self):
        pyz = make_pyz({'wing_dxf.gui': compiled('x = 1\n')})
        exe = make_carchive({'PYZ.pyz': ('z', pyz)})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('WingDXF.app/Contents/MacOS/WingDXF', exe)
            z.writestr('WingDXF.app/Contents/MacOS/._WingDXF',
                       b'\x00\x05\x16\x07' + b'\x00' * 64)
            z.writestr('__MACOSX/WingDXF.app/Contents/MacOS/._WingDXF',
                       b'\x00\x05\x16\x07' + b'\x00' * 64)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'WingDXF-macos-arm64.zip'
            path.write_bytes(buf.getvalue())
            findings, stats = check_artifact.inspect(path, require_frozen=True)
        self.assertEqual(findings, {})
        self.assertEqual(stats['carchives'], 1)

    def test_appledouble_alone_does_not_satisfy_frozen(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('WingDXF.app/Contents/MacOS/._WingDXF',
                       b'\x00\x05\x16\x07' + b'\x00' * 64)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'only-appledouble.zip'
            path.write_bytes(buf.getvalue())
            with self.assertRaises(Exception):
                check_artifact.inspect(path, require_frozen=True)

    def test_bundled_tk_contributor_address_is_allowed(self):
        # scaling.tcl copyright notice address (split literal).
        data = b'Copyright <csaba.nemethi@' + b't-online.de>\n'
        self.assertEqual(self.inspect_bytes('scaling.tcl', data), {})

    def test_email_shaped_binary_garbage_is_not_counted(self):
        data = b'\xff\xfeabc@' + b'fictional-domain.com\xff\xfe'
        self.assertEqual(self.inspect_bytes('lib.bin', data), {})
        quoted = b"contact = 'fictional-person@" + b"fictional-mail.com'\n"
        findings = self.inspect_bytes('x.bin', quoted)
        self.assertEqual(findings.get('email'), 1)

    def test_confirmed_third_party_hashes_are_allowed(self):
        # icons.tcl / libpython3.13.dylib candidates from the
        # Python 3.13.18 bundle, confirmed in the installed sources.
        for digest in (
                '947175908f09fab269dbd3955706ef9c2b4f8fc2b5c61bee21912bad0f3ade93',
                'ec2242ef9080bddd1203af919f5345bf947000f011133549bde608ca921c5742'):
            self.assertIn(digest, check_artifact.EMAIL_ALLOW_HASHES)

    def test_appledouble_base_library_is_metadata_not_broken_zip(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, 'w') as z:
            z.writestr('mod.py', 'x = 1\n')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('WingDXF.app/Contents/Frameworks/base_library.zip',
                       inner.getvalue())
            z.writestr(
                'WingDXF.app/Contents/Frameworks/._base_library.zip',
                b'\x00\x05\x16\x07' + b'\x00' * 64)
            z.writestr(
                '__MACOSX/WingDXF.app/Contents/Frameworks/._base_library.zip',
                b'\x00\x05\x16\x07' + b'\x00' * 64)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'WingDXF-macos-arm64.zip'
            path.write_bytes(buf.getvalue())
            findings, stats = check_artifact.inspect(path)
        self.assertEqual(findings, {})
        # Outer ZIP + real base_library.zip; AppleDouble not parsed.
        self.assertEqual(stats['zips'], 2)

    def test_appledouble_content_is_still_plain_scanned(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('._base_library.zip',
                       b'\x00\x05\x16\x07' + b'/' +
                       b'Users/fictional-builder/secret')
        findings = self.inspect_bytes('dist.zip', buf.getvalue())
        self.assertEqual(findings.get('home_path'), 1)

    def test_appledouble_name_with_real_zip_is_still_parsed(self):
        # A container hiding behind a metadata name (no AppleDouble
        # magic) must not bypass container inspection.
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, 'w') as z:
            z.writestr('_sysconfigdata.py',
                       "p = '" + '/' + "Users/fictional-builder/.local'\n")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.writestr('._base_library.zip', inner.getvalue())
        findings = self.inspect_bytes('dist.zip', buf.getvalue())
        self.assertEqual(findings.get('home_path'), 1)

    def test_compiled_code_constants_in_pyz_are_found(self):
        source = (
            "contact = 'fictional-person@" + "fictional-mail.com'\n"
            "def helper():\n"
            "    return '" + '/' + "Users/fictional-builder/.local'\n"
            "raise SystemExit('must not execute')\n")
        payload = marshal.dumps(compile(source, 'fictional_mod.py',
                                        'exec'))
        pyz = make_pyz({'fictional_mod': payload})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'PYZ.pyz'
            path.write_bytes(pyz)
            findings, stats = check_artifact.inspect(path)
        self.assertEqual(findings.get('email'), 1)
        self.assertEqual(findings.get('home_path'), 1)
        self.assertGreaterEqual(stats['code_objects'], 2)

    def test_compiled_code_filename_in_pyz_is_found(self):
        payload = marshal.dumps(compile(
            'x = 1\n', '/' + 'Users/fictional-builder/mod.py', 'exec'))
        pyz = make_pyz({'fictional_mod': payload})
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('home_path'), 1)

    def test_carchive_top_level_code_entries_are_found(self):
        # CArchive s/m/M entries (including the gui entry point) hold
        # marshalled code objects, like PYZ modules.
        source = (
            "contact = 'fictional-person@" + "fictional-mail.com'\n"
            "def helper():\n"
            "    return '" + '/' + "Users/fictional-builder/.local'\n")
        for typecode, name in (('s', 'gui'), ('m', 'fictional_mod'),
                               ('M', 'fictional_pkg')):
            exe = make_carchive({
                name: (typecode, compiled(source)),
                'PYZ.pyz': ('z', make_pyz(
                    {'wing_dxf.gui': compiled('x = 1\n')})),
            })
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'WingDXF.exe'
                path.write_bytes(exe)
                findings, stats = check_artifact.inspect(
                    path, require_frozen=True)
            self.assertEqual(findings.get('email'), 1, typecode)
            self.assertEqual(findings.get('home_path'), 1, typecode)
            self.assertGreaterEqual(stats['code_objects'], 2, typecode)

    def test_carchive_code_filename_is_found(self):
        exe = make_carchive({
            'gui': ('s', compiled(
                'x = 1\n', '/' + 'Users/fictional-builder/gui.py')),
            'PYZ.pyz': ('z', make_pyz(
                {'wing_dxf.gui': compiled('x = 1\n')})),
        })
        findings = self.inspect_bytes('WingDXF.exe', exe)
        self.assertEqual(findings.get('home_path'), 1)

    def test_unparseable_carchive_code_entry_fails(self):
        for typecode in ('s', 'm', 'M'):
            exe = make_carchive({
                'gui': (typecode, b'not a marshalled code object'),
                'PYZ.pyz': ('z', make_pyz(
                    {'wing_dxf.gui': compiled('x = 1\n')})),
            })
            with self.assertRaises(
                    check_artifact.InspectionError, msg=typecode):
                self.inspect_bytes('WingDXF.exe', exe)

    def test_unparseable_pyz_code_entry_fails(self):
        for kind in (0, 1):
            pyz = make_pyz({'fictional_mod': (kind, b'not marshalled')})
            with self.assertRaises(
                    check_artifact.InspectionError, msg=str(kind)):
                self.inspect_bytes('PYZ.pyz', pyz)

    def test_pyz_data_and_namespace_entries_are_distinguished(self):
        # Data entries are plain-scanned; namespace packages have no
        # data blob. Neither is forced through code restoration.
        pyz = make_pyz({
            'fictional_data': (2, b"contact = 'fictional-person@"
                               + b"fictional-mail.com'\n"),
            'namespace_pkg': (3, b''),
            'clean_mod': compiled('x = 1\n'),
        })
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('email'), 1)

    def test_unparseable_pyc_fails(self):
        with self.assertRaises(check_artifact.InspectionError):
            self.inspect_bytes('fictional_mod.pyc',
                               b'\x00' * 16 + b'not marshalled')

    def test_compiled_pyc_constants_are_found(self):
        payload = b'\x00' * 16 + compiled(
            "contact = 'fictional-person@" + "fictional-mail.com'\n")
        findings = self.inspect_bytes('fictional_mod.pyc', payload)
        self.assertEqual(findings.get('email'), 1)

    def test_failure_log_has_code_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fictional-person-secret.zip'
            path.write_bytes(b'PK\x03\x04broken')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = check_artifact.main(
                    ['check_artifact.py', str(path)])
        self.assertEqual(result, 1)
        logged = out.getvalue()
        self.assertIn('code=', logged)
        self.assertNotIn('fictional-person', logged)
        self.assertNotIn(str(path), logged)


if __name__ == '__main__':
    unittest.main()
