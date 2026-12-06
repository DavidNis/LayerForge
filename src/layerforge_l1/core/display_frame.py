"""Optional display frame (D-V3-059): a printable shadow-box frame the sheets slide into from the top.

The frame is a separate output built around a finished, valid stack.  It never changes the artwork,
the sheets or the planner: every dimension is derived from the stack's shared outer sheet size, its
artwork area (the visible aperture) and the sheets' actual stack heights.

Frame coordinates (mm): x to the right, y up (the frame standing on its bottom), z toward the viewer;
the back face is z = 0 and the front face z = depth.  The sheets stand in the cavity resting on the
bottom stop, back sheet first, their artwork centred behind the aperture.

Construction (all cuts in one boolean):
* body: rounded rectangle (vertical corner radius) with a 45-degree chamfer on the front outer edge;
* window: the aperture (exactly the artwork area) through the front plate, with a 45-degree bevel on
  its front edge (the recessed window);
* cavity: sheet outline + side clearance, depth = sum of sheet stack heights + interlayer spacing +
  depth clearance, open through the top face (the insertion opening).  Its side faces are the side
  guides, its floor the bottom stop, the front plate around the aperture the retaining lip;
* back: an opening narrower than the cavity by ``back_lip_mm`` on the left, right and bottom, with a
  45-degree chamfered ledge, so the sheets cannot fall out of the back;
* optional text, engraved or embossed, centred on the wider bottom bezel, with optional rules.  With
  its own ``text_color`` the letters (and rules) are a separate part, ``frame_text``: for engraved text
  an inlay that fills the engraving flush with the front face, for embossed text the raised letters.
  It shares the body's print placement, so the 3MF prints it on the frame plate with its own filament;
* optional removable top cap: a plug that fills the insertion opening above the sheets and a flange
  on the top face.  No screws, glue or permanent attachment.

Print orientation: the body lies on its front face (no bridges; every overhang is a 45-degree
chamfer); the cap lies on its flange.  Exported files are in that print placement; the report
carries the print -> frame matrices for the assembly view.  Checks: fit, insertion path, collisions
(boolean intersections of the reopened STEP solids with the sheet envelopes), wall thicknesses,
text fit, manufacturability notes and the build volume.  Physical fit is NOT_VERIFIED until printed.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any, Callable

import numpy as np

FRAME_SCHEMA = "layerforge.display_frame"
FRAME_SCHEMA_VERSION = "1.0.0"
EPS = 0.01                  # overlap of cutting tools beyond faces (mm)
COLLISION_TOLERANCE_MM3 = 1e-3
SHEET_FIT_TOLERANCE_MM = 0.01  # exported sheet STL vs its envelope in the cavity
VOLUME_TOLERANCE_PCT = 0.5  # reopened STL vs reopened STEP (curved faces are tessellated)
TEXT_MARGIN_MM = 1.0
RULE_GAP_MM = 5.0
RULE_WIDTH_MM = 0.8
MIN_RULE_MM = 5.0
MAX_RULE_MM = 30.0
# Automatic bezels (``border_mm`` / ``bottom_border_mm`` None): the side bezel is this fraction of the
# window's shorter side (22 mm on a 200 mm window), never less than the structure needs (sheet band +
# side clearance + minimum wall + corner radius, and the cap plug above the sheets); the bottom bezel
# keeps the reference proportion to the side bezel (32 : 22) and grows to fit the text.  Rounded up to
# BEZEL_STEP_MM.  No project size is assumed: everything follows the stack's window and sheet band.
BEZEL_FRACTION = 0.11
BOTTOM_BEZEL_RATIO = 32.0 / 22.0
BEZEL_STEP_MM = 0.5
TEXT_STYLES = ("engraved", "embossed")
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


class FrameError(ValueError):
    """The frame settings are invalid or the frame cannot be built (reasons listed)."""


@dataclass(frozen=True)
class FrameConfig:
    """Frame settings (lengths in mm).  ``depth_mm`` None: the minimum depth for the stack;
    ``border_mm`` / ``bottom_border_mm`` None: automatic from the window and the sheet band."""

    border_mm: float | None = None         # side and top bezel; None: automatic (``auto_bezels``)
    bottom_border_mm: float | None = None  # None: automatic
    corner_radius_mm: float = 6.0
    front_bevel_mm: float = 2.5
    front_thickness_mm: float = 4.0
    window_bevel_mm: float = 2.0
    back_thickness_mm: float = 3.6
    back_lip_mm: float = 2.0
    depth_mm: float | None = None
    side_clearance_mm: float = 0.4
    depth_clearance_mm: float = 0.6
    layer_spacing_mm: float = 0.0
    top_cap: bool = False
    cap_plug_mm: float = 5.0
    cap_thickness_mm: float = 3.0
    cap_clearance_mm: float = 0.25
    text: str = ""
    text_style: str = "engraved"
    text_size_mm: float = 10.0
    text_depth_mm: float = 0.6
    text_rules: bool = True
    font: str = "Arial"
    color: str = "#F4F4F0"
    text_color: str = ""      # "" = the frame color (letters are part of the body)
    min_wall_mm: float = 1.6

    def __post_init__(self) -> None:
        problems = []
        for item in fields(self):
            value = getattr(self, item.name)
            if item.name in ("top_cap", "text_rules"):
                if not isinstance(value, bool):
                    problems.append(f"{item.name} must be true or false")
            elif item.name in ("text", "text_style", "font", "color", "text_color"):
                if not isinstance(value, str):
                    problems.append(f"{item.name} must be text")
            elif item.name in ("depth_mm", "border_mm", "bottom_border_mm") and value is None:
                continue
            elif not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                problems.append(f"{item.name} must be a number")
            elif item.name in ("layer_spacing_mm", "corner_radius_mm", "front_bevel_mm", "window_bevel_mm"):
                if value < 0:
                    problems.append(f"{item.name} must not be negative")
            elif value <= 0:
                problems.append(f"{item.name} must be positive")
        if not problems:
            if self.text_style not in TEXT_STYLES:
                problems.append(f"text_style must be one of {list(TEXT_STYLES)}")
            if len(self.text) > 40 or any(ord(c) < 32 for c in self.text):
                problems.append("text must be one line of at most 40 characters")
            if not _HEX.match(self.color):
                problems.append("color must be '#RRGGBB'")
            if self.text_color and not _HEX.match(self.text_color):
                problems.append("text_color must be '#RRGGBB' or empty (the frame color)")
            if self.front_bevel_mm >= self.front_thickness_mm:
                problems.append("front_bevel_mm must be smaller than front_thickness_mm")
            if self.back_lip_mm >= self.back_thickness_mm:
                problems.append("back_lip_mm must be smaller than back_thickness_mm")
            if self.window_bevel_mm >= self.front_thickness_mm:
                problems.append("window_bevel_mm must be smaller than front_thickness_mm")
        if problems:
            raise FrameError("; ".join(problems))

    @classmethod
    def from_dict(cls, values: dict[str, Any] | None) -> FrameConfig:
        if not values:
            return cls()
        if not isinstance(values, dict):
            raise FrameError("frame settings must be an object")
        known = {item.name: item for item in fields(cls)}
        unknown = sorted(set(values) - set(known))
        if unknown:
            raise FrameError(f"unknown frame settings {unknown}; known: {sorted(known)}")
        data: dict[str, Any] = {}
        for key, value in values.items():
            if key in ("top_cap", "text_rules"):
                data[key] = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "on", "yes")
            elif key in ("text", "text_style", "font", "color", "text_color"):
                data[key] = "" if value is None else str(value).strip() if key != "text" else str(value)
            elif key in ("depth_mm", "border_mm", "bottom_border_mm") and value in (None, "", "auto"):
                data[key] = None
            else:
                try:
                    data[key] = float(value)
                except (TypeError, ValueError):
                    raise FrameError(f"{key} must be a number, got {value!r}") from None
        data["text"] = data.get("text", "").strip()
        return cls(**data)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def separate_text(self) -> bool:
        """The text is its own part (``frame_text``): there is text and its color differs from the frame."""

        return bool(self.text) and bool(self.text_color) and self.text_color.upper() != self.color.upper()


# -- the stack as the frame sees it ---------------------------------------------------------------
def stack_summary(stack: Any) -> dict[str, Any]:
    """Outer sheet size, artwork rectangle (sheet mm, x right / y up) and sheets (back to front)."""

    grid = stack.grid
    width, height = grid.outer_mm
    ex, ey = grid.edge_mm
    band = grid.perimeter_pixels * grid.mm_per_pixel
    return {
        "name": stack.name,
        "sheet_mm": [float(width), float(height)],
        "artwork_mm": [float(ex + band), float(ey + band), float(grid.artwork_mm), float(grid.artwork_height_mm)],
        "sheets": [{"name": name, "color": sheet.color, "thickness_mm": float(sheet.thickness_mm),
                    "stack_height_mm": float(sheet.stack_height_mm)}
                   for name, sheet in zip(stack.export_names(), stack.sheets)],
    }


def _check(rows: list, key: str, ok: bool, value: Any, limit: Any, note: str, warn: bool = False) -> None:
    rows.append({"id": key, "status": "PASS" if ok else ("WARN" if warn else "FAIL"),
                 "value": value, "limit": limit, "note": note})


def _r(value: float) -> float:
    return round(float(value), 3)


def _corner_wall(radius: float, a: float, b: float) -> float:
    """Material between a rounded outer corner (radius) and a square inner corner at (a, b) from it."""

    if radius <= 0 or a >= radius or b >= radius:
        return min(a, b)  # the corner square holds no part of the cavity corner: straight walls
    return min(a, b, radius - math.hypot(radius - a, radius - b))


def _step_up(value: float) -> float:
    return math.ceil(value / BEZEL_STEP_MM - 1e-9) * BEZEL_STEP_MM


def auto_bezels(summary: dict[str, Any], config: FrameConfig) -> dict[str, Any]:
    """Side/top and bottom bezel widths: the user's values, or automatic ones from this stack."""

    c = config
    sheet_w, sheet_h = summary["sheet_mm"]
    art_x0, art_y0, art_w, art_h = summary["artwork_mm"]
    band_x = max(art_x0, sheet_w - art_x0 - art_w)
    art_top = sheet_h - art_y0 - art_h
    structure = max(band_x + c.side_clearance_mm + c.min_wall_mm + c.corner_radius_mm,
                    c.front_bevel_mm + c.window_bevel_mm + 2.0,
                    art_top + (c.cap_plug_mm + c.cap_clearance_mm if c.top_cap else 0.0))
    side = c.border_mm if c.border_mm is not None else _step_up(max(BEZEL_FRACTION * min(art_w, art_h), structure))
    if c.bottom_border_mm is not None:
        bottom = c.bottom_border_mm
    else:
        need = [side * BOTTOM_BEZEL_RATIO, art_y0 + c.min_wall_mm + c.corner_radius_mm]
        if c.text:
            b = _text_bounds(c)
            need.append((b[3] - b[1]) + c.front_bevel_mm + c.window_bevel_mm + 2 * TEXT_MARGIN_MM + 1.0)
        bottom = _step_up(max(need))
    return {"side": float(side), "bottom": float(bottom),
            "side_auto": c.border_mm is None, "bottom_auto": c.bottom_border_mm is None,
            "structure_min_side": _r(structure)}


