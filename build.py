"""Run python3 build.py /path/to/public/checkout to refresh the browser engine."""
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
root = Path(sys.argv[1]).resolve()
package = root / 'wing_dxf'
with ZipFile('engine.zip', 'w', ZIP_DEFLATED) as bundle:
    for source in sorted([*package.glob('*.py'), *(package/'_geom').glob('*.py')]):
        if source.stem in ('gui', 'gui_preview','gui_settings', 'build_app', 'pinch_helper', '__main__'):
            continue
        bundle.write(source, source.relative_to(root))
    bundle.write(root/'LICENSE','LICENSE')
