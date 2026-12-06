"""Automatic image intake: a new flat-color PNG/JPEG -> exact-palette planner target.

This automates the preprocessing that was done by hand for the accepted van_gogh
reference (technical PDF ch. 3), using the same functions unchanged:

    fullres_flatten.extract_palette   (k-means in CIELAB on non-edge pixels)
    resize into the artwork grid (square or rectangular), aspect preserved   (cv2.INTER_AREA)
    fullres_flatten.snap_to_palette   (bilateral, nearest Lab, majority, fragment merge)
    pad with a frame color that is solid on every sheet and never visible

Nothing here edits the artwork to make planning succeed.  The diagnostics only
measure: palette spacing, small colors, flatness of the source, pixels changed
by snapping, and features narrower than the structural width (the project's
minimum material width, default 1.2 mm; ``IntakeConfig.material_width_mm``).  Their
findings become flags for the user; see ``propose.py``.
"""

from __future__ import annotations

from .cancel import check as check_cancelled
import hashlib
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image
from scipy import ndimage

from ..connectivity_repair import _width_parameters
from ..fullres_flatten import FlattenConfig, distinct_colors, extract_palette, nearest_palette_index, snap_to_palette
from ..geometry_thresholds import DEFAULT_CUTOUT_WIDTH_MM, DEFAULT_MATERIAL_WIDTH_MM, optimization_config
from .model import StackError, StackGrid, hex_color

# Frame candidates: saturated colors that flat illustrations rarely use.  The one
# farthest (CIELAB) from every palette color is chosen.
FRAME_CANDIDATES = ((255, 0, 255), (0, 255, 0), (0, 255, 255), (255, 255, 0), (255, 0, 0), (0, 0, 255))
# fullres_flatten's 40 px speckle threshold was set on the 2048 px / 200 mm grid.
REFERENCE_MM_PER_PIXEL = 200.0 / 2048


@dataclass(frozen=True)
class IntakeConfig:
    """Intake settings.  ``max_colors`` and ``merge_delta`` are ``extract_palette``'s own.

    ``extract_palette``'s ``min_share`` default (0.1 %) is 40 mm2 on a 200 mm artwork and
    dropped printable details such as eye highlights, so the minimum is given as an area.
    """

    max_colors: int = 12
    merge_delta: float = 14.0
    min_color_area_mm2: float = 2.0
    min_fragment_mm2: float = 40 * REFERENCE_MM_PER_PIXEL**2  # fullres_flatten default, in mm2
    alpha_threshold: int = 128
    seed: int = 0  # cv2.kmeans is otherwise unseeded (technical PDF ch. 4, LIMITATION)
    # Diagnostic thresholds (flags only; they never change the target).
    near_duplicate_delta: float = 20.0  # OpenCV 8-bit Lab units
    small_color_area_mm2: float = 25.0
    flat_residual_delta: float = 20.0
    unmatched_min_area_mm2: float = 2.0
    max_non_flat_fraction: float = 0.05
    max_snap_changed_fraction: float = 0.02
    # Speckle cleanup (``merge_undrawn_boundaries``): two touching color regions are one region when
    # the source barely changes across their boundary.  Measured on the workspace illustrations:
    # drawn edges change the source by >= 0.75 of the palette difference, grain splits by <= 0.48.
    clean_speckles: bool = True
    undrawn_step_ratio: float = 0.4
    undrawn_max_delta: float = 40.0  # OpenCV 8-bit Lab units; larger differences are never merged
    undrawn_min_boundary_px: int = 6
    # Project physical thresholds (``geometry_thresholds``): the structural width measured against,
    # and the opening width named in detail size notes.  Measurements only; the target is unchanged.
    material_width_mm: float = DEFAULT_MATERIAL_WIDTH_MM
    cutout_width_mm: float = DEFAULT_CUTOUT_WIDTH_MM


def load_image(path: Path) -> tuple[np.ndarray, np.ndarray | None, dict[str, Any]]:
    """Return RGB uint8, an optional boolean opacity mask, and source metadata."""

    path = Path(path)
    data = path.read_bytes()
    image = Image.open(path)
    info = {
        "file": path.name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "format": image.format,
        "mode": image.mode,
        "size_px": list(image.size),
    }
    opaque = None
    if image.mode in ("RGBA", "LA", "PA") or (image.mode == "P" and "transparency" in image.info):
        alpha = np.asarray(image.convert("RGBA"))[:, :, 3]
        opaque = alpha >= IntakeConfig.alpha_threshold
        if opaque.all():
            opaque = None
    return np.ascontiguousarray(np.asarray(image.convert("RGB"))), opaque, info


def _lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb.reshape(-1, 1, 3).astype(np.uint8), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)


def choose_frame_color(palette: np.ndarray) -> tuple[int, int, int]:
    palette_lab = _lab(palette)
    best = max(FRAME_CANDIDATES, key=lambda c: float(np.min(np.linalg.norm(palette_lab - _lab(np.array([c])), axis=1))))
    return tuple(int(v) for v in best)


