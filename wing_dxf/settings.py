"""Persist the settings that are shared across master files."""

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import sys
import tempfile

from .balsa_settings import BalsaSettings
from .dat_master import DatMasterSettings
from .gcode_settings import GCodeSettings
from .nesting import NestingSettings


@dataclass(frozen=True)
class Settings:
    balsa: BalsaSettings = field(default_factory=BalsaSettings)
    gcode: GCodeSettings = field(default_factory=GCodeSettings)
    dat_master: DatMasterSettings = field(default_factory=DatMasterSettings)
    # Sketch-layer state of the settings previews, keyed by tab
    # ('dat' / 'balsa'); plain JSON-able dicts from sketch_store.
    sketch: dict = field(default_factory=dict)
    nesting: NestingSettings = field(default_factory=NestingSettings)
    # WingDXF Issue #2: a processing-settings JSON the user
    # explicitly registered as the default.  It is applied on
    # every generation unless the selected inputs already carry
    # a processing-settings JSON (that one wins).  No built-in
    # default exists; this is only ever set by explicit action.
    default_processing_path: str = None
    # Owner team of these PC settings.  None means a legacy,
    # unowned settings file: its manufacturing values and label
    # catalog are never applied to a team-rule run, because their
    # team is unknown and must not be guessed.  The user assigns
    # an owner explicitly (migrate_legacy_settings).
    team_id: str = None
    # Local label catalogs registered per team ID.  Only the
    # entry for the team being processed may be opened; entries
    # for other teams are not read at all.
    label_catalogs: dict = field(default_factory=dict)


def settings_path():
    if sys.platform == 'darwin':
        parent = Path.home() / 'Library' / 'Application Support'
    elif os.name == 'nt':
        parent = Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming')
    else:
        parent = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return parent / 'WingDXF' / 'settings.json'


def load_settings(path, *, missing_ok=True):
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        if missing_ok:
            return Settings()
        raise
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('翼DXFの設定ファイル形式を確認してください。')
    balsa_data = data.get('secondary_structure', {})
    if not isinstance(balsa_data, dict):
        raise ValueError('翼の二次構造の設定形式を確認してください。')
    balsa_data = dict(balsa_data)
    catalog = balsa_data.get('label_catalog_path')
    if isinstance(catalog, str) and catalog:
        balsa_data['label_catalog_path'] = str(path.parent / Path(catalog).expanduser())
    dat_data = data.get('dat_master', {})
    if not isinstance(dat_data, dict):
        raise ValueError('マスター生成の設定形式を確認してください。')
    dat_data = dict(dat_data)
    # The pipe hole moved from a chord-line position to fixed-axis
    # x/y offsets (Issue #90); read the old key as the x offset.
    if 'pipe_position_mm' in dat_data:
        dat_data.setdefault('pipe_offset_x_mm',
                            dat_data.pop('pipe_position_mm'))
        dat_data.pop('pipe_position_mm', None)
    sketch = data.get('sketch', {})
    if not isinstance(sketch, dict) or any(
            not isinstance(value, dict) for value in sketch.values()):
        raise ValueError('スケッチの設定形式を確認してください。')
    try:
        balsa = BalsaSettings(**balsa_data)
        gcode = GCodeSettings.from_dict(data.get('gcode', {}))
        dat_master = DatMasterSettings(**dat_data)
        nesting = NestingSettings.from_dict(data.get('nesting'))
    except TypeError as error:
        raise ValueError(f'設定項目が不正です。{error}') from error
    default_processing = data.get('default_processing_path')
    if default_processing is not None and not isinstance(default_processing, str):
        raise ValueError('登録済み処理設定JSONのパスは文字列で指定してください。')
    team_id = data.get('team_id')
    if team_id is not None and (not isinstance(team_id, str)
                                or not team_id.strip()):
        raise ValueError('設定の所有チームIDは空でない文字列で指定してください。')
    label_catalogs = data.get('label_catalogs', {})
    if not isinstance(label_catalogs, dict) or any(
            not isinstance(key, str) or not key.strip()
            or not isinstance(value, str) or not value.strip()
            for key, value in label_catalogs.items()):
        raise ValueError('チーム別文字カタログ登録の形式を確認してください。')
    label_catalogs = {
        key.strip(): str(path.parent / Path(value).expanduser())
        if not Path(value).expanduser().is_absolute() else value
        for key, value in label_catalogs.items()}
    return Settings(balsa, gcode, dat_master, sketch, nesting=nesting,
                    default_processing_path=default_processing or None,
                    team_id=team_id.strip() if team_id else None,
                    label_catalogs=label_catalogs)


