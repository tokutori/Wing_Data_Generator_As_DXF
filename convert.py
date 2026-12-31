import io
import json
import os
from pathlib import Path
import zipfile
from wing_dxf import export
from wing_dxf.adapters import (is_conversion_request, is_processing_settings,
                               parse_processing_settings)


def validate_default(text):
    data = json.loads(text, object_pairs_hook=export._unique_object)
    if not is_processing_settings(data) or parse_processing_settings(data) is None:
        raise ValueError('処理設定JSONまたはチーム用ルールJSONを選択してください。')
    return data.get('team', '').strip()


def explicit_settings(files):
    for path in files:
        if path.suffix.lower() != '.json':
            continue
        data = json.loads(path.read_bytes(), object_pairs_hook=export._unique_object)
        if is_processing_settings(data) or (is_conversion_request(data) and 'processing' in data):
            return True
    return False


# One worker, one private in-memory filesystem, one writer. No native renameat2.
def publish(source, target):
    if os.path.lexists(target):
        raise FileExistsError(target)
    os.rename(source, target)

export._rename_no_replace = publish

def convert(selection):
    diagnostics = []
    files = [Path('/inputs') / name for name in json.loads(selection)]
    applied = False
    if default_text and not explicit_settings(files):
        validate_default(default_text)
        # Keep the registered copy outside selectable inputs and their relative paths.
        default = Path('/registered.json')
        default.write_text(default_text, encoding='utf-8')
        files.insert(0, default)
        applied = True
    dest, wings, errors = export.export_wings(
        files, Path('/output'), diagnostics_out=diagnostics)
    if errors or not dest:
        messages = ['　'.join(str(e[k]) for k in ('input','rib','stage','message') if k in e)
                    for e in errors]
        raise ValueError(('\n'.join(messages) or '入力を確認してください。').replace('/inputs/',''))
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as z:
        for item in sorted(dest.rglob('*')):
            if item.is_file():
                z.write(item, item.relative_to(dest).as_posix())
    notices = diagnostics[0]['notices'] if diagnostics else []
    return data.getvalue(), applied, len(wings), '\n'.join(map(str, notices))

try:
    if validate_only and edit:
        if original_text:
            json.loads(original_text, object_pairs_hook=export._unique_object)
        doc = json.loads(default_text, object_pairs_hook=export._unique_object)
        if is_conversion_request(doc) and 'processing' in doc:
            from wing_dxf.adapters import parse_processing
            parse_processing(doc['processing'])
        else:
            validate_default(default_text)
        status_json = json.dumps(dict(ok=True))
    elif validate_only:
        status_json = json.dumps(dict(team=validate_default(default_text)))
    else:
        archive, applied, count, notices = convert(selection)
        status_json = json.dumps(dict(count=count, notices=notices, applied=applied))
except (OSError, ValueError, TypeError, RuntimeError) as error:
    status_json = json.dumps(dict(error=str(error) or '入力内容を確認してください。'))
status_json
