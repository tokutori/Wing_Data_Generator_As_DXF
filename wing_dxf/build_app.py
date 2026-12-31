"""Build and verify the standalone Wing DXF app on its target platform."""

import argparse
import importlib
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import sysconfig
import tempfile


PACKAGE = Path(__file__).resolve().parent
PROJECT = PACKAGE.parent
RESULTS = PACKAGE / 'results' / 'app'
EXAMPLES = ('example.json', 'sample-rib-07.csv', 'sample-rib-07.json', 'ribs_from_dat.csv', 'naca3418.dat',
            'team_b/ribs.csv', 'team_b/naca3418.dat',
            'team_b/conversion_request.json', 'team_b/processing.json',
            'team_b/rib_processing.json',
            'team_b/triangle_balsa_processing.json',
            'team_b/support_balsa_processing.json')

# The geometry modules use importlib to load these siblings by filename.
# Analysis must also see them so that their standard-library imports are frozen.
DYNAMIC_MODULES = (
    'balsa_geometry', 'guide_detection', 'inner_outline', 'offset_lines',
    'output_policy', 'performance', 'profile_geometry',
    'single_dxf_frames', 'single_dxf_structure',
    'structural_detection', 'triangle_details', 'triangle_region',
)


def _target():
    architecture = platform.machine().lower()
    if sys.platform == 'win32' and architecture in ('amd64', 'x86_64') and struct.calcsize('P') == 8:
        return 'windows-x64', 'WingDXF', ('--onefile',)
    if sys.platform == 'darwin' and architecture == 'arm64':
        return 'macos-arm64', '翼DXF', (
            '--onedir', '--target-architecture', 'arm64',
            '--osx-bundle-identifier', 'org.example.wingdxf',
        )
    raise RuntimeError('ビルドには対象OSのWindows x64またはApple SiliconのMacが必要です。')


def _example_destination(example):
    return Path('wing_dxf/examples') / Path(example).parent


# Split literals so the pattern itself is not a home path in the tree.
# A user name may contain spaces; allow up to three internal single
# spaces, bounded, still terminated by the separator.
_HOME_PATH = re.compile(
    '(?:/' + 'Users/[^/\\s\'"]{1,32}(?: [^/\\s\'"]{1,32}){0,3}'
    '|/' + 'home/[^/\\s\'"]{1,32}(?: [^/\\s\'"]{1,32}){0,3}'
    '|[A-Za-z]:\\\\' + 'Users\\\\[^\\\\\\s\'"]{1,32}'
    '(?: [^\\\\\\s\'"]{1,32}){0,3})')


def _sanitize_value(value):
    if isinstance(value, str):
        return _HOME_PATH.sub('/build', value)
    if isinstance(value, (list, tuple)):
        return type(value)(_sanitize_value(item) for item in value)
    if isinstance(value, dict):
        return {key: _sanitize_value(item) for key, item in value.items()}
    return value


def _write_sanitized_sysconfigdata(directory):
    """Write a copy of the sysconfig data module with home paths removed.

    The stock _sysconfigdata module records the Python build
    environment's home directory (for example a uv-managed interpreter
    under the builder's home), and PyInstaller freezes it verbatim.
    HOME redirection cannot change data already present in that module,
    so the build supplies a sanitized replacement module ahead of the
    standard library on the analysis path.
    """
    if sys.platform == 'win32':
        # Windows CPython ships no _sysconfigdata module with embedded
        # build-environment data; nothing to sanitize.
        return None
    name = sysconfig._get_sysconfigdata_name()
    try:
        module = importlib.import_module(name)
        variables = _sanitize_value(dict(module.build_time_vars))
    except (ImportError, AttributeError):
        # Windows CPython ships no _sysconfigdata module; there is no
        # embedded build-environment data to sanitize.
        return None
    path = Path(directory) / (name + '.py')
    path.write_text(
        '# Sanitized at build time: build-environment home paths removed.\n'
        f'build_time_vars = {variables!r}\n', encoding='utf-8')
    return name