def save_settings(path, settings):
    data = dict(schema_version=1, secondary_structure=asdict(settings.balsa),
                gcode=settings.gcode.to_dict(),
                dat_master=asdict(settings.dat_master),
                nesting=settings.nesting.to_dict())
    if settings.sketch:
        data['sketch'] = settings.sketch
    if settings.default_processing_path:
        data['default_processing_path'] = settings.default_processing_path
    if settings.team_id:
        data['team_id'] = settings.team_id
    if settings.label_catalogs:
        data['label_catalogs'] = dict(settings.label_catalogs)
    _write_json(path, data)


def migrate_legacy_settings(settings, team):
    """Assign an explicit owner team to unowned PC settings.

    The legacy single label-catalog selection moves into the
    per-team registry under ``team`` and is cleared from the
    shared balsa settings, so it can only ever apply to that
    team.  Nothing is inferred: the caller supplies the team.
    """
    from dataclasses import replace
    team = (team or '').strip()
    if not team:
        raise ValueError('移行先のチームIDを指定してください。')
    catalogs = dict(settings.label_catalogs)
    balsa = settings.balsa
    if balsa.label_catalog_path:
        catalogs.setdefault(team, balsa.label_catalog_path)
        balsa = replace(balsa, label_catalog_path=None)
    return replace(settings, balsa=balsa, team_id=team,
                   label_catalogs=catalogs)


def migrate_legacy_settings_file(path, team):
    """Migrate a settings file in place, preserving the original.

    The pre-migration file is kept next to it as
    ``<name>.legacy-backup`` (never overwritten); returns the
    migrated Settings.
    """
    import shutil
    path = Path(path)
    settings = migrate_legacy_settings(load_settings(path), team)
    backup = path.with_name(path.name + '.legacy-backup')
    if path.is_file() and not backup.exists():
        shutil.copyfile(path, backup)
    save_settings(path, settings)
    return settings


def save_team_rules(path, settings, team):
    # Only manufacturing inputs are portable. Never include GUI state,
    # recent files, NC destinations, or a local catalogue path.
    from .adapters import Processing, dump_processing_settings
    rules = Processing(team=team.strip(), balsa=asdict(settings.balsa),
                       design=asdict(settings.dat_master), nesting=settings.nesting)
    _write_json(path, dump_processing_settings(rules))


def _write_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         prefix='.settings-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _is_processing_json(path):
    from .adapters import is_processing_settings
    try:
        data = json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return False
    return is_processing_settings(data)


def inputs_with_registered_default(inputs, default_processing_path):
    """Inputs plus the registered default processing JSON (#2).

    The registered file is prepended only when the selected
    inputs carry no processing-settings JSON of their own, so an
    explicitly selected JSON always wins.  Folders are scanned
    recursively.  A missing registered file is passed through
    so generation stops instead of falling back to PC settings.
    """
    inputs = tuple(Path(path) for path in inputs)
    if not default_processing_path:
        return inputs
    registered = Path(default_processing_path).expanduser()
    if registered in inputs:
        return inputs
    if not registered.is_file():
        # A registered default that has gone missing is a
        # processing-condition failure, not a silent fallback:
        # pass it through so generation stops with a diagnostic.
        return (registered, *inputs)
    for path in inputs:
        candidates = (path.rglob('*.json') if path.is_dir()
                      else (path,) if path.suffix.lower() == '.json' else ())
        if any(_is_processing_json(candidate) for candidate in candidates):
            return inputs
    return (registered, *inputs)
