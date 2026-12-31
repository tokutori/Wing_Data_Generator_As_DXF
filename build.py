"""Run python3 build.py /path/to/public/checkout to refresh the browser engine."""
import ast
import json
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

# Publish the version from the same engine packaged above.
module = ast.parse((package / '__init__.py').read_text(encoding='utf-8'))
version = next(ast.literal_eval(node.value) for node in module.body
               if isinstance(node, ast.Assign) and any(
                   isinstance(t, ast.Name) and t.id == 'VERSION' for t in node.targets))
Path('version.json').write_text(json.dumps({'version': version}) + '\n', encoding='utf-8')
