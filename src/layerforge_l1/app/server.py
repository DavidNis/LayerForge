"""Local HTTP server for the L4 application (Python standard library only).

``python -m layerforge_l1 app`` serves the single-page UI in ``static/`` and a
small JSON API on 127.0.0.1.  Long operations are submitted to ``JobRunner``
and return a job id at once; the page polls ``/api/jobs/<id>`` for progress.

    GET  /api/info                              version, edit ops, presets, physical status
    GET  /api/projects                          project list
    GET  /api/sheet-geometry?outer_mm=&scale=&height_mm=  sheet, artwork and perimeter band the planner would use
    POST /api/projects?filename=&scale=&...     body = image bytes -> project + L1 proposal job
    GET  /api/projects/<p>                      project state (+ active or latest job)
    GET  /api/projects/<p>/issues               issue inspector: located diagnostics and the images to show them on
    POST /api/projects/<p>/issues/review        {keys, state}: Needs review / Fix later / Accept risk (decision only)
    POST /api/projects/<p>/propose              re-run the L1 proposal (before a review exists)
    POST /api/projects/<p>/settings/thresholds  {material_width_mm?, cutout_width_mm?} | {reset: true}: physical thresholds
    POST /api/projects/<p>/artwork/preview      {"at_px", "box_px"?, "color"?, "source"?} -> region / recolor preview
    POST /api/projects/<p>/artwork/sample       {"at_px"} -> eyedropper color
    POST /api/projects/<p>/artwork/fit          {"margin"?, "anchor_cut_edges"?, "manual"?} -> Fit Artwork to Canvas preview
    POST /api/projects/<p>/artwork/simplify     {"exclude"?: [tip ids]} -> Simplify tiny tips suggestion (nothing applied)
    POST /api/projects/<p>/artwork/apply        {"op", "preview_id"} -> one artwork recolor, saved
    POST /api/projects/<p>/artwork/undo         {} or {"keep": n} -> undo last / revert artwork edits
    POST /api/projects/<p>/artwork/verify       replay the artwork edit log from its base
    POST /api/projects/<p>/artwork/session/<a>  a = add {"op"} | undo | redo | discard | save: unsaved working session
    POST /api/projects/<p>/artwork/replan       plan sheets from the edited artwork (job; keeps the attempt)
    POST /api/projects/<p>/review               {"candidate"} -> start the L2 review
    POST /api/projects/<p>/edit                 {"op": {...}} -> one L2 edit, saved and validated
    POST /api/projects/<p>/edit/check           {"op": {...}} -> dry run: change kind + validation (not saved)
    POST /api/projects/<p>/undo                 {} or {"keep": n} -> undo last / revert to n edits
    POST /api/projects/<p>/verify               replay the edit log from the base
    POST /api/projects/<p>/printability         {"process"} -> L3 estimate of the current draft
    POST /api/projects/<p>/kits                 {"process", "bambu_printer"?, "frame"?} -> L3 print kit
    POST /api/projects/<p>/frame                {"frame", "process"?} -> display frame plan (dimensions, checks)
    POST /api/projects/<p>/frame/preview        {"frame", "process"?} -> job: frame CAD + sheets for the 3D view
    POST /api/projects/<p>/reimport/check       {"settings", "image_sha256"}: what applying the Import form changes / loses
    POST /api/projects/<p>/reimport?<settings>&filename=&plan=&confirm=   (raw image or empty body) job: re-import
    POST /api/projects/<p>/display-name        {"display_name": ...}: the name shown (the id, folder and kits stay)
    POST /api/projects/<p>/kits/<k>/verify      check the kit's checksums
    POST /api/projects/<p>/kits/<k>/step        job: make (or reuse) the layer STEP files of a 3MF-first kit
    POST /api/projects/<p>/kits/<k>/delete      delete the kit's folder and record entry (not while a job runs)
    POST /api/projects/<p>/kits/<k>/open        show the kit folder in the file manager (desktop app only)
    GET  /api/projects/<p>/kits/<k>/zip         download the kit (?content=cad: only its STL + STEP files)
    GET  /api/projects/<p>/kits/<k>/3mf         the kit's Bambu Studio project, named after the current project name
    GET  /api/jobs/<id>                         job status, progress events, result or error
    POST /api/jobs/<id>/cancel                  stop a planning job (cooperative; reported "cancelled" after clean-up)
    GET  /files/<p>/<path>                      a file inside a project (previews, kit files)
"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .. import __version__
from ..core.bambu3mf import environment as bambu_environment
from ..core.editing import EDIT_OPS
from ..core.model import read_bytes
from .jobs import JobConflict, JobRunner, describe_error
from .lifecycle import Lifecycle
from .workspace import (MAX_UPLOAD_BYTES, PHYSICAL_STATUS, SCALES, AppError, Workspace, check_detail_decisions,
                        process_presets, sheet_geometry)

STATIC = Path(__file__).resolve().parent / "static"
MAX_JSON_BYTES = 1024 * 1024
TYPES = {".stl": "model/stl", ".step": "model/step", ".md": "text/markdown; charset=utf-8",
         ".json": "application/json", ".sha256": "text/plain; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8"}


def open_folder(folder: Path) -> None:
    """Show a folder in the system file manager (desktop sessions only)."""

    if sys.platform == "win32":
        os.startfile(folder)  # type: ignore[attr-defined]  # noqa: S606 - a verified kit directory
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(folder)])
    else:
        subprocess.Popen(["xdg-open", str(folder)])


class App:
    def __init__(self, workspace: Path, open_folders: bool = False) -> None:
        self.workspace = Workspace(workspace)
        self.jobs = JobRunner()
        # Only an interactive desktop session may open file-manager windows (not headless/tests).
        self.open_folders = open_folders
        # Requests in progress when the launcher window stops the server (``lifecycle``).
        self.lifecycle = Lifecycle()

    # Planning jobs: their output goes to a staging folder until they finish, so they can be stopped safely
    # (``core/cancel.py``).  Other jobs (review start, widening, kits, accept/restore ...) run to the end.
    CANCELLABLE = frozenset({"propose", "artwork_replan", "resize_retry", "upscale_retry", "resize_search",
                             "start_review", "reimport"})

    def submit(self, kind: str, project: str, work: Callable[[Callable[..., None]], Any]) -> dict[str, Any]:
        self.workspace.path(project)  # unknown project -> AppError before queueing
        return self.jobs.submit(kind, project, work, cancellable=kind in self.CANCELLABLE).to_json()


def attachment(filename: str) -> str:
    """Content-Disposition for a download: an ASCII ``filename`` (other characters as "_") and the exact UTF-8
    name in ``filename*`` (RFC 6266 / 5987; browsers use it), so display names in any language work."""

    from urllib.parse import quote

    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename)
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(filename, safe="")}'


def _state_settled(ws: Workspace, name: str) -> dict[str, Any]:
    """The project state, read again if a running job moved one of its folders while it was being read (a candidate
    switch or a restore moves ``review/`` aside for a moment): a file that existed a moment ago is then missing.
    Observed as a 500 on GET /api/projects/<p> during a switch; nothing is changed, the read is only repeated."""

    for attempt in range(4):
        try:
            return ws.state(name)
        except FileNotFoundError:
            if attempt == 3:
                raise
            time.sleep(0.25)
    raise AssertionError("unreachable")


class Handler(BaseHTTPRequestHandler):
    server_version = f"LayerForge/{__version__}"

    def __init__(self, *args: Any, app: App, **kwargs: Any) -> None:
        self.app = app
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - signature of the base class
        if args and str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write("[app] " + format % args + "\n")

    # -- responses ---------------------------------------------------------------------
    def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, value: Any, status: int = 200) -> None:
        self._send(status, json.dumps(value).encode("utf-8"), "application/json")

    def _error(self, status: int, message: str, **extra: Any) -> None:
        self._drain_body()
        self._json({"error": {"message": message, **extra}}, status)

    def _file(self, path: Path) -> None:
        kind = TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._send(200, read_bytes(path), kind)  # a review file may be replaced while it is served

    def _body(self, limit: int = MAX_JSON_BYTES) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise AppError(f"request body is larger than {limit // (1024 * 1024)} MB")
        self._body_read = True
        return self.rfile.read(length) if length else b""

    def _drain_body(self) -> None:
        """Read a request body the reply does not need (an error before the body was read): closing a socket
        with unread data resets it on Windows, and the client could lose the reply. Too large: just close."""

        if getattr(self, "_body_read", False) or self.command != "POST":
            return
        self._body_read = True
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if 0 < length <= MAX_UPLOAD_BYTES:
            self.rfile.read(length)
        elif length:
            self.close_connection = True

    def _json_body(self) -> dict[str, Any]:
        raw = self._body()
        try:
            value = json.loads(raw or b"{}")
        except json.JSONDecodeError as error:
            raise AppError(f"request body is not JSON: {error}") from None
        if not isinstance(value, dict):
            raise AppError("request body must be a JSON object")
        return value

    # -- dispatch ------------------------------------------------------------------------
    def do_HEAD(self) -> None:  # noqa: N802 - http.server naming
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch(self._get)

    def do_POST(self) -> None:  # noqa: N802
        if self.headers.get("Origin") not in (None, f"http://{self.headers.get('Host')}"):
            self._error(403, "cross-origin requests are not accepted")
            return
        self._dispatch(self._post)

    def _dispatch(self, route: Callable[[list[str], dict[str, list[str]]], None]) -> None:
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.split("/") if p]
        lifecycle = self.app.lifecycle
        if not lifecycle.request_started():
            self._error(503, "LayerForge is closing. Double-click LayerForge.exe to start it again.", closing=True)
            return
        try:
            self._route(route, url, parts)
        finally:
            lifecycle.request_finished()

    def _route(self, route: Callable[[list[str], dict[str, list[str]]], None], url: Any, parts: list[str]) -> None:
        try:
            try:
                route(parts, parse_qs(url.query))
            except ConnectionError:
                raise
            except JobConflict as error:
                self._error(409, str(error))
            except AppError as error:
                self._error(404 if str(error).startswith("no ") else 400, str(error))
            except Exception as error:  # noqa: BLE001 - report instead of dropping the connection
                import traceback

                traceback.print_exc()
                self._error(500, describe_error(error)["message"], hint=describe_error(error).get("hint"))
        except ConnectionError:  # the client left (page closed or reloaded) before the reply was written:
            self.close_connection = True  # nobody to answer; not a server error, so no 500 and no traceback

    def _get(self, parts: list[str], query: dict[str, list[str]]) -> None:
        ws = self.app.workspace
        if not parts:
            self._file(STATIC / "index.html")
        elif parts[0] == "static" and len(parts) == 2 and (STATIC / parts[1]).is_file():
            self._file(STATIC / parts[1])
        elif parts[0] == "files" and len(parts) >= 3:
            self._file(ws.file(parts[1], "/".join(parts[2:])))
        elif parts == ["api", "info"]:
            self._json({"version": __version__, "workspace": ws.root.as_posix(), "edit_ops": list(EDIT_OPS),
                        "scales": list(SCALES), "physical": PHYSICAL_STATUS, "process_presets": process_presets(),
                        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024), "bambu": bambu_environment(),
                        "can_open_folders": self.app.open_folders})
        elif parts == ["api", "projects"]:
            self._json({"projects": ws.projects()})
        elif parts == ["api", "sheet-geometry"]:
            first = lambda key: (query.get(key) or [None])[0]
            self._json(sheet_geometry(first("outer_mm"), first("scale") or 1, first("height_mm")))
        elif len(parts) == 3 and parts[:2] == ["api", "projects"]:
            state = _state_settled(ws, parts[2])
            job = self.app.jobs.active(parts[2]) or self.app.jobs.latest(parts[2])
            state["job"] = job.to_json() if job else None
            self._json(state)
        elif len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "issues":
            active = self.app.jobs.active(parts[2])
            if active is not None:  # a running job may be replacing the stack or the estimate
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; inspect when it has finished")
            self._json(ws.issues(parts[2]))
        elif len(parts) == 6 and parts[:2] == ["api", "projects"] and parts[3] == "kits" and parts[5] == "3mf":
            path, filename = ws.kit_3mf(parts[2], parts[4])
            self._send(200, path.read_bytes(), "model/3mf", {"Content-Disposition": attachment(filename)})
        elif len(parts) == 6 and parts[:2] == ["api", "projects"] and parts[3] == "kits" and parts[5] == "zip":
            content = (query.get("content") or ["all"])[0]
            data = ws.kit_zip(parts[2], parts[4], content)
            self._send(200, data, "application/zip",
                       {"Content-Disposition": attachment(ws.kit_zip_filename(parts[2], parts[4], content))})
        elif len(parts) == 3 and parts[:2] == ["api", "jobs"]:
            job = self.app.jobs.get(parts[2])
            if job is None:
                self._error(404, f"no job {parts[2]} (jobs are kept until the app restarts)")
            else:
                self._json(job.to_json())
        else:
            self._error(404, f"no such page: {self.path}")

    def _post(self, parts: list[str], query: dict[str, list[str]]) -> None:
        ws, app = self.app.workspace, self.app
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "cancel":
            self._drain_body()  # the reply does not need the body; unread, it can reset the socket (Windows)
            try:
                job = app.jobs.cancel(parts[2])
            except KeyError:
                self._error(404, f"no job {parts[2]}")
                return
            self._json(job.to_json())
            return
        if parts == ["api", "projects"]:
            settings = {k: v[0] for k, v in query.items()}
            filename = settings.pop("filename", "")
            plan = settings.pop("plan", "1") not in ("0", "false")  # 0: intake only, edit colors before planning
            data = self._body(MAX_UPLOAD_BYTES)
            name = ws.create(filename, data, settings)
            job = app.submit("propose", name, partial(ws.propose, name, plan=plan))
            self._json({"project": name, "job": job}, 201)
            return
        if len(parts) < 4 or parts[:2] != ["api", "projects"]:
            self._error(404, f"no such action: {self.path}")
            return
        name, action = parts[2], parts[3]
        if action == "reimport" and len(parts) == 4:  # the Import form of an existing project: raw image (or none)
            # Empty values count here (an empty height makes the sheet square again).
            settings = {k: v[0] for k, v in parse_qs(urlparse(self.path).query, keep_blank_values=True).items()}
            filename = settings.pop("filename", "")
            plan = settings.pop("plan", "1") not in ("0", "false")  # 0: prepare the artwork, plan later
            confirm = settings.pop("confirm", "0") in ("1", "true")
            data = self._body(MAX_UPLOAD_BYTES)
            ws.reimport_preflight(name, filename, data, settings, confirm)  # refused now, not in the job
            job = app.submit("reimport", name, partial(ws.reimport, name, filename, data, settings, plan, confirm))
            self._json({"job": job}, 202)
            return
        body = self._json_body()
        if action == "reimport" and len(parts) == 5 and parts[4] == "check":
            self._json(ws.reimport_check(name, body.get("settings") or {}, body.get("image_sha256")))
            return
        if action == "delete" and len(parts) == 4:
            active = app.jobs.active(name)
            if active is not None:  # a running job writes into the folder
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; delete it when it has finished")
            self._json(ws.delete_project(name))
            return
        if action == "issues" and len(parts) == 5 and parts[4] == "review":
            active = app.jobs.active(name)
            if active is not None:  # a running job may be replacing the stack the issues are about
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; review issues when it has finished")
            self._json(ws.review_issues(name, body.get("keys"), body.get("state")))
            return
        if action == "settings" and len(parts) == 5 and parts[4] == "thresholds":
            active = app.jobs.active(name)
            if active is not None:  # a running job plans or checks with the current values
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; change the settings when it has finished")
            self._json(ws.set_thresholds(name, body))
            return
        if action == "resize" and len(parts) == 5 and parts[4] in ("search", "preview", "retry"):
            ws.refuse_if_unsaved(name, "a physical resize")  # it plans the saved artwork: refused now
        if action == "propose" and len(parts) == 4:
            decisions = body.get("detail_decisions")
            if decisions is not None:
                decisions = check_detail_decisions(decisions)  # a bad request fails now, not in the job
            clean = body.get("clean_speckles")
            if clean is not None and not isinstance(clean, bool):
                raise AppError("clean_speckles must be true or false")
            ws.refuse_if_artwork_edited(name, "re-running intake")
            job = app.submit("propose", name, partial(ws.propose, name, decisions=decisions,
                                                      plan=body.get("plan", True) is not False, clean_speckles=clean))
        elif action == "resize" and len(parts) == 5 and parts[4] == "analyze":
            ws.resize_subject(name)  # something to assess; checked now, not in the job
            job = app.submit("resize_analysis", name, partial(ws.resize_analysis, name, body.get("process"),
                                                              body.get("bambu_printer")))
        elif action == "resize" and len(parts) == 5 and parts[4] == "search":
            _, _, analysis = ws.current_analysis(name)
            if not analysis.get("trial_search", {}).get("available"):
                raise AppError("trial planning is only offered for a failed proposal whose failure widths cannot predict")
            job = app.submit("resize_search", name, partial(ws.resize_search, name))
        elif action == "resize" and len(parts) == 5 and parts[4] == "preview":
            _, _, analysis = ws.current_analysis(name)
            size = ws.check_size(body.get("width_mm", body.get("size_mm")), analysis, body.get("height_mm"))
            job = app.submit("resize_preview", name, partial(ws.resize_preview, name, size))
        elif action == "resize" and len(parts) == 5 and parts[4] == "retry":
            args = (body.get("preview_id"), body.get("approve_size"), body.get("approve_changes"))
            ws.check_resize_retry(name, *args)  # stale preview or missing approval: refused now
            job = app.submit("resize_retry", name, partial(ws.resize_retry, name, *args))
        elif action == "upscale" and len(parts) == 5 and parts[4] == "preview":
            factor = ws.check_factor(body.get("factor"))
            ws.failed_proposal(name)  # only for a failed proposal; checked now, not in the job
            job = app.submit("upscale_preview", name, partial(ws.upscale_preview, name, factor))
        elif action == "upscale" and len(parts) == 5 and parts[4] == "retry":
            args = (body.get("factor"), body.get("preview_id"), body.get("approve_changes"))
            ws.check_upscale_retry(name, *args)  # stale preview, missing approval or memory: refused now
            job = app.submit("upscale_retry", name, partial(ws.upscale_retry, name, *args))
        elif action == "artwork" and len(parts) == 5 and parts[4] in ("preview", "sample", "apply", "undo", "verify", "fit", "simplify"):
            active = app.jobs.active(name)
            if active is not None:  # a running job reads or replaces the artwork
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; edit the artwork when it has finished")
            if parts[4] == "preview":
                self._json(ws.artwork_preview(name, body))
            elif parts[4] == "sample":
                self._json(ws.artwork_sample(name, body.get("at_px")))
            elif parts[4] == "fit":
                self._json(ws.artwork_fit(name, body))
            elif parts[4] == "simplify":
                self._json(ws.artwork_simplify(name, body))
            elif parts[4] == "apply":
                self._json(ws.artwork_apply(name, body.get("op"), body.get("preview_id")))
            elif parts[4] == "undo":
                self._json(ws.artwork_undo(name, body.get("keep")))
            else:
                self._json(ws.artwork_verify(name))
            return
        elif action == "artwork" and len(parts) == 6 and parts[4] == "session":
            active = app.jobs.active(name)
            if active is not None:  # a running job reads or replaces the artwork
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; edit the artwork when it has finished")
            self._json(ws.artwork_session(name, parts[5], body))
            return
        elif action == "artwork" and len(parts) == 5 and parts[4] == "replan":
            ws.check_artwork_replan(name)  # nothing to plan, or a log that does not replay: refused now
            job = app.submit("artwork_replan", name, partial(ws.artwork_replan, name))
        elif action == "plan" and len(parts) == 5 and parts[4] == "accept":
            ws.check_accept(name)  # nothing planned, unsaved or inconsistent: refused now
            job = app.submit("accept_plan", name, partial(ws.accept_plan, name))
        elif action == "plan" and len(parts) == 5 and parts[4] == "restore":
            ws.check_restore(name)  # no accepted plan, or nothing to restore: refused now
            job = app.submit("restore_plan", name, partial(ws.restore_plan, name))
        elif action == "review" and len(parts) == 4:
            widen = ws.check_widening_choice(body.get("widen_openings"))
            ws.refuse_if_thresholds_stale(name, "reviewing a candidate")  # refused now, not in the job
            job = app.submit("start_review", name, partial(ws.start_review, name, str(body.get("candidate", "")),
                                                           widen_openings=widen))
        elif action == "widen" and len(parts) == 4:
            ws.check_widen(name)  # no review, or nothing changed since the last widening: refused now
            job = app.submit("widen", name, partial(ws.widen, name))
        elif action == "edit" and len(parts) == 5 and parts[4] == "check":
            active = app.jobs.active(name)
            if active is not None:  # a running job may be writing the draft
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; check when it has finished")
            self._json(ws.check_edit(name, body.get("op")))
            return
        elif action == "edit" and len(parts) == 4:
            job = app.submit("edit", name, partial(ws.apply_edit, name, ws.check_op(body.get("op"))))
        elif action == "undo" and len(parts) == 4:
            job = app.submit("undo", name, partial(ws.undo, name, body.get("keep")))
        elif action == "verify" and len(parts) == 4:
            job = app.submit("verify", name, partial(ws.verify, name))
        elif action == "printability" and len(parts) == 4:
            job = app.submit("printability", name, partial(ws.printability, name, body.get("process")))
        elif action == "kits" and len(parts) == 4:
            ws.check_artwork_matches_stack(name)  # refused now, not in the job
            job = app.submit("kit", name, partial(ws.build_kit, name, body.get("process"), bambu_printer=body.get("bambu_printer"),
                                                  frame_values=body.get("frame")))
        elif action == "frame" and len(parts) == 4:
            active = app.jobs.active(name)
            if active is not None:  # a running job may be replacing the reviewed stack
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; try again when it has finished")
            self._json(ws.frame_plan(name, body.get("frame"), body.get("process")))
            return
        elif action == "frame" and len(parts) == 5 and parts[4] == "preview":
            job = app.submit("frame_preview", name, partial(ws.frame_preview, name, body.get("frame"), body.get("process")))
        elif action == "display-name" and len(parts) == 4:
            self._json(ws.set_display_name(name, body.get("display_name")))
            return
        elif action == "kits" and len(parts) == 6 and parts[5] == "step":
            ws.kit_folder(name, parts[4])  # unknown kit -> refused now, not in the job
            job = app.submit("kit_step", name, partial(ws.kit_step, name, parts[4]))
        elif action == "kits" and len(parts) == 6 and parts[5] == "verify":
            self._json(ws.verify_kit(name, parts[4]))
            return
        elif action == "kits" and len(parts) == 6 and parts[5] == "delete":
            active = app.jobs.active(name)
            if active is not None:  # a running kit job saves the kit list when it finishes
                raise JobConflict(f"'{active.kind}' is still {active.status} for this project; delete the kit when it has finished")
            self._json(ws.delete_kit(name, parts[4]))
            return
        elif action == "kits" and len(parts) == 6 and parts[5] == "open":
            if not app.open_folders:
                raise AppError("opening folders is only available in the desktop app")
            folder = ws.kit_folder(name, parts[4])
            open_folder(folder)
            self._json({"kit": parts[4], "opened": folder.as_posix()})
            return
        else:
            self._error(404, f"no such action: {self.path}")
            return
        self._json({"job": job}, 202)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR lets a second server bind a port that is already in use (requests
    # then reach either process); claim the port exclusively so an occupied port fails to bind.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


_PRELOAD = threading.Lock()
_preloaded = False


def _preload_cad() -> None:
    """Import the CAD stack (CadQuery / OCP via ``geometry.py``: ~1.5 s, mostly holding the interpreter lock)
    once when the app starts, instead of inside the first Issues check of the first project opened, where it
    slowed the user's first artwork edits.  Nothing is computed; an import error is left for the real use."""

    try:
        from .. import geometry  # noqa: F401
    except Exception:  # noqa: BLE001 - reported where the geometry is actually used
        pass


def make_server(workspace: Path, host: str = "127.0.0.1", port: int = 8765,
                open_folders: bool = False) -> ThreadingHTTPServer:
    global _preloaded
    with _PRELOAD:
        if not _preloaded:  # once per process (the launcher may try several ports)
            _preloaded = True
            threading.Thread(target=_preload_cad, name="preload-cad").start()  # not a daemon: never cut mid-import
    app = App(workspace, open_folders)
    server = _Server((host, port), partial(Handler, app=app))
    server.app = app  # type: ignore[attr-defined]
    return server


def serve(workspace: Path, host: str, port: int, open_browser: bool) -> int:
    server = make_server(workspace, host, port, open_folders=open_browser and host in ("127.0.0.1", "localhost"))
    url = f"http://{host}:{server.server_address[1]}/"
    print(f"LayerForge app: {url}  (workspace {Path(workspace).resolve().as_posix()}; Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
