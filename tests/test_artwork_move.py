"""Artwork editor Move tool: ``move_region`` edits and the cached region index behind Move selection.

A move copies one 4-connected region's exact pixels by a whole-pixel offset and fills the place it left with
the one color around it (or a chosen color when several surround it; never guessed).  Move selection uses
``RegionIndex`` (every region labelled once, cached per artwork pixel hash): it must select exactly what
``select_region`` selects, and an edit, undo or redo must never be answered from the index of other pixels.
"""

from __future__ import annotations

import numpy as np
import pytest

from layerforge_l1.core import artwork as art

from test_artwork_recolor import _import, app  # noqa: F401 - shared fixtures

MPP = 0.1
SKIN, PUPIL, WHITE, FRAME = (232, 183, 150), (20, 20, 20), (255, 255, 255), "#FF00FF"


def _eye() -> np.ndarray:
    """Skin, a black pupil with a white highlight inside it and one across its edge."""

    image = np.zeros((60, 60, 3), np.uint8)
    image[:] = SKIN
    image[10:50, 10:50] = PUPIL
    image[14:18, 14:19] = WHITE      # inside the pupil: surrounded by black only
    image[28:33, 46:54] = WHITE      # across the pupil's right edge: black and skin around it
    return image


def _move(image, at, offset, frame=None, **extra):
    return art.plan_edit(image, art.check_op({"op": "move_region", "at_px": at, "offset_px": offset, **extra}), frame, MPP)


def test_move_copies_the_exact_region_and_fills_the_place_it_left():
    image = _eye()
    after, changed, selection, change = _move(image, [15, 15], [20, 12])
    expected = image.copy()
    expected[14:18, 14:19] = PUPIL
    expected[34:38, 26:31] = WHITE
    assert np.array_equal(after, expected)  # same shape and color, nothing else changes, no new color
    assert change["fill"] == "#141414" and not change["fill_chosen"] and change["moved_px"] == 20
    assert change["palette_size_before"] == change["palette_size_after"] == 3
    assert selection["color"] == "#FFFFFF" and changed.sum() == 40


def test_overlapping_move_and_replay_are_exact():
    image = _eye()
    after, changed, selection, _ = _move(image, [15, 15], [1, 1])
    expected = image.copy()
    expected[14:18, 14:19] = PUPIL
    expected[15:19, 15:20] = WHITE
    assert np.array_equal(after, expected)
    again, changed2, selection2, _ = art.plan_edit(image, art.check_op({"op": "move_region", "at_px": [15, 15], "offset_px": [1, 1]}),
                                                   None, MPP, summarize=False)
    assert np.array_equal(again, after) and art.mask_sha256(changed2) == art.mask_sha256(changed)  # what replay checks


def test_several_colors_around_the_region_need_a_chosen_fill():
    image = _eye()
    with pytest.raises(art.ArtworkError, match="more than one color"):
        _move(image, [30, 50], [-10, -10])
    after, _, _, change = _move(image, [30, 50], [-10, -10], fill="#141414")
    assert change["fill_chosen"] and np.all(after[28:33, 50:54] == PUPIL)
    with pytest.raises(art.ArtworkError, match="its own color"):
        _move(image, [30, 50], [-10, -10], fill="#FFFFFF")


def test_bounds_and_frame_are_respected():
    image = _eye()
    with pytest.raises(art.ArtworkError, match="leave the artwork"):
        _move(image, [15, 15], [-20, 0])
    with pytest.raises(art.ArtworkError, match="not moved"):
        _move(image, [15, 15], [0, 0])
    framed = image.copy()
    framed[:, :3] = (255, 0, 255)
    with pytest.raises(art.ArtworkError, match="frame padding"):
        _move(framed, [15, 15], [0, -12], frame=FRAME)


def _blobs(seed: int = 3, size: int = 160) -> np.ndarray:
    """Many irregular flat-color regions (5 colors) and a frame border."""

    rng = np.random.default_rng(seed)
    palette = np.array([[250, 250, 250], [20, 20, 20], [240, 140, 40], [90, 200, 170], [200, 60, 60]], np.uint8)
    small = rng.integers(0, len(palette), (size // 8, size // 8))
    image = palette[np.kron(small, np.ones((8, 8), int))]
    noise = rng.random((size, size)) < 0.03
    image[noise] = palette[rng.integers(0, len(palette), int(noise.sum()))]
    image[:2] = image[-2:] = image[:, :2] = image[:, -2:] = (255, 0, 255)
    return image


def test_region_index_selects_exactly_what_select_region_selects():
    image = _blobs()
    index = art.RegionIndex(image, FRAME)
    rng = np.random.default_rng(7)
    cases = [([int(r), int(c)], None) for r, c in rng.integers(0, 160, (150, 2))]
    for _ in range(80):
        r, c = (int(v) for v in rng.integers(0, 160, 2))
        h, w = (int(v) for v in rng.integers(2, 60, 2))
        cases.append(([r, c], [r - int(rng.integers(0, h)), c - int(rng.integers(0, w)), r + h, c + w]))
    for at, box in cases:
        try:
            mask, info = art.select_region(image, FRAME, at, box, MPP)
        except art.ArtworkError as error:
            with pytest.raises(art.ArtworkError, match=str(error)[:30]):
                index.select(at, box, MPP)
            continue
        crop, bbox, got = index.select(at, box, MPP)
        full = np.zeros(mask.shape, bool)
        full[bbox[0]:bbox[2], bbox[1]:bbox[3]] = crop
        assert np.array_equal(full, mask) and got == info, (at, box)
        assert index.fill_options(crop, bbox) == art.move_fill_options(image, FRAME, mask)
        assert index.runs(crop, bbox) == art.region_runs(mask)


def test_move_selection_follows_edits_undo_and_redo(app):  # noqa: F811 - pytest fixture
    client, workspace, _ = app
    name = _import(client, "&plan=0")
    base = f"/api/projects/{name}/artwork"
    porthole = [352, 210]
    first = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})
    assert first["images"] == {} and first["selection"]["regions"] == 1 and first["fill"]["auto"]  # no image is made
    again = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})  # from the cached index
    assert again == first
    boxed = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole, "box_px": [340, 200, 353, 230]})
    assert boxed["selection"]["limited_by_box"] and boxed["selection"]["pixels"] < first["selection"]["pixels"]

    client.ok("POST", f"{base}/session/add", {"op": {"op": "move_region", "at_px": porthole, "offset_px": [6, 14]}})
    moved = [porthole[0] + 6, porthole[1] + 14]
    there = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": moved})  # a new index after the edit
    assert there["selection"]["pixels"] == first["selection"]["pixels"] and there["selection"]["color"] == first["selection"]["color"]
    assert there["region"]["bbox_px"] == [b + d for b, d in zip(first["region"]["bbox_px"], [6, 14, 6, 14])]
    assert there["region"]["runs"] == first["region"]["runs"]  # the same shape
    left = client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole})
    assert left["selection"]["color"] == first["fill"]["auto"]  # the place it left has the surrounding color

    client.ok("POST", f"{base}/session/undo", {})
    assert client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": porthole}) == first  # the earlier index
    client.ok("POST", f"{base}/session/redo", {})
    assert client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": moved})["selection"]["color"] == first["selection"]["color"]
    client.ok("POST", f"{base}/session/save", {})
    assert client.ok("POST", f"{base}/preview", {"op": "move_region", "at_px": moved})["region"] == there["region"]
    assert client.ok("POST", f"{base}/verify", {})["replay_identical"]
