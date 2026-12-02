"""Thin material in the FDM geometry check (``printkit.thin_material_parts``, D-V3-068).

* The perimeter band is material: hidden material merely attached to the band's inner edge (a shallow
  ramp, project_4 #42) is not thin; the old check cut the band off first and reported its point.
* Each thin part is classified by how it joins the wider material: a loose thin piece, a narrow
  connection, a long protrusion (all reported by width, as before) or a short tip (sticks out no farther
  than the threshold width): INFO when visible, not reported when hidden.
* A hidden thin part's cause names what made it narrow: the image area the layers in front show, or the
  planner.  Thresholds are unchanged.
"""

from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from layerforge_l1.core import issue_review as rv
from layerforge_l1.core import issues as iss
from layerforge_l1.core.model import Sheet, SheetStack, StackGrid
from layerforge_l1.core.printkit import PrintProcess, _narrow_parts, assess_printability, thin_material_parts

W = PrintProcess().min_positive_feature_mm  # 0.84 mm


def _shape_at(parts, x: float, y: float) -> str | None:
    found = [shape for part, shape, _ in parts if part.buffer(0.2).contains(Polygon([(x, y), (x + 0.01, y), (x, y + 0.01)]))]
    return found[0] if found else None


def test_thin_parts_are_classified_by_how_they_join_wider_material() -> None:
    band = box(0, 0, 100, 100).difference(box(8, 8, 92, 92))
    block_a, block_b = box(20, 20, 40, 40), box(60, 20, 80, 40)
    neck = box(40, 29.75, 60, 30.25)                  # 0.5 mm bar joining the two blocks
    protrusion = box(29.75, 40, 30.25, 45)            # 0.5 mm wide, 5 mm out of block A
    tip = box(69.65, 40, 70.35, 40.7)                 # 0.7 x 0.7 mm on block B: no longer than the threshold
    piece = box(50, 70, 55, 70.5)                     # loose 0.5 mm bar
    ramp = Polygon([(8, 50), (8, 60), (10, 60)])      # hidden-material ramp on the band edge (project_4 #42)
    sheet = unary_union([band, block_a, block_b, neck, protrusion, tip, piece, ramp])

    parts = thin_material_parts(sheet, band, W)
    assert sorted(shape for _, shape, _ in parts) == ["connection", "piece", "protrusion", "tip"]
    assert _shape_at(parts, 50, 30) == "connection"
    assert _shape_at(parts, 30, 44) == "protrusion"
    assert _shape_at(parts, 70, 40.5) == "tip"
    assert _shape_at(parts, 52, 70.2) == "piece"
    reach = {shape: r for _, shape, r in parts}
    assert reach["piece"] is None and reach["tip"] <= W < reach["protrusion"]
    # The ramp joins the solid band: nothing thin there.  Cutting the band off first (the old check) made
    # its point a free-standing sliver and reported it.
    assert _shape_at(parts, 8.3, 51) is None
    old, _ = _narrow_parts(sheet.difference(band), W)
    assert any(p.intersects(box(8, 50, 9, 53)) for p in old)


GRID = StackGrid.for_planner(150.0, 2)  # 1152 px, 64 px band, 0.1302 mm/px
N, P, MM = GRID.outer_pixels, GRID.perimeter_pixels, GRID.mm_per_pixel


def _rect(r0: int, r1: int, c0: int, c1: int) -> np.ndarray:
    m = np.zeros((N, N), bool)
    m[r0:r1, c0:c1] = True
    return m


