"""3MF-first print kits with layer STEP files made on request (D-V3-064).

A kit with a Bambu Studio project is built without layer STEP files (``build_print_kit(step=False)``); they are
made from the kit's saved layers when first asked for, kept beside the kit with their own checksums, and the kit
folder is never written to.  Compared here with a full kit built from the same stack: same STL, same 3MF, same
STEP bodies.  Kits are planned from the project-owned sailboat fixture at 180 mm (the frame then fits a 256 mm
bed), with the synthetic Bambu presets of ``test_bambu3mf``.
"""

from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from layerforge_l1 import core
from layerforge_l1.core import bambu3mf, cad, step_export
from layerforge_l1.core.model import save_stack
from layerforge_l1.core.printkit import build_print_kit, step_body, verify_checksums
from layerforge_l1.core.step_export import StepExportError, ensure_step

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bambu3mf import P1S, SAILBOAT, fake_profiles  # noqa: E402,F401

FRAME = {"top_cap": True}


def _tree(folder: Path) -> dict[str, tuple[str, int]]:
    return {p.relative_to(folder).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture(scope="module")
def kits(tmp_path_factory, fake_profiles):
    """The same stack as a full kit and as a 3MF-first kit (both with the Bambu project and the frame)."""

    stack, _ = core.plan_stack(np.asarray(Image.open(SAILBOAT).convert("RGB")),
                               core.PlanningConfig(scale=1, outer_sheet_mm=180.0), name="sailboat")
    root = tmp_path_factory.mktemp("kits")
    save_stack(stack, root / "stack")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
        mp.setattr(bambu3mf, "find_bambu_studio", lambda: None)
        build_print_kit(root / "stack", root / "full", bambu_printer=P1S, frame=FRAME, step=True)
        build_print_kit(root / "stack", root / "first", bambu_printer=P1S, frame=FRAME, step=False)
    return root / "full", root / "first"


def _fresh_copy(kit: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "kit"
    shutil.copytree(kit, copy)
    return copy


# -- 3MF-first kit ----------------------------------------------------------------------------------------------
def test_3mf_first_kit_has_checked_stl_and_3mf_and_no_layer_step(kits) -> None:
    full, first = kits
    kit = json.loads((first / "print_kit.json").read_text(encoding="utf-8"))
    assert kit["status"]["cad"] == "CAD_VALID" and kit["status"]["step"] == "ON_REQUEST"
    assert not (first / "cad" / "step").exists()
    assert all(row["file_step"] is None for row in kit["assembly_back_to_front"])
    assert (first / "frame" / "step" / "frame_body.step").is_file()  # the frame's STEP stays (collision checks)
    assert kit["frame"]["status"] == "FRAME_VALID"
    manifest = json.loads((first / "cad" / "cad_manifest.json").read_text(encoding="utf-8"))
    assert manifest["step_exported"] is False and manifest["exporter"] == cad.exporter_info(manifest["simplify_mm"])
    # Every STL check of the full kit is still made: same verdict inputs except the STEP rows.
    full_kit = json.loads((full / "print_kit.json").read_text(encoding="utf-8"))
    assert full_kit["status"]["step"] == "IN_KIT" and full_kit["status"]["cad"] == "CAD_VALID"
    for a, b in zip(kit["comparisons"]["exported_vs_reopened_cad"].values(), full_kit["comparisons"]["exported_vs_reopened_cad"].values()):
        assert a["step_valid"] is None and b["step_valid"] is True
        assert {k: a[k] for k in ("stl_volume_vs_expected_pct", "stl_watertight", "stl_components", "stl_px_diff")} == \
               {k: b[k] for k in ("stl_volume_vs_expected_pct", "stl_watertight", "stl_components", "stl_px_diff")}
    assert kit["comparisons"]["approved_artwork_vs_reopened_cad_front_view"] == full_kit["comparisons"]["approved_artwork_vs_reopened_cad_front_view"]
    assert "layer_step" in kit["not_included"] and "made on request" in (first / "PRINT_AND_STACK_GUIDE.md").read_text(encoding="utf-8")
    assert not verify_checksums(first)


def test_3mf_meshes_settings_and_stl_are_unchanged(kits) -> None:
    full, first = kits
    a = json.loads((full / "print_kit.json").read_text(encoding="utf-8"))["bambu_3mf"]
    b = json.loads((first / "print_kit.json").read_text(encoding="utf-8"))["bambu_3mf"]
    assert a["status"] == b["status"] == "WRITTEN" and b["self_check"]["pass"] and b["frame"]["included"]
    assert a["plates"] == b["plates"] and a["frame"] == b["frame"] and a["process_preset"] == b["process_preset"]
    with zipfile.ZipFile(full / a["file"]) as one, zipfile.ZipFile(first / b["file"]) as two:
        assert sorted(one.namelist()) == sorted(two.namelist())
        for member in one.namelist():
            if member != "3D/3dmodel.model":  # carries today's date
                assert one.read(member) == two.read(member), member
    for stl in sorted((full / "cad" / "stl").glob("*.stl")):
        assert stl.read_bytes() == (first / "cad" / "stl" / stl.name).read_bytes(), stl.name
    for part in sorted((full / "frame" / "stl").glob("*.stl")):
        assert part.read_bytes() == (first / "frame" / "stl" / part.name).read_bytes(), part.name


# -- STEP on request -------------------------------------------------------------------------------------------
def test_step_made_on_first_request_equals_the_full_kits_and_the_kit_is_unchanged(kits, tmp_path) -> None:
    full, first = kits
    kit = _fresh_copy(first, tmp_path)
    before = _tree(kit)
    out = tmp_path / "exports" / "kit"
    result = ensure_step(kit, out)
    assert result["reused"] is False and len(result["layers"]) == len(list((full / "cad" / "step").glob("*.step")))
    for row in result["layers"]:
        assert row["step_valid"] and row["step_solids"] == 1 and row["stl_reproduced_byte_for_byte"]
        assert abs(row["step_volume_vs_expected_pct"]) <= 0.01
        made = out / row["file"]
        assert step_body(made) == step_body(full / "cad" / "step" / made.name), made.name  # reproducible
    assert _tree(kit) == before and not verify_checksums(kit)  # the kit is never written to
    assert step_export.verify(out, kit) == []
    assert not [p for p in out.parent.iterdir() if p.name.startswith(".")]  # no temporary folders left


def test_repeated_requests_reuse_the_verified_files(kits, tmp_path, monkeypatch) -> None:
    _, first = kits
    kit = _fresh_copy(first, tmp_path)
    out = tmp_path / "exports" / "kit"
    ensure_step(kit, out)
    files = _tree(out)
    monkeypatch.setattr(cad, "build_sheet_solid", lambda *a, **k: pytest.fail("rebuilt on a repeated request"))
    again = ensure_step(kit, out)
    assert again["reused"] is True and _tree(out) == files


def test_concurrent_requests_make_the_files_once(kits, tmp_path, monkeypatch) -> None:
    _, first = kits
    kit = _fresh_copy(first, tmp_path)
    out = tmp_path / "exports" / "kit"
    calls = []
    original = cad.build_sheet_solid
    monkeypatch.setattr(cad, "build_sheet_solid", lambda *a, **k: calls.append(1) or original(*a, **k))
    results, errors = [], []

    def request() -> None:
        try:
            results.append(ensure_step(kit, out))
        except Exception as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=request) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    layers = len(json.loads((kit / "print_kit.json").read_text(encoding="utf-8"))["assembly_back_to_front"])
    assert not errors and len(results) == 4 and len(calls) == layers  # made once
    assert sorted(r["reused"] for r in results) == [False, True, True, True]
    assert step_export.verify(out, kit) == []


def test_other_exporter_versions_are_refused_not_silently_used(kits, tmp_path, monkeypatch) -> None:
    _, first = kits
    kit = _fresh_copy(first, tmp_path)
    out = tmp_path / "exports" / "kit"
    ensure_step(kit, out)  # made with the current exporter
    real = cad.exporter_info
    monkeypatch.setattr(cad, "exporter_info", lambda *a, **k: {**real(*a, **k), "cadquery": "9.9.9"})
    assert any("other versions" in p for p in step_export.verify(out, kit))  # not reused
    with pytest.raises(StepExportError, match="other versions or settings"):
        ensure_step(kit, out)
    fresh = _fresh_copy(first, tmp_path / "again")
    with pytest.raises(StepExportError, match="cadquery 2"):
        ensure_step(fresh, tmp_path / "exports" / "fresh")
    assert not (tmp_path / "exports" / "fresh").exists()


def test_a_changed_kit_or_geometry_that_does_not_reproduce_is_refused(kits, tmp_path) -> None:
    _, first = kits
    kit = _fresh_copy(first, tmp_path)
    stl = sorted((kit / "cad" / "stl").glob("*.stl"))[0]
    data = bytearray(stl.read_bytes())  # binary STL: change one coordinate byte of the last triangle
    data[-10] ^= 0x01
    stl.write_bytes(bytes(data))
    with pytest.raises(StepExportError, match="changed after it was built"):
        ensure_step(kit, tmp_path / "out")
    # Same change, checksums signed again (a consistent but different kit): the rebuilt layer no longer matches.
    from layerforge_l1.core.printkit import write_checksums

    write_checksums(kit)
    with pytest.raises(StepExportError, match="does not reproduce its verified STL"):
        ensure_step(kit, tmp_path / "out")
    assert not (tmp_path / "out").exists() and not [p for p in tmp_path.iterdir() if p.name.startswith(".out")]


def test_a_failed_step_check_leaves_nothing_and_keeps_the_kit(kits, tmp_path, monkeypatch) -> None:
    _, first = kits
    kit = _fresh_copy(first, tmp_path)
    before = _tree(kit)
    monkeypatch.setattr(cad, "step_is_valid", lambda shape: False)
    with pytest.raises(StepExportError, match="not one valid solid"):
        ensure_step(kit, tmp_path / "exports" / "kit")
    assert not (tmp_path / "exports" / "kit").exists() and not list((tmp_path / "exports").iterdir())
    assert _tree(kit) == before


def test_a_full_kit_has_nothing_to_make(kits, tmp_path) -> None:
    full, _ = kits
    with pytest.raises(StepExportError, match="already contains"):
        ensure_step(full, tmp_path / "out")


# -- the app: 3MF-first kits, the STEP request job, downloads, delete ------------------------------------------
def _get(url: str) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_app_kit_step_request_downloads_and_delete(tmp_path, fake_profiles, monkeypatch) -> None:
    from test_l4_app import start

    monkeypatch.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
    monkeypatch.setattr(bambu3mf, "find_bambu_studio", lambda: None)
    server, client = start(tmp_path / "workspace")
    try:
        workspace = tmp_path / "workspace"
        name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=180", raw=SAILBOAT.read_bytes())["project"]
        client.wait(client.state(name)["job"])
        client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
        kit_id = client.run(name, "kits", {"bambu_printer": P1S, "frame": FRAME})["result"]["kit"]
        view = client.state(name)["kits"][0]
        assert view["status"]["step"] == "ON_REQUEST" and view["step"] == {"status": "on_request"}
        assert view["bambu"]["status"] == "WRITTEN" and not view["missing_files"]
        kit = workspace / name / "kits" / kit_id
        before = _tree(kit)
        # Nothing STEP-dependent downloads before the STEP files are made (no silent export in a GET).
        status, body = _get(client.base + view["cad_zip_url"])
        assert status == 400 and b"not made yet" in body
        assert _get(client.base + view["zip_url"])[0] == 400
        assert not (workspace / name / "kit_exports").exists()
        # The request (a job) makes them; a second one reuses them.
        first = client.run(name, "kits/" + kit_id + "/step", {})["result"]
        again = client.run(name, "kits/" + kit_id + "/step", {})["result"]
        assert first["reused"] is False and again["reused"] is True
        view = client.state(name)["kits"][0]
        assert view["step"]["status"] == "ready" and len(view["step"]["urls"]) == len(view["assembly"])
        # STL + STEP zip: the kit's STL, the frame's STL + STEP, the layer STEP made on request with its record.
        status, body = _get(client.base + view["cad_zip_url"])
        assert status == 200
        prefix = f"{name}_{kit_id}/"
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names = set(archive.namelist())
        layers = len(view["assembly"])
        assert sum(n.startswith(prefix + "cad/step/") and n.endswith(".step") for n in names) == layers
        assert {prefix + "cad/step/step_export.json", prefix + "cad/step/checksums.sha256"} <= names
        assert sum(n.startswith(prefix + "cad/stl/") for n in names) == layers
        # Complete kit: every kit file (its checksums verify on the extracted copy) plus the STEP export.
        status, body = _get(client.base + view["zip_url"])
        assert status == 200
        out = tmp_path / "unzipped"
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            archive.extractall(out)
        extracted = out / f"{name}_{kit_id}"
        step_dir = extracted / "cad" / "step"
        step_files = {p.name for p in step_dir.iterdir()}
        moved = tmp_path / "step_part"
        shutil.move(step_dir, moved)  # the kit's own checksums cover the kit's files only
        assert not verify_checksums(extracted)
        rebuilt = tmp_path / "rebuilt"
        (rebuilt / "step").mkdir(parents=True)
        for f in moved.iterdir():
            shutil.copy(f, rebuilt / ("step" if f.suffix == ".step" else "") / f.name)
        assert step_files >= {"step_export.json", "checksums.sha256"}
        assert step_export.verify(rebuilt, kit) == []  # the STEP part verifies with its own checksums
        check = client.ok("POST", f"/api/projects/{name}/kits/{kit_id}/verify", {})
        assert check["checksums_ok"] and check["step_checksums_ok"] is True
        assert _tree(kit) == before  # the kit itself was never written to
        # Deleting the kit removes the STEP files made for it.
        client.ok("POST", f"/api/projects/{name}/kits/{kit_id}/delete", {})
        assert not kit.exists() and not (workspace / name / "kit_exports" / kit_id).exists()
    finally:
        server.shutdown()
        server.server_close()