def fit_into_grid(rgb: np.ndarray, opaque: np.ndarray | None,
                  side: int | tuple[int, int]) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Resize to fit the grid (``side`` x ``side``, or ``(rows, columns)``), aspect kept, and centre it.

    The image is scaled uniformly (never stretched or cropped); the rest of the grid is padding."""

    rows, cols = (side, side) if isinstance(side, int) else side
    height, width = rgb.shape[:2]
    factor = side / max(height, width) if isinstance(side, int) else min(cols / width, rows / height)
    new_w, new_h = max(1, round(width * factor)), max(1, round(height * factor))
    new_w, new_h = min(new_w, cols), min(new_h, rows)
    interpolation = cv2.INTER_AREA if factor < 1 else cv2.INTER_CUBIC
    resized = cv2.resize(rgb, (new_w, new_h), interpolation=interpolation)
    x0, y0 = (cols - new_w) // 2, (rows - new_h) // 2
    canvas = np.zeros((rows, cols, 3), np.uint8)
    canvas[y0 : y0 + new_h, x0 : x0 + new_w] = resized
    inside = np.zeros((rows, cols), bool)
    if opaque is None:
        inside[y0 : y0 + new_h, x0 : x0 + new_w] = True
    else:
        small = cv2.resize(opaque.astype(np.uint8), (new_w, new_h), interpolation=cv2.INTER_NEAREST).astype(bool)
        inside[y0 : y0 + new_h, x0 : x0 + new_w] = small
    return canvas, inside, {"scale_factor": factor, "placed_px": [new_w, new_h], "offset_px": [x0, y0]}


def _fill_transparent(rgb: np.ndarray, opaque: np.ndarray) -> np.ndarray:
    """Give transparent pixels the color of the nearest opaque pixel (palette input only)."""

    _, (rows, cols) = ndimage.distance_transform_edt(~opaque, return_indices=True)
    return np.ascontiguousarray(rgb[rows, cols])


def _nearest_palette(lab: np.ndarray, palette_lab: np.ndarray, chunk: int = 1 << 18) -> tuple[np.ndarray, np.ndarray]:
    """Index of the nearest palette color and the distance to the palette, in bounded memory.

    The index is the CIEDE2000-nearest color (``nearest_palette_index``, the same choice ``snap_to_palette``
    makes).  The distance stays the 8-bit Lab distance to the closest palette color, the scale every intake
    threshold (``flat_residual_delta``) is set in."""

    return nearest_palette_index(lab, palette_lab), _palette_distance(lab, palette_lab, chunk)


def _palette_distance(lab: np.ndarray, palette_lab: np.ndarray, chunk: int = 1 << 18) -> np.ndarray:
    """8-bit Lab distance from each row to the closest palette color, computed once per distinct color."""

    colors, inverse = distinct_colors(lab)
    distance = np.empty(len(colors), np.float32)
    for start in range(0, len(colors), chunk):
        distance[start : start + chunk] = np.linalg.norm(colors[start : start + chunk, None, :] - palette_lab[None], axis=2).min(1)
    return distance[inverse]


def _blend_distance(lab: np.ndarray, palette_lab: np.ndarray, chunk: int = 1 << 16) -> np.ndarray:
    """Distance to the nearest two-color blend (Lab segment between two palette colors).

    Anti-aliased edge pixels are mixtures of the colors they separate; they are
    not new materials (IMAGE_INPUT_CONTRACT) and must not count as unmatched.
    """

    count = len(palette_lab)
    pairs = [(i, j) for i in range(count) for j in range(i + 1, count)] or [(0, 0)]
    a = palette_lab[[i for i, _ in pairs]]
    d = palette_lab[[j for _, j in pairs]] - a
    length = np.maximum((d * d).sum(1), 1e-6)
    out = np.empty(len(lab), np.float32)
    for start in range(0, len(lab), chunk):
        x = lab[start : start + chunk, None, :] - a[None]
        t = np.clip((x * d[None]).sum(2) / length[None], 0.0, 1.0)
        out[start : start + chunk] = np.linalg.norm(x - t[:, :, None] * d[None], axis=2).min(1)
    return out


def _thin_feature_pixels(mask: np.ndarray, width_px: int) -> int:
    """Pixels of ``mask`` removed by an opening with the structural-width disc."""

    if width_px <= 1 or not mask.any():
        return 0
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (width_px, width_px))
    opened = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, kernel).astype(bool)
    return int((mask & ~opened).sum())


def _color_regions(labels: np.ndarray, inside: np.ndarray) -> tuple[np.ndarray, int]:
    """4-connected regions of one color each, numbered 1..n over the artwork (0 outside)."""

    region = np.zeros(labels.shape, np.int32)
    count = 0
    for color in np.unique(labels[inside]):
        pieces, found = ndimage.label((labels == color) & inside)
        region[pieces > 0] = pieces[pieces > 0] + count
        count += found
    return region, count


def merge_undrawn_boundaries(labels: np.ndarray, inside: np.ndarray, smooth_lab: np.ndarray, palette: np.ndarray,
                             config: IntakeConfig) -> tuple[np.ndarray, np.ndarray]:
    """Merge touching color regions whose shared boundary the source does not draw.

    Grain or texture in one drawn color (an outline, a shaded collar) can sit across the threshold
    between two palette colors; snapping then cuts it into a patchwork of both, which become extra
    cutouts and sheets.  Across a drawn edge the source changes by about the palette difference;
    across such a split it barely changes.  For each boundary between two regions the median source
    step (smoothed Lab, one pixel beyond each side) is compared with the palette difference; regions
    joined by undrawn boundaries become one region with the member color closest to their mean.
    Drawn details keep their edges whatever their size.  Returns the labels and the changed pixels.
    """

    out = labels.copy()
    palette_lab = _lab(palette)
    side_h, side_w = labels.shape
    for _ in range(4):
        region, count = _color_regions(out, inside)
        if count < 2:
            break
        color = np.zeros(count + 1, np.int64)
        color[region[inside]] = out[inside]
        first, second, steps = [], [], []
        for axis, size in ((0, side_h), (1, side_w)):
            if size < 4:
                continue
            a = region.take(range(1, size - 2), axis=axis)
            b = region.take(range(2, size - 1), axis=axis)
            across = (a != b) & (a > 0) & (b > 0)
            before = smooth_lab.take(range(0, size - 3), axis=axis)[across]
            after = smooth_lab.take(range(3, size), axis=axis)[across]
            first.append(np.minimum(a[across], b[across]))
            second.append(np.maximum(a[across], b[across]))
            steps.append(np.linalg.norm(before - after, axis=1))
        if not first or not sum(len(f) for f in first):
            break
        lo, hi, step = (np.concatenate(v) for v in (first, second, steps))
        key = lo.astype(np.int64) * (count + 1) + hi
        order = np.argsort(key, kind="stable")
        key, lo, hi, step = key[order], lo[order], hi[order], step[order]
        starts = np.r_[0, np.nonzero(np.diff(key))[0] + 1]
        lengths = np.diff(np.r_[starts, len(key)])
        median = np.array([np.median(step[s:s + n]) for s, n in zip(starts, lengths)])
        lo, hi = lo[starts], hi[starts]
        delta = np.linalg.norm(palette_lab[color[lo]] - palette_lab[color[hi]], axis=1)
        undrawn = ((lengths >= config.undrawn_min_boundary_px) & (delta <= config.undrawn_max_delta)
                   & (median < config.undrawn_step_ratio * delta))
        if not undrawn.any():
            break
        parent = np.arange(count + 1)

        def root(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for x, y in zip(lo[undrawn], hi[undrawn]):
            rx, ry = root(int(x)), root(int(y))
            if rx != ry:
                parent[max(rx, ry)] = min(rx, ry)
        roots = np.array([root(x) for x in range(count + 1)])
        group = roots[region]
        merged = np.unique(roots[np.r_[lo[undrawn], hi[undrawn]]])
        sums = np.stack([np.bincount(group[inside], weights=smooth_lab[inside][:, k], minlength=count + 1)
                         for k in range(3)], 1)
        sizes = np.maximum(np.bincount(group[inside], minlength=count + 1), 1)
        mean = sums / sizes[:, None]
        best = color.copy()
        for g in merged:
            options = np.unique(color[np.nonzero(roots == g)[0]])
            best[g] = options[np.argmin(np.linalg.norm(palette_lab[options] - mean[g], axis=1))]
        relabel = np.isin(group, merged) & inside
        new = best[group[relabel]].astype(out.dtype)
        if (new == out[relabel]).all():
            break
        out[relabel] = new
    return out, inside & (out != labels)


# -- details changed by intake ---------------------------------------------------------------
# A detail is a coherent drawn piece, not anti-aliasing: at least this area, at least two pixels
# wide somewhere, and (for removed pieces) its smoothed color close to the palette color it had.
DETAIL_MIN_AREA_MM2 = 0.05
DETAIL_ACTIONS = ("preserve", "remove", "adjust")
# Sobel gradient of the smoothed gray image below which a pixel is flat (not an edge or its anti-aliasing);
# the same threshold ``extract_palette`` and the flatness measurement use.
EDGE_GRADIENT = 40.0
# Generic process thresholds used only to describe a detail's size (the FDM estimate is separate).
DETAIL_WIDTH_NOTES = ((0.4, "narrower than a 0.4 mm nozzle"), (0.8, "narrower than the 0.8 mm generic minimum opening"),
                      (1.2, "narrower than the 1.2 mm structural width (printed by revealing it through cutouts)"))


def detail_width_notes(config: IntakeConfig) -> tuple[tuple[float, str], ...]:
    """``DETAIL_WIDTH_NOTES`` with the project's cutout and material widths (the defaults give exactly it)."""

    if (config.cutout_width_mm, config.material_width_mm) == (DEFAULT_CUTOUT_WIDTH_MM, DEFAULT_MATERIAL_WIDTH_MM):
        return DETAIL_WIDTH_NOTES
    notes = [(0.4, "narrower than a 0.4 mm nozzle"),
             (config.cutout_width_mm, f"narrower than the {config.cutout_width_mm:g} mm minimum opening"),
             (config.material_width_mm, f"narrower than the {config.material_width_mm:g} mm structural width "
                                        "(printed by revealing it through cutouts)")]
    return tuple(sorted(notes, key=lambda n: n[0]))


