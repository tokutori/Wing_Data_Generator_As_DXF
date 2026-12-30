"""Contained-circle selection for rib planning (pure geometry).

Only the part the DXF planner uses is kept here: deciding which of the
original circles lie strictly inside the rib polygon.  Finite segment
clearance decides containment, never radius ranking.
"""
import importlib.util
import math
from pathlib import Path


class RibError(ValueError):
    pass


def _load(name):
    spec=importlib.util.spec_from_file_location('_cnc_rib_'+name,Path(__file__).with_name(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def _require(condition,message):
    if not condition:raise RibError(message)


def _segment_distance(point,a,b):
    vector=[y-x for x,y in zip(a,b)];length2=sum(v*v for v in vector)
    _require(length2>0,'輪郭に長さのない区間があります。')
    t=max(0.,min(1.,sum((p-x)*v for p,x,v in zip(point,a,vector))/length2))
    return math.dist(point,[x+t*v for x,v in zip(a,vector)])


def contained_circles(polygon,circles,tolerance):
    """Finite segment clearance decides containment, never radius ranking."""
    inner=_load('inner_outline')
    edges=[dict(start=a,end=b) for a,b in zip(polygon,polygon[1:]+polygon[:1])]
    holes=[]
    for circle in circles:
        if circle['construction']:continue
        center,radius=circle['center'],circle['radius_cm']
        _require(len(center)==3 and all(type(v) in (int,float) and math.isfinite(v) for v in center)
                 and type(radius) in (int,float) and math.isfinite(radius) and radius>0,
                 '元円の中心または半径が不正です。')
        _require(circle['is2D'] and abs(center[2])<=tolerance,'元円がスケッチ平面上にありません。')
        location=inner._point_location(center,edges,tolerance)
        clearance=min(_segment_distance(center,edge['start'],edge['end']) for edge in edges)
        _require(location!=0 and clearance>radius+tolerance,
                 '元円が選択翼型に接触・交差・包含しています。穴を推測せず停止します。')
        if location<0:continue
        _require(circle['visible'] and not circle['reference'] and not circle['linked'],
                 '内側の元円が非表示・参照・リンク図形のため穴として使用できません。')
        holes.append(dict(circle))
    for index,first in enumerate(holes):
        for second in holes[index+1:]:
            _require(math.dist(first['center'],second['center'])>
                     first['radius_cm']+second['radius_cm']+tolerance,
                     '内側の円穴が重複・接触・入れ子になっています。')
    return holes