def _build(output, name, platform_options):
    requirements = PACKAGE / 'requirements-build.txt'
    expected = requirements.read_text(encoding='utf-8').strip()
    try:
        installed = f"PyInstaller=={version('PyInstaller')}"
    except PackageNotFoundError:
        installed = None
    if installed != expected:
        raise RuntimeError(f'`python -m pip install -r wing_dxf/{requirements.name}` でビルド用の依存関係を準備してください。')
    try:
        import tkinter
    except ImportError as error:
        raise RuntimeError('Tkinter付きのPythonでビルドしてください。') from error
    print(f'Python {platform.python_version()} / Tk {tkinter.TkVersion} / {installed}', flush=True)

    command = [
        sys.executable, '-m', 'PyInstaller', '--noconfirm', '--windowed', '--noupx',
        '--name', name, '--paths', str(PROJECT), '--exclude-module', 'adsk',
        '--distpath', str(output / 'dist'), '--workpath', str(output / 'work'),
        '--specpath', str(output / 'spec'),
        *platform_options,
    ]
    for example in EXAMPLES:
        destination = _example_destination(example)
        command.extend(('--add-data',
                        f'{PACKAGE / "examples" / example}:{destination}'))
    for module in DYNAMIC_MODULES:
        command.extend((
            '--add-data', f'{PACKAGE / "_geom" / (module + ".py")}:wing_dxf/_geom',
            '--hidden-import', f'wing_dxf._geom.{module}',
        ))
    command.append(str(PACKAGE / 'gui.py'))
    # Keep build-environment personal paths out of the frozen artifact:
    # point home-directory variables at a neutral directory and drop the
    # user name, so embedded modules cannot record the builder's home.
    # The stock _sysconfigdata module already contains the Python build
    # environment's home path, so also supply a sanitized replacement
    # module ahead of the standard library on the analysis path.
    env = {k: v for k, v in os.environ.items()
           if k not in ('USER', 'USERNAME', 'LOGNAME')}
    with tempfile.TemporaryDirectory(prefix='wingdxf-build-home-') as home, \
            tempfile.TemporaryDirectory(prefix='wingdxf-sysconfig-') as cleaned:
        module_name = _write_sanitized_sysconfigdata(cleaned)
        print(f'sysconfigdata sanitized: {module_name}', flush=True)
        if module_name is not None:
            # Ahead of the project path, so analysis finds the cleaned
            # module before the standard-library original.
            command[command.index('--paths'):command.index('--paths')] = [
                '--paths', cleaned, '--hidden-import', module_name]
        env.update(HOME=home, USERPROFILE=home, PYTHONDONTWRITEBYTECODE='1')
        subprocess.run(command, cwd=PROJECT, check=True, env=env)


def _receipt_ok(receipt, expected_hashes):
    # errors=2 is one invalid JSON plus one duplicate nesting
    # hold; the stage breakdown must match exactly so
    # an unexpected error cannot substitute for an expected one.
    return (isinstance(receipt, dict) and receipt.get('ok') is True
            and all(type(receipt.get(key)) is int
                    and receipt[key] == value
                    for key, value in (('wings', 2), ('dxf_files', 6),
                                       ('errors', 2),
                                       ('gcode_preparations', 2)))
            and receipt.get('error_stages') == ['入力', '板取り保留']
            and receipt.get('sha256') == {'csv': expected_hashes,
                                           'json': expected_hashes})


def _verify(output, executable):
    expected_hashes = json.loads((PACKAGE / 'benchmark.json').read_bytes())['output_sha256']
    excluded = {
        'PYTHONHOME', 'PYTHONPATH', 'PYTHONEXECUTABLE', 'VIRTUAL_ENV',
        'TCL_LIBRARY', 'TK_LIBRARY', 'TCLLIBPATH', 'DYLD_LIBRARY_PATH', 'DYLD_FRAMEWORK_PATH',
    }
    env = {name: value for name, value in os.environ.items() if name.upper() not in excluded}
    if sys.platform == 'win32':
        windows = Path(os.environ['SystemRoot'])
        env['PATH'] = os.pathsep.join((str(windows / 'System32'), str(windows)))
    else:
        env['PATH'] = os.defpath

    with tempfile.TemporaryDirectory(prefix='wing-dxf-app-test-') as temporary:
        report = Path(temporary) / 'self-test.json'
        process = subprocess.run([str(executable), '--self-test', str(report)],
                                 cwd=temporary, env=env, timeout=240)
        if not report.is_file():
            raise RuntimeError(f'配布アプリの自己試験結果がありません。終了コード {process.returncode}')
        payload = report.read_bytes()
        receipt = json.loads(payload)
        if process.returncode != 0 or not _receipt_ok(receipt, expected_hashes):
            raise RuntimeError(f'配布アプリの自己試験結果が基準と異なります。終了コード {process.returncode} / {receipt}')
        (output / 'self-test.json').write_bytes(payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description='翼DXFの配布アプリをビルドします。')
    parser.add_argument('--verify', action='store_true', help='ビルド済みのアプリで自己試験を実行します。')
    args = parser.parse_args(argv)
    try:
        target, name, platform_options = _target()
        output = RESULTS / target
        macos = target == 'macos-arm64'
        artifact = output / 'dist' / (name + ('.app' if macos else '.exe'))
        executable = artifact / 'Contents' / 'MacOS' / name if macos else artifact
        if not args.verify:
            _build(output, name, platform_options)
        if not executable.is_file():
            raise RuntimeError(f'配布アプリを確認できません。{artifact}')
        if args.verify:
            _verify(output, executable)
            print(output / 'self-test.json')
        else:
            print(artifact)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
