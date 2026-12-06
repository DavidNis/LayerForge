"""The optional display frame (D-V3-059) in the Bambu Studio project (``core.bambu3mf``).

Kits are planned from the project-owned sailboat fixture (``fixtures/l3_print_kit/sailboat_512.png``,
scale 1).  A 180 mm sheet gives a frame (with top cap) that fits a 256 mm Bambu bed; the 225 mm sheet's
frame (about 244 x 254 mm) does not fit once the bed's keep-out corner is excluded, so it is reported
and left out while the sheets' project is still written.  Format tests use the synthetic presets of
``test_bambu3mf``; the ``needs_studio`` test loads and slices the project with the installed Bambu Studio.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from layerforge_l1 import core
from layerforge_l1.core import bambu3mf
from layerforge_l1.core.bambu3mf import read_project, write_bambu_project
from layerforge_l1.core.model import save_stack
from layerforge_l1.core.printkit import build_print_kit, verify_checksums

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bambu3mf import P1S, REAL_PROFILES, REAL_STUDIO, SAILBOAT, fake_profiles, needs_studio  # noqa: E402,F401

FRAME = {"top_cap": True, "text": "Oscar", "color": "#2e4057"}


def _plan(tmp_path_factory, outer_mm: float) -> Path:
    config = core.PlanningConfig(scale=1, outer_sheet_mm=outer_mm)
    stack, _ = core.plan_stack(np.asarray(Image.open(SAILBOAT).convert("RGB")), config, name="sailboat")
    stack_dir = tmp_path_factory.mktemp(f"stack{int(outer_mm)}") / "stack"
    save_stack(stack, stack_dir)
    return stack_dir


def _hashes(kit: Path, sub: str) -> dict[str, str]:
    return {p.relative_to(kit).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((kit / sub).rglob("*")) if p.suffix in (".stl", ".step")}


@pytest.fixture(scope="module")
def framed_kit(tmp_path_factory, fake_profiles) -> Path:
    """A 180 mm kit with frame + top cap, built with the Bambu option (synthetic P1S presets)."""

    out = tmp_path_factory.mktemp("framed") / "kit"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
        mp.setattr(bambu3mf, "find_bambu_studio", lambda: None)
        build_print_kit(_plan(tmp_path_factory, 180.0), out, bambu_printer=P1S, frame=FRAME)
    return out


def test_frame_and_cap_get_their_own_plates_after_the_sheets(framed_kit) -> None:
    kit = json.loads((framed_kit / "print_kit.json").read_text(encoding="utf-8"))
    assert kit["frame"]["status"] == "FRAME_VALID"
    report = kit["bambu_3mf"]
    assert report["status"] == "WRITTEN" and report["self_check"]["pass"], report.get("self_check")
    assert report["frame"] == {"included": True, "problems": [], "parts": ["frame_body", "frame_top_cap"]}
    assert "frame_in_3mf" not in kit["not_included"] and "3mf" not in kit["not_included"]

    rows = kit["assembly_back_to_front"]
    project = read_project(framed_kit / report["file"])
    assert len(project["plates"]) == len(rows) + 2 and all(len(p["objects"]) == 1 for p in project["plates"])
    assert [p["name"] for p in project["plates"][-2:]] == ["frame", "frame top cap"]
    names = [project["objects"][p["objects"][0]]["name"] for p in project["plates"]]
    assert names == [Path(r["file_stl"]).stem for r in rows] + ["frame_body", "frame_top_cap"]

    # Same triangles as the exported frame STL files, translated only, on the bed, inside the printable
    # area, clear of the keep-out corner, in the frame color (its own filament slot).
    checks = report["self_check"]["sheets"]
    frame_color = FRAME["color"].upper()
    colors = project["project"]["filament_colour"]
    assert frame_color in colors and colors.index(frame_color) == len(colors) - 1
    for row in checks[-2:]:
        assert row["same_triangles_as_stl"] and row["watertight"] and row["no_rotation_or_scale"]
        assert row["on_bed_z_mm"] == 0 and row["inside_printable_area"] and row["clear_of_keep_out"]
        assert row["filament_color"] == frame_color
    sizes = {f["part"]: f["print_size_mm"] for f in kit["frame"]["files"]}
    assert checks[-2]["size_mm"] == pytest.approx(sizes["frame_body"], abs=1e-3)   # lies on its front face
    assert checks[-1]["size_mm"] == pytest.approx(sizes["frame_top_cap"], abs=1e-3)
    guide = (framed_kit / "PRINT_AND_STACK_GUIDE.md").read_text(encoding="utf-8")
    assert "display frame parts follow on their own plates" in guide
    assert not verify_checksums(framed_kit)


def test_sheet_plates_colors_and_settings_are_those_of_the_kit_without_frame(framed_kit, fake_profiles, tmp_path) -> None:
    plain = tmp_path / "plain"
    shutil.copytree(framed_kit, plain)
    kit = json.loads((plain / "print_kit.json").read_text(encoding="utf-8"))
    kit.pop("frame")
    (plain / "print_kit.json").write_text(json.dumps(kit), encoding="utf-8")
    without = write_bambu_project(plain, P1S, tmp_path / "plain.3mf", profiles=fake_profiles, studio=False)
    with_frame = write_bambu_project(framed_kit, P1S, tmp_path / "framed.3mf", profiles=fake_profiles, studio=False)
    assert "frame" not in without and with_frame["frame"]["included"]
    n = len(without["plates"])
    keys = ("plate_name", "object", "color_hex", "filament_slot", "size_mm", "triangles", "bed_position_mm", "rim")
    assert [{k: p[k] for k in keys} for p in with_frame["plates"][:n]] == [{k: p[k] for k in keys} for p in without["plates"]]
    with zipfile.ZipFile(tmp_path / "plain.3mf") as a, zipfile.ZipFile(tmp_path / "framed.3mf") as b:
        for i in range(1, n + 1):  # the sheet meshes are byte-identical
            assert a.read(f"3D/Objects/object_{i}.model") == b.read(f"3D/Objects/object_{i}.model")
        sa = json.loads(a.read("Metadata/project_settings.config"))
        sb = json.loads(b.read("Metadata/project_settings.config"))
    assert sb["filament_colour"][:len(sa["filament_colour"])] == sa["filament_colour"]   # sheet slots unchanged
    assert sb["print_settings_id"] == sa["print_settings_id"] and sb["printer_settings_id"] == sa["printer_settings_id"]
    for key in ("layer_height", "wall_loops", "machine_start_gcode"):
        assert sb.get(key) == sa.get(key), key


def test_frame_files_are_unchanged_by_the_project(framed_kit, fake_profiles, tmp_path) -> None:
    before = {**_hashes(framed_kit, "frame"), **_hashes(framed_kit, "cad")}
    write_bambu_project(framed_kit, P1S, tmp_path / "again.3mf", profiles=fake_profiles, studio=False)
    assert {**_hashes(framed_kit, "frame"), **_hashes(framed_kit, "cad")} == before


def test_a_frame_that_does_not_fit_the_bed_is_reported_and_left_out(tmp_path_factory, fake_profiles, monkeypatch) -> None:
    monkeypatch.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
    monkeypatch.setattr(bambu3mf, "find_bambu_studio", lambda: None)
    out = tmp_path_factory.mktemp("big") / "kit"
    kit = build_print_kit(_plan(tmp_path_factory, 225.0), out, bambu_printer=P1S, frame={"top_cap": True})
    report = kit["bambu_3mf"]
    assert report["status"] == "WRITTEN" and report["self_check"]["pass"]          # the sheets are still delivered
    assert report["frame"]["included"] is False
    assert any(p.startswith("frame:") and "does not fit the printable area" in p for p in report["frame"]["problems"])
    assert len(report["plates"]) == len(kit["assembly_back_to_front"])             # no frame plate
    sheet_colors = {r["color_hex"].upper() for r in kit["assembly_back_to_front"]}
    assert set(read_project(out / report["file"])["project"]["filament_colour"]) == sheet_colors  # no frame slot
    assert "does not fit" in kit["not_included"]["frame_in_3mf"]
    assert "The display frame is not in this project" in (out / "PRINT_AND_STACK_GUIDE.md").read_text(encoding="utf-8")
    assert (out / "frame" / "stl" / "frame_body.stl").is_file() and (out / "frame" / "step" / "frame_body.step").is_file()


NAMED = {**FRAME, "text_color": "#d4af37"}


@pytest.fixture(scope="module")
def named_kit(tmp_path_factory, fake_profiles) -> Path:
    """The 180 mm framed kit with the name in its own color."""

    out = tmp_path_factory.mktemp("named") / "kit"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
        mp.setattr(bambu3mf, "find_bambu_studio", lambda: None)
        build_print_kit(_plan(tmp_path_factory, 180.0), out, bambu_printer=P1S, frame=NAMED)
    return out


def test_name_color_is_a_second_volume_of_the_frame_plate(named_kit) -> None:
    kit = json.loads((named_kit / "print_kit.json").read_text(encoding="utf-8"))
    assert kit["frame"]["status"] == "FRAME_VALID"
    assert [f["part"] for f in kit["frame"]["files"]] == ["frame_body", "frame_text", "frame_top_cap"]
    report = kit["bambu_3mf"]
    assert report["status"] == "WRITTEN" and report["self_check"]["pass"], report.get("self_check")
    rows = kit["assembly_back_to_front"]
    project = read_project(named_kit / report["file"])
    assert len(project["plates"]) == len(rows) + 2                       # no extra plate for the name
    body = project["objects"][project["plates"][-2]["objects"][0]]
    assert body["name"] == "frame_body" and [v["name"] for v in body["volumes"]] == ["frame_body", "frame_text"]
    colors = project["project"]["filament_colour"]
    assert [colors[v["extruder"] - 1] for v in body["volumes"]] == [FRAME["color"].upper(), "#D4AF37"]
    cap = project["objects"][project["plates"][-1]["objects"][0]]
    assert len(cap["volumes"]) == 1 and colors[cap["extruder"] - 1] == FRAME["color"].upper()
    plate = report["plates"][-2]
    assert [v["object"] for v in plate["volumes"]] == ["frame_text"] and plate["size_mm"][2] == pytest.approx(
        kit["frame"]["frame_mm"][2], abs=1e-3)                            # the inlay is flush: no extra height
    assert any("own filament" in n for n in report["notes"])
    assert project["project"]["enable_prime_tower"] == "0"              # the frame leaves no room for the tower


@needs_studio
def test_bambu_studio_slices_the_frame_with_a_colored_name(named_kit, tmp_path) -> None:
    report = write_bambu_project(named_kit, P1S, tmp_path / "named.3mf")
    check = report["bambu_studio_check"]
    assert report["status"] == "WRITTEN" and check["status"] == "PASS", check.get("problems")
    plate = check["plates"][-2]
    assert plate["bambu_plate_objects"] == ["frame_body"]
    assert sorted(plate["bambu_colors"]) == sorted([FRAME["color"].upper(), "#D4AF37"])
    assert plate["size_matches"] and plate["position_matches"]


@needs_studio
def test_bambu_studio_loads_and_slices_the_frame_plates(framed_kit, tmp_path) -> None:
    report = write_bambu_project(framed_kit, P1S, tmp_path / "framed.3mf")
    check = report["bambu_studio_check"]
    assert report["status"] == "WRITTEN" and report["frame"]["included"], report.get("frame")
    assert check["status"] == "PASS", check["problems"]
    assert report["validation"]["level"] == "BAMBU_STUDIO_CLI_VERIFIED"
    kit = json.loads((framed_kit / "print_kit.json").read_text(encoding="utf-8"))
    assert len(check["plates"]) == len(kit["assembly_back_to_front"]) + 2 == check["gcode_files"]
    for plate, name in zip(check["plates"][-2:], ("frame_body", "frame_top_cap")):
        assert plate["bambu_plate_objects"] == [name] and plate["bambu_colors"] == [FRAME["color"].upper()]
        assert plate["size_matches"] and plate["position_matches"] and plate["filament_changes"] == 0
