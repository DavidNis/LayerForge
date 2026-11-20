"""Stable entry point to the approved per-cell reveal planner.

The algorithm lives in ``layerforge_l1.reveal_planner``.  This module
reproduces the call sequence of the accepted L-1 run
(``scripts/run_turtle_reveal_planner_poc.py``, variant ``per_cell``):

    exact_index -> RevealPlanner -> closure -> beam_search
    -> eliminate_sheets -> materialize

with one addition: when the closure is infeasible, the blocked cells (then
their neighbors) are re-cut finer and the closure repeated
(``RevealPlanner.closure_with_refinement``, bounded).  Physical rules are
unchanged; a feasible first closure takes exactly the original path.

After a complete plan, cells shown on a deeper sheet only because of the cell
size are re-cut at the first refinement level and the same color order is
replayed (``RevealPlanner.refine_deferred``, D-V3-057); the result is kept only
when it is better and validates (``_refine_deferred``), else the plan is unchanged.

The result is packaged as a ``SheetStack``.  Other planners in the package
(CP-SAT ``experimental_global_planner``, ``width_aware_planner``,
``subtractive_poc``, ``layer_optimization``) are experimental predecessors and
are not called here.
"""

from __future__ import annotations

from .cancel import check as check_cancelled
import time
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

from ..experimental_global_planner import exact_index
from ..geometry_thresholds import DEFAULT_CUTOUT_WIDTH_MM, DEFAULT_MATERIAL_WIDTH_MM, Thresholds, check as check_thresholds
from ..reveal_planner import DEFERRED_MIN_GAIN_MM2, RevealConfig, RevealPlanner, native_mm_per_pixel
from .model import Sheet, SheetStack, StackError, StackGrid, hex_color

PLANNER_ID = "layerforge_l1.reveal_planner.RevealPlanner/per_cell"


class PlanningError(StackError):
    """The approved planner could not produce a complete stack."""

    def __init__(self, message: str, report: dict[str, Any], obstruction: np.ndarray | None = None):
        super().__init__(message)
        self.report = report
        # Artwork-grid map of cells that can never be supported (closure failures only).
        self.obstruction = obstruction


@dataclass(frozen=True)
class PlanningConfig:
    """Planner inputs exposed by the accepted run script (same defaults)."""

    outer_sheet_mm: float = 225.0
    scale: int = 4
    cell_tile_mm: float = 3.9
    beam_width: int = 6
    beam_score: str = "area"
    planning_margin_pixels: int = 0
    frame_color: str | None = None
    thickness_mm: float = 1.6
    # Only when the first closure is infeasible: widen the local refinement by this many
    # neighbor rings (-1: whole artwork) to compare sheets and seams; 0 = minimal refinement.
    refinement_extra_rings: int = 0
    # Outer sheet height (y) when it differs from the width ``outer_sheet_mm`` (x); None: a square sheet.
    outer_sheet_height_mm: float | None = None
    # After a complete plan: re-cut cells deferred to a deeper sheet only by the cell size and keep the
    # result when it is better (``_refine_deferred``); False plans exactly as before.
    refine_deferred: bool = True
    # Physical thresholds (project settings, ``geometry_thresholds``): the structural width the planner
    # enforces, and the cutout width the planned stack carries for its checks.  Not cell-size settings.
    material_width_mm: float = DEFAULT_MATERIAL_WIDTH_MM
    cutout_width_mm: float = DEFAULT_CUTOUT_WIDTH_MM

    @property
    def thresholds(self) -> Thresholds:
        return Thresholds(self.material_width_mm, self.cutout_width_mm).normalized()

    def reveal_config(self, frame_label: int | None) -> RevealConfig:
        return RevealConfig(
            outer_sheet_mm=self.outer_sheet_mm,
            outer_sheet_height_mm=self.outer_sheet_height_mm,
            scale=self.scale,
            split_regions=True,
            beam_width=self.beam_width,
            planning_margin_pixels=self.planning_margin_pixels,
            cell_tile_mm=self.cell_tile_mm,
            beam_score=self.beam_score,
            frame_label=frame_label,
            material_width_mm=self.thresholds.material_width_mm,
        )


def _without_square_height(config: dict[str, Any]) -> dict[str, Any]:
    """Report form of a config: settings at their defaults that older reports did not have are left out
    (a square sheet's height, default thresholds), so default plans report exactly as before."""

    if config.get("outer_sheet_height_mm") is None:
        config.pop("outer_sheet_height_mm", None)
    for key, default in (("material_width_mm", DEFAULT_MATERIAL_WIDTH_MM), ("cutout_width_mm", DEFAULT_CUTOUT_WIDTH_MM)):
        if key in config and abs(float(config[key]) - default) <= 1e-9:
            config.pop(key)
    return config