def plan_frame(summary: dict[str, Any], config: FrameConfig, process: Any = None) -> dict[str, Any]:
    """Every frame dimension and the analytic checks (no CAD except measuring the text).

    ``process`` (a ``printkit.PrintProcess``) sets the build volume; default the generic process.
    """

    if process is None:
        from .printkit import PrintProcess

        process = PrintProcess()
    bezel = auto_bezels(summary, config)
    c = replace(config, border_mm=bezel["side"], bottom_border_mm=bezel["bottom"])  # resolved settings
    sheet_w, sheet_h = summary["sheet_mm"]
    art_x0, art_y0, art_w, art_h = summary["artwork_mm"]
    art_right = sheet_w - art_x0 - art_w
    art_top = sheet_h - art_y0 - art_h
    sheets = summary["sheets"]
    count = len(sheets)
    stack_mm = sum(s["stack_height_mm"] for s in sheets)
    spacing_total = c.layer_spacing_mm * max(count - 1, 0)
    cavity_depth = stack_mm + spacing_total + c.depth_clearance_mm
    min_depth = c.back_thickness_mm + cavity_depth + c.front_thickness_mm

    ax0, ay0 = c.border_mm, c.bottom_border_mm
    width = art_w + 2 * c.border_mm
    height = art_h + c.border_mm + c.bottom_border_mm
    depth = min_depth if c.depth_mm is None else float(c.depth_mm)
    sx0, sy0 = ax0 - art_x0, ay0 - art_y0           # sheet lower-left (resting on the bottom stop)
    cx0, cx1 = sx0 - c.side_clearance_mm, sx0 + sheet_w + c.side_clearance_mm
    cy0 = sy0
    z_front = depth - c.front_thickness_mm            # cavity front plane (behind the lip)
    z_back = z_front - cavity_depth                   # cavity back plane (in front of the back ledge)
    first_z = z_back + c.depth_clearance_mm / 2
    placements, z = [], first_z
    for s in sheets:
        placements.append({"name": s["name"], "color": s["color"], "x0_mm": _r(sx0), "y0_mm": _r(sy0),
                           "z0_mm": round(z, 4), "z1_mm": round(z + s["stack_height_mm"], 4)})
        z += s["stack_height_mm"] + c.layer_spacing_mm

    side_left, side_right = cx0, width - cx1
    bottom_wall = cy0
    top_gap = height - (sy0 + sheet_h)
    side_wall = min(side_left, side_right)
    rows: list[dict[str, Any]] = []
    _check(rows, "depth", depth >= min_depth - 1e-9, _r(depth), _r(min_depth),
           f"{count} sheet(s), {stack_mm:g} mm of sheets + {spacing_total:g} mm spacing + {c.depth_clearance_mm:g} mm "
           f"clearance = {cavity_depth:.3f} mm cavity; plus {c.front_thickness_mm:g} mm front and "
           f"{c.back_thickness_mm:g} mm back")
    _check(rows, "side_walls", side_wall >= c.min_wall_mm - 1e-9, _r(side_wall), c.min_wall_mm,
           "material beside the side guides (border minus the sheet's perimeter band minus clearance)")
    _check(rows, "bottom_stop", bottom_wall >= c.min_wall_mm - 1e-9, _r(bottom_wall), c.min_wall_mm,
           "material below the bottom stop")
    top_corner = side_wall - c.corner_radius_mm
    _check(rows, "top_corner_walls", top_corner >= c.min_wall_mm - 1e-9, _r(top_corner), c.min_wall_mm,
           "side wall left at the top face, where the insertion opening meets the rounded corner")
    bottom_corner = _corner_wall(c.corner_radius_mm, side_wall, bottom_wall)
    _check(rows, "bottom_corner_walls", bottom_corner >= c.min_wall_mm - 1e-9, _r(bottom_corner), c.min_wall_mm,
           "material between a rounded bottom corner and the cavity's corner")
    lip = c.front_thickness_mm - c.window_bevel_mm
    _check(rows, "front_lip", lip >= c.min_wall_mm, _r(lip), c.min_wall_mm,
           "front lip thickness at the aperture edge (front thickness minus the window bevel)")
    ledge = c.back_thickness_mm - c.back_lip_mm
    _check(rows, "back_ledge", ledge >= c.min_wall_mm, _r(ledge), c.min_wall_mm,
           "flat part of the back ledge behind the 45-degree chamfer")
    hide = min(art_x0, art_right) - c.side_clearance_mm
    hide = min(hide, art_y0, art_top)
    _check(rows, "lip_hides_sheet_edges", hide >= 1.0, _r(hide), 1.0,
           "overlap of the front lip over the sheet's perimeter band, with the sheet pushed to one side")
    back_hold = c.back_lip_mm - c.side_clearance_mm
    _check(rows, "back_ledge_holds_sheets", back_hold >= 0.8, _r(back_hold), 0.8,
           "overlap of the back ledge over the back sheet's edge, with the sheet pushed to one side")
    _check(rows, "aperture_is_artwork", True, [_r(art_w), _r(art_h)], [_r(art_w), _r(art_h)],
           f"the window is exactly the artwork area; the artwork can shift by up to {c.side_clearance_mm:g} mm "
           "sideways inside the clearance", warn=True)
    flat_ring = c.border_mm - c.front_bevel_mm - c.window_bevel_mm
    _check(rows, "front_face", flat_ring >= 2.0, _r(flat_ring), 2.0,
           "flat front face between the outer chamfer and the window bevel")
    opening_w, opening_d = cx1 - cx0, cavity_depth
    _check(rows, "insertion_opening", opening_w >= sheet_w + 2 * c.side_clearance_mm - 1e-9
           and opening_d >= stack_mm + spacing_total - 1e-9,
           [_r(opening_w), _r(opening_d)], [_r(sheet_w), _r(stack_mm + spacing_total)],
           "the top opening is the full cavity cross-section, so the sheets slide straight down to the stop")
    cap = None
    if c.top_cap:
        plug_room = top_gap - c.cap_clearance_mm
        _check(rows, "cap_plug_length", c.cap_plug_mm <= plug_room, _r(c.cap_plug_mm), _r(plug_room),
               "cap plug length must fit above the sheets' top edge")
        plug_d = cavity_depth - 2 * c.cap_clearance_mm
        _check(rows, "cap_plug_thickness", plug_d >= c.min_wall_mm, _r(plug_d), c.min_wall_mm,
               "cap plug thickness (cavity depth minus clearance)")
        _check(rows, "cap_flange", c.cap_thickness_mm >= c.min_wall_mm, _r(c.cap_thickness_mm), c.min_wall_mm,
               "cap flange thickness")
        fx0 = max(cx0 - 2.0, c.corner_radius_mm)
        cap = {"plug_mm": [_r(opening_w - 2 * c.cap_clearance_mm), _r(c.cap_plug_mm), _r(plug_d)],
               "flange_mm": [_r(width - 2 * fx0), _r(c.cap_thickness_mm), _r(min(z_front + 2.0, depth - c.front_bevel_mm))],
               "flange_x0_mm": _r(fx0)}
    text = None
    if c.text:
        text = _text_layout(c, width, ay0)
        strip = (c.front_bevel_mm + TEXT_MARGIN_MM, ay0 - c.window_bevel_mm - TEXT_MARGIN_MM)
        half_w = text["width_mm"] / 2
        fits = (text["y0_mm"] >= strip[0] - 1e-6 and text["y1_mm"] <= strip[1] + 1e-6
                and half_w <= width / 2 - c.corner_radius_mm - TEXT_MARGIN_MM)
        _check(rows, "text_fits_bezel", fits, [_r(text["width_mm"]), _r(text["height_mm"])],
               [_r(width - 2 * (c.corner_radius_mm + TEXT_MARGIN_MM)), _r(strip[1] - strip[0])],
               "text must fit on the flat bottom bezel (between the outer chamfer and the window bevel)")
        if c.text_style == "engraved":
            _check(rows, "text_depth", c.text_depth_mm <= c.front_thickness_mm - c.min_wall_mm,
                   _r(c.text_depth_mm), _r(c.front_thickness_mm - c.min_wall_mm),
                   "engraving must leave the minimum wall in the front plate")
        stroke = c.text_size_mm * 0.08
        _check(rows, "text_stroke", stroke >= process.min_positive_feature_mm if c.text_style == "embossed"
               else stroke >= process.min_opening_mm, _r(stroke),
               process.min_positive_feature_mm if c.text_style == "embossed" else process.min_opening_mm,
               "approximate letter stroke width for the process (about 8 % of the text size)", warn=True)

    # Build volume: the body prints on its front face (footprint width x height, height = depth).
    body_h = depth + (c.text_depth_mm if c.text and c.text_style == "embossed" else 0.0)
    fits_flat = width <= process.bed_x_mm and height <= process.bed_y_mm
    fits_turned = height <= process.bed_x_mm and width <= process.bed_y_mm
    fits = (fits_flat or fits_turned) and body_h <= process.max_z_mm
    _check(rows, "build_volume", fits, [_r(width), _r(height), _r(body_h)],
           [process.bed_x_mm, process.bed_y_mm, process.max_z_mm],
           f"frame body printed on its front face on the {process.bed_x_mm:g} x {process.bed_y_mm:g} mm bed"
           + ("" if fits_flat or not fits_turned else " (turned 90 degrees)"))

    notes = ["Body prints on its front face: the front chamfer, window bevel and back ledges are 45-degree "
             "chamfers, so no supports and no bridges are needed.",
             "The top cap prints on its flange." if c.top_cap else "No top cap: the sheets' top edges show in the "
             "insertion opening."]
    if c.separate_text:
        notes.append(f"The name is its own part in {c.text_color.upper()} ("
                     + ("an inlay filling the engraving" if c.text_style == "engraved" else "the raised letters")
                     + "): it prints with the body, so the frame plate changes filament (AMS, or a manual change).")
    if c.text and c.text_style == "embossed":
        rows.append({"id": "embossed_text_orientation", "status": "WARN", "value": "embossed", "limit": "engraved",
                     "note": "embossed text faces the bed in the print orientation: the body then needs supports "
                             "under the front face; engraved text prints without them"})
    status = "FAIL" if any(r["status"] == "FAIL" for r in rows) else "PASS"
    return {
        "schema": FRAME_SCHEMA, "schema_version": FRAME_SCHEMA_VERSION, "status": status,
        "config": c.to_dict(),            # resolved (automatic bezels as numbers)
        "settings": config.to_dict(),     # as given (None = automatic)
        "bezel_mm": bezel,
        "frame_mm": [_r(width), _r(height), _r(depth)],
        "aperture_mm": [_r(ax0), _r(ay0), _r(art_w), _r(art_h)],
        "sheet_mm": [_r(sheet_w), _r(sheet_h)],
        "sheet_count": count,
        "stack_mm": round(stack_mm, 4),
        "cavity_mm": {"x0": _r(cx0), "x1": _r(cx1), "y0": _r(cy0), "z_back": round(z_back, 4),
                      "z_front": round(z_front, 4), "depth": round(cavity_depth, 4), "width": _r(cx1 - cx0)},
        "min_depth_mm": round(min_depth, 4),
        "walls_mm": {"side": _r(side_wall), "bottom": _r(bottom_wall), "top_gap": _r(top_gap),
                     "front_lip": _r(lip), "back_ledge": _r(ledge), "top_corner": _r(top_corner),
                     "bottom_corner": _r(bottom_corner)},
        "placements": placements,
        "cap": cap,
        "text": text,
        "checks": rows,
        "print_orientation": {"body": "front face on the bed", "cap": "flange on the bed"},
        "notes": notes,
        "physical": "NOT_VERIFIED",
    }


