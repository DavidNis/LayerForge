"""Perimeter band shown in the UI (import note, rim tooltip and rim width limit) comes from the planner's
grid for the sheet in question, never a fixed 12.5 mm (true only for a 225 mm sheet).

The server reports ``StackGrid`` geometry (``/api/sheet-geometry`` for a size typed on the import form,
``state.geometry`` for the project's current sheet, ``draft.geometry`` for the reviewed sheets); the
browser test checks the texts themselves.  The projects use the project-owned sailboat fixture.
"""

from __future__ import annotations

import json
import math
import subprocess

import pytest

from layerforge_l1.core.model import StackGrid, load_stack
from test_l4_app import SAILBOAT, start


@pytest.fixture()
def app(tmp_path):
    server, client = start(tmp_path / "workspace")
    yield client, tmp_path / "workspace"
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("width,scale,height", [
    (225, 2, None), (200, 1, None), (120, 2, None), (400, 4, None), (200, 2, 150), (150, 1, 250),
])
def test_sheet_geometry_endpoint_is_the_planner_grid(app, width, scale, height) -> None:
    client, _ = app
    query = f"outer_mm={width}&scale={scale}" + (f"&height_mm={height}" if height else "")
    geom = client.ok("GET", f"/api/sheet-geometry?{query}")
    grid = StackGrid.for_planner(width, scale, height)
    assert geom["perimeter_band_mm"] == pytest.approx(grid.perimeter_band_mm, abs=1e-3)
    assert geom["sheet_mm"] == pytest.approx(list(grid.outer_mm), abs=1e-3)
    assert geom["artwork_mm"] == pytest.approx([grid.artwork_mm, grid.artwork_height_mm], abs=1e-3)
    if (width, height) != (225, None):
        assert geom["perimeter_band_mm"] != pytest.approx(12.5)  # 12.5 mm belongs to the 225 mm sheet only


def test_sheet_geometry_endpoint_refuses_unusable_sizes(app) -> None:
    client, _ = app
    for query in ("outer_mm=0&scale=2", "outer_mm=abc&scale=2", "outer_mm=225&scale=3", "outer_mm=-5&scale=1"):
        status, error = client.call("GET", f"/api/sheet-geometry?{query}")
        assert status == 400, (query, error)


@pytest.mark.parametrize("size", [120, 200])
def test_project_and_reviewed_sheets_report_their_band_and_rims_obey_it(app, size) -> None:
    client, workspace = app
    name = client.ok("POST", f"/api/projects?filename=sailboat_512.png&scale=1&outer_mm={size}",
                     raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    expected = StackGrid.for_planner(float(size), 1).perimeter_band_mm
    state = client.state(name)
    assert state["geometry"]["perimeter_band_mm"] == pytest.approx(expected, abs=1e-3)
    assert "draft" not in state                                   # no review yet: the rim panel is not shown
    client.run(name, "review", {"candidate": state["proposal"]["selected"]})
    draft = client.state(name)["draft"]
    band = draft["geometry"]["perimeter_band_mm"]
    assert band == pytest.approx(load_stack(workspace / name / "review").grid.perimeter_band_mm, abs=1e-3)
    assert band == pytest.approx(expected, abs=1e-3)
    # The limit shown is the limit the server enforces: the full band is accepted, wider is refused.
    sheet = draft["sheets"][0]["id"]
    height = max(s["thickness_mm"] for s in draft["sheets"]) + 0.8
    failed = client.run(name, "edit", {"op": {"op": "rim", "sheet": sheet, "enabled": True,
                                              "width_mm": round(band + 0.5, 3), "total_height_mm": height}}, expect="failed")
    assert "rim width" in failed["error"]["message"], failed["error"]
    limit = math.floor(band * 100 + 1e-9) / 100                  # the UI's width limit (rounded down)
    client.run(name, "edit", {"op": {"op": "rim", "sheet": sheet, "enabled": True, "width_mm": limit,
                                     "total_height_mm": height}})
    assert client.state(name)["draft"]["sheets"][0]["rim"]["width_mm"] == pytest.approx(limit)


def test_browser_import_note_and_rim_tip_show_the_real_band(app) -> None:
    from test_l4_app import BROWSERS, ROOT, _node_ok

    client, workspace = app
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=200", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_band.mjs"), client.base + "/", str(browser), name],
                         capture_output=True, text=True, encoding="utf-8", timeout=600)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    r = json.loads(lines[-1])
    assert r["ok"], r.get("error", "") + "\n" + run.stderr[-3000:]
    assert r["console_errors"] == []
    band = lambda w, s=2: f"{+round(StackGrid.for_planner(float(w), s).perimeter_band_mm, 2):g} mm border"
    assert band(225) in r["import_default"]                     # the default 225 mm sheet: 12.5 mm
    assert band(300) in r["import_300"] and "12.5" not in r["import_300"]
    assert band(120) in r["import_120"]
    assert band(120, 4) in r["import_120_scale4"]
    assert "follows the sheet size" in r["import_invalid"] and " mm border" not in r["import_invalid"]  # generic
    assert r["outer_after_rerender"] == "300" and band(300) in r["import_after_rerender"]  # kept across a re-render
    form = r["import_form"]  # UX stage 4: sheet size visible, the rest folded; one label for the action
    assert form["size_visible"] is True and form["scale_visible"] is False and form["advanced_open"] is False
    assert form["label"] == "Import and plan layers" == r["label_after_toggle_back"]
    # Rim tooltip and width limit: this 200 mm project's reviewed sheets.
    real = load_stack(workspace / name / "review").grid.perimeter_band_mm
    shown = f"{+round(real, 2):g}"
    assert f"shared {shown} mm perimeter band" in r["rim_tip"] and "12.5" not in r["rim_tip"]
    limit = f"{math.floor(real * 100 + 1e-9) / 100:g}"
    assert r["rim_max"] == limit and f"up to {limit} mm wide" in r["rim_tip"]
    assert f"This layer: {limit} mm of it" in r["rim_tip_after_rim"]  # follows the rim setting (accepted at the limit)
