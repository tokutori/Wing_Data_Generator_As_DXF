"""Choose one numeric release title for both platform builds."""
import os
import re
import runpy
import subprocess


def version(value):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value):
        raise ValueError(f'Expected major.minor.patch, got {value!r}')
    return tuple(map(int, value.split('.')))


def choose(base, tags, requested=None):
    if requested is not None:
        return version(requested.removeprefix('v'))
    latest = (0, 0, 0)
    for tag in tags:
        if tag.startswith('v'):
            try:
                latest = max(latest, version(tag[1:]))
            except ValueError:
                continue
    major, minor, patch = latest
    return max(version(base), (major, minor, patch + 1))


if __name__ == '__main__':
    base = runpy.run_path('wing_dxf/__init__.py')['VERSION']
    tags = subprocess.check_output(['git', 'tag', '--list', 'v*'], text=True)
    requested = os.environ['GITHUB_REF_NAME'] if os.environ['GITHUB_REF_TYPE'] == 'tag' else None
    number = choose(base, tags.splitlines(), requested)
    print('.'.join(map(str, number)))