def _rgb_hex(rgb: Any) -> str:
    return hex_color(tuple(int(v) for v in rgb))


def _parse_hex(text: str) -> np.ndarray:
    text = str(text).strip().lstrip("#")
    if len(text) != 6:
        raise StackError(f"color must be #RRGGBB, got {text!r}")
    try:
        return np.array([int(text[i:i + 2], 16) for i in (0, 2, 4)], np.uint8)
    except ValueError:
        raise StackError(f"color must be #RRGGBB, got {text!r}") from None


def _width_mm(mask: np.ndarray, mm_per_pixel: float) -> float:
    return round(2 * float(ndimage.distance_transform_edt(np.pad(mask, 1)).max()) * mm_per_pixel, 3)


def detect_details(canvas: np.ndarray, inside: np.ndarray, palette: np.ndarray, smooth_labels: np.ndarray,
                   labels: np.ndarray, smooth: np.ndarray, mm_per_pixel: float, config: IntakeConfig,
                   cleaned: np.ndarray | None = None) -> list[dict[str, Any]]:
    """Recognizable details that the default intake recolored or removed.

    * ``color_not_in_palette``: a coherent piece whose (smoothed) color is far from every palette
      color and every two-color blend; the target gives it the nearest palette color instead
      (e.g. red lips, a gold necklace).  A *flat* piece (no edge inside it, ``EDGE_GRADIENT``) far from
      every single palette color is one too even when its color lies on a blend between two palette
      colors: anti-aliasing is never flat, but a drawn darker shade of a fill (ribbing, folds) is, and
      the nearest color can be the fill itself, which would erase it without a report.  Such a piece
      (``_flat_only``) is reported only; its default leaves the target exactly as snapping made it.
    * ``removed_by_cleanup``: a coherent piece that took a palette color after smoothing but was
      erased by the majority filter / small-fragment merge (e.g. eye whites).
    Anti-aliasing (blends, one-pixel rims) is not a detail, nor is a piece merged by the speckle
    cleanup (``cleaned``: it had no drawn edge).  Each entry keeps its pixel mask under
    ``_mask``; nothing is changed here.
    """

    min_px = max(3, round(DETAIL_MIN_AREA_MM2 / mm_per_pixel**2))
    palette_lab = _lab(palette)
    smooth_lab = _lab(smooth).reshape(smooth.shape[:2] + (3,))
    details: list[dict[str, Any]] = []

    def entry(kind: str, mask: np.ndarray, original: np.ndarray, processed: int, **extra: Any) -> dict[str, Any]:
        rows, cols = np.nonzero(mask)
        width = _width_mm(mask, mm_per_pixel)
        return {
            "id": f"{'color' if kind == 'color_not_in_palette' else 'removed'}_{rows.min():04d}_{cols.min():04d}",
            "kind": kind, "bbox_px": [int(rows.min()), int(cols.min()), int(rows.max()) + 1, int(cols.max()) + 1],
            "area_mm2": round(float(mask.sum()) * mm_per_pixel**2, 3), "width_mm": width,
            "original_hex": _rgb_hex(original), "processed_hex": _rgb_hex(palette[processed]),
            "size_notes": [note for limit, note in detail_width_notes(config) if width < limit][:1],
            "_mask": mask, **extra,
        }

    # Colors missing from the palette: smoothed source far from colors and blends, or flat and far from colors.
    blend_far = np.zeros(inside.shape, bool)
    blend_far[inside] = _blend_distance(smooth_lab[inside], palette_lab) > config.flat_residual_delta
    gray = cv2.cvtColor(smooth, cv2.COLOR_RGB2GRAY).astype(np.float32)
    flat = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)) < EDGE_GRADIENT
    point_far = np.zeros(inside.shape, bool)
    point_far[inside] = _palette_distance(smooth_lab[inside], palette_lab) > config.flat_residual_delta
    far = blend_far | (flat & point_far)
    count, components = cv2.connectedComponents(far.astype(np.uint8), connectivity=8)
    for index in range(1, count):
        mask = components == index
        if mask.sum() < min_px or not ndimage.binary_erosion(mask).any():
            continue
        original = np.median(canvas[mask], axis=0)
        processed = int(np.bincount(labels[mask], minlength=len(palette)).argmax())
        details.append(entry("color_not_in_palette", mask, original, processed, _flat_only=not (mask & blend_far).any()))

    # Coherent palette-colored pieces erased by the cleanup filters.
    for color in range(len(palette)):
        pieces, count = ndimage.label((smooth_labels == color) & inside & ~far)
        if not count:
            continue
        areas = np.bincount(pieces.ravel())
        for index, box in enumerate(ndimage.find_objects(pieces), start=1):
            if areas[index] < min_px:
                continue
            local = pieces[box] == index
            lost = labels[box][local] != color
            if lost.mean() < 0.5 or not ndimage.binary_erosion(local).any():
                continue
            if cleaned is not None and (lost & cleaned[box][local]).sum() * 2 >= lost.sum():
                continue  # merged by the speckle cleanup, not erased by the filters
            residual = np.linalg.norm(smooth_lab[box][local] - palette_lab[color], axis=1)
            if np.median(residual) > config.flat_residual_delta:
                continue  # a blend that happened to snap to this color
            mask = np.zeros(inside.shape, bool)
            mask[box] = local
            processed = int(np.bincount(labels[box][local], minlength=len(palette)).argmax())
            details.append(entry("removed_by_cleanup", mask, palette[color], processed, palette_color=_rgb_hex(palette[color])))
    details.sort(key=lambda d: (d["bbox_px"][0], d["bbox_px"][1]))
    return details


