"""User-configurable physical thresholds (D-V3-058): minimum material width and minimum cutout width.

Project-owned synthetic images only.  Planning effect: a red field with a thin white ring and a spoke to
the edge, 3 px (1.17 mm) wide at scale 1.  At the default 1.2 mm the white feature cannot carry itself, so
it is shown through cutouts of a red front sheet; at 0.8 mm it can be the front sheet.  Cutout effect: a
0.59 mm slot (3 px at scale 2) counts as narrow under the default 0.8 mm cutout width, not under 0.5 mm.
"""

from __future__ import annotations

import io
import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from layerforge_l1.core import widening
from layerforge_l1.core.intake import DETAIL_WIDTH_NOTES, IntakeConfig, detail_width_notes
from layerforge_l1.core.model import Sheet, SheetStack, StackError, StackGrid, load_stack, save_stack
from layerforge_l1.core.planning import PlanningConfig, plan_stack
from layerforge_l1.core.validation import minimum_width_mm, narrow_openings, validate_stack
from layerforge_l1.geometry_thresholds import (DEFAULT_THRESHOLDS, ThresholdError, Thresholds, check,
                                               optimization_config, warnings)
from layerforge_l1.layer_optimization import DEFAULT_OPTIMIZATION_CONFIG
from layerforge_l1.reveal_planner import RevealPlanner

sys.path.insert(0, str(Path(__file__).resolve().parent))

RED, WHITE = (200, 40, 40), (245, 245, 240)


def ring_image(width: int = 3) -> np.ndarray:
    image = np.full((512, 512, 3), RED, np.uint8)
    yy, xx = np.mgrid[:512, :512]
    r = np.hypot(yy - 256, xx - 256)
    image[(r >= 60) & (r < 60 + width)] = WHITE  # thin closed ring
    image[250:250 + width, 316:] = WHITE  # thin spoke from the ring to the edge of the artwork
    return image


@pytest.fixture(scope="module")
def plans():
    out = {}
    for material in (1.2, 0.8):
        config = PlanningConfig(outer_sheet_mm=225, scale=1, material_width_mm=material, refine_deferred=False)
        out[material] = plan_stack(ring_image(), config)
    return out


def _white_on_front(stack: SheetStack) -> int:
    front = stack.sheets[-1]
    return int(front.visible.sum()) if front.color == "#F5F5F0" else 0


# -- values ---------------------------------------------------------------------------------------------
def test_defaults_are_the_approved_values_and_old_data_reads_as_defaults():
    assert DEFAULT_THRESHOLDS.to_json() == {"material_width_mm": 1.2, "cutout_width_mm": 0.8}
    assert optimization_config(1.2) is DEFAULT_OPTIMIZATION_CONFIG  # unchanged object: identical keys and reports
    assert Thresholds.from_json(None) == Thresholds.from_json({}) == DEFAULT_THRESHOLDS
    assert Thresholds(1.2000000001, 0.8).normalized().is_default
    custom = optimization_config(0.8)
    assert custom.nominal_connection_width_mm + custom.vectorization_safety_mm + custom.cad_conversion_safety_mm == 0.8


def test_values_below_the_defaults_are_accepted_with_warnings_only_unrepresentable_ones_refused():
    mpp = StackGrid.for_planner(225, 2).mm_per_pixel  # 0.195 mm
    low = Thresholds(0.8, 0.5)
    check(low, mpp)  # no clamping, no error
    assert low.material_width_mm == 0.8 and low.cutout_width_mm == 0.5
    text = " ".join(warnings(low, mpp))
    assert "fragile" in text and "close up" in text
    check(Thresholds(0.4, 0.4), mpp)  # two pixels: still testable
    with pytest.raises(ThresholdError, match="smallest width"):
        check(Thresholds(0.3, 0.8), mpp)  # one and a half pixels: the kernel would test nothing
    with pytest.raises(ThresholdError):
        Thresholds.from_json({"material_width_mm": -1})
    with pytest.raises(StackError, match="smallest width"):  # the planner refuses it too
        plan_stack(ring_image(), PlanningConfig(outer_sheet_mm=225, scale=1, cutout_width_mm=0.5))
    assert not warnings(DEFAULT_THRESHOLDS, mpp)


