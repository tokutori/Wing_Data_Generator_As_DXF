"""Read-only parametric preview in a dedicated, short-lived browser worker."""
import json
from wing_dxf import preview_geometry as pg
from wing_dxf.adapters import _parse_airfoil
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_port import plan_from_settings, master_from_plan

def compute(params):
    d = params['processing']
    rib = params['rib']
    design = DatMasterSettings(**d['design']).require_complete()
    chord = rib['chord_mm']
    plan = plan_from_settings(_parse_airfoil(rib['airfoil'], 'airfoil'), chord/10., design)
    master = master_from_plan(
        'プレビュー番翼-7', plan, spar_diameter_mm=design.spar_diameter_mm,
        stringer_surfaces=rib.get('stringer_surfaces') or
            ((design.stringer1_surface, design.stringer2_surface,
              design.stringer3_surface) if design.stringer_enabled else ()),
        trailing_distance_mm=design.trailing_distance_mm, chord_mm=chord,
        pipe_diameter_mm=design.pipe_diameter_mm if design.pipe_enabled else None)
    if params['view'] == 'design':
        return pg.master_geometry(master)
    balsa = BalsaSettings(**d['balsa']).require_complete()
    # The desktop helpers normally load their own bundled DAT. Use this plan
    # only for the duration of this isolated preview call.
    original = pg.preview_master
    try:
        pg.preview_master = lambda _: master
        fn = pg.strip_preview if params['view']=='support' else pg.triangle_preview
        return fn(design,balsa)
    finally:
        pg.preview_master = original

import os
import shutil
from pathlib import Path
import project
from wing_dxf import export
from wing_dxf.core import read_entities
from wing_dxf.geometry import plan_triangle, offset_lines

def publish(source,target):
    if os.path.lexists(target):
        raise FileExistsError(target)
    os.rename(source,target)

export._rename_no_replace = publish

def packed(dest, entry):
    # Rotate the actual nested DXF by -90 degrees for the landscape viewport.
    rows = read_entities((dest/entry['path']).read_bytes())
    lines, holes = [], []
    def point(p):
        return [p[1]/10, -p[0]/10]
    for row in rows:
        if row['type']=='LINE':
            lines.append([point(row['start']),point(row['end']),row['layer']=='SHEET'])
        elif row['type']=='CIRCLE':
            holes.append([point(row['center']),row['radius']/10])
    sheet = [p for a,b,edge in lines if edge for p in (a,b)]
    return dict(lines=lines,holes=holes,bounds=sheet,
                h=max(p[0] for p in sheet), w=-min(p[1] for p in sheet[:8]))

def component(row,view):
    _,wing,_,_,_,master,_,parts,meta=row
    if not master and meta.get('request_item'):
        master=meta['request_item'].request.master
    if view=='design':
        if not master:
            raise ValueError('この確定形状には編集可能なマスターがありません。')
        return pg.master_geometry(master)
    outline=pg._points(wing.rib_boundary)
    if view=='support':
        strip=next(p for p in parts if p.kind=='balsa')
        guides=wing.guides
        offsets=offset_lines.plan_offsets(
            wing.outline,guides['stringer'],guides['chord'],guides['horizontal'],
            wing.tolerance,distance_cm=wing.balsa_settings.stringer_offset_mm/10)
        return dict(outline=outline,strip=pg._points(strip.outline),support_holes=pg._hole_list(strip),
                    stringer=[guides['stringer'][k][:2] for k in ('start','end')],
                    offsets=[[line[k][:2] for k in ('start','end')] for line in offsets])
    tri,layout,region=plan_triangle(wing,wing.balsa_settings)
    n=layout['normal'][:2]
    holes=pg._hole_list(tri)
    leading=wing.guides['chord']['start'][:2]
    apex=layout['apex'][:2]
    axis=pg._unit(pg._sub(apex,leading))
    def side(i):
        x,y=pg._sub(holes[i][0],leading)
        return axis[0]*y-axis[1]*x
    return dict(outline=outline,triangle=pg._points(tri.outline),rectangle=pg._points(layout['rectangle']),
                rect_end=layout['baseline']['end'][:2],rect_foot=layout['foot'][:2],rect_normal=n,
                rect_across=[-n[1],n[0]],apex=apex,leading=leading,upper_point=region['upper_point'][:2],
                lower_point=region['lower_point'][:2],triangle_holes=holes,
                upper_hole_index=max(range(len(holes)),key=side,default=None))

def actual(p,root):
    files=[root/'inputs'/name for name in p['names']]
    dest,model,rows,*_=project.run(files,p.get('defaultText',''),root,True)
    if p['view']=='nesting':
        boards=model['boards']
        if not boards:
            raise ValueError('板取りは無効です。出力を有効にしてください。')
        matches=[b for b in boards if b['path']==p.get('board')]
        if p.get('board') and len(matches)!=1:
            raise ValueError('選択した板取りの対応を確認できません。')
        board=matches[0] if matches else boards[0]
        return dict(geometry=packed(dest,board),info=board['path'],boards=boards)
    matches=[]
    for idx,rec in enumerate(model['records']):
        if p.get('path') and rec['path']!=p['path']:continue
        if p.get('index') is not None and rec['index']!=p['index']:continue
        if p.get('identity') and rec['identity']!=p['identity']:continue
        if p.get('name') and rec['name']!=p['name']:continue
        matches.append((idx,rec))
    if len(matches)!=1:
        raise ValueError('対象リブを一意に特定できません。生成後に対象の図面を選択してください。')
    i,rec=matches[0]
    row=rows[i]
    src=row[1].source
    desc=[rec['path'],rec['identity'].get('rib_id',rec['name'])]
    if p.get('airfoil'):desc.append(p['airfoil'])
    if src.get('chord_mm'):desc.append('翼弦 '+format(src['chord_mm'],'g')+' mm')
    geometry=component(row,p['view'])
    if rec['path'].lower().endswith('.csv'):
        csv=root/'inputs'/rec['path']
        inspection=export._inspect_csv(csv,csv.read_bytes())
        geometry['fixed']=['default_chord_mm']
        if inspection['format']=='team':
            identity=rec['identity']
            selected=[v for _,v in inspection['parsed'][1]
                      if v['WingID']==identity.get('wing_id') and v['Station']==identity.get('rib_id')
                      and (not v.get('TeamID') or v['TeamID']==identity.get('team'))]
            if len(selected)!=1:
                raise ValueError('CSVの対応行を特定できません。')
            geometry['fixed'].append('spar_diameter_mm')
            desc.insert(2,selected[0]['AirfoilFile'])
            desc.append('桁径 '+selected[0]['SparDiameter_mm']+' mm')
        elif src.get('dat_file'):
            desc.insert(2,src['dat_file'])
    return dict(geometry=geometry,info=' ／ '.join(desc))

def preview(text):
    p=json.loads(text)
    root=Path(p['root'])
    try:
        result=actual(p,root) if p['names'] else dict(geometry=compute(p))
        return json.dumps(result,allow_nan=False)
    except Exception as exc:
        return json.dumps(dict(error=str(exc).replace(str(root/'inputs')+'/','')))
    finally:
        shutil.rmtree(root,ignore_errors=True)
