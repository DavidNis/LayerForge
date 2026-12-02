"""Kit downloads (Export split button): the complete kit zip and the STL + STEP zip are made from the files already
in the kit folder (nothing is exported again); the STL + STEP zip holds exactly the layers' and the display frame's
STL and STEP files, byte for byte.  The project uses the project-owned sailboat fixture."""

from __future__ import annotations

import io
import urllib.error
import urllib.request
import zipfile

import pytest

from test_l4_app import SAILBOAT, start


@pytest.fixture()
def app(tmp_path):
    server, client = start(tmp_path / "workspace")
    yield client, tmp_path / "workspace"
    server.shutdown()
    server.server_close()


def _get(url: str) -> tuple[int, bytes, str]:
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.read(), r.headers.get("Content-Disposition", "")
    except urllib.error.HTTPError as error:
        return error.code, error.read(), ""


def test_stl_step_zip_is_the_kits_own_cad_files(app) -> None:
    client, workspace = app
    name = client.ok("POST", "/api/projects?filename=sailboat_512.png&scale=1&outer_mm=200", raw=SAILBOAT.read_bytes())["project"]
    client.wait(client.state(name)["job"])
    client.run(name, "review", {"candidate": client.state(name)["proposal"]["selected"]})
    kit_id = client.run(name, "kits", {"frame": {"top_cap": True}})["result"]["kit"]
    kit = client.state(name)["kits"][0]
    assert kit["cad_zip_url"] == f"/api/projects/{name}/kits/{kit_id}/zip?content=cad"
    folder = workspace / name / "kits" / kit_id
    before = {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()}

    status, data, disposition = _get(client.base + kit["cad_zip_url"])
    assert status == 200 and f'filename="{name}_{kit_id}_stl_step.zip"' in disposition
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = sorted(archive.namelist())
        prefix = f"{name}_{kit_id}/"
        expected = sorted(prefix + p.relative_to(folder).as_posix() for p in folder.rglob("*")
                          if p.is_file() and p.parent.relative_to(folder).as_posix() in ("cad/stl", "cad/step", "frame/stl", "frame/step"))
        assert names == expected
        layers = len(kit["assembly"])
        assert sum(n.endswith(".stl") for n in names) == layers + 2 and sum(n.endswith(".step") for n in names) == layers + 2
        for n in names:  # byte-identical to the kit's own files
            assert archive.read(n) == (folder / n[len(prefix):]).read_bytes(), n

    status, data, disposition = _get(client.base + kit["zip_url"])
    assert status == 200 and f'filename="{name}_{kit_id}.zip"' in disposition
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert f"{name}_{kit_id}/print_kit.json" in archive.namelist()
        assert len(archive.namelist()) == len(before)  # the complete kit: every file

    status, data, _ = _get(client.base + f"/api/projects/{name}/kits/{kit_id}/zip?content=everything")
    assert status == 400 and b"content must be one of" in data
    # Downloads read the kit; nothing in it was written again.
    assert {p: p.stat().st_mtime_ns for p in folder.rglob("*") if p.is_file()} == before
