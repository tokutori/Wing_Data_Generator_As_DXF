"""Combine the existing detectors; manual role selections must be explicit."""
import copy
import importlib.util
import math
from pathlib import Path

ROLES = ('chord', 'horizontal', 'spar', 'stringer', 'trailing')
ROLE_NAMES = {'chord': '翼弦線', 'horizontal': '水平線', 'spar': '桁中心線',
              'stringer': '上下ストリンガーの中点間', 'trailing': '後縁付近の縦線'}


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_perf = load('performance')


@_perf.timed('pipeline.suggest')
def suggest(lines, point_tolerance, angle_tolerance, ignored_indices=()):
    lines = [line for line in lines if line['index'] not in ignored_indices]
    candidates, notes = {}, []
    base = load('guide_detection')
    structural = load('structural_detection')
    try:
        candidates.update(base.detect_guides(lines, point_tolerance, angle_tolerance))
    except base.DetectionError as error:
        notes.append('翼弦線・水平線・桁中心線は選択してください。' + str(error))
    try:
        candidates.update(structural.detect_structural_guides(lines, point_tolerance))
    except structural.DetectionError as error:
        notes.append('ストリンガー中点間・後縁付近の線は選択してください。' + str(error))
    return candidates, notes


def validate_selection(lines, selected):
    if set(selected) != set(ROLES):
        raise ValueError('5つの項目すべてに1本ずつ指定してください。')
    if any(type(index) is not int for index in selected.values()) or len(set(selected.values())) != 5:
        raise ValueError('5種類にはそれぞれ異なる線を指定してください。')
    by_index = {line['index']: line for line in lines}
    if len(by_index) != len(lines):
        raise ValueError('元の線番号が重複しています。')
    for role, index in selected.items():
        line = by_index.get(index)
        if line is None:
            raise ValueError(ROLE_NAMES[role] + 'が対象スケッチの線ではありません。')
        if (not line['is2D'] or line['reference'] or line['linked']
                or line['centerline'] or not line['visible']):
            raise ValueError(ROLE_NAMES[role] + 'は2Dの編集可能な直線を指定してください。')
    return [selected[role] for role in ROLES]


def _exact_values(value):
    """Immutable typed evidence; list order and every profile interval matter."""
    kind = type(value)
    if kind is float:
        if not math.isfinite(value):
            raise ValueError('事前輪郭認識の照合値に有限でない数値があります。')
        return ('float', value.hex())
    if kind in (type(None), bool, int, str):
        return (kind.__name__, value)
    if kind in (list, tuple):
        return (kind.__name__, tuple(_exact_values(item) for item in value))
    if kind is dict:
        return ('dict', frozenset((_exact_values(key), _exact_values(item)) for key, item in value.items()))
    raise ValueError('事前輪郭認識の照合に未対応の値があります。')


def _outline_evidence(records, profiles, roles, tolerance, owned):
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('事前輪郭認識の許容差が不正です。')
    if type(owned) is not dict:
        raise ValueError('事前輪郭認識の追加線記録が不正です。')
    entities, metadata = {}, {}
    for index, item in owned.items():
        if (type(index) is not int or type(item) is not dict
                or 'line' not in item or 'reference' not in item):
            raise ValueError('事前輪郭認識の追加線実体を確認できません。')
        entities[index] = (item['line'], item['reference'])
        metadata[index] = {key:value for key, value in item.items() if key not in ('line', 'reference')}
    values = _exact_values((records, profiles, roles, tolerance, metadata))
    return values, entities


class _PreparedInnerOutline:
    """Short-lived result for the same pipeline module and exact recognition input."""
    __slots__ = ('_outline', '_evidence')

    def __init__(self, outline, evidence):
        self._outline = copy.deepcopy(outline)
        self._evidence = evidence

    @property
    def outline(self):
        # A planner may modify its copy without changing the validated result.
        return copy.deepcopy(self._outline)

    def _matches(self, evidence):
        values, entities = evidence
        prior_values, prior_entities = self._evidence
        return (values == prior_values and set(entities) == set(prior_entities)
                and all(line == prior_entities[index][0] and reference == prior_entities[index][1]
                        for index, (line, reference) in entities.items()))


@_perf.timed('prepare_inner_outline')
def prepare_inner_outline(records, profiles, roles, tolerance, owned=None, *, cache=None, source_key=None):
    """Detect once for planning, then pass this result to process before mutations.

    Recognition inputs are captured before detection and rechecked afterwards.
    An explicit run cache may share pure results after an exact source/input
    match. Current native ownership is still audited by process.
    """
    owned = {} if owned is None else owned
    validate_selection(records, roles)
    evidence = _outline_evidence(records, profiles, roles, tolerance, owned)
    key = ('outline', _exact_values(source_key), evidence[0]) if cache is not None and source_key is not None else None
    if key is not None and key in cache:
        outline = copy.deepcopy(cache[key])
    else:
        outline = _perf.call('inner_outline', load('inner_outline').detect_inner_outline,
                            records, profiles, roles, tolerance, additional_guides=owned)
    prepared = _PreparedInnerOutline(outline, evidence)
    if not prepared._matches(_outline_evidence(records, profiles, roles, tolerance, owned)):
        raise ValueError('内側輪郭の事前認識中に元の入力が変化しました。')
    if key is not None:
        _exact_values(outline)  # Reject API objects before caching cross-document data.
        cache[key] = copy.deepcopy(outline)
    return prepared