# The refined plan is kept only if no visible surface moves back by more than this share of the
# surface it brings forward (the replay should move nothing back; this guards the exceptions).
DEFERRED_MAX_BACK_SHARE = 0.1


def _visible_depth(planner: RevealPlanner, reveals: list[np.ndarray]) -> np.ndarray:
    """Artwork-grid map: front-to-back index of the sheet each pixel is seen on (-1: frame)."""

    return planner.cell_depths(reveals)[planner.native_cells]


def depth_summary(depth: np.ndarray, mm2_per_pixel: float, thickness_mm: float) -> dict[str, float]:
    """Depth of the visible surface below the front face (mm): maximum, area-weighted mean."""

    shown = depth[depth >= 0]
    return {"max_visible_depth_mm": round(float(shown.max()) * thickness_mm, 2) if shown.size else 0.0,
            "mean_visible_depth_mm": round(float(shown.mean()) * thickness_mm, 3) if shown.size else 0.0,
            "visible_area_mm2": round(shown.size * mm2_per_pixel, 1)}


def _refine_deferred(planner, colors, reveals, reveal_config, config, build) -> tuple[Any, dict[str, Any]]:
    """Targeted refinement of a complete plan; returns (refined (planner, colors, reveals, stack) or None, log).

    Kept only when the replay (``RevealPlanner.refine_deferred``) uses no extra sheet, brings at least
    ``DEFERRED_MIN_GAIN_MM2`` of visible surface forward, moves almost nothing back, passes
    ``validate_stack`` and reproduces the front view exactly.
    """

    from .validation import validate_stack  # (core.validation is not needed otherwise)

    started = time.perf_counter()
    candidate, log = planner.refine_deferred(colors, reveals)
    if candidate is None:
        return None, log
    fine, fine_colors, fine_reveals = candidate
    mm2 = native_mm_per_pixel(reveal_config, planner.native_cells.shape[1]) ** 2
    before, after = _visible_depth(planner, reveals), _visible_depth(fine, fine_reveals)
    forward = float((after < before).sum()) * mm2
    back = float((after > before).sum()) * mm2
    log.update(sheets_before=len(colors), sheets_after=len(fine_colors),
               surface_forward_mm2=round(forward, 2), surface_back_mm2=round(back, 2),
               depth_before=depth_summary(before, mm2, config.thickness_mm),
               depth_after=depth_summary(after, mm2, config.thickness_mm),
               seam_mm_before=round(planner.seam_report(reveals)["seam_edge_length_mm"], 1),
               seam_mm_after=round(fine.seam_report(fine_reveals)["seam_edge_length_mm"], 1))
    reason = None
    if len(fine_colors) > len(colors):
        reason = "more sheets"
    elif forward < DEFERRED_MIN_GAIN_MM2:
        reason = "too little visible surface moves forward"
    elif back > DEFERRED_MAX_BACK_SHARE * forward:
        reason = "visible surface would move back"
    stack = None
    if reason is None:
        stack = build(fine, fine_colors, fine_reveals)
        validation = validate_stack(stack)
        mismatched = validation["reconstruction"].get("mismatched_pixels")
        log.update(validation=validation["status"], reconstruction_mismatched_pixels=mismatched)
        if validation["status"] != "PASS" or mismatched != 0:
            reason = "the refined stack does not validate"
    log.update(used=reason is None, seconds=round(log["seconds"] + time.perf_counter() - started, 1))
    if reason is not None:
        log["reason"] = reason
        return None, log
    return (fine, fine_colors, fine_reveals, stack), log


