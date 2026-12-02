"""Project display name (inline rename): editable metadata in ``<project>/display.json``.  The project's id (its
folder and URLs), files, plans and print kits are unchanged, nothing becomes stale, and the name survives an app
restart.  The project uses the project-owned sailboat fixture."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from test_bambu3mf import P1S, fake_profiles  # noqa: F401  (synthetic Bambu presets, module fixture)
from test_l4_app import BROWSERS, ROOT, SAILBOAT, _node_ok, start


def _tree(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.fixture()
def project(tmp_path):
    server, client = start(tmp_path / "workspace")
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=200", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    client.run(name, "kits", {})
    yield server, client, tmp_path / "workspace", name
    server.shutdown()
    server.server_close()


def test_display_name_is_metadata_only_and_survives_a_restart(project) -> None:
    server, client, workspace, name = project
    state = client.state(name)
    assert state["display_name"] == name  # until renamed, the id is shown
    before = _tree(workspace / name)
    kit_before = {k: state["kits"][0][k] for k in ("id", "stale", "status")}

    out = client.ok("POST", f"/api/projects/{name}/display-name", {"display_name": "  Sailboat \\t for   Mia  ".replace("\\t", "\t")})
    assert out == {"name": name, "display_name": "Sailboat for Mia"}  # trimmed, inner whitespace as single spaces
    state = client.state(name)
    assert state["name"] == name and state["display_name"] == "Sailboat for Mia"
    assert {p["name"]: p["display_name"] for p in client.ok("GET", "/api/projects")["projects"]} == {name: "Sailboat for Mia"}
    # Only display.json was added: the folder, files, plans and kits are as they were, nothing is stale.
    after = _tree(workspace / name)
    assert set(after) - set(before) == {"display.json"} and {k: after[k] for k in before} == before
    assert {k: state["kits"][0][k] for k in ("id", "stale", "status")} == kit_before
    assert json.loads((workspace / name / "project.json").read_text(encoding="utf-8"))["name"] == name
    assert (workspace / name / "kits" / kit_before["id"] / "print_kit.json").is_file()

    # App restart: a new server on the same workspace shows the same name.
    server.shutdown()
    server.server_close()
    server2, client2 = start(workspace)
    try:
        assert client2.state(name)["display_name"] == "Sailboat for Mia"
        assert client2.ok("GET", "/api/projects")["projects"][0]["display_name"] == "Sailboat for Mia"
    finally:
        server2.shutdown()
        server2.server_close()


@pytest.mark.parametrize("bad, reason", [("", "cannot be empty"), ("   \t ", "cannot be empty"), (None, "cannot be empty"),
                                         (42, "cannot be empty"), ("x" * 121, "longer than 120"), ("bell\x07", "control characters")])
def test_unusable_names_are_refused_and_nothing_is_written(project, bad, reason) -> None:
    _, client, workspace, name = project
    status, error = client.call("POST", f"/api/projects/{name}/display-name", {"display_name": bad})
    assert status == 400 and reason in error["error"]["message"], error
    assert not (workspace / name / "display.json").exists() and client.state(name)["display_name"] == name


def test_unknown_project_is_refused(project) -> None:
    _, client, _, _ = project
    status, _ = client.call("POST", "/api/projects/no_such_project/display-name", {"display_name": "x"})
    assert status in (400, 404)


def test_browser_inline_rename(project) -> None:
    _, client, workspace, name = project
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if not _node_ok() or browser is None:
        pytest.skip("needs Node >= 22 and Edge/Chrome to drive the UI in a real browser")
    shots = ROOT / "artifacts" / "project_rename_v1"
    run = subprocess.run(["node", str(ROOT / "tests" / "e2e" / "drive_rename.mjs"), client.base + "/", str(browser), name, str(shots)],
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    lines = [line for line in run.stdout.splitlines() if line.startswith("{")]
    assert lines, run.stderr[-3000:]
    r = json.loads(lines[-1])
    assert r["ok"], r.get("error", "") + "\n" + run.stderr[-3000:]
    assert r["console_errors"] == []
    assert r["title_before"] == name
    assert r["field"] == {"value": name, "focused": True, "selected": True}
    assert r["after_escape"] == name and r["after_x"] == name  # cancelled: nothing saved
    assert r["empty"]["still_editing"] is True and "Enter a name" in r["empty"]["error"]
    assert r["after_enter"] == "Sailboat for Mia" and r["selector"].startswith("Sailboat for Mia · ")
    assert r["hash"].startswith(f"#/{name}/")  # the id in the URL is unchanged
    assert r["after_reload"] == "Sailboat · Mia"
    assert r["list"] == [{"text": "Sailboat · Mia", "href": f"#/{name}"}]
    assert json.loads((workspace / name / "display.json").read_text(encoding="utf-8"))["display_name"] == "Sailboat · Mia"


# -- export file names follow the display name (new exports only) ----------------------------------------------
def _disposition(url: str) -> tuple[str, str, bytes]:
    import re
    import urllib.parse
    import urllib.request

    with urllib.request.urlopen(url) as r:
        header, body = r.headers["Content-Disposition"], r.read()
    exact = urllib.parse.unquote(re.search(r"filename\*=UTF-8''(\S+)", header).group(1))
    return header, exact, body


def test_new_exports_use_the_display_name(tmp_path, monkeypatch, fake_profiles) -> None:
    import io
    import zipfile

    from layerforge_l1.core import bambu3mf

    monkeypatch.setattr(bambu3mf, "find_profiles", lambda: fake_profiles)
    monkeypatch.setattr(bambu3mf, "find_bambu_studio", lambda: None)
    server, client = start(tmp_path / "workspace")
    try:
        name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=200", raw=SAILBOAT.read_bytes())["project"]
        client.wait(client.state(name)["job"])
        client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
        old = client.run(name, "kits", {"bambu_printer": P1S})["result"]["kit"]  # built before the rename
        old_3mf = client.state(name)["kits"][0]["bambu"]["url"]
        assert old_3mf == f"/api/projects/{name}/kits/{old}/3mf"
        _, exact, old_body = _disposition(client.base + old_3mf)
        assert exact == f"{name}_P1S.3mf"
        stored = workspace_kit_3mf(tmp_path / "workspace" / name / "kits" / old)
        assert stored.name == f"{name}_P1S.3mf" and stored.read_bytes() == old_body

        client.ok("POST", f"/api/projects/{name}/display-name", {"display_name": "Sailboat · Mia"})
        new = client.run(name, "kits", {"bambu_printer": P1S})["result"]["kit"]
        kits = {k["id"]: k for k in client.state(name)["kits"]}
        # The new kit's Bambu Studio project is named after the display name.
        assert workspace_kit_3mf(tmp_path / "workspace" / name / "kits" / new).name == "Sailboat · Mia_P1S.3mf"
        _, exact, _ = _disposition(client.base + kits[new]["bambu"]["url"])
        assert exact == "Sailboat · Mia_P1S.3mf"
        # The old kit is unchanged (same stored file and bytes); its download follows the current name.
        header, exact, body = _disposition(client.base + kits[old]["bambu"]["url"])
        assert exact == "Sailboat · Mia_P1S.3mf" and header.startswith("attachment;") and body == old_body
        assert workspace_kit_3mf(tmp_path / "workspace" / name / "kits" / old) == stored and stored.read_bytes() == old_body
        # Zips are made when downloaded: file name and top folder follow the current display name, for any kit.
        client.run(name, f"kits/{old}/step", {})  # (3MF-first kits: their STEP files first, D-V3-064)
        header, exact, body = _disposition(client.base + kits[old]["cad_zip_url"])
        assert exact == f"Sailboat · Mia_{old}_stl_step.zip" and header.startswith("attachment; filename=\"Sailboat _ Mia_")
        client.run(name, f"kits/{new}/step", {})  # (the new kit is 3MF-first: its STEP files first)
        _, exact, body = _disposition(client.base + kits[new]["zip_url"])
        assert exact == f"Sailboat · Mia_{new}.zip"
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            assert all(n.startswith(f"Sailboat · Mia_{new}/") for n in archive.namelist())
        # Characters not allowed in file names are replaced; a name with nothing usable falls back to the id.
        client.ok("POST", f"/api/projects/{name}/display-name", {"display_name": 'Boat: "A/B"?'})
        _, exact, _ = _disposition(client.base + kits[old]["zip_url"])
        assert exact.endswith(f"_{old}.zip") and not set('<>:"/\|?*') & set(exact)
        client.ok("POST", f"/api/projects/{name}/display-name", {"display_name": "..."})
        _, exact, _ = _disposition(client.base + kits[old]["zip_url"])
        assert exact == f"{name}_{old}.zip"
    finally:
        server.shutdown()
        server.server_close()


def workspace_kit_3mf(kit: Path) -> Path:
    """The Bambu Studio project stored in a kit folder (its only .3mf)."""

    (found,) = list((kit / "bambu").glob("*.3mf"))
    return found


def urllib_unquote(value: str) -> str:
    import urllib.parse

    return urllib.parse.unquote(value)