_text_cache: dict[tuple, tuple[float, float, float, float]] = {}


def _text_bounds(config: FrameConfig) -> tuple[float, float, float, float]:
    """(xmin, ymin, xmax, ymax) of the text outline at the origin (CadQuery's own font layout)."""

    key = (config.text, config.text_size_mm, config.font)
    if key not in _text_cache:
        import cadquery as cq

        shape = cq.Workplane("XY").text(config.text, config.text_size_mm, 1.0, combine=False, halign="center",
                                        valign="center", font=config.font).val()
        bb = shape.BoundingBox()
        _text_cache[key] = (bb.xmin, bb.ymin, bb.xmax, bb.ymax)
    return _text_cache[key]


def _text_layout(config: FrameConfig, width: float, aperture_y0: float) -> dict[str, Any]:
    xmin, ymin, xmax, ymax = _text_bounds(config)
    cx = width / 2
    cy = (config.front_bevel_mm + aperture_y0 - config.window_bevel_mm) / 2
    w, h = xmax - xmin, ymax - ymin
    rule = 0.0
    if config.text_rules:
        room = width / 2 - config.corner_radius_mm - TEXT_MARGIN_MM - w / 2 - RULE_GAP_MM - 4.0
        rule = min(MAX_RULE_MM, room) if room >= MIN_RULE_MM else 0.0
    return {"text": config.text, "style": config.text_style, "center_mm": [_r(cx), _r(cy)],
            "width_mm": w, "height_mm": h, "y0_mm": cy - h / 2, "y1_mm": cy + h / 2,
            "offset_mm": [cx - (xmin + xmax) / 2, cy - (ymin + ymax) / 2], "rule_mm": _r(rule)}


