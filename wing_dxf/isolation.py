"""Team isolation boundaries: shared records vs local detail.

Two separations live here:

* Settings ownership.  A team rule run resolves every
  manufacturing value from that one rule plus the label catalog
  explicitly registered for that team on this PC.  PC settings of
  another (or an unknown) team are never merged in, and other
  teams' catalog files are never opened.
* Output boundary.  The manifest in the output folder is a
  shareable record built from an allowlist of the resolved
  results only.  Rejected inputs, raw exception text, input file
  names/paths, unused settings and local catalog references stay
  in the local diagnostics returned to the caller (GUI/CLI),
  never in the shared output tree.
"""

from dataclasses import replace
from pathlib import Path

from .balsa_settings import BalsaSettings

# Fixed shareable message per diagnostic code.  Anything not listed
# falls back to a generic fixed sentence; raw messages (which may
# contain file names, paths or another team's ID) are local only.
SHARED_MESSAGES = {
    'input_team_mismatch':
        '入力のチームIDがルールのチームIDと一致しないため除外しました。',
    'input_team_unassigned':
        '所属チームが明示されていない入力を除外しました。',
    'input_assignment_stale':
        '入力一覧の確認後に変更された入力を除外しました。',
    'input_assignment_incomplete':
        '参照先まで確認できない入力を除外しました。',
    'input_processing_unreadable':
        '処理設定を読み取れないため生成を停止しました。',
    'input_ambiguous_processing':
        '処理設定の指定が競合するため生成を停止しました。',
    'input_label_catalog_path_forbidden':
        'JSON入力からの文字カタログ指定は使えません。',
    'label_catalog_invalid':
        '登録された文字カタログを読み取れないため生成を停止しました。',
    'input_processing_mixed':
        'チーム用ルールと埋め込み処理設定は併用できません。',
    'input_missing_columns': '必須列がない入力を除外しました。',
    'input_empty': '空の入力を除外しました。',
    'input_row_invalid': '不正な行を除外しました。',
    'input_unknown_fields': '未知の項目を含む入力を除外しました。',
    'input_invalid_value': '不正な値を含む入力を除外しました。',
    'input_missing_fields': '必須項目が不足する入力を除外しました。',
    'input_schema_unsupported': '対応していない形式の入力を除外しました。',
    'label_missing': '文字線がないため文字なしで出力しました。',
    'rib_conversion_failed': 'リブの変換に失敗しました。',
    'nesting_held': '板取りを保留しました。',
    'nesting_failed': '板取りに失敗しました。',
    'master_dxf_failed': 'マスターDXFの生成に失敗しました。',
    'gcode_preparation_failed': '加工準備資料の生成に失敗しました。',
    'input_failed': '入力を処理できませんでした。',
}


def resolve_label_catalog(team, label_catalogs, balsa_settings,
                          settings_team):
    """Catalog path explicitly registered for ``team``, or None.

    ``team`` is the accepted rib's team (rule, explicit TeamID /
    identity.team, or input assignment), or None for a legacy rib
    with no explicit team.  For a teamed rib only that team's
    registry entry counts; the single PC catalog selection counts
    only when the PC settings are owned by the same team, so an
    unowned or other-team catalog is never opened.  For a legacy
    rib the settings owner's registry entry, else the PC
    selection, is used.  Callers resolve this only after the
    rib's team and the settings owner are both determined.
    """
    registry = label_catalogs or {}
    if team is not None:
        if team in registry:
            return registry[team] or None
        if settings_team == team and balsa_settings is not None:
            return balsa_settings.label_catalog_path
        return None
    if settings_team is not None and settings_team in registry:
        return registry[settings_team] or None
    if balsa_settings is not None:
        return balsa_settings.label_catalog_path
    return None


def validate_label_catalog(path):
    """Raise ValueError unless the registered catalog loads.

    An explicitly registered catalog that is missing or broken
    stops the run with a diagnostic; it never silently degrades
    to label-less output and never falls back to another team's.
    """
    if not path:
        return None
    try:
        settings = BalsaSettings(label_catalog_path=str(path))
        _ = settings.label_catalog
    except ValueError as error:
        raise ValueError(
            '登録された文字カタログを読み取れません。'
            f'チーム登録を確認してください。{error}') from error
    return str(path)


def with_catalog(balsa, catalog_path):
    return replace(balsa, label_catalog_path=catalog_path)


def shared_error(entry, input_index):
    """Allowlisted shareable form of one local error entry."""
    code = entry.get('code') or 'input_failed'
    result = dict(code=code, scope=entry.get('scope') or 'input',
                  input_index=input_index,
                  message=SHARED_MESSAGES.get(
                      code, SHARED_MESSAGES['input_failed']))
    if entry.get('stage'):
        result['stage'] = entry['stage']
    row = entry.get('row')
    if row is None and entry.get('pipe_hole'):
        row = entry['pipe_hole'].get('line')
    if row is not None:
        result['row'] = row
    return result


def shared_tracking(entry, input_index):
    """Allowlisted pipe-hole trace: adopted values, no names/paths."""
    allowed = ('line', 'wing', 'rib', 'specified_offset_mm',
               'final_offset_mm', 'adopted_offset_mm',
               'rejected_candidate_offset_mm', 'reason', 'outcome',
               'refusal_cause', 'specified_kept', 'unification')
    result = {key: entry[key] for key in allowed if key in entry}
    result['input_index'] = input_index
    return result


def shared_wing(record, input_index):
    """Allowlisted wing record from the resolved result only."""
    result = dict(name=record['name'], input_index=input_index,
                  input_sha256=record['input_sha256'],
                  outputs=[dict(
                      kind=part['kind'], path=part['path'],
                      sha256=part['sha256'],
                      outline_segments=part['outline_segments'],
                      round_holes=part['round_holes'],
                      other_cutouts=part['other_cutouts'],
                      marking_strokes=part['marking_strokes'],
                      thickness_mm=part['thickness_mm'])
                      for part in record['outputs']])
    if 'identity' in record:
        result['identity'] = dict(record['identity'])
    for key in ('generated_master', 'master_dxf'):
        if key in record:
            result[key] = dict(path=record[key]['path'],
                               sha256=record[key]['sha256'])
    if 'gcode_preparation' in record:
        prep = record['gcode_preparation']
        result['gcode_preparation'] = dict(
            path=prep['path'], sha256=prep['sha256'],
            status=prep['status'])
    return result


def shared_nesting(entry):
    return dict(wing=entry['wing'], kind=entry['kind'],
                path=entry['path'], saved_name=entry['saved_name'],
                members=list(entry['members']),
                sha256=entry['sha256'], sheets=entry['sheets'],
                parts=list(entry['parts']),
                leftover_length_mm=entry['leftover_length_mm'])


def sanitized_source_name(name):
    """Base name only for a referenced data file in shared records."""
    if not name:
        return name
    return Path(str(name).replace('\\', '/')).name
