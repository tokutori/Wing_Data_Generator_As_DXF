"""In-memory source mapping. No file paths or editor data are added to the ZIP."""
import json
from pathlib import Path
from wing_dxf import export
from wing_dxf.adapters import is_conversion_request, is_processing_settings

def load(path):
    return json.loads(path.read_bytes(), object_pairs_hook=export._unique_object)

def resolve(files, default, root):
    docs = {path: load(path) for path in files if path.suffix.lower()=='.json'}
    active = [p for p,d in docs.items() if is_processing_settings(d)]
    embedded = any(is_conversion_request(d) and 'processing' in d for d in docs.values())
    applied = bool(default and not active and not embedded)
    if applied:
        path = root/'registered.json'
        path.write_text(default, encoding='utf-8')
        docs[path] = load(path)
        if not is_processing_settings(docs[path]):
            raise ValueError('登録した設定を読み込めません。')
        files = [path,*files]
    return files,docs,applied

def run(files, default, root, collect=False):
    files,docs,applied=resolve(files,default,root)
    diagnostics,prepared=[],[]
    # Capture exactly the objects consumed by this worker's exporter, in order.
    original=export._prepare_wings
    def observe(*args,**kwargs):
        for item in original(*args,**kwargs):
            prepared.append(item)
            yield item
    try:
        if collect:
            export._prepare_wings=observe
        dest,wings,errors=export.export_wings(files,root/'output',diagnostics_out=diagnostics)
    finally:
        export._prepare_wings=original
    if errors or not dest:
        details=['　'.join(str(e[k]) for k in ('input','rib','stage','message') if k in e)
                 for e in errors]
        raise ValueError(('\n'.join(details) or '入力を確認してください。').replace(str(root/'inputs')+'/',''))
    manifest=load(dest/'manifest.json')
    records=[]
    for wing in manifest['wings']:
        path=files[wing['input_index']-1]
        doc=docs.get(path)
        ident=wing.get('identity') or {}
        index=None
        if is_conversion_request(doc):
            indices=[i for i,r in enumerate(doc['ribs'])
                     if all(r['identity'].get(k,'').strip()==ident.get(k)
                            for k in ('team','wing_id','rib_id'))]
            if len(indices)==1:
                index=indices[0]
        paths=[o['path'] for o in wing['outputs']]
        if 'master_dxf' in wing:
            paths.append(wing['master_dxf']['path'])
        records.append(dict(path=path.relative_to(root/'inputs').as_posix(),index=index,
                            identity=ident,name=wing['name'],outputs=paths))
    boards=[dict(path=b['path'],kind=b['kind'],members=b['members'],wing=b['wing'])
            for b in manifest.get('nesting',[])]
    model=dict(records=records,boards=boards)
    notices=diagnostics[0]['notices'] if diagnostics else []
    return dest,model,prepared,applied,'\n'.join(map(str,notices))