def suggest_cached(records, point_tolerance, angle_tolerance, ignored_indices=(), *, cache=None, source_key=None):
    if cache is None or source_key is None:
        return suggest(records, point_tolerance, angle_tolerance, ignored_indices)
    key = ('roles', _exact_values((source_key, records, point_tolerance, angle_tolerance, tuple(ignored_indices))))
    if key not in cache:
        candidates, notes = suggest(records, point_tolerance, angle_tolerance, ignored_indices)
        if set(candidates) != set(ROLES):
            return candidates, notes
        _exact_values((candidates, notes))
        cache[key] = copy.deepcopy((candidates, notes))
    return copy.deepcopy(cache[key])


def process(sketch, before, records, profiles, roles, tolerance, *, finish, recognize, ops,
            add_offsets=False, owned=None, create_line=None, prepared_outline=None, fixation_context=None,
            capture_fixed=None, fixed_input=False, offset_distance_cm=None):
    """Recognize before mutations; the caller owns the Fusion transaction."""
    if not (finish or recognize or add_offsets):
        raise ValueError('認識または補助線変換・全固定を選んでください。')
    if capture_fixed is not None and (not callable(capture_fixed) or not finish or not add_offsets or fixed_input):
        raise ValueError('共通固定の記録には、補強用バルサの全固定と平行線作図が必要です。')
    if fixed_input and (not finish or not recognize or add_offsets):
        raise ValueError('固定済み入力は三角バルサの分岐に使用してください。')
    indices = validate_selection(records, roles)
    ops._verify(before, ops.snapshot(sketch), set(), require_original_fixed=True)
    owned = {} if owned is None else owned
    if set(owned) & set(indices):
        raise ValueError('追加した平行線を補助線の役割に指定できません。')
    for i,item in owned.items():
        if item['line'] != before['lines'][i] or item['reference'] != before['lines'][roles['stringer']]:
            raise ValueError('追加済み平行線の対象・基準が確認時と一致しません。')
    if prepared_outline is not None:
        if (not (recognize or add_offsets) or type(prepared_outline) is not _PreparedInnerOutline
                or not prepared_outline._matches(_outline_evidence(records, profiles, roles, tolerance, owned))):
            raise ValueError('内側輪郭の事前認識と現在の元線・プロファイル・役割・追加線・許容差が一致しません。')
        outline = prepared_outline.outline
    else:
        outline = (_perf.call('inner_outline', load('inner_outline').detect_inner_outline,
                             records, profiles, roles, tolerance, additional_guides=owned)
                   if recognize or add_offsets else None)
    offset_result = common = None
    keywords = dict(fixation_context=fixation_context) if fixation_context is not None else {}
    offsets = load('offset_lines') if add_offsets or (owned and outline) else None
    if offsets:
        by = {r['index']:r for r in records}
        if offset_distance_cm is None:
            raise ValueError('ストリンガー線からの距離が未指定です。')
        plans = offsets.plan_offsets(
            outline, by[roles['stringer']], by[roles['chord']], by[roles['horizontal']],
            tolerance, distance_cm=offset_distance_cm)
        offsets.verify_owned(owned,plans,before['lines'][roles['stringer']],tolerance)
        if add_offsets:
            if create_line is None:
                raise ValueError('平行線の作図処理が指定されていません。')
            if capture_fixed is not None:
                common = ops.apply(sketch, before, indices, **keywords)
                before = ops.snapshot(sketch)
                capture_fixed(sketch, roles, outline)
            offset_result = _perf.call('offsets', offsets.apply_offsets, sketch,before,plans,owned,
                                      before['lines'][roles['stringer']],tolerance,ops,create_line)
    if finish:
        if fixed_input:
            result = ops.verify_fixed(sketch, before, indices)
        elif common is not None:
            result = common
            if offset_result['added']:
                result = ops.apply_added(sketch, before, ops.snapshot(sketch))
                for key in ('changed_construction', 'fixed_curves', 'fixed_points'):
                    result[key] += common[key]
        else:
            current = ops.snapshot(sketch) if add_offsets else before
            current_indices = [current['lines'].index(before['lines'][i]) for i in indices]
            result = ops.apply(sketch, current, current_indices, **keywords)
    else:
        current = ops.snapshot(sketch)
        if not add_offsets:
            ops._verify(before, current, set(), require_original_fixed=True)
        result = dict(changed_construction=0, fixed_curves=0, fixed_points=0,
                      total_curves=len(current['curves']), total_points=len(current['points']))
    mode = 'finish' if finish else ('add_offsets' if add_offsets else 'recognition_only')
    return dict(result, mode=mode, inner_outline=outline, offset_lines=offset_result)