def _ramp() -> np.ndarray:
    m = np.zeros((N, N), bool)
    for r in range(800, 860):
        m[r, P:P + (860 - r) * 12 // 60] = True
    return m


def _stack() -> SheetStack:
    """Back to front: s0 black (all), s1 red (block A with a visible short tip and a long protrusion, block B
    with a short tip hidden under s2, the band ramp), s2 white (covers block B and the ramp)."""

    perimeter = GRID.perimeter_mask()
    block_a, tip_a, prot_a = _rect(300, 400, 300, 400), _rect(294, 300, 347, 353), _rect(400, 440, 320, 325)
    block_b, tip_b = _rect(600, 700, 600, 700), _rect(594, 600, 647, 653)
    cover, ramp = _rect(580, 720, 580, 720), _ramp()
    s1_vis = block_a | tip_a | prot_a
    s2_vis = cover | ramp
    s0 = Sheet("s0_black", "#000000", np.ones((N, N), bool), ~perimeter & ~s1_vis & ~s2_vis, 1.6)
    s1 = Sheet("s1_red", "#D02020", perimeter | s1_vis | block_b | tip_b | ramp, s1_vis, 1.6)
    s2 = Sheet("s2_white", "#FFFFFF", perimeter | s2_vis, s2_vis, 1.6)
    return SheetStack("thin_fixture", GRID, [s0, s1, s2])


def test_short_tips_and_the_band_edge_are_not_reported_as_risks() -> None:
    report = assess_printability(_stack(), PrintProcess())
    thin = [f for f in report["features"] if f["kind"] == "thin_material"]
    by_shape = {f["shape"]: f for f in thin}
    assert sorted(by_shape) == ["protrusion", "tip"] and len(thin) == 2  # nothing on the band ramp (s1 or s2)
    tip = by_shape["tip"]
    assert tip["sheet_id"] == "s1_red" and tip["severity"] == "INFO" and tip["visible_area_mm2"] > 0
    assert tip["reach_mm"] <= W and "short tip" in tip["note"]
    assert tip["bbox_mm"][1] == pytest.approx((N - 300) * MM, abs=0.2)  # block A's top edge
    prot = by_shape["protrusion"]
    assert prot["severity"] == "RISK" and prot["width_mm"] < W and prot["reach_mm"] > W  # still reported
    assert "a thin protrusion" in prot["note"]
    hidden = {s["sheet_id"]: s["hidden_short_tips_not_reported"] for s in report["sheets"]}
    assert hidden == {"s0_black": 0, "s1_red": 1, "s2_white": 0}  # block B's tip, under s2: counted, not listed
    # The issue list keeps the shape-aware notes (one INFO tip, one RISK protrusion).
    located, _ = iss.fdm_issues(report, source="geometry_check")
    assert sorted(i["severity"] for i in located if i["kind"] == "thin_material") == ["INFO", "RISK"]


# -- cause of hidden thin material -------------------------------------------------------------------
AGRID = StackGrid.for_planner(225.0, 1)
AN, AP = AGRID.outer_pixels, AGRID.perimeter_pixels
LINE = (slice(100, 300), slice(100, 101))   # artwork pixels: a 1 px black line
BLOCK = (slice(350, 420), slice(200, 300))  # a wide black block


def _outer(art):
    m = np.zeros((AN, AN), bool)
    m[art[0].start + AP:art[0].stop + AP, art[1].start + AP:art[1].stop + AP] = True
    return m


def _attribution_stack() -> SheetStack:
    a = AGRID.artwork_pixels
    target = np.full((a, a, 3), 255, np.uint8)
    target[LINE] = 0
    target[BLOCK] = 0
    front = _outer(LINE) | _outer(BLOCK)
    s0 = Sheet("s0_white", "#FFFFFF", np.ones((AN, AN), bool), ~AGRID.perimeter_mask() & ~front, 1.6)
    s1 = Sheet("s1_black", "#000000", AGRID.perimeter_mask() | front, front, 1.6)
    return SheetStack("attribution", AGRID, [s0, s1], target_rgb=target)


def _issue(sheet: str, mask: np.ndarray) -> dict:
    outline, bbox, _ = iss.mask_outline(mask, AGRID)
    return {"id": "issue_001", "kind": "thin_material", "sheet": sheet, "source": "geometry_check", "severity": "INFO",
            "outline_mm": outline, "bbox_mm": bbox, "at_mm": iss._centre(bbox), "details": {},
            "measured": {"label": "narrowest width", "value": 0.39, "unit": "mm"},
            "threshold": {"label": "process", "value": 0.84, "unit": "mm"}}


def test_hidden_thin_material_names_the_image_or_the_planner() -> None:
    features = rv.FeatureMap(_attribution_stack())
    # Under the 1 px line the front layer shows: the image area itself is narrow.
    f = features.attribute(_issue("s0_white", _outer(LINE)))
    assert f["cause"] == "image" and f["regions"] == [] and f["covered_by"] == ["s1_black"]
    assert f["covered_width"]["narrow"] and "Hidden material under the layers in front" in f["cause_text"]
    assert "made narrow by" not in f["cause_text"]
    # Under the wide block: the image is wide there, so a narrow hidden part is the planner's.
    g = features.attribute(_issue("s0_white", _outer((slice(380, 381), slice(220, 280)))))
    assert g["cause"] == "planner" and not g["covered_width"]["narrow"]
    assert "made narrow by the layer planner" in g["cause_text"]
