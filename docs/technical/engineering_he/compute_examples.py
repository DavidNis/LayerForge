"""Compute every number and figure of the engineering textbook from the real LayerForge code.

Read-only with respect to the project: it imports ``src/layerforge_l1`` and runs it on
project-owned inputs only (synthetic drawings defined here or in the tests, and the
project-owned ``fixtures/l3_print_kit/sailboat_512.png``).  It writes ``examples.json`` and
``fig/*.png`` next to this file, and scratch output (CAD, proposal) under ``build/work/``.

    python compute_examples.py [toy|eye|bow|refine|intake|sailboat|all]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
FIG = HERE / "fig"
WORK = HERE / "build" / "work"
EXAMPLES = HERE / "examples.json"
FONT = ImageFont.truetype("arial.ttf", 15) if Path("C:/Windows/Fonts/arial.ttf").exists() else ImageFont.load_default()


def load() -> dict:
    return json.loads(EXAMPLES.read_text(encoding="utf-8")) if EXAMPLES.exists() else {}


def save(data: dict) -> None:
    EXAMPLES.write_text(json.dumps(data, indent=1, default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)),
                        encoding="utf-8")


def rgb(hexstr: str) -> tuple[int, int, int]:
    return tuple(int(hexstr[i:i + 2], 16) for i in (1, 3, 5))


def png(array: np.ndarray, name: str, zoom: int = 1) -> None:
    if array.dtype == bool:
        array = np.where(array, 0, 255).astype(np.uint8)
    if zoom > 1:
        array = np.repeat(np.repeat(array, zoom, 0), zoom, 1)
    Image.fromarray(array).save(FIG / name)


def label_tile(image: np.ndarray, text: str, pad: int = 26) -> np.ndarray:
    h, w = image.shape[:2]
    canvas = Image.new("RGB", (w, h + pad), (255, 255, 255))
    canvas.paste(Image.fromarray(image), (0, pad))
    ImageDraw.Draw(canvas).text((4, 4), text, fill=(20, 30, 40), font=FONT)
    return np.asarray(canvas)


def row(tiles: list[np.ndarray], gap: int = 10) -> np.ndarray:
    h = max(t.shape[0] for t in tiles)
    out = []
    for t in tiles:
        t = np.pad(t, ((0, h - t.shape[0]), (0, gap), (0, 0)), constant_values=255)
        out.append(t)
    return np.concatenate(out, axis=1)


def sheet_tile(retained: np.ndarray, visible: np.ndarray, color: str) -> np.ndarray:
    """Retained material in the sheet color, visible part full color, hidden part hatched, cutouts light grey."""

    c = np.array(rgb(color), np.float32)
    out = np.full(retained.shape + (3,), 236, np.uint8)
    hidden = retained & ~visible
    out[visible] = c.astype(np.uint8)
    pale = (0.45 * c + 0.55 * 255).astype(np.uint8)
    out[hidden] = pale
    yy, xx = np.mgrid[: retained.shape[0], : retained.shape[1]]
    stripes = ((yy + xx) % 6) < 2
    out[hidden & stripes] = (0.8 * c).astype(np.uint8)
    return out


# ----------------------------------------------------------------------------------------------
def toy(data: dict) -> None:
    """Small exact grids for the morphology / connectivity / width chapters."""

    from scipy import ndimage

    from layerforge_l1.connectivity_repair import _width_parameters, audit_connection_width, audit_edge_connectivity
    from layerforge_l1.core.artwork import stroke_mask
    from layerforge_l1.core.intake import _blend_distance, _lab, _nearest_palette
    from layerforge_l1.core.model import StackGrid
    from layerforge_l1.core.printkit import PrintProcess, _narrow_parts, inscribed_diameter_mm
    from layerforge_l1.layer_optimization import DEFAULT_OPTIMIZATION_CONFIG
    from layerforge_l1.reveal_planner import _anchored

    out: dict = {}
    # 4- vs 8-connectivity: two blocks that touch only at a corner.
    m = np.zeros((8, 10), np.uint8)
    m[1:4, 1:5] = 1
    m[4:7, 5:9] = 1
    out["diag"] = m
    out["diag_counts"] = {"four": int(cv2.connectedComponents(m, connectivity=4)[0] - 1),
                          "eight": int(cv2.connectedComponents(m, connectivity=8)[0] - 1)}

    # Kernels as OpenCV builds them.
    out["kernels"] = {str(k): cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)) for k in (3, 5, 7)}

    # Erosion / anchored core / orphan core / restored support on a tiny sheet.
    n = 24
    band = 4
    sheet = np.zeros((n, n), np.uint8)
    sheet[:band, :] = sheet[-band:, :] = sheet[:, :band] = sheet[:, -band:] = 1  # perimeter band
    sheet[band:10, 6:11] = 1      # a wide tab (5 px) attached to the top band
    sheet[band:10, 14:19] = 1     # another wide tab ...
    sheet[10:13, 16:18] = 1       # ... with a 2 px neck ...
    sheet[13:19, 12:19] = 1       # ... holding a blob
    perimeter = np.zeros((n, n), bool)
    perimeter[:band, :] = perimeter[-band:, :] = perimeter[:, :band] = perimeter[:, -band:] = True
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    core = cv2.erode(sheet, kernel).astype(bool)
    anchored = _anchored(core, perimeter)
    orphan = core & ~anchored
    restored = cv2.dilate(anchored.astype(np.uint8), kernel).astype(bool) & sheet.astype(bool)
    out["erosion_sheet"] = sheet
    out["erosion_core"] = np.where(anchored, 2, np.where(orphan, 3, sheet))
    out["erosion_restored"] = np.where(restored, 2, np.where(sheet.astype(bool), 3, 0))
    out["erosion_counts"] = {"material_px": int(sheet.sum()), "core_px": int(core.sum()),
                             "anchored_core_px": int(anchored.sum()), "orphan_core_px": int(orphan.sum()),
                             "restored_px": int(restored.sum()), "lost_px": int(sheet.sum() - restored.sum())}

    # Width parameters on the real grids.
    params = {}
    for outer, scale in ((225.0, 1), (225.0, 2), (225.0, 4), (150.0, 2), (60.0, 1)):
        grid = StackGrid.for_planner(outer, scale)
        p = _width_parameters(grid.poc_config(), DEFAULT_OPTIMIZATION_CONFIG)
        params[f"{outer:g}mm_s{scale}"] = {k: p[k] for k in (
            "sheet_size_mm", "outer_pixels", "mm_per_pixel", "enforced_connection_width_mm",
            "requested_connection_width_pixels", "enforced_connection_width_pixels",
            "morphology_kernel_size_pixels", "morphology_kernel_radius_pixels")}
        params[f"{outer:g}mm_s{scale}"]["perimeter_pixels"] = grid.perimeter_pixels
        params[f"{outer:g}mm_s{scale}"]["artwork_mm"] = grid.artwork_mm
        params[f"{outer:g}mm_s{scale}"]["kernel_mm"] = p["morphology_kernel_size_pixels"] * p["mm_per_pixel"]
    out["width_params"] = params

    # Discrete width measurement of a neck of known width (the validator's own audit).
    grid = StackGrid.for_planner(225.0, 1)
    poc = grid.poc_config()
    necks = {}
    for w in (1, 2, 3, 4, 5, 6):
        mask = grid.perimeter_mask().copy()
        mask[200:260, 200:300] = True               # a plate ...
        mask[32:200, 248:248 + w] = True             # ... hanging from a w-px bar
        visible = np.zeros((grid.artwork_pixels,) * 2, bool)
        report, _ = audit_connection_width(mask, visible, poc, DEFAULT_OPTIMIZATION_CONFIG)
        edge, _ = audit_edge_connectivity(mask)
        detail = report["orphan_structural_core_details"]
        necks[str(w)] = {"bar_mm": w * grid.mm_per_pixel, "status": report["status"],
                         "four_neighbor": edge["four_neighbor_status"],
                         "largest_passing_kernel_px": detail[0]["largest_passing_kernel_pixels"] if detail else None,
                         "required_kernel_px": report["morphology_kernel_size_pixels"]}
    out["neck_audit"] = necks

    # Stroke rasterization: 0.5 px vs sqrt(2)/2 px minimum radius on a 1 px diagonal.
    four = ndimage.generate_binary_structure(2, 1)
    strokes = {}
    for name, r in (("r050", 0.5), ("r0707", 0.7072)):
        s = stroke_mask((12, 12), [[0, 0], [11, 7]], 0.1, min_radius_px=r)
        strokes[name] = s.astype(int)
        strokes[name + "_components4"] = int(ndimage.label(s, structure=four)[1])
        region = np.ones((12, 12), bool) & ~s
        strokes[name + "_sides4"] = int(ndimage.label(region, structure=four)[1])
    out["strokes"] = strokes

    # Anti-aliasing: an edge blend is near a two-color segment, far from both colors.
    palette = np.array([[200, 30, 30], [30, 60, 200]], np.uint8)
    blend = np.array([[115, 45, 115]], np.uint8)
    lab_p, lab_b = _lab(palette), _lab(blend)
    _, nearest = _nearest_palette(lab_b, lab_p)
    out["blend"] = {"palette_lab": lab_p, "blend_lab": lab_b[0], "nearest_palette_delta": float(nearest[0]),
                    "blend_segment_delta": float(_blend_distance(lab_b, lab_p)[0]), "threshold": 20.0}

    # FDM width measurement on exact geometry.
    from shapely.geometry import LineString, Point, box

    process = PrintProcess()
    slot = box(10, 10, 10.5, 15)
    dumbbell = Point(0, 0).buffer(2).union(Point(6, 0).buffer(2)).union(box(1.5, -0.3, 4.5, 0.3))
    residue, pieces = _narrow_parts(dumbbell, process.min_opening_mm)
    out["fdm_geometry"] = {
        "slot_0_5x5_inscribed_mm": inscribed_diameter_mm(slot, process.min_opening_mm),
        "dumbbell_pieces_after_opening": pieces,
        "dumbbell_residue_parts": len(residue),
        "dumbbell_residue_width_mm": [inscribed_diameter_mm(p, process.min_opening_mm) for p in residue],
        "process": {k: getattr(process, k) for k in ("nozzle_diameter_mm", "line_width_mm", "min_opening_mm",
                                                      "min_positive_feature_mm", "bed_x_mm")},
    }

    # Artwork editor: a curve that splits one region, then Fill of one side (the real functions).
    from layerforge_l1.core.artwork import centre_line, recolor, region_count, select_region
    img = np.full((60, 90, 3), (245, 245, 235), np.uint8)
    img[:6] = img[-6:] = img[:, :6] = img[:, -6:] = (60, 40, 30)          # a dark outline
    white = lambda a: np.all(a == (245, 245, 235), axis=2)  # noqa: E731
    before = region_count(white(img))
    line = stroke_mask(img.shape[:2], centre_line([[3, 20], [20, 60], [40, 20], [57, 70]], "cubic"), 1.0)
    drawn = img.copy()
    drawn[line] = (60, 40, 30)
    after = region_count(white(drawn))
    mask, info = select_region(drawn, None, [50, 20])
    filled = recolor(drawn, mask, "#F9C832", None)
    z = 4
    Image.fromarray(row([label_tile(img.repeat(z, 0).repeat(z, 1), f"before: {before} region"),
                         label_tile(drawn.repeat(z, 0).repeat(z, 1), f"cubic line: {after} regions"),
                         label_tile(filled.repeat(z, 0).repeat(z, 1), "Fill at (50, 20)")])).save(FIG / "art_split.png")
    out["art_split"] = {"regions_before": before, "regions_after": after, "line_px": int(line.sum()),
                        "filled_px": info["pixels"], "regions_of_color": info["regions_of_color"]}
    data["toy"] = out


# ----------------------------------------------------------------------------------------------
BLUE, SKIN, BLACK, WHITE = (96, 174, 229), (252, 183, 127), (22, 16, 13), (250, 243, 228)


def eye_image() -> np.ndarray:
    img = np.full((512, 512, 3), BLUE, np.uint8)
    cv2.ellipse(img, (256, 256), (200, 220), 0, 0, 360, SKIN, -1)
    cv2.ellipse(img, (256, 256), (46, 28), 0, 0, 360, BLACK, -1)        # the eye: 9.6 x 5.8 mm
    cv2.circle(img, (270, 246), 6, WHITE, -1)                            # highlight ~1.35 mm
    cv2.line(img, (300, 236), (340, 206), BLACK, 6)                      # eyelash ~0.6 mm wide
    return img


def eye(data: dict) -> None:
    from layerforge_l1.core.planning import PlanningConfig, plan_stack
    from layerforge_l1.core.printkit import PrintProcess, assess_printability
    from layerforge_l1.core.validation import validate_stack

    img = eye_image()
    config = PlanningConfig(outer_sheet_mm=60.0, scale=1)
    t0 = time.perf_counter()
    stack, report = plan_stack(img, config, name="eye")
    seconds = time.perf_counter() - t0
    validation = validate_stack(stack)
    fdm = assess_printability(stack, PrintProcess())
    grid = stack.grid
    p = grid.perimeter_pixels
    ys, xs = slice(p + 196, p + 316), slice(p + 196, p + 356)
    tiles, sheets, thumbs = [], [], []
    order = list(range(len(stack.sheets) - 1, -1, -1))  # front first
    for depth, index in enumerate(order):
        s = stack.sheets[index]
        tile = sheet_tile(s.retained[ys, xs], s.visible[ys, xs], s.color)
        tile = np.repeat(np.repeat(tile, 2, 0), 2, 1)
        tiles.append(label_tile(tile, f"depth {depth}{' (front)' if depth == 0 else ''}  {s.color}"))
        thumbs.append(label_tile(cv2.resize(sheet_tile(s.retained, s.visible, s.color), (150, 150), interpolation=cv2.INTER_AREA), f"depth {depth}"))
        row_v = validation["sheets"][index]
        sheets.append({"id": s.id, "color": s.color, "depth_from_front": depth,
                       "retained_px": int(s.retained.sum()), "visible_px": int(s.visible.sum()),
                       "hidden_px": int((s.retained & ~s.visible).sum()),
                       "retained_px_crop": int(s.retained[ys, xs].sum()), "visible_px_crop": int(s.visible[ys, xs].sum()),
                       "pass": row_v["pass"], "four_neighbor": row_v["four_neighbor"], "width": row_v["width_status"],
                       "orphan_cores": row_v["orphan_structural_cores"], "thin_warnings": row_v["thin_decorative_warnings"],
                       "cutout_holes": row_v["cutout_holes"]})
    shown = stack.composite_sheet_index()
    front = np.full(shown.shape + (3,), 255, np.uint8)
    for index, s in enumerate(stack.sheets):
        front[shown == index] = rgb(s.color)
    target_crop = np.repeat(np.repeat(img[196:316, 196:356], 2, 0), 2, 1)
    front_crop = np.repeat(np.repeat(front[ys, xs], 2, 0), 2, 1)
    Image.fromarray(row([label_tile(target_crop, "target (artwork)"), label_tile(front_crop, "front view of the stack")])).save(FIG / "eye_target_front.png")
    # Two rows of sheets.
    half = (len(tiles) + 1) // 2
    Image.fromarray(row(tiles[:half])).save(FIG / "eye_sheets_a.png")
    if tiles[half:]:
        Image.fromarray(row(tiles[half:])).save(FIG / "eye_sheets_b.png")
    Image.fromarray(row(thumbs)).save(FIG / "eye_thumbs.png")
    # Mask stages of the planner's sheet rule, recomputed from the finished stack (front to back).
    from layerforge_l1.reveal_planner import _anchored, structural_support, width_kernel, physical_grid
    from layerforge_l1.core.planning import PlanningConfig as _PC
    rconf = _PC(outer_sheet_mm=60.0, scale=1).reveal_config(None)
    kernel, _ = width_kernel(physical_grid(rconf))
    perim = grid.perimeter_mask()
    covered_before = perim.copy()
    stages = {}
    for depth, index in enumerate(order):
        s = stack.sheets[index]
        U = covered_before | s.visible
        core = cv2.erode(U.astype(np.uint8), kernel).astype(bool)
        anch = _anchored(core, perim)
        support = structural_support(U, perim, kernel)
        M = support | s.visible
        stages[s.id] = {"depth": depth, "equals_retained": bool(np.array_equal(M, s.retained)),
                        "U_px": int(U.sum()), "core_px": int(core.sum()), "anchored_px": int(anch.sum()),
                        "support_px": int(support.sum()), "M_px": int(M.sum())}
        if depth in (1, 2):
            c = np.array(rgb(s.color), np.uint8)
            def pic(mask, colour=c):
                o = np.full(mask.shape + (3,), 236, np.uint8)
                o[mask] = colour
                return np.repeat(np.repeat(o[ys, xs], 1, 0), 1, 1)
            hatch = sheet_tile(M[ys, xs], s.visible[ys, xs], s.color)
            tiles5 = [label_tile(pic(U), "U = covered + visible"), label_tile(pic(core, np.array([40, 90, 160], np.uint8)), "core = erode(U, K)"),
                      label_tile(pic(anch, np.array([30, 140, 60], np.uint8)), "anchored core"),
                      label_tile(pic(support), "support = dilate & U"), label_tile(hatch, "sheet M = support + V")]
            Image.fromarray(row(tiles5, gap=6)).save(FIG / f"eye_stages_d{depth}.png")
        covered_before = covered_before | s.visible
    data.setdefault("eye_stages", {}).update(stages)
    data["eye_kernel_px"] = int(kernel.shape[0])
    # Counterfactual: the black sheet with only its visible pixels (no hidden material).
    from layerforge_l1.connectivity_repair import audit_edge_connectivity
    black = next(i for i, s in enumerate(stack.sheets) if s.color == "#16100D")
    bare = grid.perimeter_mask() | stack.sheets[black].visible
    bare_edge, _ = audit_edge_connectivity(bare)
    from layerforge_l1.core.validation import validate_sheet_mask
    bare_check = validate_sheet_mask(stack, bare, stack.sheets[black].visible)
    full = np.repeat(np.repeat(img, 1, 0), 1, 1)
    Image.fromarray(label_tile(cv2.resize(full, (256, 256), interpolation=cv2.INTER_NEAREST), "eye fixture, whole artwork")).save(FIG / "eye_whole.png")
    data["eye"] = {
        "config": {"outer_sheet_mm": 60.0, "scale": 1}, "mm_per_px": grid.mm_per_pixel, "grid_px": grid.outer_pixels,
        "kernel_px": stack.provenance["planning"]["reveal_config"] and None,
        "palette": report["palette"], "cells": report["cells"], "closure_feasible": report["closure_feasible"],
        "closure_round_robin_sheets": report["closure_round_robin_sheets"],
        "beam_sheet_count": report["beam_sheet_count"], "evaluations": report["search_reveal_evaluations"],
        "eliminated": report["eliminated_sheets"], "sheet_count": report["sheet_count"],
        "front_to_back": report["front_to_back_colors"], "seams": report["seams"], "seconds": round(seconds, 1),
        "validation_status": validation["status"], "mismatched": validation["reconstruction"]["mismatched_pixels"],
        "sheets": sheets,
        "fdm_counts": fdm["counts"],
        "fdm_features": [{k: f[k] for k in ("sheet_id", "kind", "severity", "width_mm", "visible_area_mm2", "at_mm")}
                         for f in fdm["features"] if f.get("width_mm") is not None or f["severity"] != "INFO"],
        "bare_black": {"four_neighbor": bare_edge["four_neighbor_status"], "components4": bare_edge["four_neighbor_components"],
                       "orphan_components": bare_edge["four_neighbor_orphan_components"],
                       "orphan_px": bare_edge["four_neighbor_orphan_pixels"], "width": bare_check["width_status"],
                       "pass": bare_check["pass"]},
        "sizes_mm": {"eye_w": 92 * grid.mm_per_pixel, "eye_h": 56 * grid.mm_per_pixel,
                     "highlight": 13 * grid.mm_per_pixel, "lash": 6 * grid.mm_per_pixel},
    }


# ----------------------------------------------------------------------------------------------
def bow(data: dict) -> None:
    """The bow-and-face fixture of tests/test_reveal_planner.py: indivisible regions vs per-cell depth."""

    from test_reveal_planner import _fixture

    from layerforge_l1.reveal_planner import RevealConfig, RevealPlanner

    labels = _fixture()
    pal = np.array([[150, 200, 240], [20, 20, 20], [245, 205, 60], [210, 50, 50], [250, 250, 250]], np.uint8)
    Image.fromarray(label_tile(cv2.resize(pal[labels], (300, 300), interpolation=cv2.INTER_NEAREST), "bow-face fixture")).save(FIG / "bow_fixture.png")
    t0 = time.perf_counter()
    stuck = RevealPlanner(labels, RevealConfig(scale=2, split_regions=False))
    closure_whole = stuck.closure()
    t_whole = time.perf_counter() - t0
    blocked = np.zeros(stuck.cell_count, bool)
    blocked[closure_whole["obstruction_cells"]] = True
    covered = closure_whole["covered_cells"]
    vis = pal[labels].copy()
    vis[blocked[stuck.native_cells]] = (vis[blocked[stuck.native_cells]] * 0.25 + np.array([255, 0, 255]) * 0.75).astype(np.uint8)
    Image.fromarray(label_tile(cv2.resize(vis, (300, 300), interpolation=cv2.INTER_NEAREST), "indivisible regions: blocked (magenta)")).save(FIG / "bow_blocked.png")

    t0 = time.perf_counter()
    planner = RevealPlanner(labels, RevealConfig(scale=2))
    closure = planner.closure()
    plan = planner.beam_search()
    t_cells = time.perf_counter() - t0
    sheets = planner.materialize(plan["reveals"])
    # Cell map picture.
    rng = np.random.default_rng(3)
    colors = rng.integers(60, 255, (planner.cell_count, 3)).astype(np.uint8)
    cellpic = colors[planner.native_cells]
    edges = np.zeros(labels.shape, bool)
    edges[:, 1:] |= planner.native_cells[:, 1:] != planner.native_cells[:, :-1]
    edges[1:, :] |= planner.native_cells[1:, :] != planner.native_cells[:-1, :]
    cellpic[edges] = 0
    Image.fromarray(label_tile(cellpic[60:200, 150:362].repeat(2, 0).repeat(2, 1), "cells (region x 3.9 mm tiles), bow")).save(FIG / "bow_cells.png")
    tiles = []
    names = ["sky", "black", "yellow", "red", "white"]
    p = planner.grid.perimeter_pixels
    for depth, (sheet, color) in enumerate(zip(sheets, plan["front_to_back_colors"])):
        hexc = "#%02X%02X%02X" % tuple(pal[color])
        t = sheet_tile(sheet["physical_mask"][p:-p, p:-p], sheet["visible_mask"][p:-p, p:-p], hexc)
        t = cv2.resize(t, (200, 200), interpolation=cv2.INTER_AREA)
        tiles.append(label_tile(t, f"depth {depth}: {names[color]}"))
    Image.fromarray(row(tiles[:3])).save(FIG / "bow_sheets_a.png")
    Image.fromarray(row(tiles[3:])).save(FIG / "bow_sheets_b.png")
    data["bow"] = {
        "indivisible": {"cells": stuck.cell_count, "feasible": closure_whole["feasible"],
                        "round_robin_sheets": closure_whole["round_robin_sheet_count"],
                        "blocked_cells": int(blocked.sum()), "blocked_px": int(blocked[stuck.native_cells].sum()),
                        "covered_cells": int(covered.sum()), "seconds": round(t_whole, 1)},
        "per_cell": {"cells": planner.cell_count, "feasible": closure["feasible"],
                     "round_robin_sheets": closure["round_robin_sheet_count"], "status": plan["status"],
                     "sheets": len(plan["front_to_back_colors"]),
                     "front_to_back": [names[c] for c in plan["front_to_back_colors"]],
                     "evaluations": plan["evaluations"], "seams": planner.seam_report(plan["reveals"]),
                     "kernel_px": int(planner.width_parameters["planning_kernel_size_pixels"]),
                     "nub_steps": planner.nub_steps, "seconds": round(t_cells, 1)},
    }


# ----------------------------------------------------------------------------------------------
def refine(data: dict) -> None:
    """The eye/brow deadlock of tests/test_refinement_and_details.py and its local refinement."""

    from test_refinement_and_details import _eyes

    from layerforge_l1.core.planning import PlanningConfig, plan_stack
    from layerforge_l1.core.validation import validate_stack
    from layerforge_l1.experimental_global_planner import exact_index
    from layerforge_l1.reveal_planner import RevealPlanner

    img = _eyes()
    labels, _ = exact_index(img)
    cfg = PlanningConfig(outer_sheet_mm=150.0, scale=1)
    planner = RevealPlanner(labels, cfg.reveal_config(None))
    coarse = planner.closure()
    refined, closure, log = planner.closure_with_refinement()
    stack, report = plan_stack(img, cfg)
    validation = validate_stack(stack)
    ys, xs = slice(226, 262), slice(232, 322)

    def cells_picture(p: RevealPlanner) -> np.ndarray:
        rng = np.random.default_rng(5)
        colors = rng.integers(90, 255, (p.cell_count, 3)).astype(np.uint8)
        pic = colors[p.native_cells]
        e = np.zeros(labels.shape, bool)
        e[:, 1:] |= p.native_cells[:, 1:] != p.native_cells[:, :-1]
        e[1:, :] |= p.native_cells[1:, :] != p.native_cells[:-1, :]
        pic[e] = 0
        dark = labels == labels[245, 245]
        pic[dark] = (pic[dark] * 0.3).astype(np.uint8)
        return pic

    blocked = np.zeros(planner.cell_count, bool)
    blocked[coarse["obstruction_cells"]] = True
    vis = img.copy()
    vis[blocked[planner.native_cells]] = (vis[blocked[planner.native_cells]] * 0.3 + np.array([255, 0, 255]) * 0.7).astype(np.uint8)
    z = 5
    tiles = [label_tile(img[ys, xs].repeat(z, 0).repeat(z, 1), "artwork (brow, 1 px gap, eye)"),
             label_tile(vis[ys, xs].repeat(z, 0).repeat(z, 1), "coarse closure: blocked cells")]
    Image.fromarray(row(tiles)).save(FIG / "refine_blocked.png")
    tiles = [label_tile(cells_picture(planner)[ys, xs].repeat(z, 0).repeat(z, 1), "cells before (3.9 mm tiles)"),
             label_tile(cells_picture(refined)[ys, xs].repeat(z, 0).repeat(z, 1), "cells after local refinement")]
    Image.fromarray(row(tiles)).save(FIG / "refine_cells.png")
    data["refine"] = {
        "coarse_cells": planner.cell_count, "coarse_feasible": coarse["feasible"],
        "blocked_cells": len(coarse["obstruction_cells"]),
        "blocked_px": int(blocked[planner.native_cells].sum()),
        "log": log, "refined_cells": refined.cell_count, "refined_feasible": closure["feasible"],
        "sheet_count": report["sheet_count"], "front_to_back": report["front_to_back_colors"],
        "validation": validation["status"], "mismatched": validation["reconstruction"]["mismatched_pixels"],
        "mm_per_px": stack.grid.mm_per_pixel, "seams": report["seams"],
    }


# ----------------------------------------------------------------------------------------------
def intake(data: dict) -> None:
    """The anti-aliased face of tests/test_refinement_and_details.py through the real intake."""

    from test_refinement_and_details import _face

    from layerforge_l1.core.intake import IntakeConfig, prepare_target
    from layerforge_l1.core.model import StackGrid

    src = _face()
    grid = StackGrid.for_planner(150.0, 2)
    prepared = prepare_target(src, None, grid, IntakeConfig(max_colors=4))
    m = prepared["measurements"]
    target = prepared["target_rgb"]
    small = lambda a: cv2.resize(a, (300, 300), interpolation=cv2.INTER_AREA)  # noqa: E731
    crop = lambda a: a[330:600, 380:650]  # noqa: E731
    up = lambda a: cv2.resize(crop(a), (270, 270), interpolation=cv2.INTER_NEAREST)  # noqa: E731
    Image.fromarray(row([label_tile(small(src), "source (anti-aliased)"), label_tile(small(target), "planner target"),
                         label_tile(small(prepared["detail_overview"]), "details changed by intake")])).save(FIG / "intake_face.png")
    edge = src[560 - 6:560 + 6, 512 - 80:512 - 56]
    Image.fromarray(label_tile(edge.repeat(12, 0).repeat(12, 1), "lip edge pixels (12x): blends")).save(FIG / "intake_edge.png")
    data["intake"] = {
        "source_px": list(src.shape[:2]), "grid_side": m["artwork_grid_px"], "mm_per_px": m["artwork_mm_per_pixel"],
        "palette": [c["hex"] for c in m["colors"]], "unused": m["unused_palette_clusters"],
        "colors": m["colors"], "min_palette_delta": m["min_palette_delta"], "mean_snap_delta": m["mean_snap_delta"],
        "snap_changed_fraction": m["snap_changed_fraction"], "non_flat": m["non_flat_interior_fraction"],
        "unmatched": m["unmatched_regions_at_least_min_area"], "structural_width_px": m["structural_width_px"],
        "frame": prepared["frame_color"], "placement": m["placement"],
        "details": [{k: d[k] for k in ("id", "kind", "area_mm2", "width_mm", "original_hex", "processed_hex",
                                       "result_hex", "size_notes", "action")} for d in prepared["details"]],
        "flatten": m["flatten_config"], "palette_min_share": m["palette_min_share"],
    }


# ----------------------------------------------------------------------------------------------
def sailboat(data: dict) -> None:
    """End-to-end: the project-owned sailboat through propose (intake, planning, CAD, read-back, previews)."""

    import shutil

    from layerforge_l1.core.cad import sheet_geometry
    from layerforge_l1.core.model import load_stack
    from layerforge_l1.core.planning import PlanningConfig
    from layerforge_l1.core.printkit import PrintProcess, assess_printability, printability_maps
    from layerforge_l1.core.propose import ProposalConfig, propose

    src = ROOT / "fixtures" / "l3_print_kit" / "sailboat_512.png"
    out = WORK / "sailboat"
    if out.exists():
        shutil.rmtree(out)
    events = []
    t0 = time.perf_counter()
    result = propose(src, out, config=ProposalConfig(planning=PlanningConfig(scale=1)),
                     progress=lambda stage, **k: events.append([stage, round(time.perf_counter() - t0, 1), {
                         kk: vv for kk, vv in k.items() if isinstance(vv, (int, float, str, bool))}]))
    seconds = time.perf_counter() - t0
    selected = result["selected"]
    stack = load_stack(out / "candidates" / selected / "stack")
    validation = json.loads((out / "candidates" / selected / "validation.json").read_text(encoding="utf-8"))
    cad_manifest = json.loads((out / "selected" / "cad" / "cad_manifest.json").read_text(encoding="utf-8"))
    cad_check = json.loads((out / "selected" / "cad" / "cad_revalidation.json").read_text(encoding="utf-8"))
    fdm = assess_printability(stack, PrintProcess())
    maps = printability_maps(stack, fdm, WORK / "sailboat_maps")

    srcimg = np.asarray(Image.open(src).convert("RGB"))
    target = np.asarray(Image.open(out / "intake" / "target.png").convert("RGB"))
    Image.fromarray(row([label_tile(cv2.resize(srcimg, (300, 300), interpolation=cv2.INTER_NEAREST), "source sailboat_512.png"),
                         label_tile(cv2.resize(target, (300, 300), interpolation=cv2.INTER_NEAREST), "planner target")])).save(FIG / "sail_source_target.png")
    tiles = []
    p = stack.grid.perimeter_pixels
    order = list(range(len(stack.sheets) - 1, -1, -1))
    for depth, index in enumerate(order):
        s = stack.sheets[index]
        t = sheet_tile(s.retained, s.visible, s.color)
        t = cv2.resize(t, (190, 190), interpolation=cv2.INTER_AREA)
        tiles.append(label_tile(t, f"depth {depth}  {s.color}"))
    for k in range(0, len(tiles), 4):
        Image.fromarray(row(tiles[k:k + 4])).save(FIG / f"sail_sheets_{k // 4}.png")
    previews = out / "selected" / "previews"
    for name in ("assembled_front.png", "exploded.png", "source_comparison.png"):
        if (previews / name).exists():
            shutil.copy(previews / name, FIG / f"sail_{name}")
    for m in maps:
        mp = Path(m)
        if mp.exists():
            shutil.copy(mp, FIG / f"sail_map_{mp.name}")
    # Polygon outline of the hull sheet with its holes, for the CAD chapter.
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from layerforge_l1.core.cad import polygons

    hull_index = min(range(len(stack.sheets)), key=lambda i: sum((a - b) ** 2 for a, b in zip(rgb(stack.sheets[i].color), (120, 70, 40))))
    geometry = sheet_geometry(stack, hull_index)
    fig, ax = plt.subplots(figsize=(5, 5), dpi=130)
    for poly in polygons(geometry):
        x, y = poly.exterior.xy
        ax.fill(x, y, color="#c8a68a", lw=0)
        ax.plot(x, y, color="#5a3a20", lw=0.8)
        for ring in poly.interiors:
            x, y = ring.xy
            ax.fill(x, y, color="white", lw=0)
            ax.plot(x, y, color="#c92a2a", lw=0.8)
    ax.set_aspect("equal")
    ax.set_xlabel("x [mm]")
    ax.set_ylabel("y [mm]")
    ax.set_title(f"{stack.export_names()[hull_index]}: exterior (brown) and holes (red)")
    fig.tight_layout()
    fig.savefig(FIG / "sail_hull_polygons.png")
    plt.close(fig)
    rows = [{k: r[k] for k in ("layer", "polygons", "holes", "vertices", "step_solids", "step_valid", "stl_triangles",
                               "stl_watertight", "stl_components", "stl_volume_mm3", "expected_volume_mm3",
                               "volume_vs_area_x_thickness_pct", "traced_area_vs_mask_pct", "seconds_trace",
                               "seconds_cad_export", "seconds_readback")} for r in cad_manifest["layers"]]
    data["sailboat"] = {
        "seconds": round(seconds, 1), "events": events,
        "status": result["status"], "selected": selected, "intake": {k: result["intake"][k] for k in (
            "artwork_grid_px", "artwork_mm_per_pixel", "palette_size", "colors", "snap_changed_fraction",
            "mean_snap_delta", "non_flat_interior_fraction", "unmatched_regions_at_least_min_area",
            "structural_width_mm", "structural_width_px", "placement", "details_changed_by_default_intake")},
        "frame_color": result["frame_color"], "flags": [{k: f[k] for k in ("code", "severity")} for f in result["flags"]],
        "candidates": [{k: c.get(k) for k in ("name", "status", "sheet_count", "front_to_back_colors",
                                              "source_regions_split_across_sheets", "seam_length_mm",
                                              "planning_seconds", "reconstruction_mismatched_pixels")} for c in result["candidates"]],
        "planning_report": {k: v for k, v in stack.provenance["planning"].items() if k not in ("reveal_config",)},
        "validation": {"status": validation["status"], "sheets": [{k: s[k] for k in (
            "id", "color", "four_neighbor", "width_status", "orphan_structural_cores", "thin_decorative_warnings",
            "shared_perimeter_complete", "visible_inside_retained", "cutout_holes", "narrow_openings_under_0_8mm",
            "retained_fraction", "pass")} for s in validation["sheets"]],
            "reconstruction": validation["reconstruction"], "assembly_z_mm": validation["assembly_z_mm"],
            "mm_per_pixel": validation["mm_per_pixel"]},
        "cad": {"rows": rows, "total_seconds": cad_manifest["total_seconds"], "revalidation": {
            "pass": cad_check["pass"], "stack_mismatch_px": cad_check["stack_mismatch_px"],
            "reconstruction_from_stl": cad_check["reconstruction_from_stl"],
            "layers": cad_check["layers"]}, "proposal_cad": result.get("cad")},
        "fdm": {"status": fdm["status"], "counts": fdm["counts"],
                "features": [{k: f.get(k) for k in ("sheet_id", "kind", "severity", "width_mm", "visible_area_mm2",
                                                     "at_mm", "note")} for f in fdm["features"]]},
        "color_topology": result.get("color_topology"),
    }


def sailboat_exact(data: dict) -> None:
    """The same fixture planned directly (exact 6-color palette, no intake), as the L3 tests do."""

    from layerforge_l1.core.planning import PlanningConfig, plan_stack
    from layerforge_l1.core.printkit import PrintProcess, assess_printability, printability_maps
    from layerforge_l1.core.validation import validate_stack

    src = np.asarray(Image.open(ROOT / "fixtures" / "l3_print_kit" / "sailboat_512.png").convert("RGB"))
    t0 = time.perf_counter()
    stack, report = plan_stack(src, PlanningConfig(scale=1))
    seconds = time.perf_counter() - t0
    validation = validate_stack(stack)
    fdm = assess_printability(stack, PrintProcess())
    maps = printability_maps(stack, fdm, WORK / "sailboat_exact_maps")
    for m in maps:
        mp = Path(m)
        if mp.exists():
            Image.open(mp).convert("RGB").save(FIG / f"sailx_map_{mp.stem}.png")
    front = WORK / "sailboat_exact_maps" / maps[-1]
    crop = np.asarray(Image.open(front).convert("RGB"))[400:500, 40:520]
    Image.fromarray(crop.repeat(2, 0).repeat(2, 1)).save(FIG / "sailx_map_crop.png")
    tiles = []
    for depth, index in enumerate(range(len(stack.sheets) - 1, -1, -1)):
        s = stack.sheets[index]
        tl = cv2.resize(sheet_tile(s.retained, s.visible, s.color), (170, 170), interpolation=cv2.INTER_AREA)
        tiles.append(label_tile(tl, f"depth {depth}  {s.color}"))
    for k in range(0, len(tiles), 4):
        Image.fromarray(row(tiles[k:k + 4])).save(FIG / f"sailx_sheets_{k // 4}.png")
    data["sailboat_exact"] = {
        "seconds": round(seconds, 1), "report": {k: v for k, v in report.items() if k != "reveal_config"},
        "validation": validation["status"], "mismatched": validation["reconstruction"]["mismatched_pixels"],
        "sheets": [{k: s[k] for k in ("id", "color", "pass", "cutout_holes", "narrow_openings_under_0_8mm",
                                       "thin_decorative_warnings", "retained_fraction")} for s in validation["sheets"]],
        "fdm_status": fdm["status"], "fdm_counts": fdm["counts"],
        "fdm_features": [{k: f.get(k) for k in ("sheet_id", "kind", "severity", "width_mm", "area_mm2", "visible_area_mm2",
                                                 "at_mm", "note")} for f in fdm["features"]],
        "maps": [Path(m).name for m in maps],
    }


STEPS = {"toy": toy, "eye": eye, "bow": bow, "refine": refine, "intake": intake, "sailboat": sailboat, "sailboat_exact": sailboat_exact}

if __name__ == "__main__":
    FIG.mkdir(exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    wanted = sys.argv[1:] or ["all"]
    data = load()
    for name, step in STEPS.items():
        if "all" in wanted or name in wanted:
            t = time.perf_counter()
            step(data)
            save(data)
            print(name, "done", round(time.perf_counter() - t, 1), "s", flush=True)
