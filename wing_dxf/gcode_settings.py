"""Pure G-code preparation notes, never CAM, NC text, posting or machine I/O.

The reference preset below is an illustrative placeholder, not a
machining condition for any real machine. A flat DXF does not prove
machining side, safe
heights, stepdown, workholding, machine setup, or a usable toolpath.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math


@dataclass(frozen=True)
class GCodeSettings:
    emit: bool = False
    origin_side: int = -1
    planned_directory: str | None = None

    def __post_init__(self):
        if type(self.emit) is not bool:
            raise ValueError('G-code加工準備の資料保存はtrue/falseで指定してください。')
        if type(self.origin_side) is not int or self.origin_side not in (-1, 1):
            raise ValueError('原点側は入力DXFの-Y（-1）または+Y（+1）で指定してください。')
        directory = self.planned_directory
        if directory is not None:
            if type(directory) is not str or '\0' in directory:
                raise ValueError('G-codeの保存予定先は文字列または未指定にしてください。')
            if not directory.strip():
                object.__setattr__(self, 'planned_directory', None)

    def to_dict(self):
        return dict(emit=self.emit, origin_side=self.origin_side,
                    planned_directory=self.planned_directory)

    @classmethod
    def from_dict(cls, value=None):
        if value is None:
            return cls()
        if not isinstance(value, dict) or set(value) - {'emit', 'origin_side', 'planned_directory'}:
            raise ValueError('G-code加工準備の保存設定の形式が不正です。')
        return cls(**value)


def _number(value, label):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label}は有限の数値で指定してください。')
    return value


def _circle(value):
    if not isinstance(value, dict):
        raise ValueError('元円穴の記録が不正です。')
    center = value.get('center')
    if not isinstance(center, (list, tuple)) or len(center) != 3:
        raise ValueError('元円穴の中心を[x, y, 0]で指定してください。')
    center = [_number(coordinate, '円中心') for coordinate in center]
    radius = _number(value.get('radius_cm'), '円半径')
    if center[2] != 0 or radius <= 0:
        raise ValueError('元円穴はXY平面上の正の半径の円で指定してください。')
    return center, radius


def _json_copy(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError('G-code加工準備の出典または形状記録がJSON値ではありません。') from error


def _reference_preset():
    # Illustrative round values only; not applied to any CAM model and
    # not a machining condition.  Replace with verified conditions for
    # the actual machine, tool and material before cutting anything.
    return dict(
        status='reference_only', applied=False,
        tool=dict(type='flat end mill', number=1, diameter_mm=6, shaft_diameter_mm=6,
                  flutes=2, material='hss', clockwise=True, overall_length_mm=50,
                  body_length_mm=30, shoulder_length_mm=25, flute_length_mm=20),
        operation=dict(spindle_rpm=10000, ramp_spindle_rpm=10000,
                       cutting_feed_mm_min=1000, entry_feed_mm_min=1000,
                       exit_feed_mm_min=1000, transition_feed_mm_min=1000,
                       ramp_feed_mm_min=300, plunge_feed_mm_min=300,
                       coolant='disabled'),
        post=dict(name='Grbl', useToolCall=True, useM06=False,
                  library_configuration_verified=False),
        unspecified=dict(stepdown_mm=None, safe_height_mm=None, stock_allowance_mm=None,
                         tool_compensation=None, workholding=None),
    )


def _origin(wing, cnc_part, index, side):
    if type(index) is not int or not 0 <= index < len(wing.original_holes):
        raise ValueError('桁穴の番号は元円穴の0-based番号で指定してください。')
    center, radius = _circle(wing.original_holes[index])
    matches = [position for position, hole in enumerate(cnc_part.holes)
               if _circle(hole) == (center, radius)]
    if len(matches) != 1:
        raise ValueError('指定した元円穴がCNC用DXFに厳密に1個残っていることを確認できません。')
    return dict(
        source='explicit_original_hole_index', spar_hole_index=index,
        cnc_hole_index=matches[0], side=side, coordinate_frame='input_dxf_xy',
        center_mm=[coordinate * 10 for coordinate in center], diameter_mm=radius * 20,
        point_mm=[center[0] * 10, (center[1] + side * radius) * 10, 0.],
        surface='flat_part_lower_surface_z0', fusion_model_frame_verified=False,
    )


def plan_gcode(wing, cnc_part, settings, spar_hole_index=None):
    """Describe a machining-preparation review; never infer a spar-hole role.

    spar_hole_index is the explicit zero-based position in wing.original_holes
    (for CSV imports, data['spar_hole_index']). It is never an index among the
    added alignment circles, never a largest/nearest-circle selection.
    Invalid or missing selections produce needs_spar_hole so DXF export can
    continue. Invalid settings or a non-CNC part remain programming/input errors.
    """
    if not isinstance(settings, GCodeSettings):
        raise ValueError('G-code加工準備にはGCodeSettingsを指定してください。')
    if cnc_part.kind != 'cnc':
        raise ValueError('G-code加工準備の確認対象はCNC用リブです。')
    thickness = _number(cnc_part.thickness_mm, 'リブ厚さ')
    if thickness <= 0:
        raise ValueError('リブ厚さは正の値で指定してください。')
    candidates = []
    for index, hole in enumerate(wing.original_holes):
        center, radius = _circle(hole)
        candidates.append(dict(index=index, center_mm=[value * 10 for value in center],
                               diameter_mm=radius * 20, role='unspecified_original_circle'))

    contours = []
    for index, hole in enumerate(cnc_part.holes):
        center, radius = _circle(hole)
        contours.append(dict(order=len(contours) + 1, role='inner', type='circle',
                             cnc_hole_index=index, center_mm=[value * 10 for value in center],
                             diameter_mm=radius * 20))
    for index, cutout in enumerate(cnc_part.cutouts):
        contours.append(dict(order=len(contours) + 1, role='inner', type='cutout',
                             cutout_index=index, vertex_count=len(cutout)))
    contours.append(dict(order=len(contours) + 1, role='outer', type='outline',
                         vertex_count=len(cnc_part.outline)))

    status = 'not_requested'
    message = 'G-code加工準備の確認資料は保存対象に選ばれていません。'
    origin = None
    if settings.emit:
        status = 'needs_spar_hole'
        message = ('桁穴の元円穴番号が未指定です。CNC用DXFは保存できます。'
                   '元円穴の0-based番号を指定すると原点の確認資料を作れます。')
        if spar_hole_index is not None:
            try:
                origin = _origin(wing, cnc_part, spar_hole_index, settings.origin_side)
            except ValueError as error:
                message = str(error) + ' CNC用DXFの保存は継続できます。'
            else:
                status = 'preparation_only'
                message = 'G-code加工準備の確認資料です。工具経路・NCファイルは生成していません。'

    return dict(
        schema_version=1, artifact_kind='gcode_preparation', status=status, message=message,
        name=wing.name, source=_json_copy(wing.source), units='mm',
        settings=settings.to_dict(), thickness_mm=thickness,
        spar_hole_candidates=candidates, origin=origin,
        contours=contours, contour_order='inner_input_order_then_outer',
        toolpath_generated=False, generated_gcode=False, cam_created=False,
        ready_to_machine=False, stop_before_post=True,
        planned_directory=settings.planned_directory, planned_directory_verified=False,
        reference_preset=_reference_preset(),
        manual_checks=[
            '指定した元円穴が実際の桁穴であること。大きさや位置で用途を推定していません。',
            '原点側は入力DXFのY方向です。Fusionモデル座標との対応と実機の原点を確認してください。',
            'DXFにはリブ外周と穴の図形だけがあり、工具径補正・切削側・進入退出・送り経路は未生成です。',
            '内周の入力順を先に、外周を最後に記録しています。CAMの加工順・方向を実際に確認してください。',
            '安全高さ・切込み・ストック・固定方法・実工具・機械設定は未検証です。',
            '参照条件をCAMへ適用し、工具経路とシミュレーションを確認してからポスト直前で止めてください。',
        ],
        references=[],
    )


def render_gcode_preparation(plan):
    """Return a local review document as Markdown; do not write any file."""
    if (not isinstance(plan, dict) or plan.get('artifact_kind') != 'gcode_preparation'
            or plan.get('generated_gcode') is not False):
        raise ValueError('G-code加工準備の確認記録ではありません。')
    lines = ['# G-code加工準備（NC出力なし）', '',
             str(plan['name']), '', str(plan['message']), '',
             'この資料は加工の確認用です。CAM・工具経路・G-codeを作成した結果ではありません。', '',
             f"リブ厚さ: {plan['thickness_mm']:g} mm", '']
    origin = plan.get('origin')
    if origin is None:
        lines += ['原点: 未設定。元円穴の0-based番号で桁穴を明示指定してください。', '']
    else:
        point = ', '.join(f'{value:g}' for value in origin['point_mm'])
        lines += [f"原点: 元円穴 {origin['spar_hole_index']}、入力DXFの{'-Y' if origin['side'] == -1 else '+Y'}側",
                  f'円周上の点 [mm]: ({point})', '',
                  'Fusionモデル座標との対応・実機の原点は未確認です。', '']

    if plan.get('cnc_dxf'):
        lines.extend([f"CNCリブのDXF `{plan['cnc_dxf']}`", ''])
    lines += [f"G-code保存予定先 {plan.get('planned_directory') or '未指定'}（存在・保存可否は未確認）", '',
              '加工順の確認用一覧（工具経路ではありません）:', '']
    for contour in plan['contours']:
        label = '外周' if contour['role'] == 'outer' else '内周'
        detail = (f"円 φ{contour['diameter_mm']:g} mm" if contour['type'] == 'circle'
                  else f"{contour['vertex_count']}頂点の輪郭")
        lines.append(f"- {contour['order']}: {label}、{detail}")
    reference = plan['reference_preset']
    tool, operation = reference['tool'], reference['operation']
    lines += ['', '例示の参照値（CAMへ未適用、実機の加工条件ではない）:', '',
              f"- フラットエンドミル φ{tool['diameter_mm']:g} mm、工具番号{tool['number']}、"
              f"{tool['flutes']}枚刃{tool['material'].upper()}、{'右回転' if tool['clockwise'] else '左回転'}",
              f"- 全長{tool['overall_length_mm']:g} mm、ホルダー下{tool['body_length_mm']:g} mm、"
              f"首下{tool['shoulder_length_mm']:g} mm、刃長{tool['flute_length_mm']:g} mm",
              f"- 主軸{operation['spindle_rpm']:g} rpm、ランプ{operation['ramp_spindle_rpm']:g} rpm",
              f"- 切削{operation['cutting_feed_mm_min']:g}、進入{operation['entry_feed_mm_min']:g}、"
              f"退出{operation['exit_feed_mm_min']:g}、遷移{operation['transition_feed_mm_min']:g} mm/min",
              f"- ランプ{operation['ramp_feed_mm_min']:g}、切込み{operation['plunge_feed_mm_min']:g} mm/min、"
              f"クーラント: {operation['coolant']}",
              '- Grbl参照設定: 工具番号出力あり、M6なし（ポスト設定は未適用）', '',
              '未確認事項:', '']
    lines += ['- ' + item for item in plan['manual_checks']]
    lines += ['', '出典:', '']
    lines += [f"- {reference['path']}: {reference['section']}" for reference in plan['references']]
    return '\n'.join(lines) + '\n'
