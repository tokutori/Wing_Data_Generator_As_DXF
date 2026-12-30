"""Exact alignment-circle transfer from confirmed outputs in the same run.

No Fusion import, re-planning of hole positions, text or rectangular-hole copy.
Coordinates are sketch-0 centimetres; the source frame is audited separately.
"""
import copy
import math


def _require(condition, message):
    if not condition:raise ValueError(message)


def _circle(hole, radius_cm=.2):
    _require(isinstance(hole, dict), '位置合わせ穴の記録が不正です。')
    center, radius = hole.get('center'), hole.get('radius_cm')
    _require(isinstance(center, (list, tuple)) and len(center) == 3
             and all(type(v) in (int, float) and math.isfinite(v) for v in center)
             and center[2] == 0 and type(radius) in (int, float)
             and math.isfinite(radius) and radius == radius_cm,
             f'完成バルサの位置合わせ穴は平面上の直径{radius_cm*20:g} mm円に限ります。')
    return dict(center=list(center), radius_cm=radius)


def reference(job, sketch, report):
    """Called after that adapter's actual body/holes audit has succeeded."""
    frame = list(sketch.transform.asArray())
    _require(len(frame) == 16 and all(type(v) in (int, float) and math.isfinite(v) for v in frame),
             '位置合わせ穴の元座標系を確認できません。')
    _require(report.get('completed') is True and isinstance(report.get('holes'), list)
             and report['holes'], '完成バルサの位置合わせ穴がありません。')
    return dict(schema=1, source_id=job['source_id'], source_version=job['version'],
                kind=job['kind'], frame=frame, holes=[_circle(h) for h in report['holes']])


def collect(job, snapshot, operations):
    """Fail before opening CNC source if any selected dependency was not saved."""
    dependencies = job.get('dependencies')
    _require(isinstance(dependencies, list) and dependencies
             and len(set(dependencies)) == len(dependencies), 'CNCリブの依存出力が不正です。')
    records = snapshot['results']; frames = []; holes = []; sources = []
    for identifier in dependencies:
        found = [r for r in records if r['job']['id'] == identifier]
        _require(len(found) == 1, 'バルサの実行記録を一意に確認できません。')
        item = found[0]; prior = item['job']; kind = prior.get('kind')
        _require(kind in ('balsa', 'triangle') and identifier == job['source_id']+'::'+kind
                 and prior.get('source_id') == job['source_id']
                 and prior.get('version') == job['version']
                 and prior.get('source_name') == job['source_name'], '別の元データの穴は転記しません。')
        _require(item.get('status') == 'succeeded' and item.get('executed') is True
                 and item.get('saved') is True and item.get('closed') is True,
                 prior['name']+'の保存完了を確認できないため、CNCリブは作成しません。')
        result = (operations.get(identifier) or {}).get('result') or {}
        report = result.get(kind) or {}; ref = result.get('alignment_reference') or {}
        destination = result.get('destination') or {}
        _require(result.get('source_unchanged') is True and report.get('completed') is True
                 and ref.get('schema') == 1 and ref.get('kind') == kind
                 and ref.get('source_id') == job['source_id']
                 and ref.get('source_version') == job['version']
                 and isinstance(report.get('holes'), list) and report['holes']
                 and ref.get('holes') == [_circle(h) for h in report['holes']]
                 and destination.get('id') and destination.get('version') == item.get('saved_version'),
                 '保存済みバルサの完成穴・作成元・保存版が一致しません。')
        frame = ref.get('frame')
        _require(isinstance(frame, list) and len(frame) == 16
                 and all(type(v) in (int, float) and math.isfinite(v) for v in frame),
                 '保存済みバルサの元座標系が不正です。')
        frames.append(frame)
        holes.extend(dict(_circle(h), balsa_kind=kind, hole_index=i)
                     for i, h in enumerate(report['holes']))
        sources.append(dict(job_id=identifier, kind=kind, id=destination['id'], version=destination['version']))
    _require(all(frame == frames[0] for frame in frames), 'バルサ間で元スケッチの座標系が一致しません。')
    return copy.deepcopy(dict(schema=1, source_id=job['source_id'], source_version=job['version'],
                              frame=frames[0], holes=holes, dependencies=sources))


def merge(polygon, original_holes, alignment, tolerance, contained_circles, *, radius_cm):
    """Keep all original circles; merge exactly identical circles only once."""
    combined = copy.deepcopy(original_holes)
    next_index = max((h['index'] for h in combined), default=-1)+1
    _require(alignment.get('schema') == 1 and isinstance(alignment.get('holes'), list)
             and alignment['holes'], 'CNCへ転記する位置合わせ穴がありません。')
    _require(type(radius_cm) in (int, float) and math.isfinite(radius_cm) and radius_cm > 0,
             'CNCへ転記する位置合わせ穴の半径が不正です。')
    for source in alignment['holes']:
        hole = _circle(source, radius_cm)
        if any(h['center'] == hole['center'] and h['radius_cm'] == hole['radius_cm'] for h in combined):
            continue
        hole.update(index=next_index, construction=False, is2D=True, visible=True, reference=False, linked=False)
        next_index += 1; combined.append(hole)
    verified = contained_circles(polygon, combined, tolerance)
    _require(verified == combined, '位置合わせ穴が外側翼型の外にあります。穴を省略せずCNC出力を保留します。')
    return combined