# -- planning and validation ---------------------------------------------------------------------------
def test_a_narrower_material_width_genuinely_changes_the_plan(plans):
    (default, default_report), (narrow, narrow_report) = plans[1.2], plans[0.8]
    assert validate_stack(default)["status"] == "PASS" and validate_stack(narrow)["status"] == "PASS"
    assert _white_on_front(default) == 0  # 1.17 mm white cannot be its own sheet at 1.2 mm
    # At 0.8 mm it can: the front sheet is white (measured 640 of 1751 px; the rest of the curved ring is
    # deferred by the 3.9 mm planner cells, not by the width).
    assert _white_on_front(narrow) > 0.3 * (ring_image() == WHITE).all(axis=2).sum()
    assert narrow.thresholds.material_width_mm == 0.8 and narrow.thresholds.cutout_width_mm == 0.8
    assert narrow_report["planning_config"]["material_width_mm"] == 0.8
    assert narrow_report["reveal_config"]["material_width_mm"] == 0.8
    assert "material_width_mm" not in default_report["planning_config"]  # default reports unchanged
    planner = RevealPlanner(np.zeros((512, 512), np.int32), PlanningConfig(scale=1, material_width_mm=0.8).reveal_config(None))
    assert planner.width_parameters["enforced_connection_width_mm"] == 0.8


def _neck_stack(thresholds: Thresholds) -> SheetStack:
    """One sheet: the perimeter band and a 12 mm disk hanging on a 3 px (1.17 mm at scale 1) neck."""

    grid = StackGrid.for_planner(225.0, 1)
    retained = grid.perimeter_mask()
    yy, xx = np.mgrid[:grid.shape[0], :grid.shape[1]]
    retained |= np.hypot(yy - 288, xx - 288) <= 15
    retained[287:290, 288:grid.shape[1] - 32] = True
    return SheetStack("neck", grid, [Sheet("only", "#C82828", retained, retained & ~grid.perimeter_mask(), 1.6)],
                      thresholds=thresholds)


def test_validation_uses_the_stack_values_not_the_defaults(plans):
    narrow = plans[0.8][0]
    assert minimum_width_mm(narrow) == 0.8 and minimum_width_mm() == 1.2
    # The disk's structural core is cut off by the 1.17 mm neck under 1.2 mm, not under 0.8 mm.
    strict, relaxed = validate_stack(_neck_stack(DEFAULT_THRESHOLDS)), validate_stack(_neck_stack(Thresholds(0.8, 0.8)))
    assert strict["status"] == "FAIL" and strict["sheets"][0]["width_status"] == "CONFLICT_REQUIRES_USER_DECISION"
    assert strict["sheets"][0]["orphan_structural_cores"] == 1 and strict["sheets"][0]["enforced_width_mm"] == 1.2
    assert relaxed["status"] == "PASS" and relaxed["sheets"][0]["enforced_width_mm"] == 0.8
    # The planned 0.8 mm sheets judged at 1.2 mm: the thin white front sheet is reported as thin there.
    as_default = validate_stack(replace(narrow, thresholds=DEFAULT_THRESHOLDS))["sheets"][-1]
    as_planned = validate_stack(narrow)["sheets"][-1]
    assert as_default["thin_decorative_warnings"] > as_planned["thin_decorative_warnings"] == 0


def test_the_settings_are_independent(plans):
    base = PlanningConfig(outer_sheet_mm=225, scale=1, refine_deferred=False)
    cutout_only = plan_stack(ring_image(), replace(base, cutout_width_mm=1.0))[0]
    default = plans[1.2][0]
    assert cutout_only.thresholds == Thresholds(1.2, 1.0)  # material width untouched
    assert [s.color for s in cutout_only.sheets] == [s.color for s in default.sheets]
    assert all(np.array_equal(a.retained, b.retained) for a, b in zip(cutout_only.sheets, default.sheets))
    narrow = plans[0.8][0]
    assert narrow.thresholds.cutout_width_mm == 0.8  # cutout width untouched by the material width


def test_default_settings_plan_exactly_as_before(plans):
    stack, report = plans[1.2]
    explicit, explicit_report = plan_stack(ring_image(), PlanningConfig(outer_sheet_mm=225, scale=1, refine_deferred=False,
                                                                        material_width_mm=1.2, cutout_width_mm=0.8))
    assert stack.thresholds.is_default and explicit.thresholds.is_default
    assert all(np.array_equal(a.retained, b.retained) for a, b in zip(stack.sheets, explicit.sheets))
    drop = lambda r: {k: v for k, v in r.items() if "seconds" not in k}  # noqa: E731
    assert drop(report) == drop(explicit_report)


