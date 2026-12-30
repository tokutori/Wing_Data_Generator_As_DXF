"""Geometry and DXF modules vendored into the wing_dxf package.

These modules were originally shared with a separate sketch-automation
tool; the copies here are the ones wing_dxf depends on, with the
aircraft-specific dimension constants replaced by the illustrative
defaults documented in the top-level README.  Several modules load
their siblings by file name (``Path(__file__).with_name(...)``), so
they must stay together in this directory.
"""

from . import (  # noqa: F401
    balsa_geometry,
    guide_detection,
    inner_outline,
    inner_rib,
    offset_lines,
    output_policy,
    performance,
    pipeline,
    profile_geometry,
    rib_alignment,
    single_dxf_frames,
    single_dxf_io,
    single_dxf_structure,
    structural_detection,
    triangle_details,
    triangle_geometry,
    triangle_region,
)
