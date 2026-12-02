"""Re-import from the Import screen of an existing project (D-V3-066): a replacement image and/or changed settings
through the normal intake and planner, beside the working plan.  Compatible artwork edits are kept, others are
dropped only with confirmation; a replacement image never gets the old edits; a failure or a stop changes nothing;
the accepted plan restores its own source image; earlier images and print kits are kept.

Projects use the project-owned sailboat fixture (the pixel positions of ``test_artwork_recolor``).
"""

from __future__ import annotations

import hashlib
import io
import json
import urllib.parse

import numpy as np
import pytest
from PIL import Image

from layerforge_l1.core import artwork as art
from layerforge_l1.core.model import MANIFEST_NAME, StackError
from test_artwork_recolor import PORTHOLES, SKY, SUN, _import, _recolor
from test_l4_app import SAILBOAT, start


@pytest.fixture()
def app(tmp_path):
    server, client = start(tmp_path / "workspace")
    yield client, tmp_path / "workspace"
    server.shutdown()
    server.server_close()


def _tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _reimport(client, name, settings=None, image: bytes | None = None, filename="", plan=True, confirm=True, expect="done"):
    query = urllib.parse.urlencode({**(settings or {}), "filename": filename, "plan": "1" if plan else "0",
                                    "confirm": "1" if confirm else "0"})
    status, data = client.call("POST", f"/api/projects/{name}/reimport?{query}", raw=image or b"")
    if expect == "refused":
        assert status == 400, (status, data)
        return data["error"]["message"]
    assert status == 202, (status, data)
    result = client.wait(data["job"])
    assert result["status"] == expect, result.get("error")
    return result


def _pixel(workspace, name, rel, at):
    return art.hex_color(art.load_rgb(workspace / name / rel)[at[0], at[1]])


def _is_red(hex_color: str) -> bool:
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return r > 150 and g < 100 and b < 100


def _new_image() -> tuple[bytes, str]:
    """The sailboat with a red sky: a replacement image of the same picture."""

    rgb = np.asarray(Image.open(SAILBOAT).convert("RGB")).copy()
    sky = np.all(rgb == (170, 215, 245), axis=2)
    rgb[sky] = (200, 60, 50)
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, format="PNG")
    return out.getvalue(), "#C83C32"


def test_settings_only_keep_compatible_artwork_edits_and_print_kits(app) -> None:
    client, workspace = app
    name = _import(client)
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    client.run(name, "kits", {})
    kit = client.state(name)["kits"][0]["id"]
    kit_files = _tree(workspace / name / "kits" / kit)
    source = client.state(name)["record"]["source"]
    _recolor(client, name, PORTHOLES[0], SUN, "palette")  # an artwork edit, not planned yet

    check = client.ok("POST", f"/api/projects/{name}/reimport/check", {"settings": {"thickness_mm": 2.0}})
    assert check["changed"] == ["thickness_mm"] and not check["image_changed"] and check["replaces_plan"]
    assert check["artwork_edits"] == 1 and check["artwork_edits_kept"] == 1 and check["artwork_edits_lost"] == 0
    assert check["kits_kept"] == 1 and check["current"]["thickness_mm"] == 1.6
    message = _reimport(client, name, {"thickness_mm": 2.0}, confirm=False, expect="refused")
    assert "confirm" in message and "current plan" in message  # never replaced silently
    _reimport(client, name, {"thickness_mm": 2.0})

    state = client.state(name)
    assert state["import_settings"]["thickness_mm"] == 2.0 and state["record"]["source"] == source
    assert state["proposal"]["status"] == "PROPOSAL_READY_FOR_REVIEW" and "draft" not in state
    assert _pixel(workspace, name, "proposal/intake/target.png", PORTHOLES[0]) == SUN  # the edit, planned again
    assert state["artwork"]["planned_from_edited_artwork"]
    stack = json.loads((workspace / name / "proposal" / "candidates" / state["proposal"]["selected"] / "stack" / MANIFEST_NAME).read_text(encoding="utf-8"))
    assert all(abs(s["thickness_mm"] - 2.0) < 1e-9 for s in stack["sheets"])
    # The print kit is kept, unchanged, and shown as out of date.
    assert [k["id"] for k in state["kits"]] == [kit] and state["kits"][0]["stale"] is True
    assert _tree(workspace / name / "kits" / kit) == kit_files