def default_action(detail: dict[str, Any]) -> dict[str, Any]:
    """Removed pieces are kept (never dropped for being small); missing colors keep the nearest
    palette color until the user decides (adding a color adds a filament)."""

    if detail["kind"] == "removed_by_cleanup":
        return {"action": "preserve"}
    return {"action": "adjust", "color": detail["processed_hex"]}


def group_details(details: list[dict[str, Any]], near_delta: float) -> None:
    """Presentation groups (``detail["group"]``: the id of the group's first detail), in place.

    Details of one kind whose original colors are closer than ``near_delta`` (8-bit Lab; intake passes
    ``merge_delta``, the threshold at which preserving them shares one new palette color) form a group,
    compared with the group's first detail in detail order.  Grouping changes no decision: every detail
    keeps its own id, default and choice; the review can apply one choice to a whole group."""

    groups: list[tuple[str, np.ndarray, str]] = []
    for detail in details:
        lab = _lab(_parse_hex(detail["original_hex"])[None])[0]
        for kind, reference, group in groups:
            if kind == detail["kind"] and np.linalg.norm(reference - lab) < near_delta:
                detail["group"] = group
                break
        else:
            groups.append((detail["kind"], lab, detail["id"]))
            detail["group"] = detail["id"]


def apply_detail_decisions(labels: np.ndarray, smooth: np.ndarray, palette: np.ndarray, details: list[dict[str, Any]],
                           decisions: dict[str, Any] | None, merge_delta: float) -> tuple[np.ndarray, np.ndarray]:
    """Labels and palette after each detail's action (``decisions`` by detail id, else the default).

    preserve: a removed piece gets back its palette color; a missing color becomes a new palette
              color (details of near-identical color share one), applied to the piece and to the
              pixels around it that are closer to it than to any other color (its anti-aliased rim).
    remove:   a removed piece stays as the cleanup left it; a recolored piece takes the dominant
              color around it.
    adjust:   the piece takes the given #RRGGBB (a new palette color if it is not one).
    """

    decisions = decisions or {}
    unknown = sorted(set(decisions) - {d["id"] for d in details})
    if unknown:
        raise StackError(f"unknown intake details {unknown}; the image or settings changed, review the details again")
    labels, palette = labels.copy(), [np.asarray(c, np.uint8) for c in palette]
    base = len(palette)

    def color_index(rgb: np.ndarray, near_delta: float = 0.0) -> int:
        lab = _lab(np.asarray(rgb, np.uint8)[None])[0]
        for i, existing in enumerate(palette):
            if np.array_equal(existing, rgb) or (near_delta and i >= base and np.linalg.norm(_lab(existing[None])[0] - lab) < near_delta):
                return i
        palette.append(np.asarray(rgb, np.uint8))
        return len(palette) - 1

    order = sorted(details, key=lambda d: d["kind"] != "color_not_in_palette")  # recolors first, then restores
    for detail in order:
        choice = decisions.get(detail["id"]) or default_action(detail)
        action = choice.get("action")
        if action not in DETAIL_ACTIONS:
            raise StackError(f"detail {detail['id']}: action must be one of {DETAIL_ACTIONS}, got {action!r}")
        detail["action"] = {"action": action, **({"color": choice["color"]} if action == "adjust" else {}),
                            "default": detail["id"] not in decisions}
        mask = detail["_mask"]
        if action == "adjust" and detail.get("_flat_only") and choice.get("color", "").upper() == detail["processed_hex"].upper():
            pass  # reported by the flat rule only: keeping its color leaves the pixels exactly as snapping made them
        elif action == "adjust":
            labels[mask] = color_index(_parse_hex(choice.get("color", "")))
        elif action == "remove":
            if detail["kind"] == "color_not_in_palette":
                ring = ndimage.binary_dilation(mask, iterations=2) & ~mask
                labels[mask] = np.bincount(labels[ring]).argmax() if ring.any() else labels[mask]
        elif detail["kind"] == "removed_by_cleanup":
            labels[mask] = color_index(_parse_hex(detail["palette_color"]))
        else:
            new = color_index(_parse_hex(detail["original_hex"]), merge_delta)
            rim = ndimage.binary_dilation(mask, iterations=2)
            lab = _lab(smooth[rim])
            colors_lab = _lab(np.array(palette))
            nearest = np.linalg.norm(lab[:, None] - colors_lab[None], axis=2).argmin(1)
            pick = np.zeros(mask.shape, bool)
            pick[rim] = nearest == new
            labels[mask | pick] = new
        detail["result_hex"] = _rgb_hex(palette[int(np.bincount(labels[mask]).argmax())])
    return labels, np.array(palette, np.uint8)