def plan_stack(
    target_rgb: np.ndarray, config: PlanningConfig = PlanningConfig(), name: str = "stack"
) -> tuple[SheetStack, dict[str, Any]]:
    """Plan physical sheets for an exact flat-color target image.

    ``target_rgb`` must be a uint8 RGB image that divides the planner's artwork
    grid by the same factor in both axes (square sheets: ``512 * scale`` px; see
    ``model.check_target_shape``); every distinct RGB triplet is a palette color.  Raises ``PlanningError`` (with ``report``) when closure is
    infeasible or the bounded beam does not cover every cell.
    """

    target_rgb = np.ascontiguousarray(target_rgb)
    if target_rgb.dtype != np.uint8 or target_rgb.ndim != 3 or target_rgb.shape[2] != 3:
        raise StackError(f"target must be uint8 RGB, got {target_rgb.dtype} {target_rgb.shape}")
    if config.beam_score not in ("area", "colors"):
        raise StackError(f"beam_score must be 'area' or 'colors', got {config.beam_score!r}")
    grid = StackGrid.for_planner(config.outer_sheet_mm, config.scale, config.outer_sheet_height_mm)
    try:
        check_thresholds(config.thresholds, grid.mm_per_pixel)
    except ValueError as error:
        raise StackError(str(error)) from None
    rows, analysis = grid.poc_config().analysis_shape
    height, width = target_rgb.shape[:2]
    if grid.square and (height != width or analysis % height):
        raise StackError(f"target must be square with a side dividing {analysis} px, got {width}x{height}")
    if not grid.square and (analysis % width or rows * width != analysis * height):
        raise StackError(f"target must divide the {analysis} x {rows} px artwork grid by the same factor in both "
                         f"axes, got {width}x{height}")
    check_cancelled()  # Stop in the app (no effect otherwise)
    if len(np.unique(target_rgb.reshape(-1, 3), axis=0)) > 255:
        raise StackError("target has more than 255 exact colors; flatten it to a palette first")

    check_cancelled()
    labels, palette = exact_index(target_rgb)
    check_cancelled()
    hexes = [hex_color(color) for color in palette]
    frame_label = None
    if config.frame_color:
        if config.frame_color.upper() not in hexes:
            raise StackError(f"frame color {config.frame_color} does not occur in the target")
        frame_label = hexes.index(config.frame_color.upper())

    reveal_config = config.reveal_config(frame_label)
    started = time.perf_counter()
    planner = RevealPlanner(labels, reveal_config)
    check_cancelled()
    report: dict[str, Any] = {
        "planner": PLANNER_ID,
        # (the height only for a rectangular sheet: square reports are unchanged)
        "planning_config": _without_square_height(asdict(config)),
        "reveal_config": _without_square_height(dict(reveal_config.__dict__)),
        "palette": hexes,
        "cells": planner.cell_count,
    }
    # Unchanged closure for images that plan; on failure, bounded local cell refinement.
    planner, closure, refinement = planner.closure_with_refinement(config.refinement_extra_rings)
    if refinement:
        report["cell_refinement"] = refinement
        report["cells_after_refinement"] = planner.cell_count
    report["closure_feasible"] = closure["feasible"]
    report["closure_round_robin_sheets"] = closure["round_robin_sheet_count"]
    report["closure_seconds"] = round(time.perf_counter() - started, 1)
    if not closure["feasible"]:
        stuck = np.zeros(planner.cell_count, dtype=bool)
        stuck[closure["obstruction_cells"]] = True
        report["obstruction_pixels_native"] = int(stuck[planner.native_cells].sum())
        raise PlanningError(
            "reveal closure is infeasible: some cells can never be supported", report, stuck[planner.native_cells]
        )

    plan = planner.beam_search()
    report["search_status"] = plan["status"]
    report["search_reveal_evaluations"] = plan["evaluations"]
    report["beam_sheet_count"] = len(plan["front_to_back_colors"])
    if plan["status"] != "COMPLETE":
        raise PlanningError(f"beam search ended {plan['status']} within {reveal_config.max_sheets} sheets", report)
    colors, reveals, eliminated = planner.eliminate_sheets(plan["front_to_back_colors"], plan["reveals"])
    report["eliminated_sheets"] = eliminated

    def build(planner: RevealPlanner, colors: list[int], reveals: list[np.ndarray]) -> SheetStack:
        materialized = planner.materialize(reveals)
        sheets = []
        for depth in range(len(colors) - 1, -1, -1):  # back to front
            back_index = len(colors) - 1 - depth
            color = hexes[colors[depth]]
            sheets.append(
                Sheet(
                    id=f"layer_{back_index:02d}_{color[1:].lower()}",
                    color=color,
                    retained=materialized[depth]["physical_mask"].astype(bool),
                    visible=materialized[depth]["visible_mask"].astype(bool),
                    thickness_mm=config.thickness_mm,
                )
            )
        return SheetStack(
            name=name,
            grid=grid,
            sheets=sheets,
            target_rgb=target_rgb,
            frame_color=hexes[frame_label] if frame_label is not None else None,
            provenance={"generated_by": PLANNER_ID, "planning": report},
            thresholds=config.thresholds,
        )

    stack = None
    if config.refine_deferred:
        check_cancelled()
        refined, report["deferred_refinement"] = _refine_deferred(planner, colors, reveals, reveal_config, config, build)
        if refined is not None:
            planner, colors, reveals, stack = refined
            report["cells_after_deferred_refinement"] = planner.cell_count
    report["sheet_count"] = len(colors)
    report["front_to_back_colors"] = [hexes[c] for c in colors]
    report["seams"] = planner.seam_report(reveals)
    if stack is None:
        stack = build(planner, colors, reveals)
    report["planning_seconds"] = round(time.perf_counter() - started, 1)
    return stack, report
