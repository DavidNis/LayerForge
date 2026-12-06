"""Nearest-palette matching (CIEDE2000, cached per distinct color) and the flat-piece detail rule (D-V3-072).

Intake keeps its color values and thresholds in OpenCV 8-bit Lab; only the choice of the nearest palette
color uses CIEDE2000 on rescaled CIELAB.  A flat drawn shade missing from the palette (ribbing on a sweater)
is reported in the existing detail review instead of disappearing into its fill; reporting changes nothing
until the user decides.  The drawings are original synthetic fixtures made here.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

import layerforge_l1.core.intake as intake
from layerforge_l1.core.intake import IntakeConfig, group_details, prepare_target
from layerforge_l1.core.model import StackGrid
from layerforge_l1.fullres_flatten import _ciede2000_argmin, ciede2000, lab8_to_cielab, nearest_palette_index
from test_l4_app import app  # noqa: F401 - shared fixture


def _lab8(rgb) -> np.ndarray:
    return cv2.cvtColor(np.asarray(rgb, np.uint8).reshape(-1, 1, 3), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)


# -- CIEDE2000 and its input scale ---------------------------------------------------------------
@pytest.mark.parametrize("lab1, lab2, expected", [
    # Sharma, Wu, Dalal (2005), test pairs 1, 7, 16, 17, 18, 19, 20, 25, 34
    ((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425),
    ((50, 0, 0), (50, -1, 2), 2.3669),
    ((50, 2.5, 0), (50, 0, -2.5), 4.3065),
    ((50, 2.5, 0), (73, 25, -18), 27.1492),
    ((50, 2.5, 0), (61, -5, 29), 22.8977),
    ((50, 2.5, 0), (56, -27, -3), 31.9030),
    ((50, 2.5, 0), (58, 24, 15), 19.4535),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((2.0776, 0.0795, -1.135), (0.9033, -0.0636, -0.5514), 0.9082),
])
def test_ciede2000_matches_the_published_reference_pairs(lab1, lab2, expected):
    assert float(ciede2000(np.array(lab1, float), np.array(lab2, float))) == pytest.approx(expected, abs=1e-4)


def test_8bit_lab_is_rescaled_to_cielab_before_ciede2000():
    rgb = np.random.default_rng(0).integers(0, 256, (50_000, 3), dtype=np.uint8)
    exact = cv2.cvtColor(rgb.reshape(-1, 1, 3).astype(np.float32) / 255, cv2.COLOR_RGB2LAB).reshape(-1, 3)
    err = np.abs(lab8_to_cielab(_lab8(rgb)) - exact)
    # Only OpenCV's 8-bit rounding remains (L* step 100/255, a*/b* step 1; its fixed-point path adds a little).
    assert np.percentile(err, 95, axis=0).max() < 0.7 and err.max() < 3.0
    assert lab8_to_cielab(_lab8([255, 255, 255]))[0] == pytest.approx([100.0, 0.0, 0.0], abs=1e-9)


def test_cached_matching_is_identical_to_per_pixel_matching():
    rng = np.random.default_rng(1)
    palette = _lab8(rng.integers(0, 256, (9, 3)))
    pixels = _lab8(rng.integers(0, 256, (4_000, 3)))[rng.integers(0, 4_000, 60_000)]  # many repeats
    assert np.array_equal(nearest_palette_index(pixels, palette), _ciede2000_argmin(pixels, palette))
    odd = pixels + 0.25  # not 8-bit values: matched row by row, still identical
    assert np.array_equal(nearest_palette_index(odd, palette), _ciede2000_argmin(odd, palette))


def test_a_blend_of_a_light_fill_and_a_dark_outline_does_not_take_an_unrelated_hue():
    cream, outline, mauve, brown = (251, 229, 200), (26, 11, 4), (168, 91, 112), (149, 85, 41)
    palette = _lab8([cream, outline, mauve, brown])
    blends = _lab8([(138, 121, 102), (142, 120, 94), (128, 112, 93)])  # anti-aliased edge pixels
    by_8bit = np.linalg.norm(blends[:, None] - palette[None], axis=2).argmin(1)
    assert (by_8bit == 2).all()  # the former 8-bit Euclidean rule: mauve, same lightness, wrong hue
    assert (nearest_palette_index(blends, palette) != 2).all()


def test_intake_distances_and_thresholds_keep_the_8bit_scale():
    rng = np.random.default_rng(2)
    palette = _lab8(rng.integers(0, 256, (6, 3)))
    pixels = _lab8(rng.integers(0, 256, (5_000, 3)))
    index, distance = intake._nearest_palette(pixels, palette)
    assert np.array_equal(index, nearest_palette_index(pixels, palette))
    assert np.allclose(distance, np.linalg.norm(pixels[:, None] - palette[None], axis=2).min(1))
    assert IntakeConfig().flat_residual_delta == 20.0 and IntakeConfig().merge_delta == 14.0


# -- flat shades missing from the palette ---------------------------------------------------------
CREAM, GREEN, RIB, OUTLINE = (245, 232, 212), (53, 69, 44), (31, 39, 21), (26, 11, 4)


def _sweater() -> np.ndarray:
    """A green sweater with a dark outline on a cream card, its cuff drawn with dark-green ribbing."""

    img = np.full((1024, 1024, 3), CREAM, np.uint8)
    cv2.rectangle(img, (200, 300), (820, 760), OUTLINE, -1)
    cv2.rectangle(img, (216, 316), (804, 744), GREEN, -1)
    for x in (300, 380, 460, 540):
        cv2.line(img, (x, 600), (x + 24, 700), RIB, 7, cv2.LINE_AA)  # ribbing, about 0.9 mm wide
    return img


def _grid():
    return StackGrid.for_planner(150.0, 2)


@pytest.fixture(scope="module")
def sweater():
    return prepare_target(_sweater(), None, _grid(), IntakeConfig(max_colors=3))


def _ribs(prepared):
    return [d for d in prepared["details"] if d["kind"] == "color_not_in_palette" and d["bbox_px"][0] >= 590]


def test_a_flat_shade_missing_from_the_palette_is_reported_in_one_group(sweater):
    green = "#%02X%02X%02X" % GREEN
    ribs = _ribs(sweater)
    assert len(ribs) == 4
    assert {d["group"] for d in ribs} == {ribs[0]["id"]}  # near-identical colors: one group, four pieces
    for d in ribs:
        assert np.linalg.norm(np.array([int(d["original_hex"][i:i + 2], 16) for i in (1, 3, 5)]) - RIB) < 12
        assert d["action"] == {"action": "adjust", "color": d["processed_hex"], "default": True}
        assert np.linalg.norm(np.array([int(d["processed_hex"][i:i + 2], 16) for i in (1, 3, 5)])
                              - np.array([int(green[i:i + 2], 16) for i in (1, 3, 5)])) < 12  # snapped into the fill
    assert len({d["group"] for d in sweater["details"]}) == len({d["group"] for d in sweater["details"] if d not in ribs}) + 1


def test_reporting_alone_changes_no_pixel(sweater, monkeypatch):
    # Choosing "adjust" with the color it already has is the same as the default.
    same = prepare_target(_sweater(), None, _grid(), IntakeConfig(max_colors=3),
                          {d["id"]: {"action": "adjust", "color": d["processed_hex"]} for d in _ribs(sweater)})
    assert np.array_equal(same["target_rgb"], sweater["target_rgb"])
    detect = intake.detect_details

    def without_flat_pieces(*args, **kwargs):
        return [d for d in detect(*args, **kwargs) if not d.get("_flat_only")]

    monkeypatch.setattr(intake, "detect_details", without_flat_pieces)
    unreported = prepare_target(_sweater(), None, _grid(), IntakeConfig(max_colors=3))
    assert len(unreported["details"]) == len(sweater["details"]) - 4
    assert np.array_equal(unreported["target_rgb"], sweater["target_rgb"])
    assert sweater["measurements"]["palette_added_by_decisions"] == []


def test_a_group_choice_shares_one_filament_and_pieces_stay_independent(sweater):
    first, *rest = _ribs(sweater)
    decisions = {d["id"]: {"action": "preserve"} for d in rest}
    decisions[first["id"]] = {"action": "remove"}
    decided = prepare_target(_sweater(), None, _grid(), IntakeConfig(max_colors=3), decisions)
    rows = {d["id"]: d for d in decided["details"]}
    added = decided["measurements"]["palette_added_by_decisions"]
    assert len(added) == 1  # three preserved pieces of near-identical color share one new color
    assert all(rows[d["id"]]["result_hex"] == added[0] for d in rest)
    assert rows[first["id"]]["result_hex"] == first["processed_hex"]  # its own decision
    r0, c0, r1, c1 = rest[0]["bbox_px"]
    rib = np.array([int(added[0][i:i + 2], 16) for i in (1, 3, 5)])
    assert (decided["target_rgb"][r0:r1, c0:c1] == rib).all(-1).sum() >= 0.8 * rest[0]["area_mm2"] / decided["measurements"]["artwork_mm_per_pixel"] ** 2


def test_groups_are_per_kind_and_by_near_identical_original_color():
    details = [
        {"id": "a", "kind": "color_not_in_palette", "original_hex": "#1E2415"},
        {"id": "b", "kind": "color_not_in_palette", "original_hex": "#5C2F16"},
        {"id": "c", "kind": "color_not_in_palette", "original_hex": "#1F2615"},  # near a
        {"id": "d", "kind": "removed_by_cleanup", "original_hex": "#1E2415"},     # same color, other kind
        {"id": "e", "kind": "color_not_in_palette", "original_hex": "#2E3A20"},   # same hue, clearly lighter
    ]
    group_details(details, IntakeConfig().merge_delta)
    assert [d["group"] for d in details] == ["a", "b", "a", "d", "e"]


# -- the review in a real browser -----------------------------------------------------------------
def test_browser_group_choice_applies_to_every_piece_and_pieces_stay_independent(app, tmp_path):
    """In a real browser (``tests/e2e/drive_details.mjs``): the ribbing is one group row, its pieces collapsed;
    one group choice sets every piece; one piece's own choice makes the group "different choices"; the re-run
    preserves the others with one shared new color and removes that piece."""

    import json
    import subprocess

    from test_l4_app import BROWSERS, ROOT, _node_ok

    client, _ = app
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    path = tmp_path / "sweater.png"
    cv2.imwrite(str(path), _sweater()[..., ::-1])
    name = client.ok("POST", "/api/projects?filename=sweater.png&scale=2&outer_mm=150&max_colors=3&plan=0",
                     raw=path.read_bytes())["project"]
    client.wait({"id": client.state(name)["job"]["id"]})
    shots = ROOT / "artifacts" / "detail_groups_v1"
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_details.mjs"), client.base + "/", str(browser), "-",
                          str(shots), name], capture_output=True, text=True, encoding="utf-8", timeout=900)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    r = json.loads(lines[-1])
    (shots / "drive_result.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
    assert r["ok"], r.get("error", "") + "\n" + run.stderr[-3000:]
    assert r["console_errors"] == []

    group = max(r["initial"]["groups"], key=lambda g: g["pieces"])
    assert group["pieces"] == 4 and group["checked"] == "adjust" and not group["mixed"] and not group["piecesOpen"]
    assert not r["initial"]["rerunPrimary"]
    chosen = next(g for g in r["group_preserve"]["groups"] if g["id"] == group["id"])
    assert chosen["checked"] == "preserve" and not chosen["mixed"] and r["group_preserve"]["rerunPrimary"]
    pieces = r["one_overridden"]["pieceChoices"]
    overridden = r["overridden_piece"]
    assert pieces[overridden] == "remove" and sum(v == "preserve" for k, v in pieces.items() if k != overridden) == 3
    assert next(g for g in r["one_overridden"]["groups"] if g["id"] == group["id"])["mixed"]

    p = client.state(name)["proposal"]
    rows = {d["id"]: d for d in p["details"]}
    members = [d for d in p["details"] if d.get("group") == group["id"]]
    assert len(members) == 4 and len(p["palette_added"]) == 1
    assert rows[overridden]["action"]["action"] == "remove" and rows[overridden]["result_hex"] == rows[overridden]["processed_hex"]
    assert all(d["result_hex"] == p["palette_added"][0] for d in members if d["id"] != overridden)