def test_incompatible_change_drops_artwork_edits_only_with_confirmation(app) -> None:
    client, workspace = app
    name = _import(client)
    _recolor(client, name, PORTHOLES[0], SUN, "palette")
    check = client.ok("POST", f"/api/projects/{name}/reimport/check", {"settings": {"scale": 2}})
    assert check["artwork_edits_lost"] == 1 and check["artwork_edits_kept"] == 0
    message = _reimport(client, name, {"scale": 2}, confirm=False, expect="refused")
    assert "1 artwork edit(s)" in message
    assert _pixel(workspace, name, "artwork/current.png", PORTHOLES[0]) == SUN  # still there after the refusal
    _reimport(client, name, {"scale": 2})
    state = client.state(name)
    assert state["import_settings"]["scale"] == 2 and not state["artwork"]["edits"]
    target = art.load_rgb(workspace / name / "proposal" / "intake" / "target.png")
    assert target.shape[0] == 2 * 512  # the finer grid
    assert art.hex_color(target[2 * PORTHOLES[0][0], 2 * PORTHOLES[0][1]]) == SKY  # the edit was not replayed


def test_prepare_artwork_first_option_does_not_start_the_planner(app) -> None:
    client, workspace = app
    name = _import(client)
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    image, _ = _new_image()
    _reimport(client, name, image=image, filename="sailboat_red.png", plan=False)
    state = client.state(name)
    assert state["proposal"]["status"] == "ARTWORK_READY_NOT_PLANNED" and not state["proposal"]["candidates"]
    assert "draft" not in state and state["artwork"]["can_replan"]  # the review was replaced; plan when ready
    assert _is_red(_pixel(workspace, name, "proposal/intake/target.png", [20, 20]))
    client.run(name, "artwork/replan", {})  # planning later is the usual action
    assert client.state(name)["proposal"]["status"] == "PROPOSAL_READY_FOR_REVIEW"


def test_rectangular_size_is_kept_unless_changed(app) -> None:
    client, _ = app
    name = _import(client)
    _reimport(client, name, {"outer_mm": 200, "outer_height_mm": 150, "cutout_width_mm": 1.0})
    assert client.state(name)["import_settings"]["outer_height_mm"] == 150.0
    _reimport(client, name, {"thickness_mm": 2.0})  # no height sent: the sheet stays 200 x 150
    settings = client.state(name)["import_settings"]
    assert settings["outer_mm"] == 200.0 and settings["outer_height_mm"] == 150.0
    _reimport(client, name, {"outer_height_mm": ""})  # explicitly square again
    assert client.state(name)["import_settings"]["outer_height_mm"] is None


