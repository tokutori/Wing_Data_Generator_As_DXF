"""Configurable stringer offsets, clipped to exact inner-polyline intervals.

Pure geometry plus duck-typed creation/auditing. The Fusion Command caller must
abort its transaction on any exception; this module never rolls back manually.
Only this module's validated ownership attributes permit virtual face merging.
"""
import importlib.util
import json
import math
from pathlib import Path

GROUP = 'WingDXF'
ATTRIBUTE = 'stringer_offset_v1'
SIDES = ('leading', 'trailing')


class OffsetError(ValueError):
    pass


def _require(test, message):
    if not test:
        raise OffsetError(message)


def _geometry_module():
    spec = importlib.util.spec_from_file_location('offset_inner_geometry',Path(__file__).with_name('inner_outline.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _xyz(point):
    return [point.x,point.y,point.z]


def _vector(a,b):
    return tuple(y-x for x,y in zip(a,b))


def _dot(a,b):
    return sum(x*y for x,y in zip(a,b))


def _same_segment(a,b,c,d,tolerance):
    return ((math.dist(a,c)<=tolerance and math.dist(b,d)<=tolerance)
            or (math.dist(a,d)<=tolerance and math.dist(b,c)<=tolerance))


def plan_offsets(outline, stringer, chord, horizontal, tolerance, *, distance_cm):
    """Return two ordinary segments at equal perpendicular offsets.

    Label sides by leading/trailing edge, independent of source endpoint order.
    A side with disconnected interior intervals or a collinear boundary stops.
    Circular holes are not the inner airfoil boundary and do not trim these lines.
    """
    geo = _geometry_module()
    _require(math.isfinite(tolerance) and tolerance>0, '許容差が不正です。')
    _require(type(distance_cm) in (int, float) and math.isfinite(distance_cm) and distance_cm>0,
             'ストリンガーからの距離は正の有限数で指定してください。')
    distance_mm=distance_cm*10.
    distance_label=f'{distance_mm:g} mm'
    boundary=outline['segments']
    _require(boundary and geo._simple(boundary,tolerance), '内側輪郭を確認できません。')
    _require(all(math.dist(a['end'],b['start'])<=tolerance
                 for a,b in zip(boundary,boundary[1:]+boundary[:1])), '内側輪郭が閉じていません。')
    a,b=stringer['start'],stringer['end']
    length=math.dist(a,b)
    _require(length>tolerance and all(abs(p[2])<=tolerance for p in (a,b)), 'ストリンガー線が2D直線ではありません。')
    direction=tuple(v/length for v in _vector(a,b))
    normal=(-direction[1],direction[0],0.)
    shared=[p for p in (chord['start'],chord['end'])
            if any(math.dist(p,q)<=tolerance for q in (horizontal['start'],horizontal['end']))]
    _require(len(shared)==1, '平行線の前縁側・後縁側を区別できません。')
    leading=shared[0]
    trailing=max((chord['start'],chord['end']),key=lambda p:math.dist(p,leading))
    along=_dot(normal,_vector(leading,trailing))
    _require(abs(along)>tolerance, 'ストリンガー線が翼弦と平行です。左右を区別できません。')
    if along<0:
        normal=tuple(-v for v in normal)
    center=tuple((x+y)/2 for x,y in zip(a,b))
    result=[]
    for side,sign in (('leading',-1),('trailing',1)):
        origin=tuple(p+sign*distance_cm*n for p,n in zip(center,normal))
        intersections=[]
        for s in boundary:
            p,q=s['start'],s['end']
            fp,fq=(_dot(_vector(origin,r),normal) for r in (p,q))
            _require(not (abs(fp)<=tolerance and abs(fq)<=tolerance),
                     f'{distance_label}平行線が内側輪郭の辺と重なります。自動作図を中止します。')
            for point,value in ((p,fp),(q,fq)):
                if abs(value)<=tolerance:
                    intersections.append(_dot(_vector(origin,point),direction))
            if fp*fq<0 and abs(fp)>tolerance and abs(fq)>tolerance:
                u=fp/(fp-fq)
                point=tuple(x+u*(y-x) for x,y in zip(p,q))
                intersections.append(_dot(_vector(origin,point),direction))
        clusters=[]
        for value in sorted(intersections):
            if clusters and value-clusters[-1][-1]<=tolerance:
                _require(value-clusters[-1][0]<=tolerance, '輪郭交点の許容差内の対応が曖昧です。')
                clusters[-1].append(value)
            else:
                clusters.append([value])
        parameters=[sum(c)/len(c) for c in clusters]
        def point_at(t):
            return [p+t*v for p,v in zip(origin,direction)]
        intervals=[]
        for start,end in zip(parameters,parameters[1:]):
            location=geo._point_location(point_at((start+end)/2),boundary,tolerance)
            _require(location!=0, '平行線が輪郭に接し、内側区間を決められません。')
            if location==1:
                intervals.append((start,end))
        _require(len(intervals)==1,
                 f'{"前縁" if side=="leading" else "後縁"}側{distance_label}の平行線は内側区間が{len(intervals)}個です。1本に決められません。')
        start,end=(point_at(t) for t in intervals[0])
        _require(math.dist(start,end)>tolerance and all(geo._point_location(p,boundary,tolerance)==0 for p in (start,end)),
                 '平行線の端点が内側輪郭上にありません。')
        result.append(dict(side=side,start=start,end=end,distance_mm=distance_mm,construction=False))
    return result


def read_owned(sketch, lines, tolerance, resolve_token):
    """Validate tagged lines BEFORE they can be ignored during recognition."""
    owned={}
    for index,line in enumerate(lines):
        attribute=line.attributes.itemByName(GROUP,ATTRIBUTE)
        if not attribute:
            continue
        try:
            data=json.loads(attribute.value)
            _require(data['schema']==1 and data['side'] in SIDES and data['distance_mm']==20., '追加線の記録形式が不正です。')
            _require(line.parentSketch==sketch and line.is2D and line.isVisible
                     and not (line.isConstruction or line.isCenterLine or line.isReference or line.isLinked),
                     '追加済みの平行線の線種・状態が変わっています。')
            a,b=_xyz(line.startSketchPoint.geometry),_xyz(line.endSketchPoint.geometry)
            _require(_same_segment(a,b,data['start'],data['end'],tolerance),
                     '追加済みの平行線が編集されています。元の記録との対応を確認してください。')
            resolved=resolve_token(data['reference_token'])
            _require(len(resolved)==1 and resolved[0].isValid and resolved[0].parentSketch==sketch,
                     '追加線の基準ストリンガーを再確認できません。')
            _require(data['side'] not in [o['side'] for o in owned.values()], '同じ側の追加線が重複しています。')
            owned[index]=dict(side=data['side'],line=line,reference=resolved[0],metadata=data)
        except (KeyError,TypeError,json.JSONDecodeError) as error:
            raise OffsetError('追加済み平行線の識別記録を読み取れません。') from error
    return owned


def verify_owned(owned, plans, reference, tolerance):
    expected={p['side']:p for p in plans}
    for item in owned.values():
        _require(item['reference']==reference, '追加済み平行線と今回のストリンガーの対応が違います。')
        p=expected[item['side']]
        line=item['line']
        _require(_same_segment(_xyz(line.startSketchPoint.geometry),_xyz(line.endSketchPoint.geometry),p['start'],p['end'],tolerance),
                 '追加済み平行線が現在の内側輪郭・指定位置と一致しません。自動で移動・重複作図はしません。')


def _verify_addition(sketch, before, created, ops):
    """Only the returned lines and their new endpoints may have been added."""
    after=ops.snapshot(sketch)
    def old_entity(entity, records):
        return any(entity==r['entity'] for r in records)
    _require([r['entity'] for r in after['curves'] if not old_entity(r['entity'],before['curves'])]==created,
             '予定外のスケッチ図形が追加されました。')
    endpoints=[p for l in created for p in (l.startSketchPoint,l.endSketchPoint)]
    _require(all(old_entity(r['entity'],before['points']) or r['entity'] in endpoints for r in after['points']),
             '予定外のスケッチ点が追加されました。')
    filtered=dict(after,
                  curves=[r for r in after['curves'] if old_entity(r['entity'],before['curves'])],
                  points=[r for r in after['points'] if old_entity(r['entity'],before['points'])],
                  lines=[l for l in after['lines'] if l in before['lines']],fully=before['fully'])
    ops._verify(before,filtered,set(),require_original_fixed=True)
    _require(filtered['lines']==before['lines'], '作図中に元線の対応が変わりました。')
    return after


def apply_offsets(sketch, before, plans, owned, reference, tolerance, ops, create_line):
    """Create only missing segments; errors must abort the caller's transaction."""
    verify_owned(owned,plans,reference,tolerance)
    ops._verify(before,ops.snapshot(sketch),set(),require_original_fixed=True)
    for plan in plans:
        a,b=plan['start'],plan['end']
        length=math.dist(a,b)
        direction=tuple(v/length for v in _vector(a,b))
        normal=(-direction[1],direction[0],0.)
        for index,line in enumerate(before['lines']):
            if index in owned:
                continue
            points=[_xyz(line.startSketchPoint.geometry),_xyz(line.endSketchPoint.geometry)]
            if all(abs(_dot(_vector(a,p),normal))<=tolerance for p in points):
                bounds=sorted(_dot(_vector(a,p),direction) for p in points)
                _require(min(length,bounds[1])-max(0.,bounds[0])<=tolerance,
                         '作図位置に別の既存線が重なっています。重複作図を中止します。')
    existing={o['side']:o['line'] for o in owned.values()}
    created=[]
    returned=[]
    completed=[]
    metadata_by_side={o['side']:o['metadata'] for o in owned.values()}
    for plan in plans:
        line=existing.get(plan['side'])
        if line is None:
            line=create_line(plan['start'],plan['end'])
            _require(line is not None and line.isValid and line.parentSketch==sketch
                     and line.objectType==ops.LINE_TYPE, '平行線を作成できません。')
            created.append(line)
            _require(not (line.isConstruction or line.isCenterLine or line.isReference or line.isLinked),
                     '追加した平行線が通常線ではありません。')
            _require(_same_segment(_xyz(line.startSketchPoint.geometry),_xyz(line.endSketchPoint.geometry),
                                  plan['start'],plan['end'],tolerance), '追加した線の端点が計算結果と一致しません。')
            data=dict(plan,schema=1,reference_token=reference.entityToken)
            value=json.dumps(data,separators=(',',':'))
            attribute=line.attributes.add(GROUP,ATTRIBUTE,value)
            _require(attribute is not None and attribute.value==value, '追加線の識別記録を保存できません。')
            metadata_by_side[plan['side']]=data
        completed.append((plan,line))
        returned.append(dict(plan,entity_token=line.entityToken))
    _verify_addition(sketch,before,created,ops)
    # Later creation can invoke the solver and affect an earlier new line.
    # Audit ALL requested lines again only after the entire addition finishes.
    for plan,line in completed:
        _require(line.isValid and line.parentSketch==sketch and line.objectType==ops.LINE_TYPE
                 and line.is2D and line.isVisible
                 and not (line.isConstruction or line.isCenterLine or line.isReference or line.isLinked),
                 '作図完了後の平行線の実体・通常線状態が一致しません。')
        _require(_same_segment(_xyz(line.startSketchPoint.geometry),_xyz(line.endSketchPoint.geometry),
                              plan['start'],plan['end'],tolerance), '作図完了後の平行線の端点が計画と一致しません。')
        attribute=line.attributes.itemByName(GROUP,ATTRIBUTE)
        _require(attribute is not None and json.loads(attribute.value)==metadata_by_side[plan['side']],
                 '作図完了後の平行線の識別記録が一致しません。')
    return dict(added=len(created),reused=len(existing),distance_mm=20.,segments=returned)
