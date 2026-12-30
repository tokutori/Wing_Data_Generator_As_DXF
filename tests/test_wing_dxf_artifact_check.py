"""Tests for tools/check_artifact.py (packaged-artifact inspection)."""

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
    body = bytearray(b'PYZ\x00' + b'\x00' * 8)
    toc = []
    for name, payload in modules.items():
        compressed = zlib.compress(payload)
        toc.append((name, (0, len(body), len(compressed))))
        body += compressed
    toc_offset = len(body)
    body += marshal.dumps(toc)
    body[8:12] = struct.pack('!i', toc_offset)
    return bytes(body)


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
        pyz = make_pyz({'_sysconfigdata': b"p = '" + b'/' + b"home/someone/python'\n"})
        findings = self.inspect_bytes('PYZ.pyz', pyz)
        self.assertEqual(findings.get('home_path'), 1)

    def test_runner_paths_are_neutral(self):
        data = b'/' + b'Users/runner/work /' + b'home/runner/work C:' + b'\\Users\\runneradmin\\work'
        self.assertEqual(self.inspect_bytes('x.bin', data), {})

    def test_unparseable_zip_fails(self):
        with self.assertRaises(Exception):
            self.inspect_bytes('bad.zip', b'PK\x03\x04broken')


if __name__ == '__main__':
    unittest.main()