# -- cutout width ----------------------------------------------------------------------------------------
def _slot_stack(thresholds: Thresholds = DEFAULT_THRESHOLDS) -> SheetStack:
    """A back sheet with a 3 px (0.59 mm) slot, hidden behind a solid front sheet."""

    grid = StackGrid.for_planner(225.0, 2)
    back = np.ones(grid.shape, bool)
    back[400:700, 500:503] = False
    front = np.ones(grid.shape, bool)
    sheets = [Sheet("back", "#C82828", back, np.zeros(grid.shape, bool), 1.6),
              Sheet("front", "#F5F5F0", front, front.copy(), 1.6)]
    return SheetStack("slot", grid, sheets, thresholds=thresholds)


def test_a_narrower_cutout_width_changes_detection_and_widening():
    default, fine = _slot_stack(), _slot_stack(Thresholds(1.2, 0.5))
    mpp = default.grid.mm_per_pixel
    assert narrow_openings(default.sheets[0].retained, mpp, 0.8) == 1
    assert narrow_openings(default.sheets[0].retained, mpp, 0.5) == 0
    rows = {s.thresholds.cutout_width_mm: validate_stack(s)["sheets"][0] for s in (default, fine)}
    assert rows[0.8]["narrow_openings_under_0_8mm"] == 1 and "narrow_opening_threshold_mm" not in rows[0.8]
    assert rows[0.5]["narrow_openings_under_0_8mm"] == 0 and rows[0.5]["narrow_opening_threshold_mm"] == 0.5
    config = widening.WideningConfig()  # no value of its own: the stack's cutout width
    assert widening.opening_width_mm(default, config) == 0.8 and widening.opening_width_mm(fine, config) == 0.5
    outside = default.grid.perimeter_mask()
    found = {}
    for stack in (default, fine):
        add, _ = widening.candidate_pixels(stack, 0, stack.composite_sheet_index(), config, outside)
        found[stack.thresholds.cutout_width_mm] = int(add.sum())
    # Under 0.8 mm the whole 0.59 mm slot is narrow and grows; under 0.5 mm only its two square ends
    # (corner pixels the 3 px disk cannot reach) remain candidates (measured 1220 vs 56 px).
    assert found[0.8] > 10 * found[0.5]


def test_intake_and_the_default_geometry_check_use_the_project_values():
    assert detail_width_notes(IntakeConfig()) == DETAIL_WIDTH_NOTES
    notes = dict(detail_width_notes(IntakeConfig(material_width_mm=0.9, cutout_width_mm=0.6)))
    assert notes[0.6].startswith("narrower than the 0.6 mm minimum opening") and 0.9 in notes and 1.2 not in notes
    from layerforge_l1.app.workspace import project_process
    from layerforge_l1.core.printkit import PrintProcess

    assert project_process(DEFAULT_THRESHOLDS) == PrintProcess()
    assert project_process(Thresholds(1.2, 0.6)).min_opening_mm == 0.6
    assert project_process(Thresholds(1.2, 1.0)).min_opening_mm == 1.0
    assert project_process(Thresholds(1.2, 0.3)).min_opening_mm == 0.4  # the nozzle: narrower is unsupported anyway
    assert "0.4 mm nozzle" in project_process(Thresholds(1.2, 0.3)).source


