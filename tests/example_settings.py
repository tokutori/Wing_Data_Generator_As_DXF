"""Explicit fictional processing settings for tests.

The application has no built-in defaults, so tests supply complete
processing settings explicitly.  All values are those of the bundled
examples/example.json (so benchmark hashes match).
"""

import json
from pathlib import Path

from wing_dxf.balsa_settings import BalsaSettings
from wing_dxf.dat_master import DatMasterSettings
from wing_dxf.export import _batch_fallback
from wing_dxf.nesting import NestingSettings

EXAMPLES = Path(__file__).resolve().parents[1] / 'wing_dxf' / 'examples'
PROCESSING = json.loads(
    (EXAMPLES / 'example.json').read_text(encoding='utf-8'))['processing']

DESIGN = PROCESSING['design']
NESTING = PROCESSING['nesting']


def example_balsa(**overrides):
    return BalsaSettings(**{**PROCESSING['balsa'], **overrides})


def example_design(**overrides):
    return DatMasterSettings(**{**DESIGN, **overrides})


def example_nesting(**overrides):
    return NestingSettings(**{**NESTING, **overrides})


def example_kwargs(**overrides):
    """export_wings keyword arguments with complete settings."""
    kwargs = dict(balsa_settings=example_balsa(),
                  dat_settings=example_design(),
                  nesting_settings=example_nesting())
    kwargs.update(overrides)
    return kwargs


def batch_fallback(**overrides):
    """Batch-CSV fallback mapping from the test design settings."""
    return _batch_fallback(example_design(**overrides))


def dummy_label(number):
    """A non-letter test segment, independent of any font or team."""
    from wing_dxf.balsa_settings import LABELS
    return dict(text=LABELS[number - 1], font='Simplex.shx', height_mm=10,
                rotation_degrees=90, strokes=[[[0., 0., 0.], [.17, .09, 0.]]])


def dummy_settings(folder, *numbers):
    path = Path(folder) / 'test-catalog.json'
    path.write_text(json.dumps(dict(schema_version=1, units='cm', labels={
        str(n): dummy_label(n) for n in numbers})), encoding='utf-8')
    return example_balsa(label_catalog_path=str(path))
