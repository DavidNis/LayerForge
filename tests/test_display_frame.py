"""Optional display frame (D-V3-059): sizing from the layers, checks, CAD export with read-back,
collision checks, and the app flow (plan, 3D preview, print kit with frame).

The core tests use a synthetic stack summary (no planning); the app test plans the project-owned
sailboat fixture at scale 1 through the real HTTP server, like ``test_l4_app``.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from types import SimpleNamespace

from layerforge_l1.core.display_frame import (
    BEZEL_FRACTION,
    FrameConfig,
    FrameError,
    _collisions,
    _transform,
    auto_bezels,
    build_frame_solids,
    export_frame,
    plan_frame,
    stack_summary,
)
from layerforge_l1.core.model import StackGrid, load_stack
from layerforge_l1.core.printkit import PrintProcess
from test_l4_app import SAILBOAT, start


def summary(count: int = 7, thickness: float = 1.4, size: float = 225.0, band: float = 12.5,
            height: float | None = None) -> dict:
    h = size if height is None else height
    return {"name": "synthetic", "sheet_mm": [size, h], "artwork_mm": [band, band, size - 2 * band, h - 2 * band],
            "sheets": [{"name": f"layer_{i:02d}_336699", "color": "#336699", "thickness_mm": thickness,
                        "stack_height_mm": thickness} for i in range(count)]}


def check(plan: dict, key: str) -> dict:
    return next(r for r in plan["checks"] if r["id"] == key)


# -- sizing ----------------------------------------------------------------------------------------
def test_cavity_depth_is_the_layers_plus_spacing_plus_clearance() -> None:
    plan = plan_frame(summary(7, 1.4), FrameConfig())
    assert plan["stack_mm"] == pytest.approx(9.8)                     # seven 1.4 mm layers
    assert plan["cavity_mm"]["depth"] == pytest.approx(9.8 + 0.6)     # + default depth clearance
    spaced = plan_frame(summary(7, 1.4), FrameConfig(layer_spacing_mm=0.5, depth_clearance_mm=1.0))
    assert spaced["cavity_mm"]["depth"] == pytest.approx(9.8 + 6 * 0.5 + 1.0)
    c = FrameConfig()
    assert plan["frame_mm"][2] == pytest.approx(c.back_thickness_mm + 10.4 + c.front_thickness_mm)
    assert plan["status"] == "PASS"
    # Layers are placed back to front with the clearance split front and back.
    z = [p["z0_mm"] for p in plan["placements"]]
    assert z[0] == pytest.approx(plan["cavity_mm"]["z_back"] + 0.3)
    assert plan["placements"][-1]["z1_mm"] == pytest.approx(plan["cavity_mm"]["z_front"] - 0.3)
    assert all(b - a == pytest.approx(1.4) for a, b in zip(z, z[1:]))


def test_frame_follows_layer_count_and_thickness_and_keeps_the_aperture() -> None:
    base = plan_frame(summary(7, 1.4), FrameConfig())
    more = plan_frame(summary(9, 1.4), FrameConfig())
    thick = plan_frame(summary(7, 1.6), FrameConfig())
    assert more["frame_mm"][2] == pytest.approx(base["frame_mm"][2] + 2 * 1.4)
    assert thick["frame_mm"][2] == pytest.approx(base["frame_mm"][2] + 7 * 0.2)
    art = summary()["artwork_mm"][2:]
    for plan in (base, more, thick):
        assert plan["aperture_mm"][2:] == art                          # the visible artwork window
        assert plan["frame_mm"][:2] == base["frame_mm"][:2]
    # The cavity is the shared outer sheet plus clearance; the sheet's artwork sits behind the window.
    cav = base["cavity_mm"]
    band = summary()["artwork_mm"][0]
    assert cav["width"] == pytest.approx(summary()["sheet_mm"][0] + 2 * 0.4)
    assert base["placements"][0]["x0_mm"] + band == pytest.approx(base["aperture_mm"][0])
    assert base["placements"][0]["y0_mm"] + band == pytest.approx(base["aperture_mm"][1])
    # A requested depth larger than needed keeps the cavity and thickens the back.
    deep = plan_frame(summary(7, 1.4), FrameConfig(depth_mm=30))
    assert deep["frame_mm"][2] == 30 and deep["cavity_mm"]["depth"] == pytest.approx(10.4)


def grid_stack(width: float, height: float | None = None, count: int = 6, thickness: float = 1.6):
    """A stack with a real planner grid (``StackGrid.for_planner``) of the given sheet size; no planning."""

    grid = StackGrid.for_planner(width, 1, height)
    sheets = [SimpleNamespace(color="#336699", thickness_mm=thickness, stack_height_mm=thickness) for _ in range(count)]
    return SimpleNamespace(name="grid", grid=grid, sheets=sheets,
                           export_names=lambda: [f"layer_{i:02d}_336699" for i in range(count)])


# Square and rectangular sheets, portrait and landscape, small to large: no size is special.
SIZES = [(120.0, None), (180.0, None), (225.0, None), (300.0, None), (400.0, None),
         (200.0, 150.0), (150.0, 250.0), (300.0, 120.0), (160.0, 320.0)]


@pytest.mark.parametrize("width,height", SIZES)
def test_window_cavity_and_bezels_follow_the_projects_real_grid(width, height) -> None:
    stack = grid_stack(width, height)
    grid = stack.grid
    s = stack_summary(stack)
    # The summary is the grid's own geometry: outer sheet, artwork aperture, band on all four sides.
    assert s["sheet_mm"] == list(grid.outer_mm)
    x0, y0, aw, ah = s["artwork_mm"]
    assert (aw, ah) == (pytest.approx(grid.artwork_mm), pytest.approx(grid.artwork_height_mm))
    assert x0 + aw + x0 == pytest.approx(grid.outer_mm[0]) and y0 + ah + y0 == pytest.approx(grid.outer_mm[1])
    c = FrameConfig()
    plan = plan_frame(s, c, PrintProcess(bed_x_mm=1000, bed_y_mm=1000, max_z_mm=500))
    assert plan["status"] == "PASS", [r for r in plan["checks"] if r["status"] == "FAIL"]
    assert plan["aperture_mm"][2:] == [pytest.approx(aw, abs=1e-3), pytest.approx(ah, abs=1e-3)]
    assert plan["cavity_mm"]["width"] == pytest.approx(grid.outer_mm[0] + 2 * c.side_clearance_mm, abs=1e-3)
    assert plan["stack_mm"] == pytest.approx(6 * 1.6)
    # Outer size = window + bezels; automatic bezels follow the window and never undercut the structure.
    b = plan["bezel_mm"]
    assert b["side_auto"] and b["bottom_auto"]
    assert plan["frame_mm"][:2] == [pytest.approx(aw + 2 * b["side"], abs=1e-3),
                                    pytest.approx(ah + b["side"] + b["bottom"], abs=1e-3)]
    assert b["side"] >= BEZEL_FRACTION * min(aw, ah) - 1e-9 and b["side"] >= b["structure_min_side"]
    assert b["bottom"] > b["side"]                                    # the wider bottom bezel
    assert plan["walls_mm"]["side"] >= c.min_wall_mm and plan["walls_mm"]["top_corner"] >= c.min_wall_mm
    # The sheet sits centred behind the window: artwork offset inside the sheet = window offset in the frame.
    p0 = plan["placements"][0]
    assert p0["x0_mm"] + x0 == pytest.approx(plan["aperture_mm"][0], abs=1e-3)
    assert p0["y0_mm"] + y0 == pytest.approx(plan["aperture_mm"][1], abs=1e-3)


def test_auto_bezels_keep_the_reference_look_and_user_values_win() -> None:
    # The reference proportions (22 mm sides, 32 mm bottom on a 200 mm window) come from the ratio, not a constant.
    s = stack_summary(grid_stack(225.0))
    assert auto_bezels(s, FrameConfig())["side"] == pytest.approx(22.0)
    assert auto_bezels(s, FrameConfig())["bottom"] == pytest.approx(32.0)
    # A large sheet has a wider perimeter band: the automatic bezel grows so the side walls still hold
    # (a fixed 22 mm bezel would leave no wall beside the side guides on a 400 mm sheet).
    big = stack_summary(grid_stack(400.0))
    assert big["artwork_mm"][0] > 20.0
    roomy = PrintProcess(bed_x_mm=1000, bed_y_mm=1000)
    assert check(plan_frame(big, FrameConfig(border_mm=22.0), roomy), "side_walls")["status"] == "FAIL"
    assert check(plan_frame(big, FrameConfig(), roomy), "side_walls")["status"] == "PASS"
    # The cap plug and the text make the automatic bezels grow; typed values are kept as typed.
    small = stack_summary(grid_stack(120.0))
    base = auto_bezels(small, FrameConfig())
    assert auto_bezels(small, FrameConfig(top_cap=True, cap_plug_mm=12.0))["side"] > base["side"]
    assert auto_bezels(small, FrameConfig(text="Boat", text_size_mm=24.0))["bottom"] > base["bottom"]
    assert plan_frame(small, FrameConfig(top_cap=True, cap_plug_mm=12.0))["status"] == "PASS"
    mine = auto_bezels(small, FrameConfig(border_mm=30.0, bottom_border_mm=31.0))
    assert (mine["side"], mine["bottom"], mine["side_auto"], mine["bottom_auto"]) == (30.0, 31.0, False, False)
    plan = plan_frame(small, FrameConfig(border_mm=30.0))
    assert plan["settings"]["border_mm"] == 30.0 and plan["settings"]["bottom_border_mm"] is None
    assert plan["config"]["bottom_border_mm"] == plan["bezel_mm"]["bottom"]


def test_non_square_artwork_exports_without_collisions(tmp_path) -> None:
    report = export_frame(summary(5, 1.4, size=175.0, height=125.0), FrameConfig(top_cap=True), tmp_path / "frame")
    assert report["status"] == "FRAME_VALID", report["problems"]
    assert report["aperture_mm"][2:] == [150.0, 100.0]
    b = report["bezel_mm"]
    assert report["frame_mm"][:2] == [150.0 + 2 * b["side"], 100.0 + b["side"] + b["bottom"]]
    assert report["collisions"]["pass"]
    assert all(r["volume_mm3"] <= 1e-3 for r in report["collisions"]["rows"])


def test_settings_are_validated() -> None:
    assert FrameConfig.from_dict({"depth_mm": "auto", "top_cap": "true", "border_mm": "24"}) == FrameConfig(
        top_cap=True, border_mm=24.0)
    assert FrameConfig.from_dict({"border_mm": "", "bottom_border_mm": "auto"}) == FrameConfig()
    assert FrameConfig().border_mm is None and FrameConfig().bottom_border_mm is None   # automatic by default
    for values, message in [
        ({"bordr_mm": 20}, "unknown frame settings"),
        ({"border_mm": -1}, "positive"),
        ({"border_mm": "wide"}, "must be a number"),
        ({"text_style": "painted"}, "text_style"),
        ({"text": "x" * 41}, "at most 40"),
        ({"color": "white"}, "color"),
        ({"front_bevel_mm": 5}, "front_bevel_mm must be smaller"),
    ]:
        with pytest.raises(FrameError, match=message):
            FrameConfig.from_dict(values)


@pytest.mark.parametrize("config, process, failing", [
    (FrameConfig(depth_mm=12.0), None, "depth"),
    (FrameConfig(border_mm=14.0), None, "side_walls"),
    (FrameConfig(border_mm=22.0, corner_radius_mm=8.5), None, "top_corner_walls"),
    (FrameConfig(window_bevel_mm=3.0), None, "front_lip"),
    (FrameConfig(border_mm=22.0, top_cap=True, cap_plug_mm=12.0), None, "cap_plug_length"),  # typed bezel
    (FrameConfig(text="A rather long dedication line", text_size_mm=20.0), None, "text_fits_bezel"),
    (FrameConfig(), PrintProcess(bed_x_mm=220.0, bed_y_mm=220.0), "build_volume"),
])
def test_settings_that_do_not_fit_are_reported(config, process, failing) -> None:
    plan = plan_frame(summary(), config, process)
    assert plan["status"] == "FAIL"
    assert check(plan, failing)["status"] == "FAIL"
    with pytest.raises(FrameError, match=failing):
        export_frame(summary(), config, Path("unused"), process)


def test_bed_fit_turned_and_embossed_text_warning() -> None:
    w, h, _ = plan_frame(summary(), FrameConfig())["frame_mm"]
    assert h > w                                   # taller than wide (the wider bottom bezel)
    plan = plan_frame(summary(), FrameConfig(), PrintProcess(bed_x_mm=h + 1, bed_y_mm=w + 1, max_z_mm=200))
    assert check(plan, "build_volume")["status"] == "PASS" and "turned 90" in check(plan, "build_volume")["note"]
    embossed = plan_frame(summary(), FrameConfig(text="Oscar", text_style="embossed"))
    assert check(embossed, "embossed_text_orientation")["status"] == "WARN"
    assert embossed["status"] == "PASS"


# -- CAD ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    out = tmp_path_factory.mktemp("frame") / "frame"
    config = FrameConfig(top_cap=True, text="Oscar")
    return out, export_frame(summary(), config, out)


def test_export_is_valid_reopened_cad_in_print_placement(exported) -> None:
    out, report = exported
    assert report["status"] == "FRAME_VALID", report["problems"]
    assert report["physical"] == "NOT_VERIFIED"
    body, cap = report["parts"]
    for part in (body, cap):
        assert part["step_solids"] == 1 and part["step_valid"]
        assert part["stl_watertight"] and part["stl_components"] == 1
        assert abs(part["stl_vs_step_volume_pct"]) < 0.5
        assert (out / part["file_step"]).is_file() and (out / part["file_stl"]).is_file()
        assert min(part["print_min_mm"]) > -1e-3 and abs(part["print_min_mm"][2]) < 1e-3   # on the bed
    assert body["print_size_mm"] == report["frame_mm"]                  # lies on its front face
    w, h, d = report["frame_mm"]
    solid = w * h * d
    assert 0.1 * solid < body["step_volume_mm3"] < 0.5 * solid          # a hollow frame, not a block
    assert (out / "previews" / "frame_section.png").is_file()
    saved = json.loads((out / "frame_report.json").read_text(encoding="utf-8"))
    assert saved["status"] == "FRAME_VALID"
    kinds = [p["kind"] for p in saved["viewer"]["parts"]]
    assert kinds == ["frame", "cap"] + ["sheet"] * 7
    assert all(p["stl"] is None and p["box_mm"][2] == pytest.approx(1.4) for p in saved["viewer"]["parts"][2:])


def test_no_collisions_in_place_along_the_insertion_path_or_with_the_cap(exported) -> None:
    _, report = exported
    rows = report["collisions"]["rows"]
    assert report["collisions"]["pass"]
    assert len(rows) == 7 + 1 + 1 + 7
    assert any("insertion path" in r["what"] for r in rows)
    assert all(r["volume_mm3"] <= 1e-3 for r in rows)


def test_collision_check_detects_a_layer_that_does_not_fit() -> None:
    plan = plan_frame(summary(), FrameConfig())
    body, _ = build_frame_solids(plan)
    wide = json.loads(json.dumps(plan))
    wide["sheet_mm"][0] += 3.0  # a layer 3 mm wider than the cavity was sized for
    report = _collisions(wide, {"frame_body": body})
    assert not report["pass"] and report["max_mm3"] > 1.0
    thick = json.loads(json.dumps(plan))
    thick["placements"][-1]["z1_mm"] += 1.0  # the front layer pushed into the front lip
    assert not _collisions(thick, {"frame_body": body})["pass"]


def test_embossed_text_is_one_part_and_stands_on_the_front(tmp_path) -> None:
    config = FrameConfig(text="Oscar", text_style="embossed")
    report = export_frame(summary(5, 1.6), config, tmp_path / "frame")
    assert report["status"] == "FRAME_VALID", report["problems"]
    body = report["parts"][0]
    assert body["stl_components"] == 1
    assert body["print_size_mm"][2] == pytest.approx(report["frame_mm"][2] + config.text_depth_mm, abs=1e-3)


@pytest.fixture(scope="module")
def named(tmp_path_factory):
    """The same frame with the name in its own color, engraved and embossed."""

    out = tmp_path_factory.mktemp("named")
    reports = {}
    for style in ("engraved", "embossed"):
        config = FrameConfig(text="Oscar", text_style=style, color="#2E4057", text_color="#D4AF37")
        reports[style] = export_frame(summary(), config, out / style)
    return reports


def test_name_in_its_own_color_is_a_separate_part(named) -> None:
    for style, report in named.items():
        assert report["status"] == "FRAME_VALID", (style, report["problems"])
        body, text = report["parts"]
        assert [body["part"], text["part"]] == ["frame_body", "frame_text"]
        assert text["color"] == "#D4AF37" and "color" not in body
        assert body["step_solids"] == 1 and body["stl_components"] == 1          # the body stays one part
        assert text["step_valid"] and text["stl_watertight"] and text["step_solids"] == 7   # O, s, c, a, r + 2 rules
        assert abs(text["stl_vs_step_volume_pct"]) < 0.5
        assert text["print_size_mm"][2] == pytest.approx(0.6, abs=1e-3)
        assert text["print_min_mm"][2] == pytest.approx(0.0, abs=1e-3)          # on the bed with the body
        rows = [r for r in report["collisions"]["rows"] if r["what"].startswith("name part")]
        assert len(rows) == 1 + 7 and all(r["volume_mm3"] <= 1e-3 for r in rows)  # touches the body only
        colors = {p["name"]: p["color"] for p in report["viewer"]["parts"]}
        assert colors["frame_body"] == "#2E4057" and colors["frame_text"] == "#D4AF37"
        assert any("its own part in #D4AF37" in n for n in report["notes"])


def test_engraved_name_inlay_fills_the_engraving_flush(named) -> None:
    engraved, embossed = named["engraved"], named["embossed"]
    w, h, d = engraved["frame_mm"]
    # Engraved: the body is the full depth and the inlay exactly replaces the material the engraving removed.
    assert engraved["parts"][0]["print_size_mm"] == [w, h, d]
    removed = embossed["parts"][0]["step_volume_mm3"] - engraved["parts"][0]["step_volume_mm3"]
    assert removed == pytest.approx(engraved["parts"][1]["step_volume_mm3"], rel=1e-4)
    # Embossed: the body has no letters and sits on the raised letters (front face down).
    assert embossed["parts"][0]["print_size_mm"] == [w, h, d]
    assert embossed["parts"][0]["print_min_mm"][2] == pytest.approx(0.6, abs=1e-3)


def test_name_in_the_frame_color_stays_part_of_the_body() -> None:
    assert not FrameConfig(text="Oscar", color="#2E4057", text_color="#2e4057").separate_text
    assert not FrameConfig(text="Oscar", text_color="").separate_text
    assert not FrameConfig(text="", text_color="#D4AF37").separate_text
    with pytest.raises(FrameError, match="text_color"):
        FrameConfig(text="Oscar", text_color="gold")


def test_transform_is_rigid_and_reversible() -> None:
    import numpy as np

    plan = plan_frame(summary(), FrameConfig(top_cap=True))
    body, cap = build_frame_solids(plan)
    from layerforge_l1.core.display_frame import _matrices

    for shape, matrix in ((body, _matrices(plan)["body"]), (cap, _matrices(plan)["cap"])):
        assert np.linalg.det(matrix[:3, :3]) == pytest.approx(1.0)
        moved = _transform(shape, matrix)
        assert moved.Volume() == pytest.approx(shape.Volume(), rel=1e-9)
        back = _transform(moved, np.linalg.inv(matrix)).BoundingBox()
        orig = shape.BoundingBox()
        assert (back.xmin, back.ymin, back.zmin, back.xmax) == pytest.approx((orig.xmin, orig.ymin, orig.zmin, orig.xmax),
                                                                              abs=1e-6)


# -- app ----------------------------------------------------------------------------------------------
@pytest.fixture()
def app(tmp_path):
    server, client = start(tmp_path / "workspace")
    yield client, tmp_path / "workspace"
    server.shutdown()
    server.server_close()


def test_app_plan_preview_and_kit_with_frame(app) -> None:
    client, workspace = app
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    # No review yet: the frame needs the reviewed layers.
    status, error = client.call("POST", f"/api/projects/{name}/frame", {"frame": {}})
    assert status == 404 and "no review yet" in error["error"]["message"]
    client.run(name, "review", {"candidate": "beam_area"})
    state = client.state(name)
    assert state["frame"]["defaults"]["border_mm"] == FrameConfig().border_mm and state["frame"]["preview"] is None
    sheets = len(state["draft"]["sheets"])

    plan = client.ok("POST", f"/api/projects/{name}/frame", {"frame": {"top_cap": True, "text": "Boat"}})
    assert plan["status"] == "PASS" and plan["sheet_count"] == sheets
    real = stack_summary(load_stack(workspace / name / "review"))       # this project's own geometry
    assert plan["aperture_mm"][2:] == pytest.approx(real["artwork_mm"][2:], abs=1e-3)
    assert plan["sheet_mm"] == pytest.approx(real["sheet_mm"], abs=1e-3)
    assert client.state(name)["record"]["frame"]["text"] == "Boat"   # settings remembered
    status, error = client.call("POST", f"/api/projects/{name}/frame", {"frame": {"border_mm": "wide"}})
    assert status == 400 and "border_mm" in error["error"]["message"]
    too_small = client.ok("POST", f"/api/projects/{name}/frame", {"frame": {"depth_mm": 5}})
    assert too_small["status"] == "FAIL"

    client.run(name, "frame/preview", {"frame": {"top_cap": True, "text": "Boat"}})
    preview = client.state(name)["frame"]["preview"]
    assert preview["status"] == "FRAME_VALID" and not preview["stale_layers"] and preview["collisions"]["pass"]
    report_path = next((workspace / name / "frame_preview").glob("run_*/frame/frame_report.json"))
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(report["sheet_containment"]) == sheets                  # every real sheet STL checked in its slot
    assert all(r["outside_mm"] <= 0.01 for r in report["sheet_containment"])
    parts = preview["viewer"]["parts"]
    assert [p["kind"] for p in parts].count("sheet") == sheets
    for part in parts:  # every part of the 3D view is a real exported STL the browser can load
        assert part["url"] and len(client.ok("GET", part["url"])) > 84
    assert len(client.ok("GET", preview["section_url"])) > 1000

    kit_job = client.run(name, "kits", {"frame": {"top_cap": True, "text": "Boat"}})
    kit = client.state(name)["kits"][0]
    assert kit["frame"]["status"] == "FRAME_VALID" and kit_job["result"]["status"]["cad"] == "CAD_VALID"
    assert all(p["url"].startswith(f"/files/{name}/kits/") for p in kit["frame"]["viewer"]["parts"])
    archive = zipfile.ZipFile(io.BytesIO(client.ok("GET", kit["zip_url"])))
    files = archive.namelist()
    for part in ("frame/stl/frame_body.stl", "frame/step/frame_body.step", "frame/stl/frame_top_cap.stl",
                 "frame/frame_report.json", "frame/previews/frame_section.png"):
        assert any(f.endswith(part) for f in files), part
    guide = next(f for f in files if f.endswith("PRINT_AND_STACK_GUIDE.md"))
    assert "Display frame" in archive.read(guide).decode()
    checksums = archive.read(next(f for f in files if f.endswith("checksums.sha256"))).decode()
    assert "frame/stl/frame_body.stl" in checksums

    # Settings that do not fit the stack are refused before the kit is written.
    kits_before = len(client.state(name)["kits"])
    failed = client.run(name, "kits", {"frame": {"depth_mm": 5}}, expect="failed")
    assert "frame" in failed["error"]["message"] and len(client.state(name)["kits"]) == kits_before
    assert not any(p.name.startswith("kit_") and not (p / "print_kit.json").exists()
                   for p in (workspace / name / "kits").iterdir())


def test_browser_frame_settings_preview_and_kit(app) -> None:
    import subprocess

    from test_l4_app import BROWSERS, ROOT, _node_ok

    client, client_workspace = app
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    client.run(name, "review", {"candidate": "beam_area"})
    shots = ROOT / "artifacts" / "display_frame_v1" / "screens"
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_frame.mjs"), client.base + "/", str(browser), name,
                          str(shots)], capture_output=True, text=True, encoding="utf-8", timeout=1500)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    result = json.loads(lines[-1])
    assert result["ok"], result.get("error", "") + "\n" + run.stderr[-3000:]
    assert result["console_errors"] == []
    # The sizes come from this project's plan (read from the page), not from a fixed project size.
    w, h, _ = result["frame_default"]
    side, bottom = result["bezel_default"]
    assert result["bezel_border"][0] == side + 2
    assert result["frame_border"][:2] == [pytest.approx(w + 4), pytest.approx(h + 2 + result["bezel_border"][1] - bottom)]
    real = stack_summary(load_stack(client_workspace / name / "review"))
    assert result["window_default"] == pytest.approx(real["artwork_mm"][2:], abs=1e-3)
    assert result["border_placeholder"].startswith("auto · ")
    # Default view: nothing technical to fill in, and the frame can be previewed as is.
    view = result["default_view"]
    assert view["visible"] == ["frame-on", "frame-name-on"] and view["name_input"] is False, view
    assert view["advanced_open"] is False and view["overrides"] == "automatic"
    assert view["preview_label"] == "Preview frame in 3D" and view["preview_enabled"] is True
    assert result["overrides_after_border"] == "1 changed"
    assert result["fail_visible_folded"] is True
    assert "cavity" in result["depth_fail"] and result["preview_disabled_when_failing"] is True
    assert "Frame files checked" in result["preview_text"] and "collisions none" in result["preview_text"]
    assert result["webgl"] is True
    assert "top cap" in result["kit_frame_summary"] and "Oscar" in result["kit_frame_summary"]
    assert [row.split()[1] for row in result["kit_frame_files"]] == ["frame_body", "frame_top_cap"], result["kit_frame_files"]
    assert all("STL" in row and "STEP" in row for row in result["kit_frame_files"])
    assert result["kit_frame_section_links"] == 0  # listed once, in Layers & files
    state = client.state(name)
    assert state["kits"][0]["frame"]["status"] == "FRAME_VALID"


def test_app_frame_follows_the_projects_size_square_then_rectangular(app) -> None:
    """Real projects at other sizes: a 200 mm square sheet, then the same project resized to 200 x 150 mm.
    Window, cavity, depth and outer size all come from that project's reviewed stack."""

    client, workspace = app
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=200", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])

    def frame_matches_project() -> dict:
        client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
        stack = load_stack(workspace / name / "review")
        real = stack_summary(stack)
        plan = client.ok("POST", f"/api/projects/{name}/frame", {"frame": {"top_cap": True}})
        assert plan["status"] == "PASS", [r for r in plan["checks"] if r["status"] == "FAIL"]
        assert plan["sheet_mm"] == pytest.approx(real["sheet_mm"], abs=1e-3)
        assert plan["aperture_mm"][2:] == pytest.approx(real["artwork_mm"][2:], abs=1e-3)
        assert plan["stack_mm"] == pytest.approx(sum(s["stack_height_mm"] for s in real["sheets"]), abs=1e-3)
        b = plan["bezel_mm"]
        aw, ah = plan["aperture_mm"][2:]
        assert plan["frame_mm"][:2] == pytest.approx([aw + 2 * b["side"], ah + b["side"] + b["bottom"]], abs=1e-3)
        client.run(name, "frame/preview", {"frame": {"top_cap": True}})
        preview = client.state(name)["frame"]["preview"]
        assert preview["status"] == "FRAME_VALID" and preview["collisions"]["pass"], preview.get("problems")
        report_path = next((workspace / name / "frame_preview").glob("run_*/frame/frame_report.json"))
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert len(report["sheet_containment"]) == len(real["sheets"])
        assert all(r["outside_mm"] <= 0.01 for r in report["sheet_containment"]), report["sheet_containment"]
        return plan

    square = frame_matches_project()
    assert square["sheet_mm"] == [200.0, 200.0] and square["aperture_mm"][2] < 200.0  # the window is the artwork, not the sheet

    bed = {"process": {"bed_x_mm": 320.0, "bed_y_mm": 260.0}, "bambu_printer": None}
    client.run(name, "resize/analyze", bed)
    client.run(name, "resize/preview", {"width_mm": 200.0, "height_mm": 150.0})
    preview = client.state(name)["resize"]["preview"]
    assert preview["status"] == "READY_TO_RESIZE", preview.get("boundaries")
    client.run(name, "resize/retry", {"preview_id": preview["preview_id"], "approve_size": True, "approve_changes": True})
    rect = frame_matches_project()
    assert rect["sheet_mm"] == pytest.approx([200.0, 150.0], abs=0.5)
    assert rect["aperture_mm"][2] > rect["aperture_mm"][3] + 40            # landscape window
    assert rect["frame_mm"][1] < square["frame_mm"][1]                     # the frame follows the new size