# -- CAD --------------------------------------------------------------------------------------------
def _box(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float):
    import cadquery as cq

    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, cq.Vector(x0, y0, z0))


def _frustum(lower: tuple, z_lower: float, upper: tuple, z_upper: float):
    """Loft between two axis-aligned rectangles (x0, x1, y0, y1) at two z levels."""

    import cadquery as cq

    def wire(r: tuple, z: float):
        x0, x1, y0, y1 = r
        return cq.Wire.makePolygon([cq.Vector(x0, y0, z), cq.Vector(x1, y0, z), cq.Vector(x1, y1, z),
                                    cq.Vector(x0, y1, z)], close=True)

    return cq.Solid.makeLoft([wire(lower, z_lower), wire(upper, z_upper)], True)


def _fuse(shapes: list):
    result = shapes[0]
    for shape in shapes[1:]:
        result = result.fuse(shape)
    return result.clean()


def build_frame_solids(plan: dict[str, Any]) -> tuple[Any, Any | None]:
    """(body, cap or None) as CadQuery shapes in frame coordinates.  With a separate text color the
    body carries the engraving (engraved) or no letters (embossed); see ``build_text_part``."""

    import cadquery as cq

    c = FrameConfig.from_dict(plan["config"])
    width, height, depth = plan["frame_mm"]
    ax0, ay0, aw, ah = plan["aperture_mm"]
    cav = plan["cavity_mm"]
    cx0, cx1, cy0, zb, zf = cav["x0"], cav["x1"], cav["y0"], cav["z_back"], cav["z_front"]
    work = cq.Workplane("XY").box(width, height, depth, centered=False)
    if c.corner_radius_mm > 0:
        work = work.edges("|Z").fillet(c.corner_radius_mm)
    if c.front_bevel_mm > 0:
        work = work.faces(">Z").edges().chamfer(c.front_bevel_mm)
    body = work.val()
    top = height + 10.0
    lip = c.back_lip_mm
    cutters = [
        _box(cx0, cx1, cy0, top, zb, zf),                                        # cavity + insertion opening
        _box(ax0, ax0 + aw, ay0, ay0 + ah, zf - EPS, depth + EPS),              # window
        _box(cx0 + lip, cx1 - lip, cy0 + lip, top, -EPS, zb - lip + EPS),       # back opening
        _frustum((cx0, cx1, cy0, top), zb, (cx0 + lip, cx1 - lip, cy0 + lip, top), zb - lip),  # back ledge chamfer
    ]
    if c.window_bevel_mm > 0:
        b = c.window_bevel_mm + EPS
        cutters.append(_frustum((ax0, ax0 + aw, ay0, ay0 + ah), depth - c.window_bevel_mm,
                                (ax0 - b, ax0 + aw + b, ay0 - b, ay0 + ah + b), depth + EPS))
    text = plan.get("text")
    marks = []
    if text:
        ox, oy = text["offset_mm"]
        engraved = c.text_style == "engraved"
        z0 = depth - c.text_depth_mm if engraved else depth - EPS
        letters = (cq.Workplane("XY").text(c.text, c.text_size_mm, c.text_depth_mm + EPS, combine=False,
                                           halign="center", valign="center", font=c.font).val()
                   .translate(cq.Vector(ox, oy, z0)))
        marks.append(letters)
        rule = text["rule_mm"]
        if rule > 0:
            cx, cy = text["center_mm"]
            inner = text["width_mm"] / 2 + RULE_GAP_MM
            for sign in (-1, 1):
                x_a, x_b = cx + sign * inner, cx + sign * (inner + rule)
                marks.append(_box(min(x_a, x_b), max(x_a, x_b), cy - RULE_WIDTH_MM / 2, cy + RULE_WIDTH_MM / 2,
                                  z0, z0 + c.text_depth_mm + EPS))
        if engraved:
            cutters += marks
    body = body.cut(_fuse(cutters)).clean()
    if text and c.text_style == "embossed" and not c.separate_text:
        body = body.fuse(_fuse(marks)).clean()
    cap = None
    if c.top_cap:
        cc = c.cap_clearance_mm
        fx0 = plan["cap"]["flange_x0_mm"]
        z_hi = min(zf + 2.0, depth - c.front_bevel_mm)
        plug = _box(cx0 + cc, cx1 - cc, height - c.cap_plug_mm, height + EPS, zb + cc, zf - cc)
        flange = _box(fx0, width - fx0, height, height + c.cap_thickness_mm, 0.0, z_hi)
        cap = plug.fuse(flange).clean()
    return body, cap


