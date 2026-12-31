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

def preview(text):
    try:
        return json.dumps(dict(geometry=compute(json.loads(text))),allow_nan=False)
    except Exception as exc:
        return json.dumps(dict(error=str(exc)))
