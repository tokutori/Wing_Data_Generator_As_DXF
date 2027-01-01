import io
import project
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


# One worker, one private in-memory filesystem, one writer. No native renameat2.
def publish(source, target):
    if os.path.lexists(target):
        raise FileExistsError(target)
    os.rename(source, target)

export._rename_no_replace = publish

def convert(selection):
    files = [Path('/inputs') / name for name in json.loads(selection)]
    dest,model,_,applied,notices = project.run(files,default_text,Path('/'))
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as z:
        for item in sorted(dest.rglob('*')):
            if item.is_file():
                z.write(item, item.relative_to(dest).as_posix())
    return data.getvalue(), applied, model, notices

try:
    if validate_only and edit:
        if original_text:
            json.loads(original_text, object_pairs_hook=export._unique_object)
        doc = json.loads(candidate_text, object_pairs_hook=export._unique_object)
        if is_conversion_request(doc) and 'processing' in doc:
            from wing_dxf.adapters import parse_processing
            parse_processing(doc['processing'])
        else:
            validate_default(candidate_text)
        if json.loads(selection):
            convert(selection)
        status_json = json.dumps(dict(ok=True))
    elif validate_only:
        status_json = json.dumps(dict(team=validate_default(default_text)))
    else:
        archive, applied, model, notices = convert(selection)
        status_json = json.dumps(dict(model=model, count=len(model["records"]), notices=notices, applied=applied))
except (OSError, ValueError, TypeError, RuntimeError) as error:
    status_json = json.dumps(dict(error=str(error) or '入力内容を確認してください。'))
status_json
