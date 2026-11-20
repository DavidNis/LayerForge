"""Targeted refinement of cells deferred to a deeper sheet only by the cell size (planning step after a plan).

Synthetic, project-owned image: a large sky region with a paw (pad and toes).  Some gaps between the toes
are narrower than the 1.2 mm material width, so that sky must be shown on a later sky sheet; with 3.9 mm
cells the open sky around those gaps is dropped with them.  The refinement re-cuts those cells at 1.2 mm
and replays the same color order: the plan keeps its sheet count and order, brings visible surface forward,
moves nothing back, validates and reproduces the front view.  Images with nothing deferred plan exactly as
before; a refined plan that does not validate falls back to the original; Stop interrupts it.
"""

from __future__ import annotations

import threading

import numpy as np
import pytest

import layerforge_l1.core  # noqa: F401  (import order)
from layerforge_l1 import reveal_planner
from layerforge_l1.core import cancel, planning
from layerforge_l1.core.model import mask_bits_sha256
from layerforge_l1.core.planning import PlanningConfig, plan_stack
from layerforge_l1.core.validation import validate_stack
from layerforge_l1.experimental_global_planner import exact_index

SKY, PAW = (141, 189, 209), (249, 240, 230)
CONFIG = PlanningConfig(outer_sheet_mm=150.0, scale=1)  # 0.26 mm per artwork pixel, 1.2 mm = 4.6 px


def _paw() -> np.ndarray:
    img = np.full((512, 512, 3), SKY, np.uint8)
    yy, xx = np.mgrid[:512, :512]

    def disk(cy: int, cx: int, r: int) -> None:
        img[(yy - cy) ** 2 + (xx - cx) ** 2 <= r * r] = PAW

    disk(300, 256, 42)  # pad
    for cx in (178, 221, 264, 314):  # toes: gaps of 3 px (0.8 mm, sub-width), 3 px, 10 px (2.6 mm)
        disk(222, cx, 20)
    return img


def _hashes(stack) -> list[tuple[str, str, str]]:
    return [(s.color, mask_bits_sha256(s.retained), mask_bits_sha256(s.visible)) for s in stack.sheets]


def _depth(stack) -> np.ndarray:
    """Front-to-back index of the sheet seen at each physical pixel (from the stack's visible masks)."""

    depth = np.full(stack.sheets[0].visible.shape, -1)
    for index, sheet in enumerate(stack.front_to_back):
        depth[(depth < 0) & sheet.visible] = index
    return depth


@pytest.fixture(scope="module")
def plans():
    img = _paw()
    off = plan_stack(img, PlanningConfig(**{**CONFIG.__dict__, "refine_deferred": False}))
    on = plan_stack(img, CONFIG)
    return img, off, on


def test_deferred_cells_are_refined_and_the_plan_improves(plans):
    _, (old, old_report), (new, report) = plans
    log = report["deferred_refinement"]
    assert "deferred_refinement" not in old_report and old_report["sheet_count"] == len(old.sheets)
    assert log["used"] is True and log["deferred_cells"] > 0
    assert log["estimated_gain_mm2"] >= reveal_planner.DEFERRED_MIN_GAIN_MM2
    # Same sheets and order; surface only moves forward; shorter seams; same physics checks.
    assert report["front_to_back_colors"] == old_report["front_to_back_colors"]
    assert log["sheets_after"] == log["sheets_before"] == len(new.sheets)
    assert log["surface_forward_mm2"] >= reveal_planner.DEFERRED_MIN_GAIN_MM2 and log["surface_back_mm2"] == 0
    assert log["seam_mm_after"] < log["seam_mm_before"]
    assert log["depth_after"]["mean_visible_depth_mm"] < log["depth_before"]["mean_visible_depth_mm"]
    assert log["depth_after"]["max_visible_depth_mm"] <= log["depth_before"]["max_visible_depth_mm"]
    assert report["seams"]["seam_edge_length_mm"] == pytest.approx(log["seam_mm_after"], abs=0.05)
    assert report["cells_after_deferred_refinement"] == log["cells_after"] > report["cells"]
    # Only the deferred cells and one ring are refined, not the whole artwork.
    assert log["pixels_refined"] < 0.25 * 512 * 512
    validation = validate_stack(new)
    assert validation["status"] == "PASS" and validation["reconstruction"]["mismatched_pixels"] == 0
    assert log["validation"] == "PASS" and log["reconstruction_mismatched_pixels"] == 0
    # Per pixel: nothing seen deeper than before, some sky seen nearer the front.
    before, after = _depth(old), _depth(new)
    assert not (after > before).any() and (after < before).any()


def test_physically_necessary_gaps_stay_deeper(plans):
    """The 0.8 mm sky gaps between toes cannot be held by the front sky sheet with or without refinement."""

    img, (old, _), (new, _) = plans
    p = new.grid.perimeter_pixels
    gap = np.zeros(img.shape[:2], bool)
    gap[218:226, 199:201] = True  # between the first two toes (sky, 3 px wide)
    assert (img[gap] == SKY).all()
    front = new.front_to_back[0]
    assert front.color == "#8DBDD1" and not front.visible[p:-p, p:-p][gap].any()


def test_nothing_deferred_plans_exactly_as_before():
    img = np.full((512, 512, 3), SKY, np.uint8)
    img[100:400, 150:350] = PAW  # one wide rectangle: no partly supportable deferred cells
    old, _ = plan_stack(img, PlanningConfig(**{**CONFIG.__dict__, "refine_deferred": False}))
    new, report = plan_stack(img, CONFIG)
    assert report["deferred_refinement"]["used"] is False
    assert report["deferred_refinement"]["reason"] == "no deferred surface worth refining"
    assert _hashes(new) == _hashes(old)


def test_a_refined_plan_that_does_not_validate_falls_back(monkeypatch, plans):
    img, (old, _), _ = plans
    import layerforge_l1.core.validation as validation_module

    real = validation_module.validate_stack

    def failing(stack):
        report = real(stack)
        return {**report, "status": "FAIL"}

    monkeypatch.setattr(validation_module, "validate_stack", failing)
    new, report = plan_stack(img, CONFIG)
    log = report["deferred_refinement"]
    assert log["used"] is False and log["reason"] == "the refined stack does not validate"
    assert _hashes(new) == _hashes(old) and "cells_after_deferred_refinement" not in report


def test_stop_interrupts_the_refinement(plans):
    img, (old, old_report), _ = plans
    labels, palette = exact_index(img)
    planner = reveal_planner.RevealPlanner(labels, CONFIG.reveal_config(None))
    plan = planner.beam_search()
    colors, reveals, _ = planner.eliminate_sheets(plan["front_to_back_colors"], plan["reveals"])
    event = threading.Event()
    event.set()
    with cancel.bound(event), pytest.raises(cancel.JobCancelled):
        with cancel.interruptible():
            planner.refine_deferred(colors, reveals)


def test_saved_planning_settings_without_the_new_field_still_load():
    saved = {"outer_sheet_mm": 150.0, "scale": 2, "cell_tile_mm": 3.9, "beam_width": 6, "beam_score": "area",
             "planning_margin_pixels": 0, "frame_color": None, "thickness_mm": 1.6, "refinement_extra_rings": 0}
    assert PlanningConfig(**saved).refine_deferred is True
    assert planning.DEFERRED_MAX_BACK_SHARE < 1