def test_a_cutout_width_below_the_nozzle_is_still_applied_and_the_tested_widths_are_the_real_kernels():
    """0.25 mm < the 0.4 mm nozzle at scale 4: the opening count and widening use 0.25 mm, not the nozzle;
    the nozzle is a separate warning; the tested widths shown are the kernels the tests actually build."""

    import math

    from layerforge_l1.connectivity_repair import _width_parameters
    from layerforge_l1.geometry_thresholds import describe, effective_mm, widening_mm

    grid = StackGrid.for_planner(225.0, 4)
    mpp = grid.mm_per_pixel
    sub = Thresholds(1.2, 0.25)  # 0.3 would be tested as 0.488 mm here, like 0.4 (both a 5 px kernel)
    check(sub, mpp)  # representable at scale 4 (smallest 0.195 mm)
    back = np.ones(grid.shape, bool)
    back[400:700, 500:504] = False  # a 4 px (0.39 mm) slot: wider than 0.25 mm, narrower than the nozzle
    assert narrow_openings(back, mpp, 0.25) == 0 and narrow_openings(back, mpp, 0.4) == 1
    front = np.ones(grid.shape, bool)
    widened = {}
    for t, count in ((sub, 0), (Thresholds(1.2, 0.4), 1)):
        stack = SheetStack("slot", grid, [Sheet("back", "#C82828", back.copy(), np.zeros(grid.shape, bool), 1.6),
                                          Sheet("front", "#F5F5F0", front, front.copy(), 1.6)], thresholds=t)
        assert validate_stack(stack)["sheets"][0]["narrow_openings_under_0_8mm"] == count
        add, _ = widening.candidate_pixels(stack, 0, stack.composite_sheet_index(), widening.WideningConfig(),
                                           grid.perimeter_mask())
        widened[t.cutout_width_mm] = int(add.sum())
    assert widened[0.4] > 10 * widened[0.25]  # the slot is widened under 0.4 mm; at 0.25 mm only its corners
    view = describe(sub, mpp)
    assert any("nozzle" in w and "0.25 mm" in w for w in view["warnings"])
    assert view["tested"] == {"material_width_mm": effective_mm(1.2, mpp), "cutout_width_mm": effective_mm(0.25, mpp),
                              "widening_cutout_mm": widening_mm(0.25, mpp)}
    assert describe(Thresholds(1.2, 0.3), mpp)["tested"]["cutout_width_mm"] == 0.488  # shown, not hidden
    for scale in (1, 2, 4):
        g = StackGrid.for_planner(225.0, scale)
        for m in (0.8, 1.0, 1.2, 1.5):
            px = _width_parameters(g.poc_config(), optimization_config(m))["morphology_kernel_size_pixels"]
            assert effective_mm(m, g.mm_per_pixel) == round(px * g.mm_per_pixel, 3)
        for c in (0.5, 0.65, 0.8, 1.0):
            size = math.ceil(c / g.mm_per_pixel - 1e-9)
            assert effective_mm(c, g.mm_per_pixel) == round((size + 1 - size % 2) * g.mm_per_pixel, 3)
            assert widening_mm(c, g.mm_per_pixel) == round((int(round(c / g.mm_per_pixel)) | 1) * g.mm_per_pixel, 3)
        assert effective_mm(0.8, g.mm_per_pixel) == widening_mm(0.8, g.mm_per_pixel)  # the default: one width


# -- persistence -----------------------------------------------------------------------------------------
def test_custom_values_survive_save_and_reload_defaults_are_not_written(tmp_path, plans):
    narrow = plans[0.8][0]
    save_stack(narrow, tmp_path / "custom")
    manifest = json.loads((tmp_path / "custom" / "sheet_stack.json").read_text(encoding="utf-8"))
    assert manifest["physical_thresholds"] == {"material_width_mm": 0.8, "cutout_width_mm": 0.8}
    assert load_stack(tmp_path / "custom").thresholds == narrow.thresholds
    save_stack(plans[1.2][0], tmp_path / "default")
    manifest = json.loads((tmp_path / "default" / "sheet_stack.json").read_text(encoding="utf-8"))
    assert "physical_thresholds" not in manifest  # written as before D-V3-058
    assert load_stack(tmp_path / "default").thresholds.is_default