def build_text_part(plan: dict[str, Any]) -> Any | None:
    """The letters and rules as their own part (frame coordinates) when the text has its own color, else
    None: engraved = an inlay exactly filling the engraving (flush with the front face), embossed = the
    raised letters standing on the front face.  Touches the body only along faces (no overlap)."""

    import cadquery as cq

    c = FrameConfig.from_dict(plan["config"])
    text = plan.get("text")
    if not (text and c.separate_text):
        return None
    depth = plan["frame_mm"][2]
    z0 = depth - c.text_depth_mm if c.text_style == "engraved" else depth
    ox, oy = text["offset_mm"]
    marks = [cq.Workplane("XY").text(c.text, c.text_size_mm, c.text_depth_mm, combine=False, halign="center",
                                     valign="center", font=c.font).val().translate(cq.Vector(ox, oy, z0))]
    rule = text["rule_mm"]
    if rule > 0:
        cx, cy = text["center_mm"]
        inner = text["width_mm"] / 2 + RULE_GAP_MM
        for sign in (-1, 1):
            x_a, x_b = cx + sign * inner, cx + sign * (inner + rule)
            marks.append(_box(min(x_a, x_b), max(x_a, x_b), cy - RULE_WIDTH_MM / 2, cy + RULE_WIDTH_MM / 2,
                              z0, z0 + c.text_depth_mm))
    return _fuse(marks)


def _matrices(plan: dict[str, Any]) -> dict[str, np.ndarray]:
    """frame -> print placement (4x4) for the body and the cap (proper rotations + translations)."""

    width, height, depth = plan["frame_mm"]
    c = plan["config"]
    raised = c["text_depth_mm"] if c["text"] and c["text_style"] == "embossed" else 0.0  # on the bed side
    body = np.array([[-1, 0, 0, width], [0, 1, 0, 0], [0, 0, -1, depth + raised], [0, 0, 0, 1]], float)
    out = {"body": body}
    if plan.get("cap"):
        fx0 = plan["cap"]["flange_x0_mm"]
        top = height + c["cap_thickness_mm"]
        out["cap"] = np.array([[1, 0, 0, -fx0], [0, 0, 1, 0], [0, -1, 0, top], [0, 0, 0, 1]], float)
    return out


def _transform(shape: Any, matrix: np.ndarray) -> Any:
    """A rigid motion (rotation + translation, 4x4) applied to a CadQuery shape."""

    import cadquery as cq
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf

    trsf = gp_Trsf()
    trsf.SetValues(*(float(matrix[r, c]) for r in range(3) for c in range(4)))
    return cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, trsf, True).Shape())


def _interference(a: Any, b: Any) -> float:
    common = a.intersect(b)
    return float(common.Volume()) if common.Solids() else 0.0