def detail_images(canvas: np.ndarray, default_rgb: np.ndarray, result_rgb: np.ndarray,
                  details: list[dict[str, Any]], pad: int = 14, zoom: int = 6) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Overview with numbered boxes, and per detail: original | default intake | with the decision."""

    overview = canvas.copy()
    crops = {}
    for number, detail in enumerate(details, start=1):
        r0, c0, r1, c1 = detail["bbox_px"]
        color = (255, 0, 255) if detail["kind"] == "color_not_in_palette" else (0, 200, 0)
        cv2.rectangle(overview, (c0 - 3, r0 - 3), (c1 + 2, r1 + 2), color, 2)
        cv2.putText(overview, str(number), (c0, max(12, r0 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA)
        ys = slice(max(r0 - pad, 0), min(r1 + pad, canvas.shape[0]))
        xs = slice(max(c0 - pad, 0), min(c1 + pad, canvas.shape[1]))
        tiles = []
        for image in (canvas, default_rgb, result_rgb):
            tile = np.repeat(np.repeat(image[ys, xs], zoom, axis=0), zoom, axis=1)
            tiles.append(np.pad(tile, ((4, 4), (4, 4), (0, 0)), constant_values=255))
        crops[detail["id"]] = np.concatenate(tiles, axis=1)
    return overview, crops


def use_edited_target(prepared: dict[str, Any], edited: np.ndarray, config: IntakeConfig = IntakeConfig(),
                      edited_frame: str | None = None,
                      composition_ops: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Replace ``prepared``'s target by a user-edited version of it (artwork recolor) and re-measure.

    The edit may only change artwork pixels to exact colors other than the frame: the shape and the
    frame padding must be identical, so the grid, placement and frame stay those of this intake.
    ``edited_frame`` is the edited artwork's own frame color; when this intake chose another one (the
    palette, and so the farthest frame candidate, can differ on another sheet size), the edited frame
    padding is given this intake's frame color, provided it covers exactly the same pixels.
    Color measurements (palette, areas, regions, thin features, near duplicates) are recomputed
    for the edited target; source-fidelity measurements (snap/flatness) still describe intake.

    ``composition_ops`` are the artwork's ``fit_composition`` edits (``core/artwork.py``), in order.
    They move the subject inside the artwork aperture, so the frame padding may differ from this
    intake's: the edited artwork's own frame pixels then define the frame (same grid, same aperture),
    and the intake's spatial evidence (unmatched-region map, detail boxes) is moved the same way.
    """

    target, inside = prepared["target_rgb"], prepared["artwork_mask"]
    edited = np.array(edited, dtype=np.uint8)
    if edited.shape != target.shape:
        raise StackError(f"the edited artwork is {edited.shape[:2]} px, intake produced {target.shape[:2]} px; "
                         "settings changed since it was edited")
    frame = np.asarray(_parse_hex(prepared["frame_color"]), np.uint8)
    moved: dict[str, Any] = {}
    if composition_ops:
        from .artwork import remap, remap_box

        own = np.asarray(_parse_hex(edited_frame or prepared["frame_color"]), np.uint8)
        padding = np.all(edited == own, axis=2)
        if not np.array_equal(own, frame):
            if np.all(edited == frame, axis=2).any():
                raise StackError(f"the edited artwork uses {prepared['frame_color']}, this intake's frame color")
            edited[padding] = frame
        inside = ~padding
        unmatched, details = prepared["unmatched_mask"], [dict(d) for d in prepared["details"]]
        for op in composition_ops:
            unmatched = remap(unmatched, op, False)
            for detail in details:
                if detail.get("bbox_px") is not None:
                    detail["bbox_px"] = remap_box(detail["bbox_px"], op, unmatched.shape)
        kept = [d for d in details if d.get("bbox_px") is not None]
        moved = {"artwork_mask": inside, "has_frame": bool(padding.any()), "unmatched_mask": unmatched & inside,
                 "details": kept}
        m_extra = {"recomposed_by_artwork_edits": len(composition_ops),
                   "details_outside_composition": len(details) - len(kept)}
    elif edited_frame and edited_frame.upper() != prepared["frame_color"].upper() and (~inside).any():
        padding = np.all(edited == np.asarray(_parse_hex(edited_frame), np.uint8), axis=2)
        if not np.array_equal(padding, ~inside):
            raise StackError("the edited artwork's frame padding does not cover the same pixels as this intake's")
        edited[padding] = frame
    if not composition_ops and (not np.array_equal(edited[~inside], target[~inside])
                                or np.all(edited[inside] == frame, axis=1).any()):
        raise StackError("the edited artwork changes the frame padding or uses the frame color inside the artwork")
    m = dict(prepared["measurements"])
    if composition_ops:
        m.update(m_extra)
    mm_per_pixel, width_px = m["artwork_mm_per_pixel"], m["structural_width_px"]
    colors_rgb, counts = np.unique(edited[inside].reshape(-1, 3), axis=0, return_counts=True)
    order = {c["hex"]: i for i, c in enumerate(m["colors"])}
    rows = []
    for rgb, count in zip(colors_rgb, counts):
        mask = inside & np.all(edited == rgb, axis=2)
        n, components = cv2.connectedComponents(mask.astype(np.uint8), connectivity=4)
        sizes = np.bincount(components.ravel())[1:] if n > 1 else np.array([], int)
        rows.append({
            "hex": hex_color(rgb), "share": round(float(count) / max(int(inside.sum()), 1), 6),
            "area_mm2": round(float(count) * mm_per_pixel**2, 2), "source_regions_4": int(n - 1),
            "smallest_region_mm2": round(float(sizes.min()) * mm_per_pixel**2, 3) if sizes.size else 0.0,
            "sub_width_feature_mm2": round(_thin_feature_pixels(mask, width_px) * mm_per_pixel**2, 2),
        })
    rows.sort(key=lambda r: (order.get(r["hex"], len(order)), r["hex"]))  # intake order, new colors last
    lab = _lab(np.array([_parse_hex(r["hex"]) for r in rows]))
    distances = np.linalg.norm(lab[:, None] - lab[None], axis=2)
    np.fill_diagonal(distances, np.inf)
    m.update(colors=rows, palette_size=len(rows),
             min_palette_delta=round(float(distances.min()), 2) if len(rows) > 1 else None,
             nearest_palette_pairs=[[rows[i]["hex"], rows[j]["hex"], round(float(distances[i, j]), 2)]
                                    for i, j in zip(*np.nonzero(np.triu(distances < config.near_duplicate_delta)))])
    return {**prepared, **moved, "target_rgb": edited, "intake_target_rgb": target, "measurements": m,
            "palette": np.array([_parse_hex(r["hex"]) for r in rows], np.uint8)}


