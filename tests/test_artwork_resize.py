"""Artwork editor: resize one region (``scale_region``).

A resize copies one region (with what it encloses) to a new whole-pixel size around the centre of its box, by
nearest-neighbour pixel copies only: no new color, no blending.  It is painted over its neighbours; the part of its
old place it no longer covers takes the one color around its outline (or a chosen one: never guessed).  A size at
which the region breaks into pieces, leaves the artwork or covers the frame is refused.  The edit goes through the
working session like every artwork edit (undo, redo, save, replay).
"""

from __future__ import annotations

import numpy as np
import pytest

from layerforge_l1.core import artwork as art

from test_artwork_recolor import _import, app  # noqa: F401 - shared fixtures

MPP = 0.1
SKIN, BLACK, WHITE, RED, BLUE = (232, 183, 150), (20, 20, 20), (255, 255, 255), (200, 40, 40), (40, 60, 200)
FRAME = "#FF00FF"


def _resize(image, at, size, frame=None, summarize=True, **extra):
    op = art.check_op({"op": "scale_region", "at_px": at, "size_px": size, **extra})
    return art.plan_edit(image, op, frame, MPP, summarize)


def _colors(image) -> set[tuple[int, ...]]:
    return {tuple(int(v) for v in c) for c in art.unique_colors(image.reshape(-1, 3))}


def _pupil() -> np.ndarray:
    """Skin, a black pupil with a white highlight inside it."""

    image = np.zeros((60, 60, 3), np.uint8)
    image[:] = SKIN
    image[10:50, 10:50] = BLACK
    image[20:24, 20:24] = WHITE
    return image


def test_enlarge_copies_whole_pixels_around_the_centre():
    image = _pupil()
    after, changed, selection, change = _resize(image, [21, 21], [8, 8])  # the 4 x 4 highlight, twice as large
    expected = image.copy()
    expected[18:26, 18:26] = WHITE  # centred on the old box: 20 + (4 - 8) // 2 = 18
    assert np.array_equal(after, expected)  # only the region grew; nothing else changed
    assert change["colors_added"] == [] and change["palette_size_before"] == change["palette_size_after"] == 3
    assert change["exposed_px"] == 0 and change["fill"] is None  # it covers its old place: no fill needed
    assert change["covered_colors"] == ["#141414"] and change["covered_px"] == 48 and change["region_px_after"] == 64
    assert change["scale"] == [2.0, 2.0] and change["bbox_px"] == [18, 18, 26, 26]
    assert int(changed.sum()) == 64 and selection["color"] == "#FFFFFF"


def test_shrink_resizes_what_the_region_encloses_and_fills_the_rest_with_the_color_around_it():
    image = _pupil()
    after, _, _, change = _resize(image, [12, 12], [20, 20])  # the pupil (with its highlight) to half its size
    expected = image.copy()
    expected[10:50, 10:50] = SKIN           # the area it no longer covers: the one color around its outline
    expected[20:40, 20:40] = BLACK          # centred: 10 + (40 - 20) // 2 = 20
    expected[25:27, 25:27] = WHITE          # the highlight comes along (source rows 1, 3, ... 39 of the box)
    assert np.array_equal(after, expected)
    assert change["fill"] == "#E8B796" and not change["fill_chosen"] and change["exposed_px"] == 1600 - 400
    assert change["enclosed_colors"] == ["#FFFFFF"] and change["enclosed_colors_lost"] == []
    assert _colors(after) == _colors(image) and change["colors_added"] == []


def test_non_uniform_resize_keeps_the_box_centre():
    image = _pupil()
    after, _, _, change = _resize(image, [21, 21], [4, 10])  # free resize: wider only
    expected = image.copy()
    expected[20:24, 17:27] = WHITE  # 20 + (4 - 10) // 2 = 17
    assert np.array_equal(after, expected) and change["scale"] == [1.0, 2.5]


def test_growing_over_neighbours_paints_on_top_and_reports_split_regions():
    image = np.zeros((40, 40, 3), np.uint8)
    image[:] = WHITE
    image[16:24, 10:18] = RED
    image[4:36, 20:22] = BLUE  # a thin bar right of the red square
    after, _, _, change = _resize(image, [20, 12], [8, 16])  # twice as wide: across the bar
    expected = image.copy()
    expected[16:24, 6:22] = RED  # 10 + (8 - 16) // 2 = 6
    assert np.array_equal(after, expected)  # predictable: the region is on top, nothing else moves
    assert change["covered_colors"] == ["#283CC8", "#FFFFFF"] and change["split_colors"] == ["#283CC8"]
    assert change["regions_before"]["#283CC8"] == 1 and change["regions_after"]["#283CC8"] == 2
    assert change["colors_added"] == [] and change["exposed_px"] == 0