def test_failure_or_stop_changes_nothing(app, monkeypatch) -> None:
    from layerforge_l1.core import propose as core_propose

    client, workspace = app
    name = _import(client)
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    before = {k: v for k, v in _tree(workspace / name).items() if not k.startswith(("cache", "draft/cache"))}
    record = (workspace / name / "project.json").read_bytes()
    image, _ = _new_image()

    def boom(*a, **k):
        raise StackError("planning failed on purpose")

    monkeypatch.setattr(core_propose, "propose", boom)
    result = _reimport(client, name, {"thickness_mm": 2.0}, image=image, filename="new.png", expect="failed")
    assert "nothing was changed" in result["error"]["message"]
    monkeypatch.setattr(core_propose, "propose", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    _reimport(client, name, {"thickness_mm": 2.0}, image=image, filename="new.png", expect="failed")
    after = {k: v for k, v in _tree(workspace / name).items() if not k.startswith(("cache", "draft/cache"))}
    assert (workspace / name / "project.json").read_bytes() == record
    assert after == before and not (workspace / name / "proposal.next").exists()
    assert sorted(p.name for p in (workspace / name / "source").iterdir()) == ["sailboat_512.png"]  # no new file left


def test_nothing_to_apply_and_unsaved_artwork_are_refused(app) -> None:
    client, _ = app
    name = _import(client)
    assert "nothing to apply" in _reimport(client, name, {"thickness_mm": 1.6}, expect="refused")
    assert "nothing to apply" in _reimport(client, name, image=SAILBOAT.read_bytes(), filename="same.png", expect="refused")
    base = f"/api/projects/{name}/artwork"
    preview = client.ok("POST", f"{base}/preview", {"at_px": PORTHOLES[0], "color": SUN, "source": "palette"})
    client.ok("POST", f"{base}/session/add", {"op": preview["op"]})
    assert client.state(name)["artwork"]["unsaved"]["count"] == 1
    assert "unsaved" in _reimport(client, name, {"thickness_mm": 2.0}, expect="refused")


def test_accepted_plan_restores_its_own_source_image(app) -> None:
    client, workspace = app
    name = _import(client)
    _recolor(client, name, PORTHOLES[0], SUN, "palette")
    client.run(name, "artwork/replan", {})  # planned from the edited artwork
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    client.run(name, "plan/accept", {})
    old = client.state(name)["record"]["source"]

    image, _ = _new_image()
    check = client.ok("POST", f"/api/projects/{name}/reimport/check",
                      {"settings": {}, "image_sha256": hashlib.sha256(image).hexdigest()})
    assert check["image_changed"] and check["artwork_edits_lost"] == 1 and check["working_is_accepted"]
    _reimport(client, name, image=image, filename="sailboat_red.png")
    state = client.state(name)
    new = state["record"]["source"]
    assert new["sha256"] == hashlib.sha256(image).hexdigest() and new["file"] != old["file"]
    assert (workspace / name / old["file"]).is_file()  # the earlier image is kept for the accepted plan
    target = "review/target.png" if (workspace / name / "review" / "target.png").is_file() else "proposal/intake/target.png"
    assert _is_red(_pixel(workspace, name, target, [20, 20])) and _pixel(workspace, name, target, PORTHOLES[0]) != SUN
    assert state["checkpoint"]["exists"] and not state["checkpoint"]["working_is_accepted"]

    client.run(name, "plan/restore", {})
    state = client.state(name)
    assert state["record"]["source"] == old  # the matching image, its identity and settings
    assert state["checkpoint"]["working_is_accepted"] and state["draft"]["status"]["printable"]
    assert _pixel(workspace, name, "review/target.png", PORTHOLES[0]) == SUN  # its artwork state with the edit
    assert _pixel(workspace, name, "review/target.png", [20, 20]) == SKY
    assert (workspace / name / new["file"]).is_file()  # nothing deleted


def test_browser_import_of_an_open_project(app, tmp_path) -> None:
    import subprocess

    from test_l4_app import BROWSERS, ROOT, _node_ok

    client, workspace = app
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    name = _import(client)
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    client.run(name, "kits", {})
    # A rectangular project (artwork only, no planning: quick), made rectangular through re-import.
    rect = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=225&plan=0&name=rect", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(rect)["job"])
    _reimport(client, rect, {"outer_height_mm": "180"}, plan=False)
    rect_settings = client.state(rect)["import_settings"]
    assert rect_settings["outer_height_mm"] == 180
    image, _ = _new_image()
    new_file = tmp_path / "sailboat_red.png"
    new_file.write_bytes(image)
    shots = ROOT / "artifacts" / "reimport_v1"
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_reimport.mjs"), client.base + "/", str(browser), name,
                          str(new_file), str(shots), rect], capture_output=True, text=True, encoding="utf-8", timeout=1200)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    r = json.loads(lines[-1])
    assert r["ok"], r.get("error", "") + "\n" + run.stderr[-3000:]
    assert r["console_errors"] == []
    # New project: the large upload area, the name field, the short artwork note (explanation in its tooltip).
    assert r["new_project"] == {"big_zone": True, "compact": False, "create_enabled": True, "name_field": True,
                                "band": "Artwork 200 × 200 mm inside a 12.5 mm border"}
    assert r["import_step_is_button"] == "BUTTON"  # the Import step opens the form of this project
    p = r["prefill"]
    assert p["hash"].endswith("/import") and p["outer"] == "225" and p["scale"] == "1" and p["thick"] == "1.6"
    assert p["colors"] == "12" and p["material"] == "1.2" and p["cutout"] == "0.8"
    assert p["height"] is False and p["name_field"] is False and p["current_image"] is True  # square: one size field
    assert p["big_zone"] is False and p["replace"] == "Replace image…" and p["advanced_open"] is False
    assert p["form_width"] <= 720  # compact, centered
    assert r["button_unchanged"] == {"label": "No changes to apply", "disabled": True}  # nothing suggests planning
    # Cancel goes back to the step Import was opened from; nothing applied, nothing started.
    assert r["back"] == {"hash": r["prefill"]["hash"][: -len("import")] + "review", "same_plan": True, "same_source": True,
                         "kits": 1, "new_job": False}
    assert r["button_changed"] == {"label": "Apply and plan again", "disabled": False}
    assert r["button_same_value"] == {"label": "No changes to apply", "disabled": True}  # 1.60 = 1.6
    assert "Changed: layer thickness" in r["confirm_text"] and "cannot be restored" in r["confirm_text"]
    assert "Kept: 1 print kit" in r["confirm_text"] and "layer edit" not in r["confirm_text"]  # widening is automatic
    assert r["after_cancel"] == {"thick": "2", "hash": r["prefill"]["hash"], "thickness": 1.6}  # nothing applied
    assert r["after_settings"] == {"thickness": 2.0, "status": "PROPOSAL_READY_FOR_REVIEW", "kits": 1, "stale": True}
    assert r["prefill_after"] == "2"
    assert r["replaced"]["thumbs"] == 2 and "sailboat_red.png" in r["replaced"]["text"]
    assert "replaces sailboat_512.png" in r["replaced"]["text"]
    assert r["button_replaced"] == {"label": "Replace image and plan again", "disabled": False}
    assert r["reverted"] == {"current": True, "button": {"label": "No changes to apply", "disabled": True}}
    assert r["button_plan_later"] == "Replace image and prepare artwork"
    assert "New image: sailboat_red.png" in r["confirm_image"]
    assert r["after_image"] == {"status": "ARTWORK_READY_NOT_PLANNED", "candidates": 0, "source": "sailboat_red.png",
                                "previous_image": True}
    # Rectangular: width and height pre-filled; a change then Cancel leaves the project as it was.
    from layerforge_l1.app.workspace import sheet_geometry
    g = sheet_geometry(225, 1, 180)  # the band note measures this project's own rectangular sheet
    shown = lambda v: f"{+round(v, 2):g}"
    assert r["rect"] == {"width": "225", "height": "180", "band": f"Artwork {shown(g['artwork_mm'][0])} × {shown(g['artwork_mm'][1])} mm "
                                                                    f"inside a {shown(g['perimeter_band_mm'])} mm border"}
    assert r["rect_button"] == {"label": "Apply and plan again", "disabled": False}  # the page was reloaded: unticked
    assert r["rect_after"]["hash"].endswith("/proposal") and r["rect_after"]["settings"] == rect_settings
    assert r["rect_reopened"] == "180" and r["phone_no_hscroll"] is True
    assert r["replan"] == "done" and r["review"] == "done"
    assert r["kit_title"] == "Kit from a previous image"