def prepare_target(
    rgb: np.ndarray, opaque: np.ndarray | None, grid: StackGrid, config: IntakeConfig = IntakeConfig(),
    decisions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the exact-palette target on the grid's artwork area and measure what the snapping did.

    Details that the default snapping would recolor or erase are reported (``details``) and
    resolved by ``decisions`` (``{detail id: {"action": ..., "color": ...}}``) or the default.
    """

    shape = grid.poc_config().analysis_shape  # (rows, columns)
    side = shape[1]
    mm_per_pixel = grid.artwork_mm / side
    if opaque is not None:
        if not opaque.any():
            raise StackError("the image is fully transparent")
        rgb = _fill_transparent(rgb, opaque)
    canvas, inside, placement = fit_into_grid(rgb, opaque, side if grid.square else shape)
    artwork_mm2 = placement["placed_px"][0] * placement["placed_px"][1] * mm_per_pixel**2
    min_share = config.min_color_area_mm2 / artwork_mm2
    cv2.setRNGSeed(config.seed)
    palette = extract_palette(rgb, config.max_colors, config.merge_delta, min_share)
    if len(palette) == 0:
        raise StackError("no palette colors found in the image")
    fragment_px = max(1, round(config.min_fragment_mm2 / mm_per_pixel**2))
    flatten = replace(FlattenConfig(), min_fragment_pixels=fragment_px)
    default_labels = snap_to_palette(canvas, palette, flatten)
    check_cancelled()  # Stop in the app (no effect otherwise)

    # The same smoothing and nearest-color step as ``snap_to_palette``, before its cleanup filters.
    smooth = cv2.bilateralFilter(canvas, flatten.bilateral_diameter, flatten.bilateral_sigma_color, flatten.bilateral_sigma_space)
    smooth_lab = _lab(smooth)
    smooth_labels = _nearest_palette(smooth_lab, _lab(palette))[0].reshape(shape)
    snapped_labels = default_labels
    cleaned = np.zeros(shape, bool)
    if config.clean_speckles:
        default_labels, cleaned = merge_undrawn_boundaries(default_labels, inside, smooth_lab.reshape(*shape, 3),
                                                           palette, config)
    check_cancelled()  # Stop in the app (no effect otherwise)
    details = detect_details(canvas, inside, palette, smooth_labels, default_labels, smooth, mm_per_pixel, config,
                             cleaned)
    group_details(details, config.merge_delta)
    check_cancelled()
    default_palette = palette
    labels, palette = apply_detail_decisions(default_labels, smooth, palette, details, decisions, config.merge_delta)
    frame_rgb = choose_frame_color(palette)
    before_cleanup = None
    if cleaned.any():  # the same intake with the cleanup off, shown as "before" (choices that still apply)
        plain = detect_details(canvas, inside, default_palette, smooth_labels, snapped_labels, smooth, mm_per_pixel, config)
        known = {d["id"] for d in plain}
        plain_labels, plain_palette = apply_detail_decisions(
            snapped_labels, smooth, default_palette, plain, {k: v for k, v in (decisions or {}).items() if k in known},
            config.merge_delta)
        before_cleanup = np.empty((*shape, 3), np.uint8)
        before_cleanup[:] = choose_frame_color(plain_palette)
        before_cleanup[inside] = plain_palette[plain_labels[inside]]

    check_cancelled()
    # Measurements on the artwork area only (never on the frame padding).
    canvas_lab = _lab(canvas[inside])
    palette_lab = _lab(palette)
    snapped_lab = palette_lab[labels[inside]]
    nearest, residual = _nearest_palette(canvas_lab, palette_lab)
    gray = cv2.cvtColor(canvas, cv2.COLOR_RGB2GRAY).astype(np.float32)
    gradient = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    interior = cv2.erode((gradient < EDGE_GRADIENT).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)[inside]

    unmatched = np.zeros(shape, bool)
    unmatched[inside] = _blend_distance(canvas_lab, palette_lab) > config.flat_residual_delta
    count, components = cv2.connectedComponents(unmatched.astype(np.uint8), connectivity=8)
    unmatched_sizes = np.bincount(components.ravel())[1:] * mm_per_pixel**2
    large_unmatched = unmatched_sizes[unmatched_sizes >= config.unmatched_min_area_mm2]

    target = np.empty((*shape, 3), np.uint8)
    target[:] = frame_rgb
    target[inside] = palette[labels[inside]]

    width = _width_parameters(grid.poc_config(), optimization_config(config.material_width_mm))
    width_px = max(1, round(width["enforced_connection_width_mm"] / mm_per_pixel))
    # k-means can return clusters of edge blends that receive no pixel after snapping;
    # they are not materials and are reported separately instead of as palette colors.
    used = np.unique(labels[inside])
    unused = [hex_color(palette[i]) for i in range(len(palette)) if i not in used]
    colors = []
    total = int(inside.sum())
    for index in used:
        color = palette[index]
        mask = inside & (labels == index)
        count, components = cv2.connectedComponents(mask.astype(np.uint8), connectivity=4)
        sizes = np.bincount(components.ravel())[1:] if count > 1 else np.array([], int)
        colors.append({
            "hex": hex_color(color),
            "share": round(float(mask.sum()) / max(total, 1), 6),
            "area_mm2": round(float(mask.sum()) * mm_per_pixel**2, 2),
            "source_regions_4": int(count - 1),
            "smallest_region_mm2": round(float(sizes.min()) * mm_per_pixel**2, 3) if sizes.size else 0.0,
            "sub_width_feature_mm2": round(_thin_feature_pixels(mask, width_px) * mm_per_pixel**2, 2),
        })
    cleanup = {"enabled": config.clean_speckles, "pixels": int(cleaned.sum()),
               "area_mm2": round(float(cleaned.sum()) * mm_per_pixel**2, 2),
               "regions_before": _color_regions(snapped_labels, inside)[1] if cleaned.any() else None,
               "regions_after": _color_regions(default_labels, inside)[1] if cleaned.any() else None}
    used_lab = palette_lab[used]
    distances = np.linalg.norm(used_lab[:, None] - used_lab[None], axis=2)
    np.fill_diagonal(distances, np.inf)

    default_rgb = np.empty_like(target)
    default_rgb[:] = frame_rgb
    default_rgb[inside] = default_palette[default_labels[inside]]
    overview, crops = detail_images(canvas, default_rgb, target, details)
    return {
        "target_rgb": target,
        "target_before_cleanup_rgb": before_cleanup,
        "details": [{k: v for k, v in d.items() if not k.startswith("_")} for d in details],
        "detail_overview": overview,
        "source_canvas": canvas,
        "detail_crops": crops,
        "artwork_mask": inside,
        "unmatched_mask": np.isin(components, 1 + np.nonzero(unmatched_sizes >= config.unmatched_min_area_mm2)[0]),
        "has_frame": bool((~inside).any()),
        "palette": palette[used],
        "frame_color": hex_color(frame_rgb),
        "measurements": {
            "intake_config": asdict(config),
            "flatten_config": asdict(flatten),
            "artwork_grid_px": side if grid.square else [shape[1], shape[0]],  # rectangular: [width, height]
            "artwork_mm_per_pixel": mm_per_pixel,
            "placement": placement,
            "artwork_size_mm": [round(v * mm_per_pixel, 2) for v in placement["placed_px"]],
            "palette_size": len(used),
            "unused_palette_clusters": unused,
            "colors": colors,
            "min_palette_delta": round(float(distances.min()), 2) if len(used) > 1 else None,
            "nearest_palette_pairs": [
                [hex_color(palette[used[i]]), hex_color(palette[used[j]]), round(float(distances[i, j]), 2)]
                for i, j in zip(*np.nonzero(np.triu(distances < config.near_duplicate_delta)))
            ],
            "mean_snap_delta": round(float(np.linalg.norm(canvas_lab - snapped_lab, axis=1).mean()), 3),
            "non_flat_interior_fraction": round(float((residual[interior] > config.flat_residual_delta).mean()), 5)
            if interior.any() else 0.0,
            "unmatched_regions_at_least_min_area": int(large_unmatched.size),
            "unmatched_area_mm2": round(float(large_unmatched.sum()), 2),
            "palette_min_share": min_share,
            "snap_changed_fraction": round(float(((labels[inside] != nearest) & ~cleaned[inside]).mean()), 5),
            "speckle_cleanup": cleanup,
            "structural_width_mm": width["enforced_connection_width_mm"],
            "structural_width_px": width_px,
            "transparency": "alpha below threshold becomes frame" if opaque is not None else "none",
            "details_changed_by_default_intake": len(details),
            "palette_added_by_decisions": [hex_color(c) for c in palette[len(default_palette):]],
        },
    }