def test_growing_into_a_region_of_the_same_color_merges_it():
    image = np.zeros((30, 30, 3), np.uint8)
    image[:] = WHITE
    image[10:14, 4:8] = RED
    image[10:14, 12:16] = RED
    _, _, _, change = _resize(image, [11, 5], [4, 12])  # 4 + (4 - 12) // 2 = 0 -> columns 0..12: touches the other
    assert change["merged_with_adjacent_regions"] == 1 and change["regions_after"]["#C82828"] == 1


def test_several_colors_around_the_outline_need_a_chosen_fill():
    image = np.zeros((40, 40, 3), np.uint8)
    image[:, :20] = SKIN
    image[:, 20:] = BLUE
    image[12:28, 12:28] = WHITE  # across the border of two colors
    with pytest.raises(art.ArtworkError, match="more than one color"):
        _resize(image, [20, 20], [8, 8])
    after, _, _, change = _resize(image, [20, 20], [8, 8], fill="#E8B796")
    assert change["fill_chosen"] and np.all(after[12:16, 12:28] == SKIN) and np.all(after[16:24, 16:24] == WHITE)
    with pytest.raises(art.ArtworkError, match="its own color"):
        _resize(image, [20, 20], [8, 8], fill="#FFFFFF")
    # enlarging needs no fill: the old place is covered completely
    assert _resize(image, [20, 20], [20, 20])[3]["fill"] is None


def test_a_size_that_breaks_the_region_apart_is_refused():
    image = np.zeros((40, 60, 3), np.uint8)
    image[:] = WHITE
    image[10:20, 5:15] = RED
    image[10:20, 45:55] = RED
    image[14:15, 15:45] = RED  # a 1 px bridge: two blocks, one region
    with pytest.raises(art.ArtworkError, match="break into 2 pieces"):
        _resize(image, [15, 10], [5, 50])  # half the height: the bridge row is not sampled
    _resize(image, [15, 10], [20, 50])  # enlarging never breaks it (every pixel becomes a block)


def test_bounds_frame_and_no_op_are_refused():
    image = _pupil()
    with pytest.raises(art.ArtworkError, match="leave the artwork"):
        _resize(image, [12, 12], [70, 70])
    with pytest.raises(art.ArtworkError, match="not resized"):
        _resize(image, [12, 12], [40, 40])
    with pytest.raises(art.ArtworkError, match="at least 1"):
        _resize(image, [12, 12], [0, 4])
    framed = image.copy()
    framed[:, :3] = (255, 0, 255)
    with pytest.raises(art.ArtworkError, match="frame padding"):
        _resize(framed, [12, 12], [56, 56], frame=FRAME)


def _blobs(seed: int = 5, size: int = 120) -> np.ndarray:
    rng = np.random.default_rng(seed)
    palette = np.array([[250, 250, 250], [20, 20, 20], [240, 140, 40], [90, 200, 170], [200, 60, 60]], np.uint8)
    small = rng.integers(0, len(palette), (size // 8, size // 8))
    return palette[np.kron(small, np.ones((8, 8), int))]


def test_palette_is_preserved_and_replay_is_exact_for_many_regions_and_sizes():
    image = _blobs()
    rng = np.random.default_rng(11)
    done = 0
    for _ in range(120):
        at = [int(v) for v in rng.integers(0, 120, 2)]
        mask, info = art.select_region(image, None, at)
        r0, c0, r1, c1 = info["bbox_px"]
        size = [max(1, int(round((r1 - r0) * f))) for f in rng.uniform(0.4, 2.0, 2)]
        fill = "#FAFAFA" if info["color"] != "#FAFAFA" else "#141414"
        try:
            after, changed, _, change = _resize(image, at, size, fill=fill)
        except art.ArtworkError as error:
            assert any(k in str(error) for k in ("leave the artwork", "pieces", "not resized")), error
            continue
        done += 1
        assert _colors(after) <= _colors(image) and change["colors_added"] == []  # never a new color
        outside = ~changed
        assert np.array_equal(after[outside], image[outside])  # nothing outside the old and new place changes
        again, changed2, _, _ = _resize(image, at, size, summarize=False, fill=fill)
        assert np.array_equal(again, after) and art.mask_sha256(changed2) == art.mask_sha256(changed)  # what replay checks
        region = art.select_region(after, None, [int(v) for v in np.argwhere(
            (after == np.asarray(art.parse_hex(info["color"]), np.uint8)).all(axis=2) & changed)[0]])[0]
        assert art.region_count(region) == 1
    assert done >= 30


def test_resize_in_the_session_undo_redo_save_and_replay(app):  # noqa: F811 - pytest fixture
    client, workspace, _ = app
    name = _import(client, "&plan=0")
    base = f"/api/projects/{name}/artwork"
    porthole = [352, 210]
    first = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})
    assert first["outline"]["bbox_px"] == first["region"]["bbox_px"] and first["outline_fill"]["auto"]
    r0, c0, r1, c1 = first["region"]["bbox_px"]
    size = [(r1 - r0) * 2, (c1 - c0) * 2]
    before = client.state(name)["artwork"]
    added = client.ok("POST", f"{base}/session/add", {"op": {"op": "scale_region", "at_px": porthole, "size_px": size}})
    assert added["change"]["size_px"] == size and added["change"]["colors_added"] == []
    grown = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})
    assert grown["region"]["bbox_px"] == art.scale_placement([r0, c0, r1, c1], size)
    assert grown["selection"]["color"] == first["selection"]["color"]
    assert client.state(name)["artwork"]["unsaved"]["count"] == 1  # nothing saved until Save

    client.ok("POST", f"{base}/session/undo", {})
    assert client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole}) == first
    client.ok("POST", f"{base}/session/redo", {})
    assert client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})["region"] == grown["region"]
    client.ok("POST", f"{base}/session/save", {})
    state = client.state(name)["artwork"]
    assert not (state["unsaved"] or {}).get("count") and len(state["edits"]) == len(before["edits"]) + 1
    saved = state["edits"][-1]
    assert saved["op"] == {"op": "scale_region", "at_px": porthole, "size_px": size}
    assert client.ok("POST", f"{base}/verify", {})["replay_identical"]  # persisted: replays from the base exactly
    log = art.read_log(workspace / name / "artwork")
    assert log["edits"][-1]["op"]["op"] == "scale_region"
    assert art.rgb_sha256(art.replay(workspace / name / "artwork", log)) == log["current_sha256"]


