"""Per-project physical geometry thresholds (D-V3-058).

Two independent values:

* ``material_width_mm`` - the minimum retained-material (structural connection) width.  It is the
  *enforced* width of the connection audit (``connectivity_repair._width_parameters``), i.e. the
  approved default 1.2 mm = 0.8 mm nominal + 0.2 mm vectorization + 0.2 mm CAD safety.  A project
  value replaces that sum as a whole (the safety allowances are not added on top of it).  The planner,
  the sheet validation (raster and vector), widening's structure guards, the issue inspector and the
  intake's structural-width measurements all use it.
* ``cutout_width_mm`` - the minimum opening width: openings narrower than this are counted by the
  validation diagnostic, widened by the opening widening, described by intake and reported by the
  project's geometry checks.

The defaults are not lower limits.  The only hard bound is technical: a width must span at least
``MIN_GRID_PIXELS`` pixels of the project's grid, because the morphological tests that apply it use
an odd elliptical kernel of ``ceil(width / mm_per_pixel)`` pixels (made odd) - at one pixel the kernel
erodes nothing and the rule would silently switch off.  Values below the defaults only add warnings.
Adaptive cell refinement (``reveal_planner.REFINEMENT_ROUNDS``) does not depend on either value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

from .layer_optimization import DEFAULT_OPTIMIZATION_CONFIG, OptimizationConfig

_D = DEFAULT_OPTIMIZATION_CONFIG
DEFAULT_MATERIAL_WIDTH_MM = _D.nominal_connection_width_mm + _D.vectorization_safety_mm + _D.cad_conversion_safety_mm
DEFAULT_CUTOUT_WIDTH_MM = 0.8
# The smallest width a morphological test can resolve: a 3 px kernel needs a width above 2 px.
MIN_GRID_PIXELS = 2
# Generic 0.4 mm-nozzle values (``printkit.PrintProcess`` defaults), used only for warnings.
NOZZLE_MM = 0.4
LINE_WIDTH_MM = 0.42


class ThresholdError(ValueError):
    """A threshold that cannot be applied on this grid."""


@dataclass(frozen=True)
class Thresholds:
    material_width_mm: float = DEFAULT_MATERIAL_WIDTH_MM
    cutout_width_mm: float = DEFAULT_CUTOUT_WIDTH_MM

    @property
    def material_is_default(self) -> bool:
        return math.isclose(self.material_width_mm, DEFAULT_MATERIAL_WIDTH_MM, abs_tol=1e-9)

    @property
    def cutout_is_default(self) -> bool:
        return math.isclose(self.cutout_width_mm, DEFAULT_CUTOUT_WIDTH_MM, abs_tol=1e-9)

    @property
    def is_default(self) -> bool:
        return self.material_is_default and self.cutout_is_default

    def to_json(self) -> dict[str, float]:
        return {"material_width_mm": self.material_width_mm, "cutout_width_mm": self.cutout_width_mm}

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> Thresholds:
        """Saved values (missing keys, or no block: the defaults, as for projects saved before D-V3-058)."""

        data = data or {}
        try:
            out = cls(float(data.get("material_width_mm", DEFAULT_MATERIAL_WIDTH_MM)),
                      float(data.get("cutout_width_mm", DEFAULT_CUTOUT_WIDTH_MM)))
        except (TypeError, ValueError) as error:
            raise ThresholdError(f"invalid threshold value: {error}") from None
        for name, value in out.to_json().items():
            if not (math.isfinite(value) and value > 0):
                raise ThresholdError(f"{name} must be a positive number, got {value!r}")
        return out.normalized()

    def normalized(self) -> Thresholds:
        """Exact defaults for values equal to them (so default projects keep identical keys and reports)."""

        return Thresholds(DEFAULT_MATERIAL_WIDTH_MM if self.material_is_default else self.material_width_mm,
                          DEFAULT_CUTOUT_WIDTH_MM if self.cutout_is_default else self.cutout_width_mm)


DEFAULT_THRESHOLDS = Thresholds()


def optimization_config(material_width_mm: float = DEFAULT_MATERIAL_WIDTH_MM) -> OptimizationConfig:
    """The width-audit configuration whose enforced width is ``material_width_mm``.

    The default is the unchanged approved configuration object; any other value is used as the
    whole enforced width (nominal = value, no extra safety added)."""

    if math.isclose(material_width_mm, DEFAULT_MATERIAL_WIDTH_MM, abs_tol=1e-9):
        return DEFAULT_OPTIMIZATION_CONFIG
    return replace(DEFAULT_OPTIMIZATION_CONFIG, nominal_connection_width_mm=float(material_width_mm),
                   vectorization_safety_mm=0.0, cad_conversion_safety_mm=0.0)


def smallest_mm(mm_per_pixel: float) -> float:
    """The smallest value either threshold can take on a grid of ``mm_per_pixel``."""

    return round(MIN_GRID_PIXELS * mm_per_pixel, 3)


def check(thresholds: Thresholds, mm_per_pixel: float) -> None:
    """Raise ``ThresholdError`` when a value cannot be applied on this grid (the only hard bound)."""

    low = smallest_mm(mm_per_pixel)
    for label, value in (("minimum material width", thresholds.material_width_mm),
                         ("minimum cutout width", thresholds.cutout_width_mm)):
        if value < low - 1e-9:
            raise ThresholdError(
                f"{label} {value:g} mm is below {low:g} mm, the smallest width this project's grid can test "
                f"({MIN_GRID_PIXELS} pixels of {mm_per_pixel:.3f} mm); use a larger value or a higher "
                "processing resolution")


def effective_mm(width_mm: float, mm_per_pixel: float) -> float:
    """Width the odd raster kernel actually tests (``ceil(width / mpp)`` px, made odd)."""

    size = math.ceil(width_mm / mm_per_pixel - 1e-9)
    size += 1 - size % 2
    return round(size * mm_per_pixel, 3)


def widening_mm(width_mm: float, mm_per_pixel: float) -> float:
    """Disk width the opening widening uses (``round(width / mpp) | 1`` px, unchanged by D-V3-058).

    It can differ from ``effective_mm`` by a pixel either way; at the default 0.8 mm on the 225 mm
    planner grids (scales 1-4) the two are equal."""

    return round((int(round(width_mm / mm_per_pixel)) | 1) * mm_per_pixel, 3)


def tested(thresholds: Thresholds, mm_per_pixel: float) -> dict[str, float]:
    """The widths the raster tests actually apply on this grid (shown next to the values)."""

    return {"material_width_mm": effective_mm(thresholds.material_width_mm, mm_per_pixel),
            "cutout_width_mm": effective_mm(thresholds.cutout_width_mm, mm_per_pixel),
            "widening_cutout_mm": widening_mm(thresholds.cutout_width_mm, mm_per_pixel)}


def warnings(thresholds: Thresholds, mm_per_pixel: float | None = None) -> list[str]:
    """Plain warnings for fragile or hard-to-print values (they never prevent a choice)."""

    out = []
    m, c = thresholds.material_width_mm, thresholds.cutout_width_mm
    if m < DEFAULT_MATERIAL_WIDTH_MM - 1e-9:
        out.append(f"Material narrower than {DEFAULT_MATERIAL_WIDTH_MM:g} mm can be fragile and may break "
                   "when the sheet is handled or removed from the bed.")
    if m < 2 * LINE_WIDTH_MM - 1e-9:
        out.append(f"{m:g} mm material is less than two {LINE_WIDTH_MM:g} mm extrusion lines wide; "
                   "with a 0.4 mm nozzle it may print poorly or not at all.")
    if c < DEFAULT_CUTOUT_WIDTH_MM - 1e-9:
        out.append(f"Openings narrower than {DEFAULT_CUTOUT_WIDTH_MM:g} mm may close up when printed.")
    if c < NOZZLE_MM - 1e-9:
        out.append(f"{c:g} mm is narrower than a {NOZZLE_MM:g} mm nozzle. The opening count and widening use "
                   f"{c:g} mm; the printer check separately reports openings under {NOZZLE_MM:g} mm as unsupported.")
    return out


def describe(thresholds: Thresholds, mm_per_pixel: float | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {**thresholds.to_json(), "is_default": thresholds.is_default,
                           "defaults": DEFAULT_THRESHOLDS.to_json(),
                           "warnings": warnings(thresholds, mm_per_pixel)}
    if mm_per_pixel:
        out["smallest_mm"] = smallest_mm(mm_per_pixel)
        out["mm_per_pixel"] = mm_per_pixel
        out["tested"] = tested(thresholds, mm_per_pixel)
    return out