# -- the app: project settings, staleness, re-plan -----------------------------------------------------------
def _png(image: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(image).save(buffer, "PNG")
    return buffer.getvalue()


def test_project_settings_persist_and_changing_them_marks_the_plan_stale(tmp_path):
    from test_l4_app import start

    server, client = start(tmp_path / "workspace")
    try:
        created = client.ok("POST", "/api/projects?filename=ring.png&scale=1&name=ring&material_width_mm=0.8",
                            raw=_png(ring_image()))
        name = created["project"]
        assert client.wait(created["job"])["status"] == "done"
        state = client.state(name)
        t = state["thresholds"]
        assert (t["material_width_mm"], t["cutout_width_mm"], t["stale"]) == (0.8, 0.8, False)
        assert t["planned"] == {"material_width_mm": 0.8, "cutout_width_mm": 0.8}
        candidate = state["proposal"]["selected"]
        stack = load_stack(tmp_path / "workspace" / name / "proposal" / "candidates" / candidate / "stack")
        assert stack.thresholds == Thresholds(0.8, 0.8)

        # Change only the cutout width: saved, the material width is kept, the plan is stale.
        t = client.ok("POST", f"/api/projects/{name}/settings/thresholds", {"cutout_width_mm": 1.0})
        assert (t["material_width_mm"], t["cutout_width_mm"], t["stale"]) == (0.8, 1.0, True)
        server2, client2 = start(tmp_path / "workspace")  # reopened: restored from the project record
        try:
            again = client2.state(name)["thresholds"]
            assert (again["material_width_mm"], again["cutout_width_mm"], again["stale"]) == (0.8, 1.0, True)
        finally:
            server2.shutdown()
            server2.server_close()
        status, error = client.call("POST", f"/api/projects/{name}/review", {"candidate": candidate})
        assert status == 400 and "planned with a minimum material width of 0.8 mm" in error["error"]["message"]
        assert client.call("POST", f"/api/projects/{name}/kits", {})[0] == 400
        status, error = client.call("POST", f"/api/projects/{name}/settings/thresholds", {"material_width_mm": 0.3})
        assert status == 400 and "smallest width" in error["error"]["message"]

        # Plan again: the new values are used and the plan is current.
        job = client.ok("POST", f"/api/projects/{name}/artwork/replan", {})["job"]
        assert client.wait(job)["status"] == "done"
        state = client.state(name)
        assert state["thresholds"]["stale"] is False
        assert state["thresholds"]["planned"] == {"material_width_mm": 0.8, "cutout_width_mm": 1.0}
        stack = load_stack(tmp_path / "workspace" / name / "proposal" / "candidates" / state["proposal"]["selected"] / "stack")
        assert stack.thresholds == Thresholds(0.8, 1.0)
        assert client.wait(client.ok("POST", f"/api/projects/{name}/review",
                                     {"candidate": state["proposal"]["selected"]})["job"])["status"] == "done"

        # Reset to defaults: the stored keys go away (old-format record) and the plan is stale again.
        t = client.ok("POST", f"/api/projects/{name}/settings/thresholds", {"reset": True})
        assert t["is_default"] and t["stale"]
        record = json.loads((tmp_path / "workspace" / name / "project.json").read_text(encoding="utf-8"))
        assert "material_width_mm" not in record["proposal_settings"] and "cutout_width_mm" not in record["proposal_settings"]
        assert client.call("POST", f"/api/projects/{name}/plan/accept", {})[0] == 400
    finally:
        server.shutdown()
        server.server_close()


def test_a_threshold_replan_keeps_the_planned_artwork_edits(tmp_path):
    """Sheets planned from recolored artwork, then only the limits change: planning again uses the same
    edited artwork (recolor kept, its log moved with the new proposal) with the new limits."""

    from layerforge_l1.core.model import file_sha256
    from test_artwork_recolor import _recolor
    from test_l4_app import start

    server, client = start(tmp_path / "workspace")
    try:
        created = client.ok("POST", "/api/projects?filename=ring.png&scale=1&name=edited", raw=_png(ring_image()))
        name = created["project"]
        assert client.wait(created["job"])["status"] == "done"
        _recolor(client, name, [256, 256], "#2050C0")  # the inner disk
        assert client.wait(client.ok("POST", f"/api/projects/{name}/artwork/replan", {})["job"])["status"] == "done"
        project = tmp_path / "workspace" / name
        target_sha = file_sha256(project / "proposal" / "intake" / "target.png")
        assert client.state(name)["proposal"]["artwork_edits"]["region_recolors"] == 1
        status, error = client.call("POST", f"/api/projects/{name}/artwork/replan", {})
        assert status == 400 and "nothing to re-plan" in error["error"]["message"]  # unchanged limits

        assert client.ok("POST", f"/api/projects/{name}/settings/thresholds", {"material_width_mm": 0.8})["stale"]
        assert client.wait(client.ok("POST", f"/api/projects/{name}/artwork/replan", {})["job"])["status"] == "done"
        state = client.state(name)
        assert state["thresholds"]["stale"] is False and state["thresholds"]["planned"]["material_width_mm"] == 0.8
        assert state["proposal"]["artwork_edits"]["region_recolors"] == 1
        assert (project / "proposal" / "artwork_edits" / "edits.json").is_file()
        assert file_sha256(project / "proposal" / "intake" / "target.png") == target_sha  # the same edited artwork
        assert "#2050C0" in state["proposal"]["palette"]
    finally:
        server.shutdown()
        server.server_close()


def test_an_old_project_record_without_thresholds_uses_the_defaults(tmp_path):
    from layerforge_l1.app.workspace import Workspace

    record = {"proposal_settings": {"scale": 2, "outer_mm": 225.0, "thickness_mm": 1.6, "max_colors": 12}}
    assert Workspace.thresholds(record) == DEFAULT_THRESHOLDS
    assert Workspace.intake_config(record) == IntakeConfig(max_colors=12)