def export_frame(summary: dict[str, Any], config: FrameConfig, output: Path, process: Any = None, *,
                 sheet_stl_dir: Path | None = None, sheet_stl_ref: str | None = None,
                 progress: Callable[..., None] | None = None) -> dict[str, Any]:
    """Build, export (STEP + STL, print placement), reopen and check the frame; write ``frame_report.json``.

    ``sheet_stl_dir`` holds the stack's exported sheet STL files (``<name>.stl``, print placement): they
    are cut in the section images and listed in the assembly view as ``<sheet_stl_ref><name>.stl``
    (a path relative to ``output``); without them the sheets are their outline boxes.  Raises ``FrameError`` when the
    analytic plan fails (nothing is written); CAD-level problems are reported in the result.
    """

    import cadquery as cq
    import trimesh

    from .cad import STL_ANGULAR_TOLERANCE, STL_TOLERANCE_MM, step_is_valid

    started = time.perf_counter()
    plan = plan_frame(summary, config, process)
    failed = [r for r in plan["checks"] if r["status"] == "FAIL"]
    if failed:
        raise FrameError("frame settings do not fit this stack: "
                         + "; ".join(f"{r['id']} {r['value']} (limit {r['limit']})" for r in failed))
    output = Path(output)
    (output / "step").mkdir(parents=True, exist_ok=True)
    (output / "stl").mkdir(parents=True, exist_ok=True)
    if progress:
        progress("FRAME_CAD_STARTED", frame_mm=plan["frame_mm"])
    body, cap = build_frame_solids(plan)
    text_part = build_text_part(plan)
    matrices = _matrices(plan)
    parts = {"frame_body": (body, matrices["body"])}
    if text_part is not None:
        parts["frame_text"] = (text_part, matrices["body"])  # printed with the body, in its own filament
    if cap is not None:
        parts["frame_top_cap"] = (cap, matrices["cap"])
    files, reopened, problems = [], {}, []
    for name, (solid, matrix) in parts.items():
        placed = _transform(solid, matrix)
        step_path, stl_path = output / "step" / f"{name}.step", output / "stl" / f"{name}.stl"
        cq.exporters.export(placed, str(step_path), exportType="STEP")
        cq.exporters.export(placed, str(stl_path), exportType="STL", tolerance=STL_TOLERANCE_MM,
                            angularTolerance=STL_ANGULAR_TOLERANCE)
        step_shape = cq.importers.importStep(str(step_path)).val()
        mesh = trimesh.load_mesh(stl_path, file_type="stl", process=True)
        bb = step_shape.BoundingBox()
        row = {
            "part": name, "file_step": f"step/{name}.step", "file_stl": f"stl/{name}.stl",
            "step_solids": len(step_shape.Solids()), "step_valid": step_is_valid(step_shape),
            "step_volume_mm3": round(float(step_shape.Volume()), 3),
            "stl_watertight": bool(mesh.is_watertight), "stl_components": len(mesh.split(only_watertight=False)),
            "stl_volume_mm3": round(float(mesh.volume), 3), "stl_triangles": int(len(mesh.faces)),
            "print_size_mm": [_r(bb.xlen), _r(bb.ylen), _r(bb.zlen)],
            "print_min_mm": [_r(bb.xmin), _r(bb.ymin), _r(bb.zmin)],
        }
        row["stl_vs_step_volume_pct"] = round(100 * (row["stl_volume_mm3"] - row["step_volume_mm3"])
                                              / max(row["step_volume_mm3"], 1e-9), 4)
        if name == "frame_text":  # separate letters (and rules): one solid each is expected
            row["color"] = config.text_color.upper()
            if not (row["step_valid"] and row["step_solids"] >= 1):
                problems.append(f"{name}: STEP is not valid")
            if not row["stl_watertight"]:
                problems.append(f"{name}: STL is not watertight")
        else:
            if not (row["step_valid"] and row["step_solids"] == 1):
                problems.append(f"{name}: STEP is not one valid solid")
            if not (row["stl_watertight"] and row["stl_components"] == 1):
                problems.append(f"{name}: STL is not one watertight part")
        if abs(row["stl_vs_step_volume_pct"]) > VOLUME_TOLERANCE_PCT:
            problems.append(f"{name}: STL volume differs from STEP by {row['stl_vs_step_volume_pct']} %")
        # The body and its text part are one print object: their lowest point is on the bed together.
        on_bed = abs(row["print_min_mm"][2]) <= 1e-3 or (name == "frame_body" and text_part is not None
                                                         and config.text_style == "embossed")
        if min(row["print_min_mm"]) < -1e-3 or not on_bed:
            problems.append(f"{name}: not placed on the bed (min {row['print_min_mm']})")
        files.append(row)
        reopened[name] = _transform(step_shape, np.linalg.inv(matrix))  # back to frame coordinates
        if progress:
            progress("FRAME_PART_EXPORTED", part=name, step_valid=row["step_valid"], watertight=row["stl_watertight"])

    width, height, depth = plan["frame_mm"]
    raised = config.text and config.text_style == "embossed" and text_part is None
    expected = [width, height, depth + (config.text_depth_mm if raised else 0)]
    size = files[0]["print_size_mm"]
    if max(abs(a - b) for a, b in zip(size, expected)) > 1e-2:
        problems.append(f"frame body is {size} mm, expected {[_r(v) for v in expected]} mm")
    if text_part is not None:
        lowest = min(r["print_min_mm"][2] for r in files if r["part"] in ("frame_body", "frame_text"))
        if abs(lowest) > 1e-3:
            problems.append(f"frame body and text are not on the bed together (lowest z {lowest})")

    collisions = _collisions(plan, reopened)
    problems += [f"collision: {row['what']} ({row['volume_mm3']} mm3)" for row in collisions["rows"]
                 if row["volume_mm3"] > COLLISION_TOLERANCE_MM3]
    if progress:
        progress("FRAME_CHECKED", collisions=collisions["max_mm3"])

    sheet_meshes = _sheet_meshes(plan, sheet_stl_dir)
    sheet_fit = _sheet_containment(plan, sheet_stl_dir, sheet_meshes)
    problems += [f"sheet STL outside its slot: {row['name']} (by {row['outside_mm']} mm)" for row in sheet_fit
                 if row["outside_mm"] > SHEET_FIT_TOLERANCE_MM]
    frame_meshes = {name: trimesh.load_mesh(output / "stl" / f"{name}.stl", file_type="stl", process=True)
                    .apply_transform(np.linalg.inv(matrices["cap" if name == "frame_top_cap" else "body"]))
                    for name in parts}
    (output / "previews").mkdir(exist_ok=True)
    section = frame_sections(plan, frame_meshes, sheet_meshes, output / "previews" / "frame_section.png")

    viewer = _viewer(plan, parts, matrices, sheet_stl_dir, sheet_stl_ref)
    report = {
        **{k: plan[k] for k in ("schema", "schema_version", "config", "settings", "bezel_mm", "frame_mm", "aperture_mm", "sheet_mm",
                                "sheet_count", "stack_mm", "cavity_mm", "min_depth_mm", "walls_mm", "placements",
                                "cap", "text", "checks", "print_orientation", "notes")},
        "status": "FRAME_VALID" if not problems else "FRAME_INVALID",
        "problems": problems,
        "physical": "NOT_VERIFIED",
        "parts": files,
        "collisions": collisions,
        "sheet_containment": sheet_fit,
        "section": section,
        "viewer": viewer,
        "basis": "reopened STEP solids (collisions, volumes) and reopened STL meshes (sections, assembly view)",
        "seconds": round(time.perf_counter() - started, 1),
    }
    (output / "frame_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def _collisions(plan: dict[str, Any], reopened: dict[str, Any]) -> dict[str, Any]:
    """Intersection volumes of the reopened solids with the sheet envelopes, in place and along insertion."""

    width, height, depth = plan["frame_mm"]
    sheet_w, sheet_h = plan["sheet_mm"]
    rows = []
    body = reopened["frame_body"]
    envelopes = []
    for p in plan["placements"]:
        envelope = _box(p["x0_mm"], p["x0_mm"] + sheet_w, p["y0_mm"], p["y0_mm"] + sheet_h, p["z0_mm"], p["z1_mm"])
        envelopes.append(envelope)
        rows.append({"what": f"{p['name']} in place vs frame", "volume_mm3": round(_interference(body, envelope), 6)})
    first, last = plan["placements"][0], plan["placements"][-1]
    sweep = _box(first["x0_mm"], first["x0_mm"] + sheet_w, first["y0_mm"], height + sheet_h + 5.0,
                 first["z0_mm"], last["z1_mm"])
    rows.append({"what": "insertion path (all sheets slid down from above the top) vs frame",
                 "volume_mm3": round(_interference(body, sweep), 6)})
    cap = reopened.get("frame_top_cap")
    if cap is not None:
        rows.append({"what": "top cap vs frame", "volume_mm3": round(_interference(body, cap), 6)})
        for p, envelope in zip(plan["placements"], envelopes):
            rows.append({"what": f"top cap vs {p['name']}", "volume_mm3": round(_interference(cap, envelope), 6)})
    text = reopened.get("frame_text")
    if text is not None:
        rows.append({"what": "name part vs frame (they only touch)", "volume_mm3": round(_interference(body, text), 6)})
        for p, envelope in zip(plan["placements"], envelopes):
            rows.append({"what": f"name part vs {p['name']}", "volume_mm3": round(_interference(text, envelope), 6)})
    return {"rows": rows, "max_mm3": max(r["volume_mm3"] for r in rows), "tolerance_mm3": COLLISION_TOLERANCE_MM3,
            "pass": all(r["volume_mm3"] <= COLLISION_TOLERANCE_MM3 for r in rows)}


def _sheet_containment(plan: dict[str, Any], stl_dir: Path | None, meshes: list) -> list[dict[str, Any]]:
    """For every exported sheet STL: how far its placed mesh reaches outside the sheet envelope used by
    the collision check (verifies the sheet CAD origin and size against the frame's assumptions)."""

    sheet_w, sheet_h = plan["sheet_mm"]
    rows = []
    for p, (_, mesh) in zip(plan["placements"], meshes):
        if not (stl_dir and (Path(stl_dir) / f"{p['name']}.stl").is_file()):
            continue
        lo, hi = mesh.bounds
        env_lo = [p["x0_mm"], p["y0_mm"], p["z0_mm"]]
        env_hi = [p["x0_mm"] + sheet_w, p["y0_mm"] + sheet_h, p["z1_mm"]]
        outside = max(0.0, *(e - v for e, v in zip(env_lo, lo)), *(v - e for e, v in zip(env_hi, hi)))
        rows.append({"name": p["name"], "outside_mm": round(float(outside), 4),
                     "mesh_bounds_mm": [[round(float(v), 3) for v in lo], [round(float(v), 3) for v in hi]]})
    return rows


def _sheet_matrix(placement: dict[str, Any]) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = [placement["x0_mm"], placement["y0_mm"], placement["z0_mm"]]
    return m


def _sheet_meshes(plan: dict[str, Any], stl_dir: Path | None) -> list[tuple[str, Any]]:
    """(color, mesh in frame coordinates) per sheet: the exported STL, else its outline box."""

    import trimesh

    sheet_w, sheet_h = plan["sheet_mm"]
    out = []
    for p in plan["placements"]:
        path = Path(stl_dir) / f"{p['name']}.stl" if stl_dir else None
        if path is not None and path.is_file():
            mesh = trimesh.load_mesh(path, file_type="stl", process=True).apply_transform(_sheet_matrix(p))
        else:
            mesh = trimesh.creation.box(extents=[sheet_w, sheet_h, p["z1_mm"] - p["z0_mm"]])
            mesh.apply_translation([p["x0_mm"] + sheet_w / 2, p["y0_mm"] + sheet_h / 2, (p["z0_mm"] + p["z1_mm"]) / 2])
        out.append((p["color"], mesh))
    return out


def _viewer(plan: dict[str, Any], parts: dict, matrices: dict, stl_dir: Path | None, ref: str | None) -> dict[str, Any]:
    """Assembly view: each part's STL (print placement, path relative to the frame folder) and its
    print -> frame matrix (row-major); a sheet without an STL is drawn as its outline box."""

    color = plan["config"]["color"]
    rows = []
    for name in parts:
        inv = np.linalg.inv(matrices["cap" if name == "frame_top_cap" else "body"])
        part_color = plan["config"]["text_color"] if name == "frame_text" else color
        rows.append({"name": name, "kind": "cap" if name == "frame_top_cap" else "frame", "color": part_color,
                     "stl": f"stl/{name}.stl", "matrix": np.round(inv, 6).flatten().tolist()})
    for p in plan["placements"]:
        path = Path(stl_dir) / f"{p['name']}.stl" if stl_dir else None
        rows.append({"name": p["name"], "kind": "sheet", "color": p["color"],
                     "stl": f"{ref or ''}{p['name']}.stl" if path is not None and path.is_file() else None,
                     "matrix": np.round(_sheet_matrix(p), 6).flatten().tolist(),
                     "box_mm": [*plan["sheet_mm"], round(p["z1_mm"] - p["z0_mm"], 4)]})
    return {"frame_mm": plan["frame_mm"], "parts": rows, "insertion_axis": [0, 1, 0],
            "units": "mm; matrices map each STL (print placement) into frame coordinates (y up, z to the viewer)"}


# -- section images (from the reopened meshes) ----------------------------------------------------
def _section(mesh: Any, normal: list[float], origin: list[float], axes: tuple[int, int]):
    """Material polygons of a plane section (even-odd of the closed section rings)."""

    import trimesh
    from shapely.geometry import LineString, Polygon
    from shapely.ops import linemerge, unary_union

    lines = trimesh.intersections.mesh_plane(mesh, normal, origin)
    snap = lambda v: (round(float(v[axes[0]]), 4), round(float(v[axes[1]]), 4))
    segments = [LineString([snap(a), snap(b)]) for a, b in lines if snap(a) != snap(b)]
    if not segments:
        return None
    merged = linemerge(unary_union(segments))
    rings = [g for g in getattr(merged, "geoms", [merged]) if g.is_closed and len(g.coords) >= 4]
    result = None
    for ring in rings:
        poly = Polygon(ring.coords).buffer(0)
        result = poly if result is None else result.symmetric_difference(poly)
    return result


def _draw(panel: dict, shapes: list[tuple[Any, tuple[int, int, int]]]) -> np.ndarray:
    import cv2

    from .cad import polygons

    x0, x1, y0, y1, scale = panel["x0"], panel["x1"], panel["y0"], panel["y1"], panel["scale"]
    w, h = int((x1 - x0) * scale) + 1, int((y1 - y0) * scale) + 1
    image = np.full((h, w, 3), 255, np.uint8)
    to_px = lambda pts: np.round([[(x - x0) * scale, (y1 - y) * scale] for x, y in pts]).astype(np.int32)
    for geometry, color in shapes:
        if geometry is None:
            continue
        for poly in polygons(geometry):
            cv2.fillPoly(image, [to_px(poly.exterior.coords)] + [to_px(r.coords) for r in poly.interiors], color,
                         lineType=cv2.LINE_AA)
            cv2.polylines(image, [to_px(poly.exterior.coords)] + [to_px(r.coords) for r in poly.interiors], True,
                          (70, 70, 70), 1, cv2.LINE_AA)
    return image


def _label(image: np.ndarray, text: str) -> np.ndarray:
    import cv2

    width = max(image.shape[1], int(len(text) * 8.5) + 12)
    image = np.pad(image, ((0, 0), (0, width - image.shape[1]), (0, 0)), constant_values=255)
    bar = np.full((28, width, 3), 255, np.uint8)
    cv2.putText(bar, text, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 1, cv2.LINE_AA)
    return np.concatenate([image, bar], axis=0)


def frame_sections(plan: dict[str, Any], frame_meshes: dict[str, Any], sheet_meshes: list, path: Path) -> dict[str, Any]:
    """True-scale sections: across the width at mid height (side guides, lip, back ledge) and through the
    middle from top to bottom (insertion opening, cap, bottom stop), with details."""

    from PIL import Image

    width, height, depth = plan["frame_mm"]
    ax0, ay0, aw, ah = plan["aperture_mm"]
    rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
    frame_rgb = (200, 200, 196)
    cap_rgb = (160, 175, 200)
    y_mid, x_mid = ay0 + ah / 2, width / 2
    # Horizontal section (plane y = y_mid): drawn x right, z up (front of the frame at the top).
    horiz = [(_section(m, [0, 1, 0], [0, y_mid, 0], (0, 2)), frame_rgb) for m in frame_meshes.values()]
    horiz += [(_section(m, [0, 1, 0], [0, y_mid, 0], (0, 2)), rgb(c)) for c, m in sheet_meshes]
    # Vertical section (plane x = x_mid): drawn z right (front to the right), y up.
    vert = []
    for name, m in frame_meshes.items():
        vert.append((_section(m, [1, 0, 0], [x_mid, 0, 0], (2, 1)), cap_rgb if name == "frame_top_cap" else frame_rgb))
    vert += [(_section(m, [1, 0, 0], [x_mid, 0, 0], (2, 1)), rgb(c)) for c, m in sheet_meshes]
    top = height + (plan["config"]["cap_thickness_mm"] if plan.get("cap") else 0) + 2
    sheet_top = plan["placements"][0]["y0_mm"] + plan["sheet_mm"][1] if plan["placements"] else height - 20
    panels = [
        (_draw({"x0": -2, "x1": width + 2, "y0": -2, "y1": depth + 2, "scale": 3}, horiz),
         f"section across the width at y = {y_mid:g} mm (front up), 3 px/mm"),
        (_draw({"x0": -2, "x1": ax0 + 8, "y0": -2, "y1": depth + 2, "scale": 16}, horiz),
         "detail: left side guide, front lip and back ledge, 16 px/mm"),
        (_draw({"x0": -2, "x1": depth + 2, "y0": sheet_top - 8, "y1": top, "scale": 16}, vert),
         f"detail: top at x = {x_mid:g} mm (front to the right): insertion opening"
         + (" and top cap" if plan.get("cap") else "") + ", 16 px/mm"),
        (_draw({"x0": -2, "x1": depth + 2, "y0": -2, "y1": ay0 + 8, "scale": 16}, vert),
         "detail: bottom stop and front bezel, 16 px/mm"),
    ]
    images = [_label(im, text) for im, text in panels]
    full_w = max(im.shape[1] for im in images)
    pad = lambda im: np.pad(im, ((0, 8), (0, full_w - im.shape[1]), (0, 0)), constant_values=255)
    Image.fromarray(np.concatenate([pad(im) for im in images], axis=0)).save(path)
    return {"file": "previews/frame_section.png", "horizontal_y_mm": _r(y_mid), "vertical_x_mm": _r(x_mid),
            "source": "reopened STL, plane sections"}


def guide_section(report: dict[str, Any], folder: str) -> list[str]:
    """Markdown lines for the print and stack guide."""

    w, h, d = report["frame_mm"]
    c = report["config"]
    lines = [
        "## Display frame (optional)", "",
        f"Status: **{report['status']}** (reopened STEP/STL, collision checks); physical fit **NOT_VERIFIED**.", "",
        f"- Frame {w:g} x {h:g} x {d:g} mm (width x height x depth); window {report['aperture_mm'][2]:g} x "
        f"{report['aperture_mm'][3]:g} mm (the artwork area); bezel {c['border_mm']:g} mm at the sides and top, "
        f"{c['bottom_border_mm']:g} mm at the bottom.",
        f"- Cavity depth {report['cavity_mm']['depth']:g} mm for {report['sheet_count']} sheet(s) "
        f"({report['stack_mm']:g} mm) + {c['layer_spacing_mm']:g} mm spacing between sheets + "
        f"{c['depth_clearance_mm']:g} mm clearance; {c['side_clearance_mm']:g} mm side clearance.",
        f"- Files: `{folder}/stl/frame_body.stl` (and `.step`)"
        + (f", `{folder}/stl/frame_text.stl` (the name in {c['text_color'].upper()}: print it together with the body, "
           "same placement, its own filament)" if any(r["part"] == "frame_text" for r in report.get("parts", [])) else "")
        + (f", `{folder}/stl/frame_top_cap.stl`" if report.get("cap") else "") + ".",
        "- Print the body on its front face as exported (no supports needed"
        + ("; embossed text faces the bed and needs supports" if c["text"] and c["text_style"] == "embossed" else "")
        + ")." + (" Print the cap on its flange." if report.get("cap") else ""),
        "", "Assembly:", "",
        "1. Stand the frame upright (wide bezel at the bottom).",
        "2. Slide the sheets down through the top opening, back sheet (order 00) first, each in front of the "
        "previous one, artwork facing the window, until each rests on the bottom stop.",
        "3. " + ("Press the top cap into the opening." if report.get("cap") else "The frame needs no cap; "
                 "the sheets stay in place by the guides, lip and back ledge."),
        "", f"Section views: `{folder}/{report['section']['file']}`.", "",
    ]
    if report["problems"]:
        lines[3:3] = ["Problems (do not print the frame): " + "; ".join(report["problems"]), ""]
    return lines


__all__ = ["FrameConfig", "FrameError", "build_frame_solids", "build_text_part", "export_frame", "guide_section", "plan_frame",
           "stack_summary"]