def test_browser_resize_handles_preview_apply_undo_save(app, tmp_path):  # noqa: F811 - pytest fixture
    """Real browser (``tests/e2e/drive_resize.mjs``): handles, typed percentage, Cancel / Esc, a preview identical to
    the applied pixels, Undo / Redo, Save, free proportions and the fill choice."""

    import json
    import subprocess

    from test_l4_app import BROWSERS, ROOT, SAILBOAT, _node_ok

    client, _, _ = app
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    shots = ROOT / "artifacts" / "artwork_resize_v1"
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_resize.mjs"), client.base + "/", str(browser),
                          str(SAILBOAT), str(shots)], capture_output=True, text=True, encoding="utf-8", timeout=900)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    r = json.loads(lines[-1])
    (tmp_path.parent / "resize_result.json").write_text(json.dumps(r, indent=1))
    assert r["ok"], r.get("error", "") + "\n" + run.stderr[-3000:]
    assert r["console_errors"] == []
    sel = r["selected"]
    assert sel["pct"] == "100" and "Keep proportions" in sel["scale_row"]  # handles + a compact % control on Move
    box = sel["box"]
    h, w = box[2] - box[0], box[3] - box[1]
    drag = r["drag"]  # a corner dragged outward: a pending resize around the centre, proportions kept
    H, W = (int(v) for v in drag["size"].split("x"))
    assert H == W and H > h and drag["box"] == art.scale_placement(box, [H, W])
    assert drag["unsaved"] == "0" and drag["apply_enabled"] and f"was {w} × {h} px" in drag["card"]
    assert r["cancel"] == {"box": box, "unsaved": "0", "same": True}  # Cancel: nothing changed
    assert r["esc"] == {"card": 0, "size": "", "unsaved": "0"}  # Esc during a handle drag
    size150 = [int(h * 1.5 + 0.5), int(w * 1.5 + 0.5)]  # the browser rounds halves up (Math.round)
    assert r["typed"]["size"] == "x".join(map(str, size150)) and r["typed"]["box"] == art.scale_placement(box, size150)
    a = r["applied"]  # the preview is exactly what Apply makes: compared pixel by pixel (zoomed, visible pixels)
    assert a["compared"] > 5000 and a["mismatched"] == 0 and a["outside_unchanged"] and a["new_colors"] == 0
    assert a["last"].startswith(f"Resize region to {size150[1]} × {size150[0]} px") and a["unsaved"] == "1"
    assert a["reselected_box"] == r["typed"]["box"]  # the resized region stays selected for the next change
    assert r["undo"] == {"same_as_before": True} and r["redo"] == {"same_as_applied": True}
    assert r["saved"] == {"edits": 1, "op": {"op": "scale_region", "at_px": [90, 420], "size_px": size150}}
    f = r["free"]  # free proportions; several colors around the region: the fill is chosen first
    assert "W\n%\nH" in f["card"] and f["needs_fill"] == 1 and not f["apply_enabled"] and f["apply_after_fill"]
    assert f["card"].lower().count("choose the color") == 1 and f["unsaved_after_cancel"] == "0"  # asked once
