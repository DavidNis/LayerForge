"""Application projects on disk; every operation delegates to the approved core.

One project directory per artwork::

    project.json            app record: settings, chosen candidate, kit list
    source/<image>          the uploaded image, unchanged
    proposal/               L1 ``propose`` output (candidates, previews, proposal.json)
    review/                 L2 review project (``start_review``; saved after every edit)
    reviews/<candidate>/    reviews of other candidates of the same planning run, parked when the
                            user switched candidates (review/, draft/, printability/, artwork/,
                            issue_reviews.json, parked.json); archived with the proposal by a re-plan
    draft/                  cached views of the current review draft: state.json
                            (validation, inspection, last change), previews/
    printability/           L3 ``assess_printability`` estimate of the draft + maps
    kits/<kit id>/          L3 ``build_print_kit`` output
    artwork/                region recolors of the flat-color artwork (``core/artwork.py`` log),
                            not yet planned; moved to ``proposal/artwork_edits/`` by a re-plan

Planning, editing, validation, CAD and printability are not implemented here:
this module only calls ``propose``, ``review.*``, ``validate_stack``,
``assess_printability`` and ``build_print_kit`` and records their reports.  The
review project itself is the save format, so a project reloads after a restart.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shutil
import stat
import threading
import zipfile
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import asdict, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from .. import PROJECT_ROOT
from ..geometry_thresholds import DEFAULT_THRESHOLDS, ThresholdError, Thresholds
from ..core import review
from ..core.editing import EDIT_OPS, write_change_image
from ..core import cancel
from ..core.model import MANIFEST_NAME, StackError, file_sha256, replace_path
from ..core.validation import validate_stack

APP_SCHEMA = "layerforge.app_project"
APP_VERSION = "1.0.0"
PROCESS_PRESETS_DIR = PROJECT_ROOT / "fixtures" / "print_processes"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".jfif", ".jpe")  # .jfif/.jpe are JPEG files
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
SCALES = (1, 2, 4)
KIT_ID = re.compile(r"kit_\d{8}_\d{6}x*")  # ids made by ``build_kit``; nothing else is ever deleted
FRAME_RUN = re.compile(r"run_\d+")  # frame preview runs made by ``frame_preview``
# Why actions that rebuild the artwork from the source cannot keep region recolors (yet).
ARTWORK_LIMITS = {
    "Upscale & Retry": "it re-samples the source into a finer pixel grid, and recolors are recorded as exact pixel "
                       "regions of the current grid (mapping them onto new pixels is not implemented)",
    "re-running intake": "it rebuilds the flat-color artwork from the source with new intake settings or detail "
                         "choices, so the recolored regions may no longer exist as recorded",
}
PHYSICAL_STATUS = {
    "status": "NOT_VERIFIED",
    "note": "Only a real print reviewed by you (L-G10) can verify a result; no file or estimate does.",
}


class AppError(StackError):
    """A request the application cannot carry out as given (message is shown to the user)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> Any:
    if not Path(path).is_file():
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        # Core reports are written in place by running jobs; a read can catch one half-written.
        raise AppError(f"{Path(path).name} is being written or is incomplete; reload in a moment") from None


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(value, indent=2, default=_json_default) + "\n", encoding="utf-8")
    partial.replace(path)


def _json_default(value: Any) -> Any:
    if hasattr(value, "item"):
        return value.item()
    if hasattr(value, "tolist"):
        return value.tolist()
    if isinstance(value, Path):
        return value.as_posix()
    raise TypeError(f"not JSON serializable: {type(value)}")


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")[:48] or "project"


def _is_link(path: Path) -> bool:
    """A symlink or (Windows) directory junction: never followed when deleting."""

    return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda _: False)(path))


def _failure(path: Path, root_name: str, error: OSError) -> dict[str, str]:
    return {"path": path.as_posix().split(f"/{root_name}/", 1)[-1] if f"/{root_name}/" in path.as_posix()
            else path.name, "error": error.strerror or str(error)}


def _remove_link(path: Path, root_name: str) -> list[dict[str, str]]:
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            os.rmdir(path)  # a junction: removes the link, not the target's contents
        else:
            try:
                os.unlink(path)
            except IsADirectoryError:
                os.rmdir(path)
            except PermissionError:
                os.rmdir(path)  # directory symlink on Windows
        return []
    except OSError as error:
        return [_failure(path, root_name, error)]


def _remove_file(path: Path, root_name: str) -> list[dict[str, str]]:
    try:
        os.unlink(path)
        return []
    except PermissionError:
        try:  # read-only attribute (Windows): clear it once and retry
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(path)
            return []
        except OSError as error:
            return [_failure(path, root_name, error)]
    except FileNotFoundError:
        return []
    except OSError as error:
        return [_failure(path, root_name, error)]


def _remove_tree(root: Path, keep_last: str) -> tuple[int, list[dict[str, str]]]:
    """Delete ``root`` bottom-up without following links; ``keep_last`` (top level) goes last."""

    removed, failed = 0, []

    def walk(folder: Path) -> None:
        nonlocal removed
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name == keep_last and folder == root)
        except OSError as error:
            failed.append(_failure(folder, root.name, error))
            return
        for entry in entries:
            path = Path(entry.path)
            if folder == root and entry.name == keep_last and failed:
                continue  # keep the kit listed (and retryable) while anything else is left
            if entry.is_dir(follow_symlinks=False) and not _is_link(path):
                remove_dir(path)
                continue
            problems = _remove_link(path, root.name) if _is_link(path) else _remove_file(path, root.name)
            failed.extend(problems)
            removed += 0 if problems else 1

    def remove_dir(folder: Path) -> None:
        before = len(failed)
        walk(folder)
        try:
            os.rmdir(folder)
        except OSError as error:
            if len(failed) == before:  # otherwise not empty because of a failure already reported
                failed.append(_failure(folder, root.name, error))

    remove_dir(root)
    return removed, failed


def check_detail_decisions(decisions: Any) -> dict[str, dict[str, str]]:
    """``{detail id: {"action": "preserve" | "remove" | "adjust", "color": "#RRGGBB" (adjust)}}``."""

    if not isinstance(decisions, dict):
        raise AppError("detail_decisions must be an object of detail id -> decision")
    out = {}
    for key, value in decisions.items():
        if not (isinstance(key, str) and re.fullmatch(r"(color|removed)_\d{4}_\d{4}", key)):
            raise AppError(f"unknown intake detail id {key!r}")
        if not isinstance(value, dict) or value.get("action") not in ("preserve", "remove", "adjust"):
            raise AppError(f"{key}: action must be preserve, remove or adjust")
        entry = {"action": value["action"]}
        if value["action"] == "adjust":
            color = str(value.get("color", ""))
            if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                raise AppError(f"{key}: adjust needs a color #RRGGBB")
            entry["color"] = color.upper()
        out[key] = entry
    return out


def sheet_geometry_view(grid: Any) -> dict[str, Any]:
    """Sheet, artwork aperture and perimeter band of a ``StackGrid`` (its own properties; no new arithmetic)."""

    return {"sheet_mm": [round(v, 3) for v in grid.outer_mm],
            "artwork_mm": [round(grid.artwork_mm, 3), round(grid.artwork_height_mm, 3)],
            "perimeter_band_mm": round(grid.perimeter_band_mm, 3)}


def sheet_geometry(width_mm: Any, scale: Any, height_mm: Any = None) -> dict[str, Any]:
    """Geometry the planner would use for a sheet of this size and grid scale (``StackGrid.for_planner``)."""

    from ..core.model import StackGrid

    try:
        width = float(width_mm)
        height = None if height_mm in (None, "") else float(height_mm)
        scale = int(scale)
    except (TypeError, ValueError):
        raise AppError("outer_mm and height_mm must be numbers; scale an integer") from None
    if scale not in SCALES:
        raise AppError(f"scale must be one of {SCALES}")
    if not (width > 0 and (height is None or height > 0)):
        raise AppError("the sheet size must be positive")
    try:
        grid = StackGrid.for_planner(width, scale, height)
    except ValueError as error:
        raise AppError(str(error)) from None
    if grid.artwork_pixels < 1 or grid.artwork_rows < 1:
        raise AppError(f"a {width:g} mm sheet leaves no artwork inside the perimeter band")
    return sheet_geometry_view(grid)


def frame_config(values: dict[str, Any] | None):
    """A ``FrameConfig`` from form values (validated by ``FrameConfig`` itself)."""

    from ..core.display_frame import FrameConfig, FrameError

    try:
        return FrameConfig.from_dict(values)
    except FrameError as error:
        raise AppError(f"frame settings: {error}") from None


def process_from(values: dict[str, Any] | None):
    """A ``PrintProcess`` from form values (validated by ``PrintProcess`` itself)."""

    from ..core.printkit import PrintProcess

    if not values:
        return PrintProcess()
    known = {item.name: item for item in fields(PrintProcess)}
    unknown = sorted(set(values) - set(known))
    if unknown:
        raise AppError(f"unknown printer/process fields {unknown}")
    data: dict[str, Any] = {}
    for key, value in values.items():
        if known[key].type in ("float", float):
            try:
                data[key] = float(value)
            except (TypeError, ValueError):
                raise AppError(f"{key} must be a number, got {value!r}") from None
        else:
            data[key] = str(value)
    return PrintProcess(**data)


# Geometry-check reports (``assess_printability``) of the sheets shown, shared by the widening summary and
# the issue inspector: right after a review starts both check the same sheets.  The key is the content
# hash ``validate_stack`` uses (grid, target, frame, and per sheet id, color, thickness, rim, masks, exact
# geometry - everything the check reads) plus the process; reports are only read, never changed.  A check
# still running is shared too (a second caller waits for it instead of checking the same sheets again).
_GEOMETRY_CHECKS: "OrderedDict[tuple[str, str], Future]" = OrderedDict()
_GEOMETRY_CHECKS_LOCK = threading.Lock()


def geometry_check(stack: Any, process: Any) -> dict[str, Any]:
    from ..core.printkit import assess_printability
    from ..core.validation import validation_key

    key = (validation_key(stack), repr(sorted(asdict(process).items())) + str(id(assess_printability)))
    with _GEOMETRY_CHECKS_LOCK:
        entry = _GEOMETRY_CHECKS.get(key)
        owner = entry is None
        if owner:
            entry = _GEOMETRY_CHECKS[key] = Future()
            while len(_GEOMETRY_CHECKS) > 4:
                _GEOMETRY_CHECKS.popitem(last=False)
        else:
            _GEOMETRY_CHECKS.move_to_end(key)
    if owner:
        try:
            entry.set_result(assess_printability(stack, process))
        except BaseException as error:
            with _GEOMETRY_CHECKS_LOCK:
                if _GEOMETRY_CHECKS.get(key) is entry:
                    del _GEOMETRY_CHECKS[key]
            entry.set_exception(error)
            raise
    return entry.result()


def project_process(thresholds: Thresholds | None = None):
    """The default process of a project's own geometry checks (no printer process chosen): the generic
    process with the project's minimum cutout width as its opening threshold - not below the nozzle,
    since that printer cannot open narrower gaps at all (they are reported UNSUPPORTED either way).
    Default thresholds give exactly ``PrintProcess()``.  An explicitly chosen process (printability
    estimate, kit) keeps its own values."""

    from dataclasses import replace

    from ..core.printkit import PrintProcess

    process = PrintProcess()
    if thresholds is None or thresholds.cutout_is_default:
        return process
    cutout = thresholds.cutout_width_mm
    if cutout >= process.nozzle_diameter_mm:
        note = f"; min opening = the project's minimum cutout width ({cutout:g} mm)"
    else:  # NOZZLE LIMIT (intentional): PrintProcess requires min_opening_mm >= nozzle_diameter_mm
        note = (f"; min opening = the {process.nozzle_diameter_mm:g} mm nozzle (the project's {cutout:g} mm "
                "minimum cutout width is narrower than the nozzle)")
    return replace(process, min_opening_mm=max(cutout, process.nozzle_diameter_mm), source=process.source + note)


def prefetch_geometry_check(stack_dir: Path) -> None:
    """Start the default-process geometry check of a saved stack in the background (errors are left to
    the caller that needs the report, which then checks again)."""

    def run() -> None:
        from ..core.model import load_stack

        try:
            stack = load_stack(stack_dir)
            geometry_check(stack, project_process(stack.thresholds))
        except Exception:  # noqa: BLE001 - only a head start; the real caller reports errors
            pass

    threading.Thread(target=run, name="geometry-check-prefetch", daemon=True).start()


def passing_validation(stack: Any) -> dict[str, Any]:
    """Summary of a draft ``apply_to_project`` validated as PASS (per-check details not recomputed)."""

    colors = [s.color for s in stack.sheets]
    current = stack.review["current"]
    return {
        "status": "PASS", "failures": [], "details_recomputed": False,
        "reconstruction": {"evaluated": stack.target_rgb is not None,
                           "mismatched_pixels": current["reconstruction_vs_reviewed_target_px"]},
        "mm_per_pixel": stack.grid.mm_per_pixel, "outer_sheet_mm": list(stack.grid.outer_mm),
        **({} if stack.grid.square else {"raster_mm": list(stack.grid.raster_mm)}),
        "repeated_colors": sorted({c for c in colors if colors.count(c) > 1}),
        "sheets": [{"id": s.id, "pass": True} for s in stack.sheets],
    }


def process_presets() -> list[dict[str, Any]]:
    from ..core.printkit import PrintProcess

    presets = [{"file": None, **asdict(PrintProcess())}]
    for path in sorted(PROCESS_PRESETS_DIR.glob("*.json")):
        try:
            presets.append({"file": path.name, **asdict(PrintProcess.from_json(path))})
        except StackError:
            continue
    return presets


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._artwork_lock = threading.Lock()  # artwork edits are quick requests, not queued jobs
        # The last drawing preview per project (``art.planned_edit``): the edit that follows reuses it
        # when it is the same op on the same pixels (checked by hash), instead of computing it again.
        self._artwork_planned: dict[str, dict[str, Any]] = {}
        self._region_index: dict[tuple[str, str, str | None], Any] = {}  # Move tool: (artwork dir, pixel hash, frame) -> RegionIndex
        self._basis_sha: dict[tuple[str, int, int], str] = {}  # artwork file stamp -> pixel hash
        self._basis_palette: dict[tuple[str, int, int], list[dict[str, Any]]] = {}  # file stamp -> palette rows
        self._issue_cache: dict[str, tuple[Any, dict[str, Any]]] = {}  # project -> (input stamps, issues)
        # A check in progress per (project, input stamps): a second request for the same inputs (the page's
        # Issues panel and Simplify tiny tips on opening a project) waits for it instead of computing again.
        self._issue_running: dict[Any, Future] = {}
        self._issue_lock = threading.Lock()
        self._tips_cache: dict[str, tuple[Any, dict[str, Any]]] = {}  # project -> (artwork + sites, tip suggestion)
        self._planned_images: dict[str, tuple[Any, Any]] = {}  # project -> (file stamp, artwork the sheets were planned from)
        # An accept or restore cut short by a crash is finished or undone before anything else runs.
        self.recovered: dict[str, list[str]] = {}
        for path in sorted(self.root.iterdir()):
            if path.is_dir() and (path / "project.json").is_file() and any(
                    os.path.lexists(path / marker) for marker in ("restore.json", "restore.next", "restore.old",
                                                                  "attempts/accepted.next", "attempts/accepted.old")):
                try:
                    self.recovered[path.name] = self.recover_checkpoint(path)
                except (OSError, AppError) as error:
                    self.recovered[path.name] = [f"could not recover an interrupted accept/restore: {error}"]

    # -- paths and records -----------------------------------------------------------
    def path(self, name: str) -> Path:
        if slug(name) != name:
            raise AppError(f"invalid project name {name!r}")
        path = self.root / name
        if not (path / "project.json").is_file():
            raise AppError(f"no project {name!r} in {self.root}")
        return path

    def review_dir(self, name: str) -> Path:
        project = self.path(name) / "review"
        if not (project / MANIFEST_NAME).is_file():
            raise AppError("no review yet; pick a candidate from the proposal first")
        return project

    def record(self, name: str) -> dict[str, Any]:
        return _read_json(self.path(name) / "project.json")

    def _save_record(self, name: str, record: dict[str, Any]) -> None:
        _write_json(self.root / name / "project.json", record)

    # -- display name: editable metadata only (the project's id, folder, files, plans and kits keep ``name``) ------
    DISPLAY_FILE = "display.json"  # its own file: never lost to a job that rewrites project.json meanwhile
    DISPLAY_NAME_MAX = 120

    def export_stem(self, name: str) -> str:
        """File-name stem for new exports: the display name made safe for file names (the id if nothing is left)."""

        from ..core.bambu3mf import safe_file_stem

        return safe_file_stem(self.display_name(name)) or name

    def kit_zip_filename(self, name: str, kit_id: str, content: str = "all") -> str:
        return f"{self.export_stem(name)}_{kit_id}{'_stl_step' if content == 'cad' else ''}.zip"

    def display_name(self, name: str) -> str:
        data = _read_json(self.path(name) / self.DISPLAY_FILE)
        value = data.get("display_name") if isinstance(data, dict) else None
        return value if isinstance(value, str) and value.strip() else name

    def set_display_name(self, name: str, display_name: Any) -> dict[str, Any]:
        """Set the name shown for a project.  Only ``display.json`` is written: the project id (its folder and
        URLs), its files, plans and print kits are unchanged, so nothing becomes stale."""

        path = self.path(name)  # unknown project -> AppError
        if not isinstance(display_name, str) or not display_name.strip():
            raise AppError("the project name cannot be empty")
        value = " ".join(display_name.split())  # trimmed, inner whitespace (tabs, line breaks) as single spaces
        if len(value) > self.DISPLAY_NAME_MAX:
            raise AppError(f"the project name is longer than {self.DISPLAY_NAME_MAX} characters")
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise AppError("the project name contains control characters")
        _write_json(path / self.DISPLAY_FILE, {"display_name": value, "updated_utc": _now()})
        return {"name": name, "display_name": value}

    def projects(self) -> list[dict[str, Any]]:
        rows = []
        for path in sorted(self.root.iterdir()):
            record = _read_json(path / "project.json") if path.is_dir() else None
            if record and record.get("schema") == APP_SCHEMA:
                rows.append({"name": record["name"], "display_name": self.display_name(path.name),
                             "created_utc": record["created_utc"],
                             "source": record["source"]["file"], "stage": self.stage(path.name)})
        return rows

    def delete_project(self, name: str) -> dict[str, Any]:
        """Delete one project folder and everything in it (the project is its folder: nothing else
        records it).

        Only ``<workspace>/<name>`` is touched: the name must be a plain project name (no path
        parts) whose folder holds an app ``project.json`` and lies directly in the workspace.  Links
        (symlinks, junctions) inside are removed as links and never followed; a project folder that
        is itself a link is refused.  The imported image was copied into ``source/`` at import, so
        the original file elsewhere on disk is never touched.  ``project.json`` goes last: if a file
        cannot be removed (open in another program, no permission), the project stays listed with
        what is left, and deleting again retries."""

        if not isinstance(name, str) or slug(name) != name:
            raise AppError(f"invalid project name {name!r}")
        folder = self.root / name
        if _is_link(folder):
            raise AppError(f"{name!r} is a link to another location, not a project folder; it was not deleted")
        record = _read_json(folder / "project.json") if folder.is_dir() else None
        if not record or record.get("schema") != APP_SCHEMA:
            raise AppError(f"no project {name!r} in {self.root}")
        if folder.resolve().parent != self.root:
            raise AppError(f"{name!r} is not directly inside the workspace; it was not deleted")
        removed, failed = _remove_tree(folder, keep_last="project.json")
        gone = not os.path.lexists(folder)
        return {"project": name, "status": "DELETED" if gone else "PARTIALLY_DELETED", "removed_files": removed,
                "failed": failed[:50], "failed_count": len(failed), "folder": folder.as_posix(), "deleted_utc": _now(),
                "notes": ["The original image you imported from elsewhere on disk was not touched."]}

    def stage(self, name: str) -> str:
        path = self.root / name
        if (path / "kits").is_dir() and any((path / "kits").iterdir()):
            return "kit"
        if (path / "review" / MANIFEST_NAME).is_file():
            return "review"
        if (path / "proposal" / "proposal.json").is_file():
            return "proposal"
        return "new"

    # -- 1. import + L1 proposal ---------------------------------------------------------
    @staticmethod
    def _check_image(filename: str, data: bytes) -> str:
        """An uploaded image the intake can read (PNG or JPEG); returns its file suffix."""

        suffix = Path(filename).suffix.lower()
        if suffix not in IMAGE_SUFFIXES:
            raise AppError(f"{filename}: upload a flat-color PNG or JPEG ({', '.join(IMAGE_SUFFIXES)})")
        if not data:
            raise AppError("the uploaded file is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise AppError(f"the image is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        try:
            with Image.open(io.BytesIO(data)) as image:
                kind = image.format
                image.verify()
        except Exception as error:  # noqa: BLE001 - Pillow raises many types for bad files
            raise AppError(f"{filename} is not a readable image: {error}") from None
        if kind not in ("PNG", "JPEG"):
            raise AppError(f"{filename} is a {kind} image; upload a flat-color PNG or JPEG")
        return suffix

    def create(self, filename: str, data: bytes, settings: dict[str, Any]) -> str:
        suffix = self._check_image(filename, data)
        settings = self._proposal_settings(settings)
        base = slug(settings.pop("name", None) or Path(filename).stem)
        name, n = base, 1
        while (self.root / name).exists():
            n += 1
            name = f"{base}_{n}"
        path = self.root / name
        (path / "source").mkdir(parents=True)
        source = path / "source" / (slug(Path(filename).stem) + suffix)
        source.write_bytes(data)
        self._save_record(name, {
            "schema": APP_SCHEMA, "version": APP_VERSION, "name": name, "created_utc": _now(),
            "source": {"file": source.relative_to(path).as_posix(), "original_name": filename,
                       "sha256": file_sha256(source)},
            "proposal_settings": settings, "candidate": None, "kits": [],
        })
        return name

    @staticmethod
    def _proposal_settings(settings: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {"name": settings.get("name") or None}
        try:
            out["scale"] = int(settings.get("scale", 2))
            out["outer_mm"] = float(settings.get("outer_mm", 225.0))
            out["thickness_mm"] = float(settings.get("thickness_mm", 1.6))
            out["max_colors"] = int(settings.get("max_colors", 12))
            out["widen_openings"] = settings.get("widen_openings", True) is not False
            given = {k: settings[k] for k in Workspace.THRESHOLD_KEYS if settings.get(k) not in (None, "")}
            thresholds = Thresholds.from_json(given)
        except (TypeError, ValueError) as error:
            raise AppError(f"invalid proposal setting: {error}") from None
        Workspace._store_thresholds(out, thresholds)
        if out["scale"] not in SCALES:
            raise AppError(f"scale must be one of {SCALES}")
        if not (out["outer_mm"] > 0 and out["thickness_mm"] > 0 and 2 <= out["max_colors"] <= 32):
            raise AppError("outer size and thickness must be positive; max colors 2..32")
        if not thresholds.is_default:
            from ..core.model import StackGrid
            from ..geometry_thresholds import check

            try:
                check(thresholds, StackGrid.for_planner(out["outer_mm"], out["scale"]).mm_per_pixel)
            except ThresholdError as error:
                raise AppError(str(error)) from None
        return out

    # -- physical thresholds (D-V3-058) -------------------------------------------------------
    # proposal_settings keys; a key is absent while its value is the default (projects saved before
    # D-V3-058 have neither and use the defaults).
    THRESHOLD_KEYS = ("material_width_mm", "cutout_width_mm")

    @staticmethod
    def thresholds(record: dict[str, Any]) -> Thresholds:
        s = record["proposal_settings"]
        try:
            return Thresholds.from_json({k: s[k] for k in Workspace.THRESHOLD_KEYS if k in s})
        except ThresholdError as error:
            raise AppError(f"the project's threshold settings are invalid: {error}") from None

    @staticmethod
    def _store_thresholds(settings: dict[str, Any], thresholds: Thresholds) -> None:
        defaults = DEFAULT_THRESHOLDS.to_json()
        for key, value in thresholds.normalized().to_json().items():
            if value == defaults[key]:
                settings.pop(key, None)
            else:
                settings[key] = value

    def planned_thresholds(self, name: str) -> Thresholds | None:
        """The thresholds the current sheets were planned with (None: nothing planned)."""

        from ..core.propose import NOT_PLANNED

        proposal = _read_json(self.path(name) / "proposal" / "proposal.json")
        if proposal is None or proposal.get("status") == NOT_PLANNED:
            return None
        return Thresholds.from_json({k: v for k, v in (proposal.get("planning_config") or {}).items()
                                     if k in self.THRESHOLD_KEYS})

    def thresholds_stale(self, name: str) -> bool:
        planned = self.planned_thresholds(name)
        return planned is not None and planned != self.thresholds(self.record(name))

    def refuse_if_thresholds_stale(self, name: str, action: str) -> None:
        planned = self.planned_thresholds(name)
        current = self.thresholds(self.record(name))
        if planned is not None and planned != current:
            raise AppError(
                f"these sheets were planned with a minimum material width of {planned.material_width_mm:g} mm and a "
                f"minimum cutout width of {planned.cutout_width_mm:g} mm, but the project now uses "
                f"{current.material_width_mm:g} mm and {current.cutout_width_mm:g} mm. Plan the sheets again with the "
                f"new settings (or set them back) before {action}.")

    def _grid_mm_per_pixel(self, record: dict[str, Any]) -> float:
        from ..core.model import StackGrid

        return StackGrid.for_planner(self.sheet_outer_mm(record), self.processing_scale(record),
                                     self.sheet_height_mm(record)).mm_per_pixel

    def thresholds_view(self, name: str) -> dict[str, Any]:
        from ..geometry_thresholds import describe

        record = self.record(name)
        current = self.thresholds(record)
        view = describe(current, self._grid_mm_per_pixel(record))
        planned = self.planned_thresholds(name)
        view["planned"] = planned.to_json() if planned is not None else None
        view["stale"] = planned is not None and planned != current
        if view["stale"]:
            # Planned again by ``artwork_replan``: the artwork the sheets show (with its recolors and fits,
            # and any unplanned artwork edits), with the project's current settings.
            view["replan"] = "artwork_replan"
        return view

    def set_thresholds(self, name: str, body: Any) -> dict[str, Any]:
        """Change the project's physical thresholds (``{"reset": true}``: the defaults).  Values below the
        defaults are accepted with warnings; only widths the project's grid cannot test are refused.
        Sheets planned with other values are marked stale (review, accept and export are refused until
        they are planned again); nothing planned is changed here."""

        from ..geometry_thresholds import check

        if not isinstance(body, dict):
            raise AppError('send {"material_width_mm": ..., "cutout_width_mm": ...} or {"reset": true}')
        unknown = sorted(set(body) - set(self.THRESHOLD_KEYS) - {"reset"})
        if unknown:
            raise AppError(f"unknown threshold settings {unknown}; known: {list(self.THRESHOLD_KEYS)} and reset")
        record = self.record(name)
        if body.get("reset") is True:
            new = DEFAULT_THRESHOLDS
        else:
            values = self.thresholds(record).to_json()
            for key in self.THRESHOLD_KEYS:
                if key in body:
                    if isinstance(body[key], bool) or not isinstance(body[key], (int, float, str)):
                        raise AppError(f"{key} must be a number in mm, got {body[key]!r}")
                    values[key] = body[key]
            try:
                new = Thresholds.from_json(values)
            except ThresholdError as error:
                raise AppError(str(error)) from None
        try:
            check(new, self._grid_mm_per_pixel(record))
        except ThresholdError as error:
            raise AppError(str(error)) from None
        self._store_thresholds(record["proposal_settings"], new)
        self._save_record(name, record)
        return self.thresholds_view(name)

    @staticmethod
    def intake_config(record: dict[str, Any]) -> Any:
        """Intake settings of a project; projects saved before the speckle cleanup get it on re-run."""

        from ..core.intake import IntakeConfig

        s = record["proposal_settings"]
        t = Workspace.thresholds(record)
        return IntakeConfig(max_colors=s["max_colors"], clean_speckles=s.get("clean_speckles", True) is not False,
                            material_width_mm=t.material_width_mm, cutout_width_mm=t.cutout_width_mm)

    def propose(self, name: str, progress: Callable[..., None],
                decisions: dict[str, Any] | None = None, plan: bool = True,
                clean_speckles: bool | None = None) -> dict[str, Any]:
        """Run the L1 proposal; ``decisions`` (intake detail id -> action) replace the saved ones.

        ``plan=False`` stops after intake so the artwork colors can be edited before planning.
        ``clean_speckles`` (when given) turns the intake speckle cleanup on or off for the project."""

        from ..core.planning import PlanningConfig
        from ..core.propose import ProposalConfig, propose

        path, record = self.path(name), self.record(name)
        if (path / "review").exists():
            raise AppError("this project already has a review; start a new project to re-propose")
        self.refuse_if_artwork_edited(name, "re-running intake")
        if decisions is not None:
            record["detail_decisions"] = check_detail_decisions(decisions)
        if clean_speckles is not None:
            changed = record["proposal_settings"].get("clean_speckles", True) is not bool(clean_speckles)
            record["proposal_settings"]["clean_speckles"] = bool(clean_speckles)
            if changed and record.get("detail_decisions"):
                # The cleanup changes which details intake reports; choices for details that no
                # longer exist are dropped (and reported), the others are kept.
                from ..core.intake import load_image, prepare_target
                from ..core.model import StackGrid

                rgb, opaque, _ = load_image(path / record["source"]["file"])
                grid = StackGrid.for_planner(self.sheet_outer_mm(record), self.processing_scale(record),
                                             self.sheet_height_mm(record))
                ids = {d["id"] for d in prepare_target(rgb, opaque, grid, self.intake_config(record))["details"]}
                dropped = sorted(set(record["detail_decisions"]) - ids)
                record["detail_decisions"] = {k: v for k, v in record["detail_decisions"].items() if k in ids}
                if dropped:
                    progress("INTAKE_DETAIL_CHOICES_DROPPED", details=dropped)
        s = record["proposal_settings"]
        planning = PlanningConfig(outer_sheet_mm=self.sheet_outer_mm(record), scale=self.processing_scale(record),
                                  thickness_mm=s["thickness_mm"], outer_sheet_height_mm=self.sheet_height_mm(record),
                                  **self.thresholds(record).to_json())
        # Planned beside the current proposal and swapped in only when it finished (as the re-plans do), so a
        # stopped or failed run leaves the previous proposal and its settings as they were.
        staging = path / "proposal.next"
        shutil.rmtree(staging, ignore_errors=True)
        try:
            with cancel.interruptible():
                result = propose(path / record["source"]["file"], staging, self.intake_config(record),
                                 ProposalConfig(planning=planning, plan=plan), progress,
                                 record.get("detail_decisions") or None)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        if decisions is not None or clean_speckles is not None:
            self._save_record(name, record)
        shutil.rmtree(path / "proposal", ignore_errors=True)
        shutil.rmtree(path / "upscale", ignore_errors=True)  # previews of the replaced proposal
        shutil.rmtree(path / "artwork", ignore_errors=True)  # an empty log on the replaced artwork
        staging.replace(path / "proposal")
        return {"status": result["status"], "selected": result["selected"]}

    # -- 1a. re-import: the Import screen of an existing project (D-V3-066) ------------------------------------------
    # The import settings a project can change again; the rest (name, widening choice, cleanup) stay.
    IMPORT_KEYS = ("outer_mm", "outer_height_mm", "scale", "thickness_mm", "max_colors", "material_width_mm",
                   "cutout_width_mm")

    def import_settings(self, record: dict[str, Any]) -> dict[str, Any]:
        """The settings in use, as the Import form shows them (resize / upscale results included)."""

        s = record["proposal_settings"]
        return {"outer_mm": self.sheet_outer_mm(record), "outer_height_mm": self.sheet_height_mm(record),
                "scale": self.processing_scale(record), "thickness_mm": float(s["thickness_mm"]),
                "max_colors": int(s["max_colors"]), **self.thresholds(record).to_json()}

    def _new_import_settings(self, record: dict[str, Any], given: dict[str, Any]) -> dict[str, Any]:
        """The current settings with the given ones applied and checked.  A height that is not sent keeps a
        rectangular sheet rectangular; an empty height (or one equal to the width) makes it square."""

        unknown = sorted(set(given) - set(self.IMPORT_KEYS))
        if unknown:
            raise AppError(f"unknown import settings {unknown}; known: {list(self.IMPORT_KEYS)}")
        new = dict(self.import_settings(record))
        try:
            for key in ("outer_mm", "thickness_mm", "material_width_mm", "cutout_width_mm"):
                if given.get(key) not in (None, ""):
                    new[key] = float(given[key])
            for key in ("scale", "max_colors"):
                if given.get(key) not in (None, ""):
                    new[key] = int(given[key])
            if "outer_height_mm" in given:
                height = given["outer_height_mm"]
                new["outer_height_mm"] = None if height in (None, "") else float(height)
            if new["outer_height_mm"] is not None and abs(new["outer_height_mm"] - new["outer_mm"]) < 1e-9:
                new["outer_height_mm"] = None
            thresholds = Thresholds.from_json({k: new[k] for k in self.THRESHOLD_KEYS})
        except (TypeError, ValueError, ThresholdError) as error:
            raise AppError(f"invalid import setting: {error}") from None
        if new["scale"] not in SCALES:
            raise AppError(f"detail (scale) must be one of {SCALES}")
        if not (new["outer_mm"] > 0 and (new["outer_height_mm"] or 1) > 0 and new["thickness_mm"] > 0
                and 2 <= new["max_colors"] <= 32):
            raise AppError("sheet size and thickness must be positive; max colors 2..32")
        from ..core.model import StackGrid
        from ..geometry_thresholds import check

        try:
            check(thresholds, StackGrid.for_planner(new["outer_mm"], new["scale"], new["outer_height_mm"]).mm_per_pixel)
        except (ThresholdError, ValueError) as error:
            raise AppError(str(error)) from None
        return new

    def reimport_check(self, name: str, given: dict[str, Any], image_sha256: str | None = None) -> dict[str, Any]:
        """What applying the Import form would do, before anything is changed: the settings that change, whether
        the image changes, what is replaced, kept and lost (artwork edits survive only changes that keep their
        pixels: thickness, minimum widths, and a sheet size with the same proportions)."""

        from ..core.propose import NOT_PLANNED

        path, record = self.path(name), self.record(name)
        current = self.import_settings(record)
        new = self._new_import_settings(record, given)
        image = bool(image_sha256) and image_sha256 != record["source"]["sha256"]
        changed = sorted(k for k in current if (current[k] is None) != (new[k] is None)
                         or (current[k] is not None and abs(float(current[k]) - float(new[k])) > 1e-9))
        aspect = lambda v: v["outer_mm"] / (v["outer_height_mm"] or v["outer_mm"])  # noqa: E731
        proportions = abs(aspect(current) - aspect(new)) > 1e-9
        keeps_pixels = not image and not proportions and "scale" not in changed and "max_colors" not in changed
        edited = self.edited_artwork(name, load=False) if (path / "proposal" / "proposal.json").is_file() else None
        artwork_edits = edited["region_recolors"] if edited else 0
        unsaved = self.unsaved_artwork(name)
        proposal = _read_json(path / "proposal" / "proposal.json") or {}
        manifest = _read_json(path / "review" / MANIFEST_NAME)
        # The user's layer edits (the automatic cutout widening is made again when a review starts).
        review_edits = sum((e.get("op") or {}).get("op") != "widen_openings"
                           for e in ((manifest or {}).get("review") or {}).get("edits", []))
        parked = sorted(p.parent.parent.name for p in (path / "reviews").glob(f"*/review/{MANIFEST_NAME}"))
        keeps_choices = keeps_pixels and not ({"outer_mm", "outer_height_mm", "material_width_mm", "cutout_width_mm"} & set(changed))
        choices = len(record.get("detail_decisions") or {})
        checkpoint = self._checkpoint_view(path, record)
        return {
            "settings": new, "current": current, "changed": changed, "image_changed": image,
            "proportions_changed": proportions, "replaces_plan": bool(proposal) and proposal.get("status") != NOT_PLANNED,
            "artwork_edits": artwork_edits, "artwork_edits_kept": artwork_edits if keeps_pixels else 0,
            "artwork_edits_lost": 0 if keeps_pixels else artwork_edits,
            "review_edits_lost": review_edits, "saved_reviews_lost": parked,
            "detail_choices_lost": 0 if keeps_choices else choices,
            "unsaved_artwork": unsaved,
            "accepted_plan": bool(checkpoint.get("exists")), "working_is_accepted": bool(checkpoint.get("working_is_accepted")),
            "kits_kept": len(record.get("kits", [])),
            "nothing_changed": not image and not changed,
        }

    def reimport_preflight(self, name: str, filename: str, data: bytes, given: dict[str, Any],
                           confirm_loss: bool) -> tuple[dict[str, Any], str | None, str | None]:
        """Refuse a re-import now (before queueing it, and again when it starts): unsaved artwork changes, an
        unreadable image, nothing to apply, or anything unrecoverable lost without ``confirm_loss``."""

        self.refuse_if_unsaved(name, "applying the Import settings")
        suffix = self._check_image(filename, data) if data else None
        sha = hashlib.sha256(data).hexdigest() if data else None
        check = self.reimport_check(name, given, sha)
        if check["nothing_changed"]:
            raise AppError("nothing to apply: the image and the settings are the same as now")
        lost = [f"{n} {what}" for n, what in ((check["artwork_edits_lost"], "artwork edit(s)"),
                                              (check["review_edits_lost"], "layer edit(s) in the review"),
                                              (len(check["saved_reviews_lost"]), "saved review(s) of other candidates"),
                                              (check["detail_choices_lost"], "intake detail choice(s)")) if n]
        if check["replaces_plan"] and not check["working_is_accepted"]:
            lost.append("the current plan (it is not the accepted plan, so it cannot be restored)")
        if lost and not confirm_loss:
            raise AppError("applying this would discard " + ", ".join(lost) + "; confirm to continue")
        return check, suffix, sha

    def reimport(self, name: str, filename: str, data: bytes, given: dict[str, Any], plan: bool, confirm_loss: bool,
                 progress: Callable[..., None]) -> dict[str, Any]:
        """Apply the Import form to an existing project: a replacement image and/or changed settings, through the
        normal intake and planner.  Planned beside the working plan and swapped in only when it finished (a failure
        or a stop changes nothing; a new image file is removed again).  Artwork edits are planned again pixel for
        pixel when the change keeps their pixels; otherwise they (and review edits, intake choices) are dropped,
        only with ``confirm_loss``.  A replacement image is never edited with the old edits.  The accepted plan,
        earlier source images and print kits are kept."""

        from ..core.planning import PlanningConfig
        from ..core.propose import ProposalConfig, propose

        path, record = self.path(name), self.record(name)
        check, suffix, sha = self.reimport_preflight(name, filename, data, given, confirm_loss)
        new = check["settings"]
        keep_edits = check["artwork_edits_kept"] > 0
        edited = self.edited_artwork(name) if keep_edits else None
        updated = copy.deepcopy(record)
        s = updated["proposal_settings"]
        s.update(outer_mm=new["outer_mm"], scale=new["scale"], thickness_mm=new["thickness_mm"], max_colors=new["max_colors"])
        self._store_thresholds(s, Thresholds.from_json({k: new[k] for k in self.THRESHOLD_KEYS}))
        for key in ("processing_scale", "sheet_outer_mm"):  # the Import values are the settings in use now
            updated.pop(key, None)
        if new["outer_height_mm"] is None:
            updated.pop("sheet_outer_height_mm", None)
        else:
            updated["sheet_outer_height_mm"] = new["outer_height_mm"]
        if check["detail_choices_lost"]:
            updated["detail_decisions"] = {}
        source_file = path / record["source"]["file"]
        written = None
        if sha and check["image_changed"]:
            # A new file beside the earlier ones (an accepted plan may need them back).
            stem, n = slug(Path(filename).stem), 1
            written = path / "source" / f"{stem}{suffix}"
            while written.exists():
                n += 1
                written = path / "source" / f"{stem}_{n}{suffix}"
            written.write_bytes(data)
            source_file = written
            updated["source"] = {"file": written.relative_to(path).as_posix(), "original_name": filename, "sha256": sha}
        planning = PlanningConfig(outer_sheet_mm=new["outer_mm"], scale=new["scale"], thickness_mm=new["thickness_mm"],
                                  outer_sheet_height_mm=new["outer_height_mm"],
                                  **{k: new[k] for k in self.THRESHOLD_KEYS})
        artwork = None
        if edited is not None:
            artwork = {"target_rgb": edited["target_rgb"], "frame_color": edited["frame_color"],
                       "composition_ops": edited["composition_ops"],
                       "provenance": {**edited["provenance"], "carried_by": "import_settings"}}
        staging = path / "proposal.next"
        shutil.rmtree(staging, ignore_errors=True)
        progress("REIMPORT_STARTING", image_changed=check["image_changed"], changed=check["changed"])
        try:
            with cancel.interruptible():
                result = propose(source_file, staging, self.intake_config(updated), ProposalConfig(planning=planning, plan=plan),
                                 progress, updated.get("detail_decisions") or None, artwork=artwork)
        except StackError as error:
            shutil.rmtree(staging, ignore_errors=True)
            if written is not None:
                written.unlink(missing_ok=True)
            raise AppError(f"could not plan with these settings: {error}; nothing was changed") from None
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            if written is not None:
                written.unlink(missing_ok=True)
            raise
        outgoing = self._set_aside(path, self.REPLACED_PARTS)
        staging.replace(path / "proposal")
        shutil.rmtree(path / "upscale", ignore_errors=True)
        self._carry_artwork_log(path, outgoing, edited)
        updated["candidate"] = None
        self._save_record(name, updated)
        self._drop_set_aside(path)
        self._forget_caches(name)
        return {"status": result["status"], "selected": result["selected"], "image_changed": check["image_changed"],
                "changed": check["changed"], "artwork_edits_kept": check["artwork_edits_kept"]}

    # -- 1b. Upscale & Retry of a failed proposal ----------------------------------------------
    @staticmethod
    def processing_scale(record: dict[str, Any]) -> int:
        """Planner scale in use: the import setting, or the one chosen by Upscale & Retry."""

        return int(record.get("processing_scale") or record["proposal_settings"]["scale"])

    @staticmethod
    def sheet_outer_mm(record: dict[str, Any]) -> float:
        """Sheet size in use: the import setting, or the one approved in a physical resize."""

        return float(record.get("sheet_outer_mm") or record["proposal_settings"]["outer_mm"])

    @staticmethod
    def sheet_height_mm(record: dict[str, Any]) -> float | None:
        """Height of a rectangular sheet (approved in a physical resize); None: square (the width)."""

        value = record.get("sheet_outer_height_mm")
        return None if value is None else float(value)

    def sheet_size_mm(self, record: dict[str, Any]) -> list[float]:
        """[width, height] of the sheet in use."""

        width = self.sheet_outer_mm(record)
        height = self.sheet_height_mm(record)
        return [width, width if height is None else height]

    def failed_proposal(self, name: str) -> tuple[Path, dict[str, Any], dict[str, Any]]:
        from ..core.propose import NEEDS_DECISION

        path, record = self.path(name), self.record(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            raise AppError("no proposal yet; run the proposal first")
        if proposal["status"] != NEEDS_DECISION:
            raise AppError("Upscale & Retry is only offered when the automatic proposal failed")
        if (path / "review").exists():
            raise AppError("this project already has a review; start a new project to re-propose")
        self.refuse_if_artwork_edited(name, "Upscale & Retry")
        return path, record, proposal

    def _preview_id(self, record: dict[str, Any], factor: int) -> str:
        from ..core.upscale import preview_id

        s = record["proposal_settings"]
        return preview_id(record["source"]["sha256"], self.sheet_outer_mm(record), self.processing_scale(record), factor,
                          s["max_colors"], record.get("detail_decisions"))

    @staticmethod
    def check_factor(factor: Any) -> int:
        from ..core.upscale import UPSCALE_FACTORS

        if isinstance(factor, bool) or factor not in UPSCALE_FACTORS:
            raise AppError(f"factor must be one of {list(UPSCALE_FACTORS)}")
        return int(factor)

    def upscale_preview(self, name: str, factor: Any, progress: Callable[..., None]) -> dict[str, Any]:
        """Intake of the failed proposal's image at ``factor`` x the processing resolution (no planning)."""

        from ..core.upscale import preview_upscale

        path, record, _ = self.failed_proposal(name)
        factor = self.check_factor(factor)
        out = path / "upscale" / f"x{factor}"
        shutil.rmtree(out, ignore_errors=True)
        result = preview_upscale(path / record["source"]["file"], path / "proposal", out, factor,
                                 self.intake_config(record),
                                 record.get("detail_decisions"), progress)
        _write_json(out / "preview.json", {**result, "preview_id": self._preview_id(record, factor)})
        return {"status": result["status"], "changes": len(result.get("changes", []))}

    def check_upscale_retry(self, name: str, factor: Any, preview: Any, approve_changes: Any) -> dict[str, Any]:
        """The retry request is current, within bounds and approved; returns the saved preview."""

        from ..core.upscale import READY, resource_check

        path, record, _ = self.failed_proposal(name)
        factor = self.check_factor(factor)
        saved = _read_json(path / "upscale" / f"x{factor}" / "preview.json")
        if saved is None:
            raise AppError(f"preview the {factor}x processing resolution first")
        if saved.get("preview_id") != self._preview_id(record, factor) or preview != saved["preview_id"]:
            raise AppError("the preview is out of date (image, settings or choices changed); preview again")
        if saved["status"] != READY:
            raise AppError(f"the {factor}x preview did not pass ({saved['status']}); nothing was retried")
        if saved.get("changes") and approve_changes is not True:
            raise AppError(f"approve the {len(saved['changes'])} visible artwork changes shown in the preview first")
        fresh = resource_check(saved["outer_sheet_mm"], saved["to_scale"], height_mm=self.sheet_height_mm(record))
        if not fresh["fits"]:
            raise AppError(f"not enough memory for a {factor}x retry now: {fresh['reason']}")
        return saved

    def upscale_retry(self, name: str, factor: Any, preview: Any, approve_changes: Any,
                      progress: Callable[..., None]) -> dict[str, Any]:
        """Re-run the proposal at the previewed resolution in this project.

        The new run is written next to the current proposal and swapped in only when it finishes; then
        the failed proposal and the approved preview are discarded (the accepted plan, if any, is kept
        in ``attempts/accepted``).  On any error the current proposal stays untouched.
        """

        from ..core.planning import PlanningConfig
        from ..core.propose import ProposalConfig, propose

        saved = self.check_upscale_retry(name, factor, preview, approve_changes)
        path, record = self.path(name), self.record(name)
        shutil.rmtree(path / "artwork", ignore_errors=True)  # checked empty; its base is replaced
        s = record["proposal_settings"]
        staging = path / "proposal.next"
        shutil.rmtree(staging, ignore_errors=True)
        planning = PlanningConfig(outer_sheet_mm=self.sheet_outer_mm(record), scale=saved["to_scale"],
                                  thickness_mm=s["thickness_mm"], outer_sheet_height_mm=self.sheet_height_mm(record),
                                  **self.thresholds(record).to_json())
        progress("UPSCALE_RETRY_STARTING", scale=saved["to_scale"], factor=saved["factor"])
        try:
            with cancel.interruptible():
                result = propose(path / record["source"]["file"], staging, self.intake_config(record),
                                 ProposalConfig(planning=planning), progress, saved["decisions"] or None)
        except MemoryError:
            shutil.rmtree(staging, ignore_errors=True)
            raise AppError(f"ran out of memory at processing scale {saved['to_scale']}; the previous proposal is "
                           "unchanged. Close other programs or choose a smaller factor.") from None
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self._set_aside(path, ("proposal",))
        staging.replace(path / "proposal")
        shutil.rmtree(path / "upscale", ignore_errors=True)
        record["processing_scale"] = saved["to_scale"]
        record["detail_decisions"] = saved["decisions"]
        self._save_record(name, record)
        self._drop_set_aside(path)
        return {"status": result["status"], "selected": result["selected"], "scale": saved["to_scale"]}

    # -- 1c. physical resize -----------------------------------------------------------------
    def resize_subject(self, name: str) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
        """What a size analysis is about: the review draft, else the selected or failed proposal."""

        from ..core.propose import NEEDS_DECISION, READY

        path, record = self.path(name), self.record(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            raise AppError("no proposal yet; run the proposal first")
        if (path / "review" / MANIFEST_NAME).is_file():
            basis = {"stage": "review", "sha256": file_sha256(path / "review" / MANIFEST_NAME)}
        elif proposal["status"] == READY and proposal.get("selected"):
            basis = {"stage": "proposal", "candidate": proposal["selected"],
                     "sha256": file_sha256(path / "proposal" / "proposal.json")}
        elif proposal["status"] == NEEDS_DECISION:
            basis = {"stage": "failed_proposal", "sha256": file_sha256(path / "proposal" / "proposal.json")}
        else:
            raise AppError("the proposal has no selected candidate to assess")
        basis.update(sheet_mm=self.sheet_outer_mm(record), scale=self.processing_scale(record))
        if self.sheet_height_mm(record) is not None:
            basis["sheet_size_mm"] = self.sheet_size_mm(record)
        edited = self.edited_artwork(name, load=False)
        if edited is not None:
            basis["artwork"] = {"sha256": edited["sha256"], "region_recolors": edited["region_recolors"],
                                "pending": edited["pending"]}
        return path, record, proposal, basis

    def resize_analysis(self, name: str, process_values: dict[str, Any] | None, bambu_printer: str | None,
                        progress: Callable[..., None]) -> dict[str, Any]:
        """Measure the printability issues now and tabulate them against larger sheet sizes of the current
        proportions (any other width x height can also be previewed, ``check_size``)."""

        import numpy as np

        from ..core import resize
        from ..core.model import load_stack
        from ..core.printkit import assess_printability

        path, record, proposal, basis = self.resize_subject(name)
        process = process_from(process_values)
        width, height = basis.get("sheet_size_mm") or (basis["sheet_mm"], basis["sheet_mm"])
        aspect = 1.0 if width == height else height / width
        limit = resize.usable_sheet_mm(process, bambu_printer or None, aspect)
        mm_per_pixel = proposal["intake"]["artwork_mm_per_pixel"]
        if basis["stage"] == "failed_proposal":
            target = np.asarray(Image.open(path / "proposal" / "intake" / "target.png").convert("RGB"))
            obstruction = np.zeros(target.shape[:2], bool)
            for row in proposal["candidates"]:
                map_path = path / "proposal" / "candidates" / row["name"] / "obstruction.png"
                if map_path.is_file():
                    obstruction |= np.asarray(Image.open(map_path)) > 0
            issues = resize.obstruction_issues(obstruction, target, mm_per_pixel, proposal["intake"]["structural_width_mm"])
            measured: dict[str, Any] = {"source": "planner obstruction map (no stack was planned)" if obstruction.any()
                                        else "no stack was planned and no obstruction map exists (the search failed)",
                                        "counts": {"UNSUPPORTED": len(issues), "RISK": 0}, "sheet_count": None}
        else:
            stack = (review.load_project(path / "review") if basis["stage"] == "review" else
                     load_stack(path / "proposal" / "candidates" / basis["candidate"] / "stack"))
            progress("ASSESSING_PRINTABILITY", sheets=len(stack.sheets), process=process.name)
            report = assess_printability(stack, process)
            issues = resize.issue_requirements(report["features"], process, stack.grid.mm_per_pixel)
            measured = {"source": f"FDM estimate of the {basis['stage']} ({process.name})", "counts": report["counts"],
                        "sheet_count": len(stack.sheets)}
        if basis.get("artwork", {}).get("pending"):
            measured["source"] += ("; measured on the sheets planned from the previous artwork (the artwork has "
                                   f"{basis['artwork']['region_recolors']} unplanned artwork edit(s), planned by the retry)")
        options = resize.size_options(issues, basis["sheet_mm"], limit["max_sheet_mm"], aspect)
        analysis = {"schema": resize.ANALYSIS_SCHEMA, "basis": basis, "process": asdict(process),
                    "bambu_printer": bambu_printer or None, "limit": {**limit, "min_sheet_mm": resize.MIN_SHEET_MM},
                    "measured": measured, "issues": issues, "options": options, "checked_utc": _now()}
        if basis["stage"] == "failed_proposal" and options["recommended"] is None and limit["max_sheet_mm"] > basis["sheet_mm"]:
            reasons = sorted({str(c.get("reason", ""))[:80] for c in proposal["candidates"] if c["status"] == "PLANNING_FAILED"})
            analysis["trial_search"] = {
                "available": True, "planning_failures": reasons,
                "why": "the failure cannot be predicted from feature widths (e.g. the search reached its sheet limit); "
                       "trial planning at a few sizes finds the smallest size that plans",
                "estimated_minutes_per_trial": round(float(proposal.get("seconds") or 0) / max(1, len(proposal["candidates"])) / 60, 1)}
        analysis["analysis_id"] = resize.analysis_id([basis, analysis["process"], bambu_printer, limit])
        out = path / "resize"
        shutil.rmtree(out, ignore_errors=True)
        _write_json(out / "analysis.json", analysis)
        progress("RESIZE_ANALYSIS_DONE", recommended=(options["recommended"] or {}).get("sheet_mm"))
        return {"recommended": options["recommended"], "max_sheet_mm": limit["max_sheet_mm"]}

    def resize_search(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        """Trial planning (no CAD) to find the smallest sheet that plans, for a failed proposal."""

        from ..core import resize

        path, record, analysis = self.current_analysis(name)
        if not analysis.get("trial_search", {}).get("available"):
            raise AppError("trial planning is only offered for a failed proposal whose failure widths cannot predict")
        previous = _read_json(path / "proposal" / "proposal.json")
        intake = self.intake_config(record)
        source = path / record["source"]["file"]
        decisions = record.get("detail_decisions") or None
        edited = self.edited_artwork(name)

        width, height = analysis["basis"].get("sheet_size_mm") or (None, None)

        def plan(size: float) -> dict[str, Any]:  # the current proportions
            return resize.trial_plan(source, previous, size, intake, decisions, edited,
                                     None if width is None else round(size * height / width, 1))

        with cancel.interruptible():
            found = resize.search_plannable_size(plan, analysis["basis"]["sheet_mm"], analysis["limit"]["max_sheet_mm"],
                                                 progress=progress)
        analysis["trial_search"].update(found, searched_utc=_now())
        if found["smallest_plannable_mm"] is not None:
            size = found["smallest_plannable_mm"]
            row = next(r for r in found["trials"] if r["sheet_mm"] == size)
            analysis["options"]["recommended"] = {"sheet_mm": size, "factor": round(size / analysis["basis"]["sheet_mm"], 4),
                                                  "UNSUPPORTED": 0, "RISK": 0, "CLEARED": 0, "source": "trial planning",
                                                  "sheet_count": row.get("sheet_count")}
        _write_json(path / "resize" / "analysis.json", analysis)
        return {"smallest_plannable_mm": found["smallest_plannable_mm"], "trials": len(found["trials"])}

    def current_analysis(self, name: str) -> tuple[Path, dict[str, Any], dict[str, Any]]:
        path, record, _, basis = self.resize_subject(name)
        analysis = _read_json(path / "resize" / "analysis.json")
        if analysis is None:
            raise AppError("check printability at other sizes first")
        if analysis["basis"] != basis:
            raise AppError("the size analysis is out of date (the plan or settings changed); check again")
        return path, record, analysis

    def resize_preview(self, name: str, size_mm: Any, progress: Callable[..., None]) -> dict[str, Any]:
        """Intake at a proposed sheet size ``(width, height)`` (``check_size``) with checks and the predicted
        findings: the same pixels at the current proportions, the source fitted again at others."""

        from ..core.resize import preview_resize

        path, record, analysis = self.current_analysis(name)
        width, height = (self.check_size(size_mm[0], analysis, size_mm[1]) if isinstance(size_mm, (list, tuple))
                         else self.check_size(size_mm, analysis))
        out = path / "resize" / "preview"
        shutil.rmtree(out, ignore_errors=True)
        try:
            result = preview_resize(path / record["source"]["file"], path / "proposal", out, width, analysis,
                                    self.intake_config(record), record.get("detail_decisions"), progress,
                                    self.edited_artwork(name), new_height_mm=height)
        except StackError as error:
            raise AppError(str(error)) from None
        result["preview_id"] = self._resize_preview_id(record, analysis, width, height)
        _write_json(out / "preview.json", result)
        return {"status": result["status"], "changes": len(result["changes"])}

    @staticmethod
    def check_size(width_mm: Any, analysis: dict[str, Any], height_mm: Any = None) -> tuple[float, float]:
        """(width, height) of a requested sheet: each at least ``MIN_SHEET_MM``, the full outer sheet fitting the
        printer as placed or turned 90 degrees, and not the current size.  No height: a square sheet."""

        from ..core.resize import MIN_SHEET_MM, sheet_fits

        try:
            width = round(float(width_mm), 1)
            height = width if height_mm is None else round(float(height_mm), 1)
        except (TypeError, ValueError):
            raise AppError("width and height must be numbers of millimetres") from None
        current = tuple(analysis["basis"].get("sheet_size_mm") or (analysis["basis"]["sheet_mm"],) * 2)
        if width < MIN_SHEET_MM or height < MIN_SHEET_MM:
            raise AppError(f"width and height must each be at least {MIN_SHEET_MM:g} mm "
                           f"(got {width:g} x {height:g} mm)")
        if (width, height) == current:
            raise AppError(f"{width:g} x {height:g} mm is the current size; enter a different width or height")
        if not sheet_fits(width, height, analysis["limit"])["fits"]:
            raise AppError(f"a {width:g} x {height:g} mm sheet does not fit the printer's usable area in either "
                           f"orientation ({'; '.join(analysis['limit']['basis'])})")
        return width, height

    def _resize_preview_id(self, record: dict[str, Any], analysis: dict[str, Any], width: float,
                           height: float | None = None) -> str:
        from ..core.resize import analysis_id

        size: Any = width if height is None or height == width else [width, height]  # square: as before
        return analysis_id([analysis["analysis_id"], size, record.get("detail_decisions") or {},
                            record["proposal_settings"]["max_colors"]])

    def check_resize_retry(self, name: str, preview: Any, approve_size: Any, approve_changes: Any) -> dict[str, Any]:
        from ..core.resize import READY

        path, record, analysis = self.current_analysis(name)  # out of date if the artwork changed since
        saved = _read_json(path / "resize" / "preview" / "preview.json")
        if saved is None:
            raise AppError("preview the new size first")
        if preview != saved.get("preview_id") or saved["preview_id"] != self._resize_preview_id(
                record, analysis, saved["to_mm"], saved.get("to_height_mm")):
            raise AppError("the size preview is out of date; preview again")
        if saved["status"] != READY:
            raise AppError(f"the size preview did not pass ({saved['status']}); nothing was changed")
        if approve_size is not True:
            sizes = [" x ".join(f"{v:g}" for v in saved[k]) if k in saved else f"{saved[m]:g}"
                     for k, m in (("from_size_mm", "from_mm"), ("to_size_mm", "to_mm"))]
            raise AppError(f"approve changing the sheet from {sizes[0]} mm to {sizes[1]} mm first")
        if saved.get("refit") and approve_changes is not True:
            raise AppError("approve the artwork fitted into the new proportions (shown in the preview) first")
        if saved["changes"] and approve_changes is not True:
            raise AppError(f"approve the {len(saved['changes'])} visible artwork changes shown in the preview first")
        return {**saved, "_analysis": analysis}

    def resize_retry(self, name: str, preview: Any, approve_size: Any, approve_changes: Any,
                     progress: Callable[..., None]) -> dict[str, Any]:
        """Re-plan in this project at the approved size, then re-measure printability.

        The new proposal is built beside the current state and swapped in when it finishes; the
        previous proposal, review draft, printability estimate and the size analysis/preview are then
        discarded (kits stay listed; the accepted plan, if any, is kept in ``attempts/accepted``).  The
        image is never changed.  Planning uses the same planner, including its local cell refinement
        when a closure is infeasible.

        With region recolors (unplanned, or already planned), the edited artwork shown in the preview
        is planned pixel for pixel instead of the source's intake, and its edit log moves with the new
        proposal (``proposal/artwork_edits/``).
        """

        from ..core.model import load_stack
        from ..core.planning import PlanningConfig
        import numpy as np

        from ..core.printkit import PrintProcess, assess_printability, printability_maps
        from ..core.propose import ProposalConfig, propose
        from ..core.resize import issue_requirements, remaining_at

        saved = self.check_resize_retry(name, preview, approve_size, approve_changes)
        analysis = saved.pop("_analysis")
        path, record = self.path(name), self.record(name)
        edited = self.edited_artwork(name)
        if bool(edited) != bool(saved.get("artwork_edits")):
            raise AppError("the artwork edits changed since the size preview; preview the size again")
        s = record["proposal_settings"]
        staging = path / "proposal.next"
        shutil.rmtree(staging, ignore_errors=True)
        to_height = saved.get("to_height_mm")
        planning = PlanningConfig(outer_sheet_mm=saved["to_mm"], scale=self.processing_scale(record),
                                  thickness_mm=s["thickness_mm"], outer_sheet_height_mm=to_height,
                                  **self.thresholds(record).to_json())
        progress("RESIZE_RETRY_STARTING", from_mm=saved["from_mm"], to_mm=saved["to_mm"],
                 **({"to_size_mm": saved["to_size_mm"]} if "to_size_mm" in saved else {}))
        artwork = None
        if edited is not None:
            artwork = {"target_rgb": edited["target_rgb"], "frame_color": edited["frame_color"],
                       "composition_ops": edited["composition_ops"],
                       "provenance": {**edited["provenance"], "carried_by": "physical_resize", "sheet_mm": saved["to_mm"],
                                      **({"sheet_size_mm": saved["to_size_mm"]} if "to_size_mm" in saved else {})}}
            if saved.get("refit"):  # moved onto the new aperture in the preview (only the padding changed)
                artwork.update(target_rgb=np.asarray(Image.open(path / "resize" / "preview" / "target.png").convert("RGB")),
                               frame_color=saved["frame_color"], composition_ops=None)
        try:
            with cancel.interruptible():
                result = propose(path / record["source"]["file"], staging, self.intake_config(record),
                                 ProposalConfig(planning=planning), progress, saved["decisions"] or None, artwork=artwork)
        except StackError as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise AppError(f"could not plan the edited artwork at {saved['to_mm']:g} mm: {error}") from None
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        # Only the artwork the user approved in the preview may be planned.
        approved = np.asarray(Image.open(path / "resize" / "preview" / "target.png").convert("RGB"))
        planned = np.asarray(Image.open(staging / "intake" / "target.png").convert("RGB"))
        if approved.shape != planned.shape or not np.array_equal(approved, planned):
            shutil.rmtree(staging, ignore_errors=True)
            raise AppError("the re-planned artwork differs from the approved preview; nothing was changed. "
                           "Preview the size again.")
        outgoing = self._set_aside(path, self.REPLACED_PARTS)
        staging.replace(path / "proposal")
        shutil.rmtree(path / "upscale", ignore_errors=True)
        self._carry_artwork_log(path, outgoing, edited)

        check: dict[str, Any] = {"from_mm": saved["from_mm"], "to_mm": saved["to_mm"],
                                 **{k: saved[k] for k in ("from_size_mm", "to_size_mm") if k in saved},
                                 "process": analysis["process"],
                                 "before": {**analysis["measured"], "stage": analysis["basis"]["stage"]},
                                 "predicted": remaining_at(analysis["issues"], saved["ratio"]),
                                 "predicted_basis": "estimate: measured widths times the size ratio; not a result",
                                 "artwork_matches_approved_preview": True,
                                 "proposal_status": result["status"], "proposal_seconds": result["seconds"]}
        if edited is not None:
            check["artwork_edits"] = {"region_recolors": edited["region_recolors"], "pending_before": edited["pending"],
                                      "kept_pixel_for_pixel": True, "log": "artwork_edits/edits.json"}
        if result["selected"]:
            stack = load_stack(path / "proposal" / "candidates" / result["selected"] / "stack")
            progress("ASSESSING_PRINTABILITY", sheets=len(stack.sheets))
            process = PrintProcess(**analysis["process"])
            report = assess_printability(stack, process)
            maps = printability_maps(stack, report, path / "proposal" / "resize_maps")
            after = issue_requirements(report["features"], process, stack.grid.mm_per_pixel)
            check["after"] = {"source": f"FDM estimate of the re-planned candidate ({process.name})",
                              "counts": report["counts"], "sheet_count": len(stack.sheets),
                              "candidate": result["selected"], "maps": [f"resize_maps/{m}" for m in maps],
                              "unsupported": [{k: i.get(k) for k in ("kind", "sheet", "width_mm", "at_mm", "visible_area_mm2")}
                                              for i in after if i["severity"] == "UNSUPPORTED"]}
            check["more_unsupported_than_predicted"] = max(0, report["counts"]["UNSUPPORTED"] - check["predicted"]["UNSUPPORTED"])
        _write_json(path / "proposal" / "resize_check.json", check)
        record["sheet_outer_mm"] = saved["to_mm"]
        if to_height is None:
            record.pop("sheet_outer_height_mm", None)
        else:
            record["sheet_outer_height_mm"] = to_height
        record["detail_decisions"] = saved["decisions"]
        record["candidate"] = None
        self._save_record(name, record)
        self._drop_set_aside(path)
        return {"status": result["status"], "selected": result["selected"], "sheet_mm": saved["to_mm"],
                "sheet_size_mm": self.sheet_size_mm(record), "after": check.get("after", {}).get("counts")}

    # -- 1d. accepted plan: one rollback checkpoint ----------------------------------------------
    # What a re-plan replaces: moved aside, swapped for the new plan, then deleted.
    REPLACED_PARTS = ("proposal", "review", "draft", "printability", "resize", "reviews")
    # The working plan as accepted: planning candidates (with the planned artwork and its edit log), the
    # review (layer masks, edits, widening) and the parked reviews of other candidates, their caches and
    # estimate, unplanned artwork edits and the issue decisions.
    PLAN_PARTS = ("proposal", "review", "draft", "printability", "reviews", "artwork", "issue_reviews.json")
    PREVIEW_PARTS = ("resize", "upscale")  # previews of the working plan: dropped by a restore
    PLAN_SETTINGS = ("proposal_settings", "candidate", "processing_scale", "sheet_outer_mm",
                     "sheet_outer_height_mm", "detail_decisions")
    CHECKPOINT_FILE = "checkpoint.json"

    @staticmethod
    def checkpoint_dir(path: Path) -> Path:
        return path / "attempts" / "accepted"

    @staticmethod
    def _set_aside(path: Path, parts: tuple[str, ...]) -> Path:
        """Move the outgoing working plan aside before a new one is swapped in (all or nothing)."""

        outgoing = path / "replaced.tmp"
        if outgoing.exists():
            shutil.rmtree(outgoing)  # left by an interrupted replacement; the plan in use is elsewhere
        outgoing.mkdir()
        moved = []
        try:
            for part in parts:
                if (path / part).exists():
                    replace_path(path / part, outgoing / part)
                    moved.append(part)
        except BaseException:
            for part in moved:
                replace_path(outgoing / part, path / part)
            raise
        return outgoing

    @staticmethod
    def _drop_set_aside(path: Path) -> None:
        shutil.rmtree(path / "replaced.tmp", ignore_errors=True)  # a leftover goes with the next replacement

    def _plan_settings(self, record: dict[str, Any]) -> dict[str, Any]:
        return {k: copy.deepcopy(record[k]) for k in self.PLAN_SETTINGS if k in record}

    def _fingerprint(self, root: Path, settings: dict[str, Any]) -> dict[str, Any]:
        """What identifies a plan: settings, the proposal, every review manifest (masks, edits, widening),
        the artwork logs and the issue decisions."""

        files = {}
        for rel in ("proposal/proposal.json", f"review/{MANIFEST_NAME}", "issue_reviews.json", "artwork/edits.json",
                    "proposal/artwork_edits/edits.json"):
            if (root / rel).is_file():
                files[rel] = file_sha256(root / rel)
        for manifest in sorted((root / "reviews").glob(f"*/review/{MANIFEST_NAME}")):
            files[manifest.relative_to(root).as_posix()] = file_sha256(manifest)
        return {"settings": settings, "files": files}

    def _check_consistent(self, root: Path, settings: dict[str, Any]) -> None:
        """The plan files belong to these settings: same sheet size and scale, the reviewed candidate."""

        proposal = _read_json(root / "proposal" / "proposal.json") or {}
        config = proposal.get("planning_config") or {}
        width = self.sheet_outer_mm(settings)
        height = self.sheet_height_mm(settings)
        problems = []
        if "outer_sheet_mm" in config and abs(float(config["outer_sheet_mm"]) - width) > 1e-6:
            problems.append(f"planned at {config['outer_sheet_mm']:g} mm wide, settings say {width:g} mm")
        planned_height = config.get("outer_sheet_height_mm")
        if (None if planned_height in (None, config.get("outer_sheet_mm")) else float(planned_height)) != \
                (None if height in (None, width) else height):
            problems.append(f"planned sheet height {planned_height}, settings say {height}")
        if "scale" in config and int(config["scale"]) != self.processing_scale(settings):
            problems.append(f"planned at scale {config['scale']}, settings say {self.processing_scale(settings)}")
        manifest = _read_json(root / "review" / MANIFEST_NAME)
        if manifest is not None:
            base = (manifest.get("review") or {}).get("base") or {}
            names = {c["name"] for c in proposal.get("candidates", [])}
            if settings.get("candidate") not in names or base.get("name") not in (None, settings.get("candidate")):
                problems.append(f"the review is of {base.get('name')!r}, settings say {settings.get('candidate')!r}")
        if problems:
            raise AppError("the plan files and the project settings disagree (" + "; ".join(problems)
                           + "); nothing was changed")

    @staticmethod
    def _plan_files(root: Path, parts: tuple[str, ...]) -> dict[str, list[Any]]:
        """{relative path: [bytes, sha256]} of every file of these parts (links are refused)."""

        files: dict[str, list[Any]] = {}
        for part in parts:
            top = root / part
            if _is_link(top):
                raise AppError(f"{part} is a link to another location; it is not copied")
            if top.is_file():
                files[part] = [top.stat().st_size, file_sha256(top)]
                continue
            for folder, dirs, names in os.walk(top) if top.is_dir() else ():
                for entry in dirs + names:
                    if _is_link(Path(folder) / entry):
                        raise AppError(f"{(Path(folder) / entry).relative_to(root).as_posix()} is a link; it is not copied")
                for file in names:
                    item = Path(folder) / file
                    files[item.relative_to(root).as_posix()] = [item.stat().st_size, file_sha256(item)]
        return files

    @staticmethod
    def _verify_files(root: Path, files: dict[str, list[Any]], what: str) -> None:
        for rel, (size, sha) in files.items():
            item = root / rel
            if not item.is_file() or item.stat().st_size != size or file_sha256(item) != sha:
                raise AppError(f"{what} is incomplete or changed ({rel}); nothing was changed")

    def _copy_plan(self, source: Path, destination: Path) -> dict[str, list[Any]]:
        files = self._plan_files(source, self.PLAN_PARTS)
        for part in self.PLAN_PARTS:
            if (source / part).is_dir():
                shutil.copytree(source / part, destination / part)
            elif (source / part).is_file():
                shutil.copy2(source / part, destination / part)
        self._verify_files(destination, files, "the copy")
        return files

    def checkpoint_info(self, path: Path) -> dict[str, Any] | None:
        info = _read_json(self.checkpoint_dir(path) / self.CHECKPOINT_FILE)
        return info if isinstance(info, dict) and info.get("schema") == "layerforge.accepted_plan" else None

    def _plan_summary(self, root: Path, settings: dict[str, Any]) -> dict[str, Any]:
        proposal = _read_json(root / "proposal" / "proposal.json") or {}
        manifest = _read_json(root / "review" / MANIFEST_NAME)
        draft = _read_json(root / "draft" / "state.json") or {}
        out = {"proposal_status": proposal.get("status"), "candidate": settings.get("candidate"),
               "sheet_size_mm": self.sheet_size_mm(settings), "scale": self.processing_scale(settings),
               "stage": "review" if manifest is not None else "proposal",
               "saved_reviews": sorted(p.parent.parent.name for p in (root / "reviews").glob(f"*/review/{MANIFEST_NAME}")),
               "artwork_edits": (proposal.get("artwork_edits") or {}).get("region_recolors", 0)}
        if manifest is not None:
            out.update(sheets=len(manifest.get("sheets", [])), review_edits=len((manifest.get("review") or {}).get("edits", [])),
                       validation=(draft.get("validation") or {}).get("status"))
        else:
            row = next((c for c in proposal.get("candidates", []) if c["name"] == proposal.get("selected")), None)
            out["sheets"] = row["sheet_count"] if row else None
        return out

    def check_accept(self, name: str) -> tuple[Path, dict[str, Any], dict[str, Any]]:
        """Accepting is possible: a plan exists, nothing unsaved, sheets planned from this artwork."""

        from ..core.propose import NOT_PLANNED

        path, record = self.path(name), self.record(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None or proposal["status"] == NOT_PLANNED:
            raise AppError("nothing is planned yet; there is no plan to accept")
        self.refuse_if_unsaved(name, "accepting this plan")
        self.refuse_if_thresholds_stale(name, "accepting this plan")
        differs = self.artwork_differs(name)
        if differs:
            raise AppError(f"the artwork was edited ({differs['edits']} artwork edit(s)) after these sheets were planned; "
                           "plan sheets from this artwork or undo the edits before accepting")
        settings = self._plan_settings(record)
        self._check_consistent(path, settings)
        fingerprint = self._fingerprint(path, settings)
        info = self.checkpoint_info(path)
        if info is not None and info.get("fingerprint") == fingerprint:
            raise AppError("this plan is already the accepted plan; nothing changed since it was accepted")
        return path, record, fingerprint

    def accept_plan(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        """Copy the working plan into the one checkpoint ``attempts/accepted`` (replacing the previous one
        only once the new copy is complete and verified).  Accepting does not check printability."""

        path, record, fingerprint = self.check_accept(name)
        self.recover_checkpoint(path)
        target = self.checkpoint_dir(path)
        staging, old = target.with_name("accepted.next"), target.with_name("accepted.old")
        progress("PLAN_ACCEPT_COPYING")
        staging.mkdir(parents=True)
        try:
            files = self._copy_plan(path, staging)
            settings = fingerprint["settings"]
            info = {"schema": "layerforge.accepted_plan", "accepted_utc": _now(), "source_sha256": record["source"]["sha256"],
                    "source": copy.deepcopy(record["source"]),
                    "settings": settings, "fingerprint": fingerprint, "summary": self._plan_summary(path, settings),
                    "bytes": sum(size for size, _ in files.values()), "files": files}
            _write_json(staging / self.CHECKPOINT_FILE, info)
            if self._fingerprint(path, self._plan_settings(self.record(name))) != fingerprint:
                raise AppError("the plan changed while it was being accepted; nothing was changed")
            if target.exists():
                replace_path(target, old)
            try:
                replace_path(staging, target)
            except BaseException:
                if old.exists() and not target.exists():
                    replace_path(old, target)
                raise
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        shutil.rmtree(old, ignore_errors=True)
        return {"accepted_utc": info["accepted_utc"], **info["summary"], "bytes": info["bytes"]}

    def check_restore(self, name: str) -> tuple[Path, dict[str, Any], dict[str, Any]]:
        path, record = self.path(name), self.record(name)
        info = self.checkpoint_info(path)
        if info is None:
            raise AppError("there is no accepted plan in this project; use Accept this plan first")
        if info["source_sha256"] != record["source"]["sha256"]:
            self._accepted_source(path, info)  # its image must still be in source/ (refused otherwise)
        self.refuse_if_unsaved(name, "restoring the accepted plan")
        if self._fingerprint(path, self._plan_settings(record)) == info["fingerprint"]:
            raise AppError("the working plan is already the accepted plan; there is nothing to restore")
        return path, record, info

    def _accepted_source(self, path: Path, info: dict[str, Any]) -> dict[str, Any]:
        """The source entry of the image the accepted plan was made from (kept in ``source/`` when the image was
        replaced), checked by its sha256.  Accepted plans saved before the entry was recorded are found by hash."""

        entry = info.get("source")
        if entry and (path / entry["file"]).is_file() and file_sha256(path / entry["file"]) == info["source_sha256"]:
            return copy.deepcopy(entry)
        for file in sorted((path / "source").iterdir()) if (path / "source").is_dir() else ():
            if file.is_file() and file_sha256(file) == info["source_sha256"]:
                return {"file": file.relative_to(path).as_posix(), "original_name": (entry or {}).get("original_name", file.name),
                        "sha256": info["source_sha256"]}
        raise AppError("the image the accepted plan was made from is no longer in this project; nothing was changed")

    def restore_plan(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        """Replace the working plan by a copy of the accepted plan (no planning; the checkpoint is kept).

        The copy is made and verified first; then the working plan is moved aside, the copy moved in and
        the settings restored.  A journal (``restore.json``) lets a failure, or a crash, put the working
        plan back as it was."""

        path, record, info = self.check_restore(name)
        self.recover_checkpoint(path)
        source = self.checkpoint_dir(path)
        progress("PLAN_RESTORE_CHECKING", accepted_utc=info["accepted_utc"])
        self._verify_files(source, info["files"], "the accepted plan")
        self._check_consistent(source, info["settings"])
        staging, aside, journal = path / "restore.next", path / "restore.old", path / "restore.json"
        staging.mkdir()
        try:
            progress("PLAN_RESTORE_COPYING")
            self._copy_plan(source, staging)
            self._verify_files(staging, info["files"], "the restored copy")
            had = [part for part in self.PLAN_PARTS + self.PREVIEW_PARTS if os.path.lexists(path / part)]
            _write_json(journal, {"record": record, "had": had, "started_utc": _now()})
            aside.mkdir()
            with review.project_lock(path / "review"):
                for part in had:
                    replace_path(path / part, aside / part)
                for part in self.PLAN_PARTS:
                    if os.path.lexists(staging / part):
                        replace_path(staging / part, path / part)
            restored = copy.deepcopy(record)
            for key in self.PLAN_SETTINGS:
                if key in info["settings"]:
                    restored[key] = copy.deepcopy(info["settings"][key])
                else:
                    restored.pop(key, None)
            if info["source_sha256"] != record["source"]["sha256"]:  # the plan was made from an earlier image
                restored["source"] = self._accepted_source(path, info)
            self._save_record(name, restored)
            if self._fingerprint(path, self._plan_settings(self.record(name))) != info["fingerprint"]:
                raise AppError("the restored plan does not match the accepted plan; the working plan was put back")
            journal.unlink()
        except BaseException:
            if journal.is_file():
                self._undo_restore(path)
            raise
        finally:
            self._forget_caches(name)
            shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(aside, ignore_errors=True)
        return {"restored_utc": _now(), "accepted_utc": info["accepted_utc"], **info["summary"]}

    def _undo_restore(self, path: Path) -> None:
        """Put the working plan of an unfinished restore back (from ``restore.old``, per ``restore.json``)."""

        journal = _read_json(path / "restore.json")
        aside = path / "restore.old"
        with review.project_lock(path / "review"):
            for part in self.PLAN_PARTS + self.PREVIEW_PARTS:
                current, kept = path / part, aside / part
                if part in journal["had"] and not os.path.lexists(kept):
                    continue  # never moved
                if os.path.lexists(current):  # the restored copy
                    shutil.rmtree(current) if current.is_dir() and not _is_link(current) else current.unlink()
                if os.path.lexists(kept):
                    replace_path(kept, current)
        _write_json(path / "project.json", journal["record"])
        (path / "restore.json").unlink()
        shutil.rmtree(aside, ignore_errors=True)
        shutil.rmtree(path / "restore.next", ignore_errors=True)

    def recover_checkpoint(self, path: Path) -> list[str]:
        """Finish or undo an accept/restore that was interrupted (app closed or crashed in between)."""

        notes = []
        if (path / "restore.json").is_file():
            self._undo_restore(path)
            notes.append("an interrupted restore was undone; the working plan is as it was")
        for leftover in ("restore.next", "restore.old"):
            if (path / leftover).exists():
                shutil.rmtree(path / leftover, ignore_errors=True)
        target = self.checkpoint_dir(path)
        staging, old = target.with_name("accepted.next"), target.with_name("accepted.old")
        if staging.exists():
            shutil.rmtree(staging)
            notes.append("an interrupted accept was discarded")
        if old.exists():
            if target.exists():
                shutil.rmtree(old)
            else:
                replace_path(old, target)
                notes.append("the previously accepted plan was put back after an interrupted accept")
        return notes

    def _checkpoint_view(self, path: Path, record: dict[str, Any]) -> dict[str, Any]:
        from ..core.propose import NOT_PLANNED

        info = self.checkpoint_info(path)
        proposal = _read_json(path / "proposal" / "proposal.json")
        working = proposal is not None and proposal.get("status") != NOT_PLANNED
        view: dict[str, Any] = {"exists": info is not None, "working_plan": working}
        current = self._fingerprint(path, self._plan_settings(record)) if working else None
        if info is not None:
            # What a re-plan replaces (the artwork log moves on to the new plan; issue decisions stay).
            def replaced(fingerprint: dict[str, Any]) -> dict[str, Any]:
                return {**fingerprint, "files": {k: v for k, v in fingerprint["files"].items()
                                                 if k not in ("artwork/edits.json", "issue_reviews.json")}}

            view.update({k: info[k] for k in ("accepted_utc", "summary", "bytes")},
                        working_is_accepted=current == info["fingerprint"],
                        replaced_is_accepted=working and replaced(current) == replaced(info["fingerprint"]))
        if working and not view.get("working_is_accepted"):
            try:
                self.check_accept(record["name"])
            except AppError as error:
                view["accept_blocked"] = str(error)
        return view

    # -- 2. review / edit (L2) -----------------------------------------------------------
    @staticmethod
    def widening_enabled(record: dict[str, Any]) -> bool | None:
        """Cutout widening when a review starts: the project's choice.  None for projects created before
        the option existed: never applied automatically until the user chooses (the review-start choice
        is saved)."""

        value = record["proposal_settings"].get("widen_openings")
        return value if isinstance(value, bool) else None

    @staticmethod
    def check_widening_choice(value: Any) -> bool | None:
        if value is not None and not isinstance(value, bool):
            raise AppError("widen_openings must be true or false")
        return value

    @staticmethod
    def opening_risks(stack: Any) -> dict[str, Any]:
        """Risky cutouts of a stack as the issue inspector reports them (geometry check, default process)."""

        from ..core import issue_review as rv
        from ..core import issues as iss
        process = project_process(stack.thresholds)
        located, _ = iss.fdm_issues(geometry_check(stack, process), source="geometry_check")
        risky = iss.number([i for i in located if i["severity"] in ("RISK", "UNSUPPORTED")
                            and rv.ROLES.get(i["kind"]) == "opening"], stack.grid)
        rv.assign_keys(risky)
        rv.group_by_location(risky, stack.grid)
        widths = [i["measured"]["value"] for i in risky if (i.get("measured") or {}).get("value") is not None]
        return {"risky_cutouts": len(risky), "places": len({i["group"] for i in risky}),
                "narrowest_mm": min(widths, default=None), "process": process.name}

    def _widen(self, name: str, automatic: bool, progress: Callable[..., None],
                stack: Any = None, base: Any = None) -> dict[str, Any]:
        """``stack`` / ``base``: the saved draft and its base when already loaded (read only)."""

        progress("WIDENING_CUTOUTS", automatic=automatic)
        project = self.review_dir(name)
        before = review.load_project(project) if stack is None else stack
        stack, entry, report = review.widen_project(project, automatic=automatic, measure=self.opening_risks,
                                                    stack=before, base=base)
        result = {k: report.get(k) for k in ("status", "reason", "removed_mm2", "spots", "rejected", "seconds")}
        if entry is None:
            return result
        change = {"action": "widen", "index": entry["index"], "op": {"op": "widen_openings", "automatic": automatic},
                  "change": entry["change"], "validation_status": entry["validation_status"],
                  "failures": entry["failures"], "widening": entry["op"]["summary"]}
        validation = passing_validation(stack) if entry["validation_status"] == "PASS" else None
        self.refresh_draft(name, before, progress, change, validation, stack=stack, base=base)
        current = stack.review["current"]
        return {**result, "edit": entry["index"], "draft_status": current["status"], "printable": current["printable"]}

    def widen(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        """Explicit run on the current draft (e.g. after layer edits); logged as one edit."""

        self.check_widen(name)
        return self._widen(name, False, progress)

    def check_widen(self, name: str) -> None:
        project = self.path(name) / "review"
        if not (project / MANIFEST_NAME).is_file():
            raise AppError("start a review first; cutouts are widened on the reviewed sheets")
        edits = review.load_project(project).review["edits"]
        if edits and edits[-1]["op"].get("op") == "widen_openings":
            raise AppError("the cutouts were just widened and nothing changed since; edit the layers or undo first")

    def start_review(self, name: str, candidate: str, progress: Callable[..., None],
                     widen_openings: bool | None = None) -> dict[str, Any]:
        path, record = self.path(name), self.record(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            raise AppError("no proposal yet; run the proposal first")
        rows = {c["name"]: c for c in proposal["candidates"]}
        if candidate not in rows:
            raise AppError(f"unknown candidate {candidate!r}; candidates are {sorted(rows)}")
        self.refuse_if_thresholds_stale(name, "reviewing a candidate")
        if rows[candidate]["status"] == "PLANNING_FAILED":
            raise AppError(f"{candidate} failed planning and has no stack to review")
        # Stop (D-V3-056): switching puts both reviews back through its own rollback; a review started from
        # the plan is removed again and project.json is written back as it was (candidate, widening choice).
        with cancel.interruptible():
            if (path / "review").exists():
                return self.switch_review(name, candidate, progress, widen_openings)
            try:
                return self._start_review(name, candidate, progress, widen_openings)
            except cancel.JobCancelled:
                self._forget_caches(name)
                for part in ("review", "draft"):
                    shutil.rmtree(path / part, ignore_errors=True)
                self._save_record(name, record)
                raise

    # Everything that belongs to one candidate's review.  Switching candidates parks these under
    # reviews/<candidate>/ and restores the other candidate's (nothing is recomputed or discarded).
    REVIEW_PARTS = ("review", "draft", "printability", "artwork")
    REVIEW_FILES = ("issue_reviews.json",)

    def parked_reviews(self, path: Path, proposal_sha: str | None) -> dict[str, dict[str, Any]]:
        """Saved reviews of the other candidates of this planning run (by candidate)."""

        out = {}
        for folder in sorted((path / "reviews").glob("*")) if (path / "reviews").is_dir() else []:
            info = _read_json(folder / "parked.json")
            if isinstance(info, dict) and info.get("proposal_sha256") == proposal_sha:
                out[info["candidate"]] = info
        return out

    def switch_review(self, name: str, candidate: str, progress: Callable[..., None],
                      widen_openings: bool | None = None) -> dict[str, Any]:
        """Review another candidate of the same planning run: park the current review (sheets, edits,
        draft caches, printability estimate, artwork log, issue decisions) and restore the other
        candidate's saved review, or start one.  No re-planning; nothing is discarded."""

        path, record = self.path(name), self.record(name)
        current = record.get("candidate")
        if not current or not (path / "review" / MANIFEST_NAME).is_file():
            raise AppError("the review folder has no recorded candidate; it cannot be switched safely")
        if candidate == current:
            raise AppError(f"{candidate} is already the candidate in review")
        self.refuse_if_unsaved(name, "switching to another candidate")
        proposal_sha = file_sha256(path / "proposal" / "proposal.json")
        parked = path / "reviews" / current
        if parked.exists():
            raise AppError(f"a saved review of {current} already exists in {parked}; nothing was changed")
        target = path / "reviews" / candidate
        info = _read_json(target / "parked.json") if target.is_dir() else None
        if target.is_dir() and not (isinstance(info, dict) and info.get("proposal_sha256") == proposal_sha):
            raise AppError(f"the saved review of {candidate} belongs to another planning run; nothing was changed")
        progress("REVIEW_SWITCHING", candidate=candidate, previous=current)
        parked.mkdir(parents=True)
        moved = self._move_review(path, parked)
        _write_json(parked / "parked.json", {
            "candidate": current, "proposal_sha256": proposal_sha, "parked_utc": _now(),
            "manifest_sha256": file_sha256(parked / "review" / MANIFEST_NAME), "parts": moved,
            "edits": len(review.load_project(parked / "review").review["edits"])})
        self._forget_caches(name)
        try:
            if info is not None:
                self._move_review(target, path)
                record["candidate"] = candidate
                self._save_record(name, record)
                (target / "parked.json").unlink()  # last: until here a failure can put it back
                target.rmdir()
                draft = _read_json(path / "draft" / "state.json") or {}
                result = {"status": (draft.get("validation") or {}).get("status"), "restored": True}
            else:
                result = self._start_review(name, candidate, progress, widen_openings)
        except BaseException:
            # Put both reviews back exactly as they were: a saved review goes back to its folder (never
            # deleted); only a review started just now from the plan is removed.
            for part in self.REVIEW_PARTS + self.REVIEW_FILES:
                if not (path / part).exists():
                    continue
                if info is not None:
                    if (target / "parked.json").is_file() and not (target / part).exists():
                        (path / part).replace(target / part)
                elif (parked / part).exists() or part in ("review", "draft"):
                    shutil.rmtree(path / part) if (path / part).is_dir() else (path / part).unlink()
            self._move_review(parked, path)
            (parked / "parked.json").unlink()
            parked.rmdir()
            with contextlib.suppress(OSError):
                parked.parent.rmdir()  # reviews/ only if this left it empty
            record["candidate"] = current
            self._save_record(name, record)
            self._forget_caches(name)
            raise
        return {**result, "candidate": candidate, "previous_candidate": current, "previous_review_saved": True}

    def _move_review(self, source: Path, destination: Path) -> list[str]:
        # Moving a folder fails on Windows while a file in it is open: the review is moved under the lock
        # its loads take, and the move is retried briefly for other readers (``replace_path``).
        moved = []
        with review.project_lock(source / "review"), review.project_lock(destination / "review"):
            for part in self.REVIEW_PARTS + self.REVIEW_FILES:
                if (source / part).exists():
                    if (destination / part).exists():
                        raise AppError(f"{destination / part} already exists; nothing was overwritten")
                    replace_path(source / part, destination / part)
                    moved.append(part)
        return moved

    def _forget_caches(self, name: str) -> None:
        for cache in (self._issue_cache, self._tips_cache, self._planned_images, self._artwork_planned):
            cache.pop(name, None)
        prefix = str(self.root / name)
        self._basis_sha = {k: v for k, v in self._basis_sha.items() if not k[0].startswith(prefix)}
        self._basis_palette = {k: v for k, v in self._basis_palette.items() if not k[0].startswith(prefix)}

    def _basis_palette_rows(self, path: Path, origin: dict[str, Any], proposal: dict[str, Any]) -> list[dict[str, Any]]:
        """Palette of the reviewed artwork before its edit log exists (what the log shows once it starts)."""

        from ..core import artwork as art

        file = path / origin["file"]
        info = file.stat()
        key = (str(file), info.st_mtime_ns, info.st_size)
        if key not in self._basis_palette:
            rows = art.palette_summary(art.load_rgb(file), proposal["frame_color"],
                                       proposal["intake"]["artwork_mm_per_pixel"])
            self._basis_palette[key] = [{k: r[k] for k in ("hex", "area_mm2", "regions_4")} for r in rows]
        return self._basis_palette[key]

    def _start_review(self, name: str, candidate: str, progress: Callable[..., None],
                      widen_openings: bool | None = None) -> dict[str, Any]:
        path, record = self.path(name), self.record(name)
        progress("REVIEW_STARTING", candidate=candidate)
        if self.widening_enabled({"proposal_settings": {**record["proposal_settings"],
                                                        **({} if widen_openings is None else {"widen_openings": widen_openings})}}):
            # The widening summary needs the planned sheets' risky cutouts: checked while the review is created.
            prefetch_geometry_check(path / "proposal" / "candidates" / candidate / "stack")
        planned, validation = review.start_review(path / "proposal" / "candidates" / candidate / "stack", path / "review")
        record["candidate"] = candidate
        if widen_openings is not None:
            record["proposal_settings"]["widen_openings"] = widen_openings
        self._save_record(name, record)
        # The saved draft is the planned candidate and also the review base: passed on, not reloaded.
        if not (self.widening_enabled(record) and validation["status"] == "PASS"):
            return self.refresh_draft(name, None, progress, validation=validation, stack=planned, base=planned)
        # Post-planning step on the reviewed candidate only, before any edit, CAD export or kit; logged
        # as edit 1, so undo restores the planned sheets.  Never applied automatically after edits.
        widened = self._widen(name, True, progress, stack=planned, base=planned)
        if widened.get("edit"):
            return {"status": widened.pop("draft_status"), "printable": widened.pop("printable"), "widening": widened}
        progress("WIDENING_NOT_APPLIED", status=widened["status"])
        result = self.refresh_draft(name, None, progress, {"action": "widen", "widening": widened}, validation,
                                    stack=planned, base=planned)
        return {**result, "widening": widened}

    def refresh_draft(self, name: str, before: Any, progress: Callable[..., None],
                      change: dict[str, Any] | None = None,
                      validation: dict[str, Any] | None = None, stack: Any = None, base: Any = None) -> dict[str, Any]:
        """Re-derive the cached validation, inspection and previews of the saved draft.

        ``validation`` is the ``validate_stack`` report of the saved draft when the
        caller already has it; ``None`` runs the validators again.  ``stack`` / ``base``:
        the saved draft and its base when the caller already holds them (not reloaded).
        """

        path = self.path(name)
        project = path / "review"
        stack = review.load_project(project) if stack is None else stack
        if validation is None:
            progress("VALIDATING")
            validation = validate_stack(stack)
        inspection = review.inspect_project(project, stack)
        progress("PREVIEWING")
        previews = path / "draft" / "previews"
        shutil.rmtree(previews, ignore_errors=True)
        report = review.preview_project(project, previews, "base", stack, base)
        if before is not None:
            report["changes_vs_previous"] = write_change_image(before, stack, previews / "changes_vs_previous.png")
        state = {
            "manifest_sha256": file_sha256(project / MANIFEST_NAME),
            "updated_utc": _now(),
            "validation": validation,
            "inspection": inspection,
            "previews": report,
            "last_change": change,
        }
        _write_json(path / "draft" / "state.json", state)
        return {"status": inspection["status"]["status"], "printable": inspection["status"]["printable"]}

    @staticmethod
    def check_op(op: Any) -> dict[str, Any]:
        """Request-level checks only; the edit itself is checked by ``review.apply_to_project``."""

        if not isinstance(op, dict) or op.get("op") not in EDIT_OPS:
            raise AppError(f"an edit needs 'op' set to one of {', '.join(EDIT_OPS)}")
        if "mask" in op or (isinstance(op.get("region"), dict) and "mask" in op["region"]):
            raise AppError("mask-file operands are only available from the command line (stack-edit apply)")
        return op

    def apply_edit(self, name: str, op: dict[str, Any], progress: Callable[..., None]) -> dict[str, Any]:
        op = self.check_op(op)
        project = self.review_dir(name)
        before = review.load_project(project)
        progress("APPLYING", op=op["op"])
        stack, entry = review.apply_to_project(project, op)
        change = {"action": "edit", "index": entry["index"], "op": entry["op"], "change": entry["change"],
                  "validation_status": entry["validation_status"], "failures": entry["failures"]}
        # apply_to_project already validated the edit; a passing draft needs no second
        # run (every gate check passed), a failing one is re-run for per-check details.
        validation = passing_validation(stack) if entry["validation_status"] == "PASS" else None
        result = self.refresh_draft(name, before, progress, change, validation)
        return {**result, "edit": entry["index"], "kind": entry["change"]["kind"]}

    def check_edit(self, name: str, op: Any) -> dict[str, Any]:
        """Dry run of one edit on the saved draft (nothing is saved): change kind and validation."""

        op = self.check_op(op)
        if "mask" in op:
            raise AppError("mask-file operands are only available from the command line")
        try:
            return review.check_edit(self.review_dir(name), op)
        except StackError as error:
            raise AppError(str(error)) from None

    def undo(self, name: str, keep: int | None, progress: Callable[..., None]) -> dict[str, Any]:
        project = self.review_dir(name)
        before = review.load_project(project)
        count = len(before.review["edits"])
        progress("REPLAYING", kept_edits=count - 1 if keep is None else keep)
        stack, validation = review.undo(project) if keep is None else review.revert(project, int(keep))
        change = {"action": "undo" if keep is None else "revert", "edits_before": count,
                  "edits_after": len(stack.review["edits"])}
        return self.refresh_draft(name, before, progress, change, validation)

    def verify(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        progress("REPLAYING_LOG")
        report = review.verify_project(self.review_dir(name))
        report.pop("fingerprint", None)
        report["checked_utc"] = _now()
        _write_json(self.path(name) / "draft" / "verify.json", report)
        return report

    # -- 3. FDM estimate of the draft (L3) ---------------------------------------------
    def printability(self, name: str, process_values: dict[str, Any] | None,
                     progress: Callable[..., None]) -> dict[str, Any]:
        from ..core.printkit import assess_printability, printability_maps

        path = self.path(name)
        process = process_from(process_values)
        stack = review.load_project(self.review_dir(name))
        progress("ASSESSING_PRINTABILITY", sheets=len(stack.sheets), process=process.name)
        report = assess_printability(stack, process)
        out = path / "printability"
        shutil.rmtree(out, ignore_errors=True)
        maps = printability_maps(stack, report, out / "maps")
        from ..core.issues import geometry_outline

        for feature in report["features"]:
            geometry = feature.pop("_geometry", None)
            if geometry is not None:
                feature["outline_mm"] = geometry_outline(geometry)
        report.update(maps=[f"maps/{m}" for m in maps], manifest_sha256=file_sha256(path / "review" / MANIFEST_NAME),
                      checked_utc=_now(), physical=PHYSICAL_STATUS)
        _write_json(out / "printability.json", report)
        return {"status": report["status"], "counts": report["counts"]}

    # -- 4. print kit (L3) ---------------------------------------------------------------
    def build_kit(self, name: str, process_values: dict[str, Any] | None,
                  progress: Callable[..., None], bambu_printer: str | None = None,
                  frame_values: dict[str, Any] | None = None) -> dict[str, Any]:
        from ..core.bambu3mf import BAMBU_PRINTERS
        from ..core.printkit import build_print_kit

        path, record = self.path(name), self.record(name)
        self.check_artwork_matches_stack(name)
        process = process_from(process_values)
        frame = None if frame_values is None else frame_config(frame_values)
        if bambu_printer and bambu_printer not in BAMBU_PRINTERS:
            raise AppError(f"unsupported Bambu printer {bambu_printer!r}")
        kit_id = "kit_" + datetime.now().strftime("%Y%m%d_%H%M%S")
        while (path / "kits" / kit_id).exists():
            kit_id += "x"
        progress("KIT_STARTED", kit=kit_id, process=process.name)
        try:
            # With a Bambu Studio project the layer STEP files are made on request (3MF-first, D-V3-064).
            kit = build_print_kit(self.review_dir(name), path / "kits" / kit_id, process, progress,
                                  bambu_printer=bambu_printer or None, project_name=self.display_name(name), frame=frame,
                                  step=not bambu_printer)
        except BaseException:
            shutil.rmtree(path / "kits" / kit_id, ignore_errors=True)
            raise
        record = self.record(name)  # re-read: a kit may have been deleted while this one was built
        record["kits"].append({"id": kit_id, "created_utc": _now(), "status": kit["status"],
                               "candidate": record.get("candidate"), "source_sha256": record["source"]["sha256"]})
        self._save_record(name, record)
        return {"kit": kit_id, "status": kit["status"]}

    # -- optional display frame (D-V3-059) ----------------------------------------------------
    def frame_plan(self, name: str, values: dict[str, Any] | None,
                   process_values: dict[str, Any] | None = None) -> dict[str, Any]:
        """Frame dimensions and checks for the current reviewed stack; the settings are remembered."""

        from ..core.display_frame import plan_frame, stack_summary
        from ..core.model import load_stack

        config = frame_config(values)
        review_dir = self.review_dir(name)
        plan = plan_frame(stack_summary(load_stack(review_dir)), config, process_from(process_values))
        record = self.record(name)
        record["frame"] = config.to_dict()
        self._save_record(name, record)
        plan["manifest_sha256"] = file_sha256(review_dir / MANIFEST_NAME)
        return plan

    def frame_preview(self, name: str, values: dict[str, Any] | None, process_values: dict[str, Any] | None,
                      progress: Callable[..., None]) -> dict[str, Any]:
        """Build the frame and the current sheets' STL into ``frame_preview/run_<n>`` for the assembly view.

        The sheets' STL is the regular export (``export_stack``, STL only); it is reused from the previous
        preview while the reviewed stack is unchanged.  ``frame_preview/current.json`` names the run shown;
        older runs are removed when possible (a file the browser still reads stays until the next run)."""

        from ..core.cad import export_stack
        from ..core.display_frame import FrameError, export_frame, stack_summary
        from ..core.model import load_stack

        config = frame_config(values)
        process = process_from(process_values)
        review_dir = self.review_dir(name)
        sha = file_sha256(review_dir / MANIFEST_NAME)
        stack = load_stack(review_dir)
        root = self.path(name) / "frame_preview"
        root.mkdir(exist_ok=True)
        current = _read_json(root / "current.json") or {}
        run = 1 + max([int(p.name[4:]) for p in root.glob("run_*") if p.name[4:].isdigit()] or [0])
        out = root / f"run_{run}"
        try:
            previous = root / str(current.get("run", "-")) / "sheets"
            if current.get("manifest_sha256") == sha and (previous / "cad_manifest.json").is_file():
                shutil.copytree(previous, out / "sheets")
            else:
                progress("FRAME_SHEETS_EXPORT", sheets=len(stack.sheets))
                export_stack(stack, out / "sheets", step=False, progress=progress)
            try:
                report = export_frame(stack_summary(stack), config, out / "frame", process,
                                      sheet_stl_dir=out / "sheets" / "stl", sheet_stl_ref="../sheets/stl/",
                                      progress=progress)
            except FrameError as error:
                raise AppError(str(error)) from None
        except BaseException:
            shutil.rmtree(out, ignore_errors=True)
            raise
        _write_json(root / "current.json", {"run": out.name, "manifest_sha256": sha, "config": config.to_dict(),
                                            "created_utc": _now()})
        for old in root.glob("run_*"):
            if old != out:
                shutil.rmtree(old, ignore_errors=True)
        record = self.record(name)
        record["frame"] = config.to_dict()
        self._save_record(name, record)
        return {"status": report["status"], "frame_mm": report["frame_mm"], "problems": report["problems"]}

    def _frame_view(self, name: str, path: Path, record: dict[str, Any], current_sha: str | None) -> dict[str, Any]:
        from ..core.display_frame import FrameConfig

        view: dict[str, Any] = {"defaults": FrameConfig().to_dict(), "settings": record.get("frame"), "preview": None}
        current = _read_json(path / "frame_preview" / "current.json")
        run = current.get("run") if isinstance(current, dict) else None
        report = (_read_json(path / "frame_preview" / run / "frame" / "frame_report.json")
                  if isinstance(run, str) and FRAME_RUN.fullmatch(run) else None)
        if report is not None:
            view["preview"] = {
                **self._frame_report_view(name, f"frame_preview/{run}/frame", report),
                "stale_layers": current.get("manifest_sha256") != current_sha,
                "config": current.get("config"), "created_utc": current.get("created_utc"),
            }
        return view

    def _frame_report_view(self, name: str, base: str, report: dict[str, Any]) -> dict[str, Any]:
        import posixpath

        parts = [{**part, "url": self.url(name, posixpath.normpath(f"{base}/{part['stl']}")) if part.get("stl") else None}
                 for part in report["viewer"]["parts"]]
        return {
            "status": report["status"], "problems": report["problems"], "frame_mm": report["frame_mm"],
            "cavity_mm": report["cavity_mm"], "walls_mm": report["walls_mm"], "checks": report["checks"],
            "collisions": {"pass": report["collisions"]["pass"], "max_mm3": report["collisions"]["max_mm3"],
                           "count": len(report["collisions"]["rows"])},
            "files": [{**{k: row[k] for k in ("part", "print_size_mm", "step_valid", "stl_watertight")},
                       **({"color": row["color"]} if row.get("color") else {}),
                       "stl_url": self.url(name, f"{base}/{row['file_stl']}"),
                       "step_url": self.url(name, f"{base}/{row['file_step']}")} for row in report["parts"]],
            "section_url": self.url(name, f"{base}/{report['section']['file']}"),
            "report_url": self.url(name, f"{base}/frame_report.json"),
            "viewer": {"frame_mm": report["viewer"]["frame_mm"], "parts": parts},
            "cap": report.get("cap"), "text": (report.get("text") or {}).get("text"),
            "notes": report.get("notes", []),
        }

    def kit_folder(self, name: str, kit_id: str) -> Path:
        """A kit's own directory: ``kits/<kit id>`` of this project, a real directory (not a link)."""

        folder = self._kit_entry(name, kit_id)
        if _is_link(folder) or not (folder / "print_kit.json").is_file():
            raise AppError(f"no kit {kit_id!r} in project {name!r}")
        return folder

    def _kit_entry(self, name: str, kit_id: str) -> Path:
        if not isinstance(kit_id, str) or not KIT_ID.fullmatch(kit_id):
            raise AppError(f"invalid kit id {kit_id!r}")
        return self.path(name) / "kits" / kit_id

    def delete_kit(self, name: str, kit_id: str) -> dict[str, Any]:
        """Delete one kit's generated files and its record entry.

        Only ``<project>/kits/<kit id>`` is touched (id format checked, no path parts); the
        source image, proposal, review project, draft, estimate and other kits are not.  Links
        (symlinks, junctions) are removed as links and never followed, so nothing outside the
        kit folder is deleted.  ``print_kit.json`` goes last: if a file cannot be removed (open
        in another program, no permission) the kit stays listed with what is left, and deleting
        again retries.  The record entry is dropped only when the folder is gone.  The STEP files made on
        request for the kit (``kit_exports/<kit id>``) are removed first; the kit stays if they cannot be."""

        entry = self._kit_entry(name, kit_id)
        recorded = any(row["id"] == kit_id for row in self.record(name)["kits"])
        exists = os.path.lexists(entry)
        if not recorded and not exists:
            raise AppError(f"no kit {kit_id!r} in project {name!r}")
        removed, failed, notes = 0, [], []
        # The STEP files made on request for this kit (beside it) go first: if they cannot be removed the kit
        # stays listed and deleting again retries.
        exports = self.path(name) / self.KIT_EXPORTS / kit_id
        if os.path.lexists(exports):
            if _is_link(exports):
                failed += _remove_link(exports, kit_id)
            else:
                more_removed, more_failed = _remove_tree(exports, keep_last="step_export.json")
                removed += more_removed
                failed += more_failed
        if failed:  # nothing of the kit is touched while its STEP files remain
            notes.append("the kit's STEP files could not all be removed; the kit was kept")
        elif not exists:
            notes.append("the kit folder was already missing on disk; removed from the list")
        elif _is_link(entry):
            failed += _remove_link(entry, kit_id)
            notes.append("the kit entry was a link to another location; only the link was removed")
            removed += 0 if failed else 1
        elif entry.is_dir():
            more_removed, more_failed = _remove_tree(entry, keep_last="print_kit.json")
            removed += more_removed
            failed += more_failed
        else:
            failed += _remove_file(entry, kit_id)
            removed += 0 if failed else 1
        gone = not os.path.lexists(entry) and not os.path.lexists(exports)
        if gone:
            record = self.record(name)
            record["kits"] = [row for row in record["kits"] if row["id"] != kit_id]
            self._save_record(name, record)
        return {"kit": kit_id, "status": "DELETED" if gone else "PARTIALLY_DELETED", "removed_files": removed,
                "failed": failed[:50], "failed_count": len(failed), "notes": notes, "deleted_utc": _now()}

    def verify_kit(self, name: str, kit_id: str) -> dict[str, Any]:
        from ..core.printkit import verify_checksums

        from ..core.step_export import verify

        kit = self.kit_path(name, kit_id)
        bad = verify_checksums(kit)
        out = self.step_export_dir(name, kit_id)
        step = None if not out.is_dir() else verify(out, kit)  # STEP made on request: its own checksums
        return {"kit": kit_id, "checksums_ok": not bad, "changed_or_missing": bad, "checked_utc": _now(),
                "step_checksums_ok": None if step is None else not step, "step_problems": step or []}

    def kit_path(self, name: str, kit_id: str) -> Path:
        return self.kit_folder(name, kit_id)

    KIT_ZIP_CONTENTS = ("all", "cad")
    CAD_FOLDERS = ("cad/stl", "cad/step", "frame/stl", "frame/step")
    KIT_EXPORTS = "kit_exports"  # STEP made on request for 3MF-first kits: kit_exports/<kit id>/ (beside the kit)

    def step_export_dir(self, name: str, kit_id: str) -> Path:
        self._kit_entry(name, kit_id)  # id format checked
        return self.path(name) / self.KIT_EXPORTS / kit_id

    def _kit_record(self, folder: Path) -> dict[str, Any]:
        return json.loads((folder / "print_kit.json").read_text(encoding="utf-8"))

    def kit_step(self, name: str, kit_id: str, progress: Callable[..., None] | None = None) -> dict[str, Any]:
        """Make (or reuse) the verified layer STEP files of a 3MF-first kit, beside the kit (``core.step_export``);
        the kit folder itself is not written to."""

        from ..core.step_export import StepExportError, ensure_step

        folder = self.kit_folder(name, kit_id)
        try:
            result = ensure_step(folder, self.step_export_dir(name, kit_id), progress)
        except StepExportError as error:
            raise AppError(str(error)) from error
        return {"kit": kit_id, "reused": result["reused"], "layers": len(result["layers"]), "seconds": result["seconds"]}

    def _step_ready(self, name: str, kit_id: str, folder: Path) -> Path | None:
        """The verified STEP export folder of a 3MF-first kit, or None when it is not made (or not usable)."""

        from ..core.step_export import verify

        out = self.step_export_dir(name, kit_id)
        return out if out.is_dir() and not verify(out, folder) else None

    def kit_3mf(self, name: str, kit_id: str) -> tuple[Path, str]:
        """(file, download name) of a kit's Bambu Studio project.  The stored file keeps the name it was built with
        (kits are immutable); the download is named after the project's current display name, like the zips."""

        kit = self.kit_path(name, kit_id)
        report = self._kit_record(kit).get("bambu_3mf") or {}
        if report.get("status") != "WRITTEN" or not report.get("file"):
            raise AppError("this print kit has no Bambu Studio project (.3mf)")
        path = self.file(name, f"{kit.resolve().relative_to(self.path(name).resolve()).as_posix()}/{report['file']}")
        # the same form as a kit built now: <project name>_<printer model>.3mf (bambu3mf.write_bambu_project)
        model = re.sub(r" \d+(\.\d+)? nozzle$", "", str(report.get("printer") or "")).replace("Bambu Lab ", "").replace(" ", "_")
        return path, f"{self.export_stem(name)}_{model}.3mf" if model else f"{self.export_stem(name)}.3mf"

    def kit_zip(self, name: str, kit_id: str, content: str = "all") -> bytes:
        """The kit as a zip, from the files already made (nothing is exported here).  ``content``: ``all`` = the
        whole kit; ``cad`` = only the STL and STEP files of the layers and the display frame.  For a 3MF-first kit
        the layer STEP files come from its verified STEP export (``cad/step/`` in the zip, with that export's
        manifest and checksums); they must be made first (``kit_step``), else the zip is refused."""

        if content not in self.KIT_ZIP_CONTENTS:
            raise AppError(f"content must be one of {', '.join(self.KIT_ZIP_CONTENTS)}")
        kit = self.kit_path(name, kit_id)
        from ..core.step_export import needs_step

        extra: list[tuple[Path, str]] = []
        if needs_step(self._kit_record(kit)):
            step = self._step_ready(name, kit_id, kit)
            if step is None:
                raise AppError("the layer STEP files of this kit are not made yet; request them first (Download -> "
                               "STL + STEP or Complete print kit)")
            extra = [(p, f"cad/step/{p.relative_to(step).as_posix().removeprefix('step/')}")
                     for p in sorted(step.rglob("*")) if p.is_file()]
        files = sorted(p for p in kit.rglob("*") if p.is_file())
        if content == "cad":
            files = [p for p in files if p.parent.relative_to(kit).as_posix() in self.CAD_FOLDERS]
        buffer = io.BytesIO()
        top = f"{self.export_stem(name)}_{kit_id}"
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in files:
                archive.write(file, f"{top}/{file.relative_to(kit).as_posix()}")
            for file, arc in extra:
                archive.write(file, f"{top}/{arc}")
        return buffer.getvalue()

    # -- artwork recolor (flat-color target, not a sheet) ------------------------------------
    def artwork_basis(self, name: str, load: bool = True) -> tuple[Path, dict[str, Any], Any, dict[str, Any]]:
        """The artwork the stack was (or will be) planned from: the review's reviewed artwork if a
        review exists, else the proposal's intake target.  Returns (path, proposal, image, origin);
        ``load=False`` returns no image and takes the pixel hash from a cache keyed by file stamp."""

        from ..core import artwork as art

        path = self.path(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            raise AppError("no processed artwork yet; run the proposal (or intake) first")
        if (path / "review" / MANIFEST_NAME).is_file() and (path / "review" / "target.png").is_file():
            file, stage = path / "review" / "target.png", "review"
        else:
            file, stage = path / "proposal" / "intake" / "target.png", "proposal"
        info = file.stat()
        key = (str(file), info.st_mtime_ns, info.st_size)
        image = art.load_rgb(file) if load or key not in self._basis_sha else None
        if image is not None:
            self._basis_sha[key] = art.rgb_sha256(image)
        origin = {"stage": stage, "file": file.relative_to(path).as_posix(), "sha256": self._basis_sha[key],
                  "proposal_status": proposal["status"]}
        return path, proposal, image if load else None, origin

    @staticmethod
    def _planned_sha(path: Path, proposal: dict[str, Any], basis_sha: str) -> str | None:
        """Hash of the artwork the current sheets were planned from (None: nothing planned yet)."""

        from ..core.propose import NOT_PLANNED

        return None if proposal["status"] == NOT_PLANNED else basis_sha

    def _artwork_log(self, name: str, create: bool = False) -> tuple[Path, dict[str, Any] | None, dict[str, Any]]:
        """The artwork edit log, (re)started on the current basis when it has no edits."""

        from ..core import artwork as art

        path, proposal, image, origin = self.artwork_basis(name, load=create)
        directory = path / "artwork"
        try:
            log = art.read_log(directory)
        except (art.ArtworkError, json.JSONDecodeError) as error:
            raise AppError(f"the artwork edit log cannot be read: {error}") from None
        if (log is not None and not log["edits"] and log["base"]["sha256"] != origin["sha256"]
                and not self._unsaved_count(directory)):
            log = None  # an empty log on an artwork that has since been replaced
        if log is None and create:
            shutil.rmtree(directory, ignore_errors=True)
            log = art.start(directory, image, origin, proposal["frame_color"], proposal["intake"]["artwork_mm_per_pixel"])
        return directory, log, {"proposal": proposal, "origin": origin, "path": path}

    @staticmethod
    def _session(directory: Path) -> dict[str, Any] | None:
        from ..core import artwork as art

        try:
            return art.read_session(directory)
        except (art.ArtworkError, json.JSONDecodeError, OSError):
            return None

    def _unsaved_count(self, directory: Path) -> int:
        session = self._session(directory)
        return len(session["ops"]) if session else 0

    def unsaved_artwork(self, name: str) -> int:
        """Number of unsaved artwork changes (the working session); 0 when there is none."""

        try:
            return self._unsaved_count(self.path(name) / "artwork")
        except AppError:
            return 0

    def refuse_if_unsaved(self, name: str, action: str) -> None:
        count = self.unsaved_artwork(name)
        if count:
            raise AppError(f"{count} unsaved artwork change(s): {action} is not available until you save or discard "
                           "them (Save Changes / Discard Changes in the Artwork editor).")

    def artwork_differs(self, name: str) -> dict[str, Any] | None:
        """Why the current sheets are not validated against the current artwork, or None."""

        _, log, ctx = self._artwork_log(name)
        if not log or not log["edits"]:
            return None
        planned = self._planned_sha(ctx["path"], ctx["proposal"], ctx["origin"]["sha256"])
        if planned is None or log["current_sha256"] == planned:
            return None
        return {"edits": len(log["edits"]), "stage": ctx["origin"]["stage"]}

    def edited_artwork(self, name: str, load: bool = True) -> dict[str, Any] | None:
        """The artwork with region recolors that a physical resize must keep, or None.

        Either unplanned edits (``artwork/``, replayed and verified first) or a proposal already planned
        from edited artwork (its basis artwork: the review's, else the intake target it planned)."""

        from ..core import artwork as art

        path = self.path(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            return None
        if load:
            self.refuse_if_unsaved(name, "a physical resize")
        directory, log, ctx = self._artwork_log(name)
        if log and log["edits"]:
            out = {"pending": True, "sha256": log["current_sha256"], "region_recolors": len(log["edits"]),
                   "frame_color": log["base"]["frame_color"], "log_dir": directory,
                   "composition_ops": self._composition_chain(proposal, log),
                   "provenance": {"region_recolors": len(log["edits"]), "base_sha256": log["base"]["sha256"],
                                  "base_origin": log["base"]["origin"], "artwork_sha256": log["current_sha256"],
                                  "log": "artwork_edits/edits.json"}}
            if load:
                check = art.verify(directory)
                if not check["replay_identical"]:
                    raise AppError("the artwork edit log does not replay: " + "; ".join(check["problems"]))
                out["target_rgb"] = art.load_rgb(directory / "current.png")
            return out
        planned = proposal.get("artwork_edits")
        if not planned:
            return None
        origin = ctx["origin"]
        out = {"pending": False, "sha256": origin["sha256"], "region_recolors": planned["region_recolors"],
               "frame_color": proposal["frame_color"], "log_dir": path / "proposal" / "artwork_edits",
               "composition_ops": list(proposal.get("composition_ops") or []),
               "provenance": {**{k: v for k, v in planned.items() if k not in ("carried_by", "sheet_mm")},
                              "artwork_sha256": origin["sha256"], "log": "artwork_edits/edits.json"}}
        if load:
            out["target_rgb"] = self.artwork_basis(name)[2]
        return out

    @staticmethod
    def _carry_artwork_log(path: Path, archive: Path, edited: dict[str, Any] | None) -> None:
        """After a retry swapped in a new proposal: the edit history goes with it (the attempt keeps its own)."""

        if edited is None:
            shutil.rmtree(path / "artwork", ignore_errors=True)  # an empty log on the replaced artwork
            return
        if edited["pending"]:
            shutil.rmtree(path / "artwork" / "preview", ignore_errors=True)
            shutil.rmtree(path / "artwork" / "session", ignore_errors=True)  # only redo steps can be left
            (path / "artwork").replace(path / "proposal" / "artwork_edits")
        else:  # the previous proposal (with its log) is in the archive now; the new one gets a copy
            source = archive / "proposal" / "artwork_edits"
            if source.is_dir():
                shutil.copytree(source, path / "proposal" / "artwork_edits")

    def refuse_if_artwork_edited(self, name: str, action: str) -> None:
        path = self.path(name)
        proposal = _read_json(path / "proposal" / "proposal.json") or {}
        why = ARTWORK_LIMITS.get(action, "it starts again from the source image")
        self.refuse_if_unsaved(name, action)
        if proposal.get("artwork_edits"):
            raise AppError(f"this proposal was planned from artwork with your edits; {action} is not available "
                           f"for it because {why}, which would lose those recolors. Physical resize keeps them.")
        if (path / "proposal" / "proposal.json").is_file():
            _, log, _ = self._artwork_log(name)
            if log and log["edits"]:
                raise AppError(f"{len(log['edits'])} artwork edit(s) are not planned yet; {action} is not available "
                               f"while they exist because {why}. Use Plan sheets from this artwork (or Physical resize) to plan them, "
                               "or undo them first.")

    def check_artwork_matches_stack(self, name: str) -> None:
        self.refuse_if_unsaved(name, "print-kit export")
        self.refuse_if_thresholds_stale(name, "exporting")
        differs = self.artwork_differs(name)
        if differs:
            raise AppError(f"the artwork was edited ({differs['edits']} artwork edit(s)) after these sheets were planned; "
                           "the sheets are validated only against the previous artwork. Plan from the edited artwork "
                           "or undo the artwork edits before exporting.")

    def _artwork_op(self, op: Any) -> dict[str, Any]:
        from ..core import artwork as art

        try:
            return art.check_op(op)
        except art.ArtworkError as error:
            raise AppError(str(error)) from None

    def artwork_preview(self, name: str, request: Any) -> dict[str, Any]:
        """Select the region at a point (optionally inside a box) and, given a color, preview the recolor.

        Multi-region form: ``{"regions": [...], "toggle": {"at_px", "box_px"?} (optional), "color"?, ...}``.
        ``toggle`` (Shift+Click) removes the selected region containing the point or adds the region
        there; the normalized ``regions`` list is returned.  With a color, all selected regions are
        previewed as one recolor.  Nothing is saved except preview images; Apply must name the
        returned ``preview_id``."""

        from ..core import artwork as art

        if not isinstance(request, dict):
            raise AppError("an artwork preview needs at_px and optionally box_px, color and source")
        if request.get("op") == "move_region":
            return self._artwork_move_select(name, request)
        with self._artwork_lock:
            directory, log, ctx = self._artwork_log(name, create=True)
            image, sha = self._working(directory, log)
            frame, mpp = log["base"]["frame_color"], log["base"]["mm_per_pixel"]
            out = directory / "preview"
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir(parents=True)
            try:
                if request.get("op") in ("paint_stroke", "close_gap"):
                    return self._artwork_preview_drawing(name, request, image, frame, mpp, sha, out)
                if "regions" in request:
                    return self._artwork_preview_regions(name, request, image, frame, mpp, sha, out)
                if not request.get("color"):
                    mask, selection = art.select_region(image, frame, request.get("at_px"), request.get("box_px"), mpp)
                    stamp = selection["region_sha256"][:12]
                    art.save_rgb(art.highlight(image, mask, selection["box_px"]), out / "selection.png")
                    return {"selection": selection, "images": {
                        "selection": self.url(name, "artwork/preview/selection.png", stamp)}}
                op = art.check_op({**request, "op": "recolor_region"})
                after, mask, selection, change = art.plan_edit(image, op, frame, mpp)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            pid = art.preview_id(sha, op)
            art.save_rgb(art.highlight(image, mask, selection["box_px"]), out / "selection.png")
            art.save_rgb(after, out / "after.png")
            art.save_rgb(art.before_after(image, after, mask), out / "before_after.png")
            return {"preview_id": pid, "op": op, "selection": selection, "change": change,
                    "palette_after": art.palette_summary(after, frame, mpp),
                    "images": {k: self.url(name, f"artwork/preview/{k}.png", pid)
                               for k in ("selection", "after", "before_after")},
                    "notes": ["Artwork edit only: no sheet changes until you plan again from the edited artwork.",
                              "The sheet count is known only after planning; fewer colors do not guarantee fewer sheets."]}

    def _working(self, directory: Path, log: dict[str, Any]) -> tuple[Any, str]:
        """(image, sha) every selection, preview and new edit works on: the unsaved session's result if
        there is one, else the saved artwork."""

        from ..core import artwork as art

        session = self._session(directory)
        try:
            image = art.session_image(directory, log, session)
        except art.ArtworkError as error:
            raise AppError(str(error)) from None
        return image, session["current_sha256"] if session else log["current_sha256"]

    def _artwork_preview_drawing(self, name: str, request: dict[str, Any], image: Any, frame: str | None, mpp: float,
                                 sha: str, out: Path) -> dict[str, Any]:
        """Line, brush (clipped to selected regions) or gap closure: the painted pixels and the result."""

        from ..core import artwork as art

        op = art.check_op(request)
        self._artwork_planned.pop(name, None)
        planned = art.planned_edit(image, op, frame, mpp)
        after, mask, selection, change = (planned[k] for k in ("after", "mask", "selection", "change"))
        pid = art.preview_id(sha, op)
        art.save_rgb(art.highlight(image, mask), out / "selection.png")
        art.save_rgb(after, out / "after.png")
        art.save_rgb(art.before_after(image, after, mask), out / "before_after.png")
        notes = ["Artwork edit only: no sheet changes until you plan again from the edited artwork."]
        if op["width_mm"] < 1.2:
            notes.append("Thinner than the 1.2 mm structural width: the planner can only show it through cutouts "
                         "in front sheets, or planning reports it.")
        if op.get("clip_regions"):
            notes.append(f"Painted only inside the {len(op['clip_regions'])} selected region(s); nothing outside changes.")
        self._artwork_planned[name] = planned
        return {"preview_id": pid, "op": op, "selection": copy.deepcopy(selection), "change": copy.deepcopy(change),
                "stroke_px": selection["stroke_points_px"], "palette_after": copy.deepcopy(planned["palette_after"]),
                "images": {k: self.url(name, f"artwork/preview/{k}.png", pid) for k in ("selection", "after", "before_after")},
                "notes": notes}

    REGION_INDEXES = 2  # artworks whose region index is kept (the current one and the one before an undo)

    def _artwork_move_select(self, name: str, request: dict[str, Any]) -> dict[str, Any]:
        """Move tool: the region at a point (optionally inside the box) with its exact pixels as row runs, so the
        browser draws the outline and the drag preview itself, and the fill for the place it leaves (or the choices).

        Every region of the working artwork is labelled once (``art.RegionIndex``), cached under the artwork's
        pixel hash: a click reads only its region's box, and no image is decoded, encoded or sent.  An edit, undo,
        redo, discard or save changes the hash (the session's or the log's), so a stale index is never used."""

        from ..core import artwork as art

        with self._artwork_lock:
            directory, log, _ = self._artwork_log(name)
            if log is None:
                directory, log, _ = self._artwork_log(name, create=True)
            session = self._session(directory)
            stale = session is not None and art.session_stale(log, session)
            sha = (session or log)["current_sha256"]
            frame, mpp = log["base"]["frame_color"], log["base"]["mm_per_pixel"]
            key = (str(directory.resolve()), sha, frame)
            index = None if stale else self._region_index.get(key)
            if index is None:
                image, sha = self._working(directory, log)  # raises for an unusable session, as every preview does
                index = art.RegionIndex(image, frame)
                key = (str(directory.resolve()), sha, frame)
                self._region_index.pop(key, None)
                self._region_index[key] = index
                while len(self._region_index) > self.REGION_INDEXES:
                    self._region_index.pop(next(iter(self._region_index)))
            try:
                crop, bbox, selection = index.select(request.get("at_px"), request.get("box_px"), mpp)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
        selection = {**selection, "regions": 1, "items": [], "colors": [selection["color"]]}  # as a one-region Select
        # Resize handles: the region with what it encloses (resized together) and the colors around its outline.
        filled = art.region_with_holes(crop)
        return {"selection": selection, "region": index.runs(crop, bbox), "fill": index.fill_options(crop, bbox),
                "outline": index.runs(filled, bbox), "outline_fill": index.fill_options(filled, bbox), "images": {}}

    def _artwork_preview_regions(self, name: str, request: dict[str, Any], image: Any, frame: str | None, mpp: float,
                                 sha: str, out: Path) -> dict[str, Any]:
        from ..core import artwork as art

        regions = art.check_regions(request.get("regions"))
        toggle = request.get("toggle")
        if toggle is not None:
            if not isinstance(toggle, dict):
                raise art.ArtworkError("toggle needs at_px and optionally box_px")
            regions = art.toggle_region(image, frame, regions, toggle.get("at_px"), toggle.get("box_px"))
        if not regions:
            return {"regions": [], "selection": None, "images": {}}
        if not request.get("color"):
            mask, selection = art.select_regions(image, frame, regions, mpp)
            stamp = selection["region_sha256"][:12]
            art.save_rgb(art.highlight(image, mask, selection["box_px"]), out / "selection.png")
            return {"regions": regions, "selection": selection,
                    "images": {"selection": self.url(name, "artwork/preview/selection.png", stamp)}}
        op = art.check_op({**{k: request[k] for k in ("color", "source", "sampled_at_px") if k in request},
                           "op": "recolor_regions", "regions": regions})
        after, mask, selection, change = art.plan_edit(image, op, frame, mpp)
        pid = art.preview_id(sha, op)
        art.save_rgb(art.highlight(image, mask, selection["box_px"]), out / "selection.png")
        art.save_rgb(after, out / "after.png")
        art.save_rgb(art.before_after(image, after, mask), out / "before_after.png")
        return {"preview_id": pid, "op": op, "regions": regions, "selection": selection, "change": change,
                "palette_after": art.palette_summary(after, frame, mpp),
                "images": {k: self.url(name, f"artwork/preview/{k}.png", pid) for k in ("selection", "after", "before_after")},
                "notes": ["Artwork edit only: no sheet changes until you plan again from the edited artwork.",
                          f"All {selection['regions']} selected region(s) change together as one edit (one undo step)."
                          if selection["regions"] > 1 else "One region changes; nothing else in the artwork.",
                          "The sheet count is known only after planning; fewer colors do not guarantee fewer sheets."]}

    @staticmethod
    def _composition_chain(proposal: dict[str, Any], log: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Every fit between a fresh intake of the source and the artwork of ``log``: the fits the current
        proposal was already planned with (its artwork is the log's base), then the log's own fits."""

        from ..core import artwork as art

        return list(proposal.get("composition_ops") or []) + art.composition_ops(log)

    def artwork_fit(self, name: str, request: Any) -> dict[str, Any]:
        """Fit Artwork to Canvas: find the subject, propose (or check a manual) fit and preview it.

        ``{"margin": 0.08, "anchor_cut_edges": false}`` gives the automatic fit when it can be made
        without guessing; ``{"manual": {"source_box_px", "scale", "offset_px", "background"}}`` previews a
        manual framing.  Nothing is saved except preview images; the returned ``op`` is added to the
        working session like any other artwork edit (``session/add``)."""

        import numpy as np

        from ..core import artwork as art

        request = request if isinstance(request, dict) else {}
        try:
            margin = float(request.get("margin", art.FIT_MARGIN))
        except (TypeError, ValueError):
            raise AppError("the margin must be a number (a fraction such as 0.08)") from None
        manual = request.get("manual")
        if manual is not None and not isinstance(manual, dict):
            raise AppError("manual must be {source_box_px, scale, offset_px, background}")
        with self._artwork_lock:
            directory, log, ctx = self._artwork_log(name, create=True)
            image, sha = self._working(directory, log)
            frame, mpp = log["base"]["frame_color"], log["base"]["mm_per_pixel"]
            out = directory / "preview"
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir(parents=True)
            try:
                analysis = art.analyse_composition(image, frame, mpp, margin, bool(request.get("anchor_cut_edges")))
                op = (art.check_op({**manual, "op": "fit_composition", "mode": "manual", "margin": None,
                                    "accept_clipping": manual.get("accept_clipping") is True})
                      if manual else analysis["op"])
                result: dict[str, Any] = {"analysis": analysis, "op": op, "frame_color": frame, "mm_per_pixel": mpp}
                if op is None:
                    return {**result, "can_apply": False, "images": {}}
                after, _, selection, change = art.plan_edit(image, op, frame, mpp)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            pid = art.preview_id(sha, op)
            art.save_rgb(after, out / "after.png")
            art.save_rgb(art.fit_preview(image, after, op, change), out / "before_after.png")
            # Exactly the source pixels this framing would push off the canvas, in red (same mapping as the edit).
            _, clipped_mask = art.subject_loss(image, frame, op)
            overlay = np.zeros((*clipped_mask.shape, 4), np.uint8)
            overlay[clipped_mask] = (255, 0, 0, 230)
            Image.fromarray(overlay, "RGBA").save(out / "clipped.png")
            clipped, skipped = change["subject_clipped_px"], change["subject_skipped_px"]
            warnings, notes = [], []
            if change["foreground_outside_box_px"]:
                warnings.append(f"{change['foreground_outside_box_px']} subject pixels are outside the box and are not kept.")
            if clipped:
                warnings.append(f"{clipped} subject pixels would be cut off past the {' and '.join(change['clipped_edges'])} "
                                "edge of the canvas (red). " + ("You approved this loss." if op.get("accept_clipping")
                                                                 else "Move or shrink the subject, or approve the loss."))
            if op["scale"] < 1:
                warnings.append(f"Scale {op['scale'] * 100:.1f} % is below 100 %: {skipped} subject pixels are skipped by the "
                                "reduction (thin lines can vanish). They are inside the canvas, not cut off.")
            if change["subject_regions_changed"]:
                warnings.append("Region counts of some colors change: " + ", ".join(
                    f"{h} {a} -> {b}" for h, (a, b) in change["subject_regions_changed"].items()))
            if change["colors_added"] or change["colors_removed"]:
                warnings.append(f"Palette change: added {change['colors_added']}, removed {change['colors_removed']}.")
            if change["source_cropped_edges"]:
                notes.append("Already cut off in the original image at the " + " and ".join(
                    f"{e} edge ({n} px)" for e, n in change["source_cropped_edges"].items()) + "; not caused by this fit.")
            clipping = {"new_clipped_px": clipped, "new_clipped_source_px": change["subject_clipped_source_px"],
                        "clipped_edges": change["clipped_edges"], "source_cropped_edges": change["source_cropped_edges"],
                        "skipped_px": skipped, "scale": op["scale"], "transformed_box_px": change["transformed_box_px"],
                        "needs_approval": bool(clipped) and not op.get("accept_clipping"),
                        "approved": bool(clipped) and bool(op.get("accept_clipping"))}
            return {**result, "can_apply": not clipping["needs_approval"], "preview_id": pid, "change": change,
                    "selection": selection, "clipping": clipping,
                    "palette_after": art.palette_summary(after, frame, mpp), "warnings": warnings,
                    "notes": notes + ["Artwork edit only: the uploaded image, the sheet size and the shared perimeter do not "
                              "change, and the current sheets are not scaled; plan sheets from this artwork afterwards.",
                              "Nearest-neighbour scaling: every pixel is a copy of an existing one, so no new color appears."],
                    "images": {k: self.url(name, f"artwork/preview/{k}.png", pid) for k in ("after", "before_after", "clipped")}}

    def _tips_basis(self, name: str, image: Any, sha: str, suggestion: dict[str, Any], reach: int) -> tuple[dict[str, Any], set[str]]:
        """Whether the suggestion's narrow cutouts belong to the artwork shown: the sheets were planned from
        one artwork; the working artwork (saved and unsaved edits) may differ.  Returns ({"stale", "edited_px"},
        ids of tips near pixels edited since planning).  The planned image is read only when they differ."""

        import numpy as np

        from ..core import artwork as art

        path, proposal, _, origin = self.artwork_basis(name, load=False)  # pixel hash cached per file stamp
        planned_sha = self._planned_sha(path, proposal, origin["sha256"])
        if planned_sha is None or planned_sha == sha:
            return {"stale": False, "edited_px": 0}, set()
        file = path / origin["file"]
        stamp = (str(file), file.stat().st_mtime_ns, file.stat().st_size)
        cached = self._planned_images.get(name)
        basis = cached[1] if cached and cached[0] == stamp else art.load_rgb(file)
        self._planned_images[name] = (stamp, basis)
        if basis.shape != image.shape:
            return {"stale": True, "edited_px": None}, {t["id"] for t in suggestion["tips"]}
        edited = np.any(basis != image, axis=2)
        near = set()
        for tip in suggestion["tips"]:
            r0, c0, r1, c1 = tip["box"]
            if edited[max(r0 - 2 * reach, 0):r1 + 2 * reach, max(c0 - 2 * reach, 0):c1 + 2 * reach].any():
                near.add(tip["id"])
        return {"stale": True, "edited_px": int(edited.sum())}, near

    def _tip_issues(self, name: str) -> list[dict[str, Any]]:
        """The located issues Simplify tiny tips starts from: the issue inspector's (cached per input files)."""

        return self.issues(name)["issues"]

    def artwork_simplify(self, name: str, request: Any) -> dict[str, Any]:
        """Simplify tiny tips: ONE conservative suggestion (``core/tips.py``) for the working artwork, at the
        places where the printability check of the current sheets reported a cutout narrower than the
        minimum because of the image.  ``exclude`` lists tip ids left out.  Nothing is changed: the returned
        ``op`` is applied only when the user adds it (``session/add``), as one logged artwork edit."""

        from ..core import artwork as art
        from ..core import tips as tp

        exclude = request.get("exclude") if isinstance(request, dict) else None
        if exclude is not None and (not isinstance(exclude, list) or not all(isinstance(x, str) for x in exclude)):
            raise AppError("exclude must be a list of tip ids")
        sites = tp.sites_from_issues(self._tip_issues(name))  # outside the lock: the first issue check may take seconds
        min_width = min((s["min_width_mm"] for s in sites if s.get("min_width_mm")),
                        default=self.thresholds(self.record(name)).cutout_width_mm)
        with self._artwork_lock:
            directory, log, _ = self._artwork_log(name, create=True)
            image, sha = self._working(directory, log)
            frame, mpp = log["base"]["frame_color"], log["base"]["mm_per_pixel"]
            key = (sha, json.dumps(sites, sort_keys=True), min_width)
            cached = self._tips_cache.get(name)
            if cached and cached[0] == key:
                suggestion = cached[1]
            else:
                suggestion = tp.suggest(image, sites, mpp, frame, min_width)
                self._tips_cache[name] = (key, suggestion)
            ids = {t["id"] for t in suggestion["tips"]}
            excluded = sorted(set(exclude or []) & ids, key=lambda i: int(i[1:]))
            chosen = [t for t in suggestion["tips"] if t["id"] not in excluded]
            planned, edited_near = self._tips_basis(name, image, sha, suggestion, tp.disc(min_width, mpp).shape[0])
            out = {"sites": suggestion["sites"], "min_width_mm": min_width, "excluded": excluded, "planned": planned,
                   "tips": [{**t, "edited_since_planning": t["id"] in edited_near} for t in suggestion["tips"]],
                   "kept": suggestion["kept"], "op": None, "changed_pixels": 0, "changed_percent": 0.0, "images": {}}
            if not chosen:
                return out
            why = tp.check_selection(image, chosen, mpp, min_width)
            if why:
                raise AppError(f"these tips cannot be changed together ({why}); include or exclude another one")
            try:
                op = art.check_op({"op": "simplify_tips", "tips": [{k: t[k] for k in ("id", "color", "fill", "pixels")} for t in chosen]})
                if excluded:  # a changed selection: the picture only; the edit's summary is made when it is added
                    after, mask, _, _ = art.plan_edit(image, op, frame, mpp, summarize=False)
                else:  # the whole suggestion (the usual choice): computed once, reused by the add
                    planned = art.planned_edit(image, op, frame, mpp)
                    self._artwork_planned[name] = planned
                    after, mask = planned["after"], planned["mask"]
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            preview = directory / "preview"
            shutil.rmtree(preview, ignore_errors=True)
            preview.mkdir(parents=True)
            art.save_rgb(after, preview / "after.png", compress_level=1)
            pid = art.preview_id(sha, op)
            px = int(mask.sum())
            out.update(op=op, changed_pixels=px, changed_percent=round(100 * px / mask.size, 4), preview_id=pid,
                       images={"after": self.url(name, "artwork/preview/after.png", pid)})
            return out
            why = tp.check_selection(image, chosen, mpp, min_width)
            if why:
                raise AppError(f"these tips cannot be changed together ({why}); include or exclude another one")
            try:
                op = art.check_op({"op": "simplify_tips", "tips": [{k: t[k] for k in ("id", "color", "fill", "pixels")} for t in chosen]})
                planned = art.planned_edit(image, op, frame, mpp)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            self._artwork_planned[name] = planned  # the following add reuses it (same op, same pixels)
            preview = directory / "preview"
            shutil.rmtree(preview, ignore_errors=True)
            preview.mkdir(parents=True)
            art.save_rgb(planned["after"], preview / "after.png", compress_level=1)
            changes = (planned["after"].astype(np.float32) * 0.35 + 255 * 0.65).astype(np.uint8)
            changes[planned["mask"]] = (255, 0, 200)  # every changed pixel, on the faded artwork
            art.save_rgb(changes, preview / "changes.png", compress_level=1)
            pid = art.preview_id(sha, op)
            px = int(planned["mask"].sum())
            out.update(op=op, changed_pixels=px, changed_percent=round(100 * px / planned["mask"].size, 4),
                       change=planned["change"], preview_id=pid,
                       images={k: self.url(name, f"artwork/preview/{k}.png", pid) for k in ("after", "changes")})
            return out

    def artwork_sample(self, name: str, at_px: Any) -> dict[str, Any]:
        """Eyedropper: the exact artwork color at a point."""

        from ..core import artwork as art

        with self._artwork_lock:
            directory, log, ctx = self._artwork_log(name)
            image = self._working(directory, log)[0] if log else self.artwork_basis(name)[2]
            try:
                row, col = art.check_point(image, at_px)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            color = "#%02X%02X%02X" % tuple(int(v) for v in image[row, col])
            frame = ctx["proposal"]["frame_color"]
            if frame and color == frame.upper():
                raise AppError("that point is the frame padding (never visible); sample a color inside the artwork")
            return {"color": color, "at_px": [row, col]}

    def artwork_apply(self, name: str, op: Any, preview: Any) -> dict[str, Any]:
        from ..core import artwork as art

        op = self._artwork_op(op)
        with self._artwork_lock:
            self.refuse_if_unsaved(name, "applying a single edit")
            directory, log, _ = self._artwork_log(name)
            if log is None or preview != art.preview_id(log["current_sha256"], op):
                raise AppError("this preview is out of date (the artwork changed since); preview the edit again")
            try:
                _, entry = art.apply(directory, op)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            shutil.rmtree(directory / "preview", ignore_errors=True)
            (directory / "verify.json").unlink(missing_ok=True)
            return {"edit": entry["index"], "change": entry["change"]}

    def artwork_undo(self, name: str, keep: Any = None) -> dict[str, Any]:
        from ..core import artwork as art

        with self._artwork_lock:
            self.refuse_if_unsaved(name, "undoing saved edits")
            directory, log, _ = self._artwork_log(name)
            if not log or not log["edits"]:
                raise AppError("there are no artwork edits to undo")
            count = len(log["edits"])
            if keep is None:
                keep = count - 1
            if isinstance(keep, bool) or not isinstance(keep, int):
                raise AppError("keep must be a whole number of edits")
            try:
                _, log = art.revert(directory, keep)
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            shutil.rmtree(directory / "preview", ignore_errors=True)
            (directory / "verify.json").unlink(missing_ok=True)
            return {"edits_before": count, "edits_after": len(log["edits"])}

    SESSION_ACTIONS = ("add", "undo", "redo", "discard", "save")

    def artwork_session(self, name: str, action: str, request: Any) -> dict[str, Any]:
        """The working session: ``add`` one edit ({"op"}; shown at once, not saved), ``undo`` / ``redo``
        one unsaved edit, ``discard`` all of them, or ``save`` all of them to the edit log together."""

        from ..core import artwork as art

        if action not in self.SESSION_ACTIONS:
            raise AppError(f"unknown artwork session action {action!r}")
        with self._artwork_lock:
            directory, log, _ = self._artwork_log(name, create=action == "add")
            if log is None:  # nothing edited yet: nothing to undo, redo, save or discard
                if action == "discard":
                    return {"discarded": 0, "unsaved": 0, "redo": 0}
                raise AppError({"redo": "there is no undone artwork change to redo",
                                "undo": "there is no unsaved artwork change to undo"}.get(
                                    action, "there are no unsaved artwork changes to save"))
            try:
                if action == "add":
                    op = self._artwork_op((request or {}).get("op") if isinstance(request, dict) else None)
                    _, entry, _ = art.session_add(directory, op, self._artwork_planned.pop(name, None))
                    out = {"added": entry["index"], "change": entry["change"]}
                elif action == "undo":
                    art.session_undo(directory)
                    out = {}
                elif action == "redo":
                    art.session_redo(directory)
                    out = {}
                elif action == "discard":
                    out = {"discarded": art.session_discard(directory)}
                else:
                    _, entries = art.session_save(directory)
                    (directory / "verify.json").unlink(missing_ok=True)
                    out = {"saved": len(entries), "edits": entries[-1]["index"], "batch": entries[0]["batch"]}
            except art.ArtworkError as error:
                raise AppError(str(error)) from None
            shutil.rmtree(directory / "preview", ignore_errors=True)
            session = self._session(directory)
            return {**out, "unsaved": len(session["ops"]) if session else 0,
                    "redo": len(session["redo"]) if session else 0}

    def artwork_verify(self, name: str) -> dict[str, Any]:
        from ..core import artwork as art

        with self._artwork_lock:
            directory, log, _ = self._artwork_log(name)
            if log is None:
                raise AppError("there are no artwork edits to verify")
            report = art.verify(directory)
            _write_json(directory / "verify.json", report)
            return report

    def check_artwork_replan(self, name: str) -> tuple[dict[str, Any] | None, dict[str, Any], Any]:
        """(log, context, artwork to plan) when planning from the current artwork is meaningful."""

        from ..core import artwork as art
        from ..core.propose import NOT_PLANNED

        self.refuse_if_unsaved(name, "planning")
        with self._artwork_lock:
            directory, log, ctx = self._artwork_log(name)
            if log and log["edits"]:
                check = art.verify(directory)
                if not check["replay_identical"]:
                    raise AppError("the artwork edit log does not replay: " + "; ".join(check["problems"]))
                edited = art.load_rgb(directory / "current.png")
            else:
                edited = self.artwork_basis(name)[2]
            if (ctx["proposal"]["status"] != NOT_PLANNED and art.rgb_sha256(edited) == ctx["origin"]["sha256"]
                    and not self.thresholds_stale(name)):
                raise AppError("the artwork is the one the current sheets were planned from; there is nothing to re-plan")
        return log, ctx, edited

    def artwork_replan(self, name: str, progress: Callable[..., None]) -> dict[str, Any]:
        """Plan sheets from the edited artwork (explicit request only).

        The proposal is re-run with the same source, settings and detail choices; its intake target
        is replaced by the edited artwork (frame and grid unchanged) and planned by the unchanged
        planner.  The previous proposal, review, estimate and size check are then discarded (kits stay
        listed; the accepted plan, if any, is kept in ``attempts/accepted``); the artwork log moves with
        the new proposal as its provenance."""

        from ..core import artwork as art
        from ..core.model import load_stack
        from ..core.planning import PlanningConfig
        from ..core.propose import NOT_PLANNED, ProposalConfig, propose

        path, record = self.path(name), self.record(name)
        log, ctx, edited = self.check_artwork_replan(name)
        proposal, origin = ctx["proposal"], ctx["origin"]
        edits = log["edits"] if log else []
        edited_sha = art.rgb_sha256(edited)
        if proposal["status"] != NOT_PLANNED and (path / "review" / MANIFEST_NAME).is_file():
            before_sheets = len(review.load_project(path / "review").sheets)
        else:
            row = next((c for c in proposal["candidates"] if c["name"] == proposal.get("selected")), None)
            before_sheets = row["sheet_count"] if row else None
        before = {"status": proposal["status"], "stage": origin["stage"], "palette_size": proposal["intake"]["palette_size"],
                  "sheet_count": before_sheets, "artwork_sha256": origin["sha256"]}
        s = record["proposal_settings"]
        staging = path / "proposal.next"
        shutil.rmtree(staging, ignore_errors=True)
        planning = PlanningConfig(outer_sheet_mm=self.sheet_outer_mm(record), scale=self.processing_scale(record),
                                  thickness_mm=s["thickness_mm"], outer_sheet_height_mm=self.sheet_height_mm(record),
                                  **self.thresholds(record).to_json())
        provenance = {"region_recolors": len(edits), "base_sha256": log["base"]["sha256"] if log else origin["sha256"],
                      "base_origin": log["base"]["origin"] if log else origin, "artwork_sha256": edited_sha,
                      "log": "artwork_edits/edits.json" if edits else None}
        artwork = {"target_rgb": edited, "provenance": provenance, "frame_color": log["base"]["frame_color"],
                   "composition_ops": self._composition_chain(proposal, log)} if edits else None
        kept_log = None
        if not edits and (proposal.get("artwork_edits")
                          or art.rgb_sha256(art.load_rgb(path / "proposal" / "intake" / "target.png")) != edited_sha):
            # Only the physical thresholds changed (D-V3-058): plan the artwork these sheets show again,
            # with its recolors and fits; its edit log stays with the new proposal.
            artwork = {"target_rgb": edited, "frame_color": proposal["frame_color"],
                       "composition_ops": list(proposal.get("composition_ops") or []),
                       "provenance": {**(proposal.get("artwork_edits") or {"region_recolors": 0, "log": None}),
                                      "artwork_sha256": edited_sha}}
            if (path / "proposal" / "artwork_edits").is_dir():
                kept_log = path / "proposal" / "artwork_edits"
        progress("ARTWORK_REPLAN_STARTING", edits=len(edits), thresholds_changed=self.thresholds_stale(name))
        try:
            with cancel.interruptible():
                result = propose(path / record["source"]["file"], staging, self.intake_config(record),
                                 ProposalConfig(planning=planning), progress, record.get("detail_decisions") or None,
                                 artwork=artwork)
                if kept_log is not None:
                    shutil.copytree(kept_log, staging / "artwork_edits")
        except StackError as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise AppError(f"could not plan from the edited artwork: {error}") from None
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        planned = art.load_rgb(staging / "intake" / "target.png")
        if art.rgb_sha256(planned) != edited_sha:
            shutil.rmtree(staging, ignore_errors=True)
            raise AppError("the planned artwork differs from the edited artwork; nothing was changed")
        with self._artwork_lock:
            self._set_aside(path, self.REPLACED_PARTS)
            staging.replace(path / "proposal")
            shutil.rmtree(path / "upscale", ignore_errors=True)
            if (path / "artwork").exists():
                shutil.rmtree(path / "artwork" / "preview", ignore_errors=True)
                shutil.rmtree(path / "artwork" / "session", ignore_errors=True)  # only redo steps can be left
                if edits:
                    (path / "artwork").replace(path / "proposal" / "artwork_edits")
                else:
                    shutil.rmtree(path / "artwork", ignore_errors=True)
        after_sheets = None
        if result["selected"]:
            after_sheets = len(load_stack(path / "proposal" / "candidates" / result["selected"] / "stack").sheets)
        after = {"status": result["status"], "palette_size": result["intake"]["palette_size"],
                 "sheet_count": after_sheets, "selected": result["selected"], "artwork_sha256": edited_sha}
        _write_json(path / "proposal" / "artwork_check.json", {
            "before": before, "after": after, "region_recolors": len(edits), "checked_utc": _now(),
            "note": "Sheet counts are measured from the planned stacks. Merging colors can leave the count unchanged "
                    "or raise it; only these measured values count."})
        record["candidate"] = None
        self._save_record(name, record)
        self._drop_set_aside(path)
        return {"status": result["status"], "selected": result["selected"], "before": before, "after": after}

    def _artwork_view(self, name: str, path: Path, proposal: dict[str, Any]) -> dict[str, Any]:
        """Artwork colors panel: current artwork, its palette, the edit log and whether the sheets match it."""

        from ..core.propose import NOT_PLANNED

        try:
            directory, log, ctx = self._artwork_log(name)
        except Exception as error:  # noqa: BLE001 - a broken log must not hide the rest of the project
            return {"available": False, "reason": str(error)}
        origin = ctx["origin"]
        planned_sha = self._planned_sha(path, proposal, origin["sha256"])
        if log is not None:
            stamp = log["current_sha256"][:12]
            current_sha = log["current_sha256"]
            palette = log["edits"][-1]["palette_after"] if log["edits"] else log["base"]["palette"]
            image = self.url(name, "artwork/current.png", stamp)
        else:
            current_sha = origin["sha256"]
            palette = [{"hex": c["hex"], "area_mm2": c["area_mm2"], "regions_4": c["source_regions_4"]}
                       for c in proposal["intake"]["colors"]] if origin["stage"] == "proposal"                 else self._basis_palette_rows(path, origin, proposal)
            image = self.url(name, origin["file"], current_sha[:12])
        edits = (log or {}).get("edits", [])
        differs = bool(edits) and planned_sha is not None and current_sha != planned_sha
        session = self._session(directory) if log is not None else None
        saved_image = image
        unsaved = None
        if session is not None:
            from ..core import artwork as art

            stale = art.session_stale(log, session)
            ops = session["ops"]
            unsaved = {"count": len(ops), "redo": len(session["redo"]), "stale": stale,
                       "started_utc": session["started_utc"], "updated_utc": session.get("updated_utc"),
                       "ops": [{**{k: e[k] for k in ("op", "from", "to", "selection", "change")},
                                "from_colors": e.get("from_colors", [e["from"]])} for e in ops]}
            if not stale:
                image = self.url(name, "artwork/session/current.png", session["current_sha256"][:12])
                if ops:
                    palette = ops[-1]["palette_after"]
        view = {
            "available": True, "stage": origin["stage"], "planned": proposal["status"] != NOT_PLANNED,
            "image": image, "frame_color": proposal["frame_color"],
            "mm_per_pixel": proposal["intake"]["artwork_mm_per_pixel"],
            "current_sha256": current_sha, "planned_sha256": planned_sha,
            "edits": [{**{k: e[k] for k in ("index", "op", "from", "to", "selection", "change", "applied_utc")},
                       "from_colors": e.get("from_colors", [e["from"]]), "batch": e.get("batch")} for e in edits],
            "palette": palette, "differs_from_planned": differs, "saved_image": saved_image,
            "unsaved": unsaved,
            "base_changed": bool(log and edits and log["base"]["sha256"] != origin["sha256"]),
            "can_replan": proposal["status"] == NOT_PLANNED or differs,
            "planned_from_edited_artwork": proposal.get("artwork_edits"),
        }
        verify = _read_json(directory / "verify.json")
        if verify is not None and log is not None:
            view["verify"] = verify
        return view

    # -- issue inspector ------------------------------------------------------------------
    def issues(self, name: str) -> dict[str, Any]:
        """Every located diagnostic of the project (``core/issues.py``) with the images to show it on.

        Sources, each evaluated by its existing check: the review draft's sheet validation (else the
        selected candidate's), the latest FDM estimate of the draft, and the proposal's artwork-level
        evidence (a failed closure's obstruction map, unmatched intake regions).  Nothing is re-planned
        or changed; results are cached per input file state."""

        path, record = self.path(name), self.record(name)
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is None:
            raise AppError("no proposal yet; import the image first")
        review_manifest = path / "review" / MANIFEST_NAME
        estimate_file = path / "printability" / "printability.json"
        stamp = lambda f: (f.stat().st_mtime_ns, f.stat().st_size) if f.is_file() else None  # noqa: E731
        key = (name, stamp(path / "proposal" / "proposal.json"), stamp(review_manifest), stamp(estimate_file),
               stamp(path / "draft" / "state.json"))
        with self._issue_lock:
            cached = self._issue_cache.get(name)
            running = None if cached and cached[0] == key else self._issue_running.get(key)
            owner = not (cached and cached[0] == key) and running is None
            if owner:
                running = self._issue_running[key] = Future()
        if cached and cached[0] == key:
            result = cached[1]
        elif not owner:
            result = running.result()  # the same check is already running: its result (or its error)
        else:
            try:
                result = self._compute_issues(name, path, record, proposal, review_manifest, estimate_file)
            except BaseException as error:  # the waiting requests get the same error; nothing is cached
                with self._issue_lock:
                    self._issue_running.pop(key, None)
                running.set_exception(error)
                raise
            with self._issue_lock:
                self._issue_cache[name] = (key, result)
                self._issue_running.pop(key, None)
            running.set_result(result)
        artwork = self._artwork_view(name, path, proposal)
        edited = bool(artwork.get("available") and (artwork.get("differs_from_planned") or (artwork.get("unsaved") or {}).get("count")))
        out = {**result, "sources": [dict(src) for src in result["sources"]],
               "issues": [dict(i) for i in result["issues"]]}
        for src in out["sources"]:
            if src["id"] in ("proposal", "candidate") and edited:
                src["stale"] = True
                src["stale_reason"] = "the artwork was edited after this proposal; plan again to check the edited artwork"
        from ..core.issue_review import apply_decisions

        out["review"] = {**apply_decisions(out["issues"], self._issue_decisions(path)), "artwork_edited": edited}
        return out

    ISSUE_REVIEWS = "issue_reviews.json"

    def _issue_decisions(self, path: Path) -> dict[str, Any]:
        data = _read_json(path / self.ISSUE_REVIEWS)
        return data.get("decisions", {}) if isinstance(data, dict) else {}

    def review_issues(self, name: str, keys: Any, state: Any) -> dict[str, Any]:
        """Save a review state (Needs review / Fix later / Accept risk) for issues of the current result.

        Only the decision is saved (with the issue's fingerprints, ``core/issue_review.py``); the
        geometry, the checks and the issue itself are unchanged, also for Accept risk.  Needs review
        removes the decision."""

        from ..core.issue_review import REVIEW_STATES, decision_record

        if state not in REVIEW_STATES:
            raise AppError(f"state must be one of {', '.join(REVIEW_STATES)}")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise AppError("keys must be a non-empty list of issue keys")
        path = self.path(name)
        current = self.issues(name)
        by_key = {i["key"]: i for i in current["issues"]}
        missing = [k for k in keys if k not in by_key]
        if missing:
            raise AppError("these issues are no longer current; reload the issues: " + ", ".join(missing))
        with self._artwork_lock:
            file = path / self.ISSUE_REVIEWS
            data = _read_json(file)
            if not isinstance(data, dict) or not isinstance(data.get("decisions"), dict):
                data = {"schema": "layerforge.issue_reviews", "version": 1, "decisions": {}}
            when = _now()
            for key in keys:
                issue = by_key[key]
                old = (issue["review"].get("lapsed") or {}).get("key")
                if old:  # the decision this issue inherited when it moved: replaced by the new one
                    data["decisions"].pop(old, None)
                if state == "needs_review":
                    data["decisions"].pop(key, None)
                else:
                    data["decisions"][key] = decision_record(issue, state, when)
            data["updated_utc"] = when
            _write_json(file, data)
        return self.issues(name)

    def _compute_issues(self, name: str, path: Path, record: dict[str, Any], proposal: dict[str, Any],
                        review_manifest: Path, estimate_file: Path) -> dict[str, Any]:
        from ..core import issues as iss
        from ..core.artwork import load_rgb
        from ..core.intake import IntakeConfig
        from ..core.model import StackGrid, load_stack
        from ..core.propose import NOT_PLANNED

        cfg = proposal["planning_config"]
        grid = StackGrid.for_planner(cfg["outer_sheet_mm"], cfg["scale"], cfg.get("outer_sheet_height_mm"))
        size, height = grid.raster_mm  # (the outer size of a square sheet; the issue map is in the raster frame)
        outer = [0.0, 0.0, size, height]
        inner = [round(grid.perimeter_pixels * grid.mm_per_pixel, 6), round(grid.perimeter_pixels * grid.mm_per_pixel, 6),
                 round(size - grid.perimeter_pixels * grid.mm_per_pixel, 6), round(height - grid.perimeter_pixels * grid.mm_per_pixel, 6)]
        issues: list[dict[str, Any]] = []
        unlocalized: list[dict[str, Any]] = []
        sources: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        sheets: list[dict[str, Any]] = []
        notice = None
        target_rel = "proposal/intake/target.png"
        stack = None
        if review_manifest.is_file() and (path / "draft" / "state.json").is_file():
            stack = review.load_project(self.review_dir(name))
            draft = _read_json(path / "draft" / "state.json")
            dstamp = draft["manifest_sha256"][:12] + str(int((path / "draft" / "state.json").stat().st_mtime))
            base = "draft/previews"
            front = self.url(name, f"{base}/assembled_front.png", dstamp)
            sheet_url = lambda export: self.url(name, f"{base}/sheets/{export}.png", dstamp)  # noqa: E731
            sources.append({"id": "validation", "label": "Sheet validation of the review draft", "stale": False,
                            "status": draft["validation"]["status"]})
            if (path / "review" / "target.png").is_file():
                target_rel = "review/target.png"
        elif proposal.get("selected"):
            stack = load_stack(path / "proposal" / "candidates" / proposal["selected"] / "stack")
            base = "proposal/selected/previews"
            pstamp = int((path / "proposal" / "proposal.json").stat().st_mtime)
            front = self.url(name, f"{base}/assembled_front.png", pstamp)
            sheet_url = lambda export: self.url(name, f"{base}/sheets/{export}.png", pstamp)  # noqa: E731
            sources.append({"id": "candidate", "label": f"Sheet validation of the proposed candidate {proposal['selected']}",
                            "stale": False, "status": "PASS"})
        if stack is not None:
            exports = stack.export_names()
            count = len(stack.sheets)
            for order, (sheet, export) in enumerate(zip(stack.sheets, exports)):
                sheets.append({"id": sheet.id, "export_name": export, "color": sheet.color,
                               "layer_from_front": count - order, "image": sheet_url(export)})
            images.append({"key": "front", "label": "Front view (assembled)", "url": front, "extent_mm": outer})
            issues += iss.sheet_issues(stack)
        estimate = _read_json(estimate_file) if stack is not None and review_manifest.is_file() else None
        current = estimate is not None and estimate.get("manifest_sha256") == file_sha256(review_manifest)
        if current:
            located, other = iss.fdm_issues(estimate)
            issues += located
            unlocalized += other
            sources.append({"id": "fdm_estimate", "label": f"FDM estimate ({estimate['process']['name']})",
                            "stale": False, "status": estimate["status"], "checked_utc": estimate.get("checked_utc")})
        elif stack is not None:
            # No current saved estimate: the same geometry check (assess_printability) runs on the shown
            # sheets, with the process of the last estimate if there is one, else the generic default.
            from ..core.printkit import PrintProcess

            process = PrintProcess(**estimate["process"]) if estimate is not None else project_process(stack.thresholds)
            report = geometry_check(stack, process)
            located, other = iss.fdm_issues(report, source="geometry_check")
            issues += located
            unlocalized += other
            sources.append({"id": "geometry_check", "stale": False, "status": report["status"],
                            "label": f"Geometry check of these sheets ({process.name})",
                            "process_source": process.source if estimate is None else "the last printability estimate"})
            if estimate is not None:
                sources.append({"id": "fdm_estimate", "label": f"Saved FDM estimate ({estimate['process']['name']})",
                                "stale": True, "status": estimate["status"], "checked_utc": estimate.get("checked_utc"),
                                "stale_reason": "the sheets changed after this estimate; the locations shown come from the "
                                                "geometry check of the current sheets. Run the printability estimate again "
                                                "to update the saved report"})
        # Artwork-level evidence of the proposal.
        m = proposal["intake"]
        flags = proposal.get("flags", [])
        codes = {f["code"] for f in flags}
        if "UNMATCHED_COLOR_REGIONS" in codes and (path / "proposal" / "intake" / "unmatched_regions.png").is_file():
            mask = load_rgb(path / "proposal" / "intake" / "unmatched_regions.png")[..., 0] > 127
            found = iss.unmatched_issues(mask, grid, IntakeConfig().unmatched_min_area_mm2)
            issues += found
            if not found:
                unlocalized.append({"source": "intake", "code": "UNMATCHED_COLOR_REGIONS", "severity": "WARN",
                                    "text": "Raised by the intake, but the saved map (intake/unmatched_regions.png) holds no "
                                            "region of at least the minimum area, so there is no location to show."})
                codes.discard("UNMATCHED_COLOR_REGIONS")
        details = proposal.get("intake_details", [])
        if "INTAKE_DETAILS_CHANGED" in codes and details:
            issues += iss.intake_detail_issues(details, proposal.get("detail_decisions", {}), grid)
        blocked = None
        if not proposal.get("selected"):
            blocked = next((c for c in proposal.get("candidates", []) if c.get("obstruction_map")), None)
        if blocked is not None:
            obstruction_file = path / "proposal" / "candidates" / blocked["name"] / "obstruction.png"
            if obstruction_file.is_file():
                obstruction = load_rgb(obstruction_file)[..., 0] > 127
                target = load_rgb(path / "proposal" / "intake" / "target.png")
                issues += iss.obstruction_issues(obstruction, target, grid, m["structural_width_mm"], blocked["name"])
        if proposal["status"] != NOT_PLANNED:
            sources.append({"id": "proposal", "label": "Proposal (intake and planner)", "stale": False,
                            "status": proposal["status"]})
        if stack is None:
            notice = ("No valid sheets were generated, so sheet-level locations are unavailable. Artwork-level "
                      "locations from the proposal are shown.") if proposal["status"] != NOT_PLANNED else \
                     "No sheets are planned yet; only artwork-level diagnostics exist."
        images.append({"key": "artwork", "label": "Artwork (flat color)", "url": self.url(name, target_rel,
                       int((path / target_rel).stat().st_mtime)), "extent_mm": inner})
        kinds = {i["kind"] for i in issues}
        located_flags = {"UNMATCHED_COLOR_REGIONS": {"unmatched_color_region"}, "NO_VALID_CANDIDATE": {"planner_blocked_feature"},
                         "INTAKE_DETAILS_CHANGED": {"intake_detail_changed"}}
        noted = {u["code"] for u in unlocalized if u["source"] == "intake"}
        for f in flags:
            if kinds & located_flags.get(f["code"], set()) or f["code"] in noted:
                continue  # located above (or explained above)
            if f["severity"] in ("BLOCKER", "WARN"):
                unlocalized.append({"source": "proposal", "code": f["code"], "severity": f["severity"], "text": f["message"]})
        for c in proposal.get("candidates", []):
            if c.get("status") == "INVALID":
                unlocalized.append({"source": "proposal", "code": f"candidate {c['name']} INVALID", "severity": "WARN",
                                    "text": "; ".join(c.get("validation_failures") or [])})
        pstamp = int((path / "proposal" / "proposal.json").stat().st_mtime)
        for issue in issues:
            if issue["kind"] == "intake_detail_changed" and issue["details"].get("image"):
                issue["details"]["image_url"] = self.url(name, f"proposal/{issue['details']['image']}", pstamp)
        checks = None
        if stack is not None:  # the sheet checks that ran, with their thresholds (for "no issues on this layer")
            from ..core.validation import minimum_width_mm

            proc = (estimate if current else report)["process"]
            checks = {"geometry_source": next(s["label"] for s in sources if s["id"] in ("fdm_estimate", "geometry_check")),
                      "structural_width_mm": minimum_width_mm(stack), "min_opening_mm": proc["min_opening_mm"],
                      **({} if stack.thresholds.cutout_is_default else {"cutout_width_mm": stack.thresholds.cutout_width_mm}),
                      "nozzle_diameter_mm": proc["nozzle_diameter_mm"],
                      "min_positive_feature_mm": proc["min_positive_feature_mm"], "line_width_mm": proc["line_width_mm"]}
        draft_state = _read_json(path / "draft" / "state.json") if review_manifest.is_file() else None
        reviewed = draft_state is not None and stack is not None
        issues = iss.number(issues, grid)
        # What each issue shows in the processed image (the image the shown sheets were planned from),
        # its cause, a stable key, the review fingerprints and the groups across layers.
        from ..core import issue_review as rv

        features = rv.FeatureMap(stack) if stack is not None and stack.target_rgb is not None else None
        processed = load_rgb(path / target_rel)
        settings = {"checks": checks, "geometry_process": (estimate if current else report)["process"] if stack is not None else None}
        for issue in issues:
            issue["feature"] = (features.attribute(issue) if features is not None else None) or rv.artwork_cause(issue)
        rv.assign_keys(issues)
        for issue in issues:
            issue["fingerprint"] = rv.fingerprint(issue, grid, stack, processed, settings)
        groups = rv.group_by_location(issues, grid)
        return {"grid": {"outer_sheet_mm": size, "mm_per_pixel": grid.mm_per_pixel,
                         "perimeter_pixels": grid.perimeter_pixels, "artwork_pixels": grid.artwork_pixels,
                         **({} if grid.square else {"raster_mm": [size, height], "artwork_rows": grid.artwork_rows,
                                                    "outer_mm": list(grid.outer_mm)})},
                "issues": issues, "groups": groups, "unlocalized": unlocalized, "sources": sources,
                "images": images, "sheets": sheets, "notice": notice, "computed_utc": _now(),
                "has_review": review_manifest.is_file(), "checks": checks,
                "basis": f"draft:{draft_state['updated_utc']}" if reviewed else f"candidate:{proposal.get('selected') or ''}",
                "sheet_source": None if stack is None else "review" if reviewed else "candidate"}

    # -- state for the UI --------------------------------------------------------------
    def state(self, name: str) -> dict[str, Any]:
        path, record = self.path(name), self.record(name)
        current_sha = file_sha256(path / "review" / MANIFEST_NAME) if (path / "review" / MANIFEST_NAME).is_file() else None
        state: dict[str, Any] = {
            "name": name, "display_name": self.display_name(name), "record": record, "stage": self.stage(name),
            "physical": PHYSICAL_STATUS, "import_settings": self.import_settings(record),
            "source_url": self.url(name, record["source"]["file"]),
        }
        proposal = _read_json(path / "proposal" / "proposal.json")
        if proposal is not None:
            state["proposal"] = self._proposal_view(name, path, proposal)
            state["upscale"] = self._upscale_view(name, path, record, proposal)
            state["resize"] = self._resize_view(name, path, record, proposal)
            state["artwork"] = self._artwork_view(name, path, proposal)
        state["thresholds"] = self.thresholds_view(name)
        try:  # the project's sheet as planned now (follows a physical resize)
            state["geometry"] = sheet_geometry(self.sheet_outer_mm(record), self.processing_scale(record),
                                               self.sheet_height_mm(record))
        except AppError:
            state["geometry"] = None
        state["checkpoint"] = self._checkpoint_view(path, record)
        if name in self.recovered:
            state["checkpoint"]["recovered"] = self.recovered[name]
        draft = _read_json(path / "draft" / "state.json")
        if draft is not None:
            state["draft"] = self._draft_view(name, path, draft, current_sha)
        verify = _read_json(path / "draft" / "verify.json")
        if verify is not None:
            state["verify"] = verify
        estimate = _read_json(path / "printability" / "printability.json")
        if estimate is not None:
            estimate["stale"] = estimate.get("manifest_sha256") != current_sha
            for feature in estimate["features"]:
                feature.pop("outline_mm", None)  # outlines are served by the issue inspector only
            estimate["map_urls"] = [self.url(name, f"printability/{m}") for m in estimate["maps"]]
            state["printability"] = estimate
        if draft is not None:
            state["frame"] = self._frame_view(name, path, record, current_sha)
        # previous_image: built from an earlier source image of this project (recorded since D-V3-066; unknown before).
        state["kits"] = [{**self._kit_view(name, path, row["id"], current_sha), "created_utc": row.get("created_utc"),
                          "candidate": row.get("candidate"),
                          "previous_image": bool(row.get("source_sha256")) and row["source_sha256"] != record["source"]["sha256"]}
                         for row in reversed(record["kits"])
                         if KIT_ID.fullmatch(row["id"]) and not _is_link(path / "kits" / row["id"])
                         and (path / "kits" / row["id"] / "print_kit.json").is_file()]
        return state

    def url(self, name: str, relative: str, stamp: Any = None) -> str:
        suffix = f"?v={stamp}" if stamp else ""
        return f"/files/{name}/{relative}{suffix}"

    def _proposal_view(self, name: str, path: Path, proposal: dict[str, Any]) -> dict[str, Any]:
        stamp = int((path / "proposal" / "proposal.json").stat().st_mtime)
        view = {k: proposal.get(k) for k in ("status", "selected", "palette", "frame_color", "flags", "candidates",
                                             "cad", "seconds", "color_topology", "planning_config", "source",
                                             "artwork_edits")}
        # Reviews of other candidates of this same planning run, saved when the user switched candidates.
        view["saved_reviews"] = {c: {k: info.get(k) for k in ("parked_utc", "edits")} for c, info in
                                 self.parked_reviews(path, file_sha256(path / "proposal" / "proposal.json")).items()}
        check = _read_json(path / "proposal" / "artwork_check.json")
        if check is not None:
            view["artwork_check"] = check
        try:
            self.refuse_if_artwork_edited(name, "re-running intake")
        except AppError as error:
            view["intake_rerun_blocked"] = str(error)
        view["intake"] = {k: proposal["intake"].get(k) for k in ("palette_size", "colors", "transparency",
                                                                  "non_flat_interior_fraction", "snap_changed_fraction")
                          if k in proposal["intake"]}
        view["images"] = {"target": self.url(name, "proposal/intake/target.png", stamp)}
        view["details"] = [{**d, "image_url": self.url(name, f"proposal/{d['image']}", stamp)}
                           for d in proposal.get("intake_details", [])]
        view["detail_decisions"] = proposal.get("detail_decisions", {})
        if (path / "proposal" / "intake" / "details_overview.png").is_file():
            view["images"]["details_overview"] = self.url(name, "proposal/intake/details_overview.png", stamp)
        view["palette_added"] = proposal["intake"].get("palette_added_by_decisions", [])
        cleanup = proposal["intake"].get("speckle_cleanup")
        if cleanup is not None:  # proposals made before the speckle cleanup carry no entry
            view["cleanup"] = dict(cleanup)
            if (path / "proposal" / "intake" / "target_before_cleanup.png").is_file():
                view["images"]["before_cleanup"] = self.url(name, "proposal/intake/target_before_cleanup.png", stamp)
        if (path / "proposal" / "intake" / "unmatched_regions.png").is_file():
            view["images"]["unmatched"] = self.url(name, "proposal/intake/unmatched_regions.png", stamp)
        selected = path / "proposal" / "selected" / "previews"
        for image in ("assembled_front", "exploded", "source_comparison"):
            if (selected / f"{image}.png").is_file():
                view["images"][image] = self.url(name, f"proposal/selected/previews/{image}.png", stamp)
        digests: dict[str, str] = {}
        for row in view["candidates"]:
            if row.get("obstruction_map"):
                row["obstruction_url"] = self.url(name, f"proposal/candidates/{row['name']}/obstruction.png", stamp)
            # The candidate's own planned sheets (saved masks, front first) for the comparison thumbnails, and a digest
            # of them to tell candidates whose sheets are identical.  Nothing is computed beyond reading the files.
            layers = path / "proposal" / "candidates" / row["name"] / "stack" / "layers"
            masks = sorted((d for d in layers.iterdir() if (d / "retained_material_mask.png").is_file()),
                           key=lambda d: d.name, reverse=True) if layers.is_dir() else []
            if masks:
                colors = row.get("front_to_back_colors") or []
                row["sheet_masks"] = [{"color": colors[i] if len(colors) == len(masks) else "#" + d.name.rsplit("_", 1)[-1].upper(),
                                       "url": self.url(name, f"proposal/candidates/{row['name']}/stack/layers/{d.name}/retained_material_mask.png", stamp)}
                                      for i, d in enumerate(masks)]
                digest = hashlib.sha256()
                for d in masks:
                    digest.update(d.name.encode() + (d / "retained_material_mask.png").read_bytes())
                digests[row["name"]] = digest.hexdigest()
        chosen = digests.get(view.get("selected"))
        for row in view["candidates"]:
            row["same_sheets_as_selected"] = bool(chosen and row["name"] != view.get("selected") and digests.get(row["name"]) == chosen)
        return view

    def _upscale_view(self, name: str, path: Path, record: dict[str, Any], proposal: dict[str, Any]) -> dict[str, Any]:
        """Upscale & Retry: options while the proposal has failed, and the archived attempts."""

        from ..core.propose import NEEDS_DECISION
        from ..core.upscale import UPSCALE_FACTORS, resource_check

        scale = self.processing_scale(record)
        view: dict[str, Any] = {"scale": scale, "import_scale": record["proposal_settings"]["scale"], "attempts": []}
        for row in record.get("attempts", []):
            base = f"attempts/{row['id']}"
            if not re.fullmatch(r"attempt_\d{2}_(scale\d+|[\d_]+(x[\d_]+)?mm|artwork)", row["id"]) or _is_link(path / base):
                continue
            old = _read_json(path / base / "proposal" / "proposal.json") or {}
            view["attempts"].append({**row, "images": {
                "target": self.url(name, f"{base}/proposal/intake/target.png"),
                "obstruction": [self.url(name, f"{base}/proposal/candidates/{c['name']}/obstruction.png")
                                for c in old.get("candidates", []) if c.get("obstruction_map")],
                "comparison": next((self.url(name, f"{base}/{c}") for c in ("upscale_preview/comparison.png",
                                    "resize/preview/comparison.png") if (path / base / c).is_file()), None),
            }, "candidates": [{k: c.get(k) for k in ("name", "status", "reason", "sheet_count")} for c in old.get("candidates", [])]})
        view["available"] = proposal.get("status") == NEEDS_DECISION and not (path / "review").exists()
        if not view["available"]:
            return view
        try:
            self.refuse_if_artwork_edited(name, "Upscale & Retry")
        except AppError as error:  # shown instead of the options; the server refuses the request too
            view["blocked_by_artwork"] = str(error)
        view["options"] = [{"factor": f, **resource_check(self.sheet_outer_mm(record), scale * f,
                                                          height_mm=self.sheet_height_mm(record))} for f in UPSCALE_FACTORS]
        view["previews"] = {}
        for factor in UPSCALE_FACTORS:
            base = f"upscale/x{factor}"
            saved = _read_json(path / base / "preview.json")
            if saved is None:
                continue
            stamp = int((path / base / "preview.json").stat().st_mtime)
            saved["current"] = saved.get("preview_id") == self._preview_id(record, factor)
            saved["images"] = {stem: self.url(name, f"{base}/{stem}.png", stamp)
                               for stem in ("comparison", "changes_highlighted", "target", "details_overview")
                               if (path / base / f"{stem}.png").is_file()}
            for row in saved.get("changes", []) + saved.get("details", []):
                if row.get("image"):
                    row["image_url"] = self.url(name, f"{base}/{row['image']}", stamp)
            view["previews"][str(factor)] = saved
        return view

    def _resize_view(self, name: str, path: Path, record: dict[str, Any], proposal: dict[str, Any]) -> dict[str, Any]:
        """Physical size: current dimensions, the analysis and preview if current, the last re-check."""

        view: dict[str, Any] = {"sheet_mm": self.sheet_outer_mm(record), "sheet_size_mm": self.sheet_size_mm(record),
                                "import_sheet_mm": float(record["proposal_settings"]["outer_mm"])}
        try:
            *_, basis = self.resize_subject(name)
            view["available"] = True
        except AppError as error:
            view.update(available=False, reason=str(error))
            basis = None
        check = _read_json(path / "proposal" / "resize_check.json")
        if check is not None:
            if check.get("after"):
                check["after"]["map_urls"] = [self.url(name, f"proposal/{m}") for m in check["after"].get("maps", [])
                                              if (path / "proposal" / m).is_file()]
            view["last_check"] = check
        analysis = _read_json(path / "resize" / "analysis.json") if basis else None
        if analysis is not None:
            analysis["current"] = analysis["basis"] == basis
            analysis["issues"] = [i for i in analysis["issues"]]  # full list (the UI groups and limits it)
            view["analysis"] = analysis
            saved = _read_json(path / "resize" / "preview" / "preview.json")
            if saved is not None:
                stamp = int((path / "resize" / "preview" / "preview.json").stat().st_mtime)
                saved["current"] = analysis["current"] and saved.get("preview_id") == self._resize_preview_id(
                    record, analysis, saved["to_mm"], saved.get("to_height_mm"))
                saved["images"] = {stem: self.url(name, f"resize/preview/{stem}.png", stamp)
                                   for stem in ("comparison", "target") if (path / "resize" / "preview" / f"{stem}.png").is_file()}
                for row in saved.get("changes", []) + saved.get("details", []):
                    row["image_url"] = self.url(name, f"resize/preview/{row['image']}", stamp)
                view["preview"] = saved
        return view

    def _draft_view(self, name: str, path: Path, draft: dict[str, Any], current_sha: str | None) -> dict[str, Any]:
        stamp = draft["manifest_sha256"][:12] + str(int((path / "draft" / "state.json").stat().st_mtime))
        previews = draft["previews"]
        base = "draft/previews"
        images = {stem: self.url(name, f"{base}/{stem}.png", stamp)
                  for stem in ("assembled_front", "exploded", "source_comparison", "changes_vs_base", "changes_vs_previous")
                  if (path / base / f"{stem}.png").is_file()}
        sheets = []
        checks = {row["id"]: row for row in draft["validation"]["sheets"]}
        for row in draft["inspection"]["sheets_back_to_front"]:
            check = checks.get(row["id"], {})
            sheets.append({**row, "image": self.url(name, f"{base}/sheets/{row['export_name']}.png", stamp),
                           "checks": {k: check.get(k) for k in (
                               "pass", "four_neighbor", "width_status", "shared_perimeter_complete",
                               "visible_inside_retained", "retained_components_4", "orphan_structural_cores",
                               "thin_decorative_warnings", "narrow_openings_under_0_8mm")},
                           "vector_checks": check.get("vector_checks")})
        validation = draft["validation"]
        manifest = _read_json(path / "review" / MANIFEST_NAME)
        geometry = None
        if isinstance(manifest, dict) and isinstance(manifest.get("grid"), dict):
            from ..core.model import StackGrid

            try:  # the reviewed sheets' own grid (what rim edits are checked against)
                geometry = sheet_geometry_view(StackGrid.from_json(manifest["grid"]))
            except (StackError, KeyError, TypeError, ValueError):
                geometry = None
        return {
            "geometry": geometry,
            "stale": draft["manifest_sha256"] != current_sha,
            "updated_utc": draft["updated_utc"],
            "status": draft["inspection"]["status"],
            "base": draft["inspection"]["base"],
            "edits": draft["inspection"]["edits"],
            "islands": draft["inspection"]["islands"],
            "total_height_mm": draft["inspection"]["total_height_mm"],
            "sheets": sheets,
            "validation": {"status": validation["status"], "failures": validation["failures"],
                           "details_recomputed": validation.get("details_recomputed", True),
                           "reconstruction": validation["reconstruction"], "mm_per_pixel": validation["mm_per_pixel"],
                           "outer_sheet_mm": validation["outer_sheet_mm"][0],
                           **({"raster_mm": validation["raster_mm"], "outer_mm": validation["outer_sheet_mm"]}
                              if "raster_mm" in validation else {}),
                           "repeated_colors": validation["repeated_colors"]},
            "previews": {"images": images, "notice": previews.get("notice"),
                         "changes_vs_base": previews.get("changes_vs_base"),
                         "changes_vs_previous": previews.get("changes_vs_previous"),
                         "mask_source": previews.get("mask_source")},
            "last_change": draft.get("last_change"),
            "widening": self._widening_view(name, draft),
        }

    def _widening_view(self, name: str, draft: dict[str, Any]) -> dict[str, Any]:
        edits = draft["inspection"]["edits"]
        runs = [e for e in edits if e["op"].get("op") == "widen_openings"]
        last = runs[-1] if runs else None
        return {
            "enabled": self.widening_enabled(self.record(name)),
            "last": None if last is None else {"index": last["index"], "automatic": bool(last["op"].get("automatic")),
                                                "summary": last["op"].get("summary")},
            "runs": len(runs),
            "edits_after": len(edits) - last["index"] if last else None,
            "can_run": draft["validation"]["status"] == "PASS" and not (edits and edits[-1]["op"].get("op") == "widen_openings"),
        }

    def _kit_view(self, name: str, path: Path, kit_id: str, current_sha: str | None) -> dict[str, Any]:
        kit = _read_json(path / "kits" / kit_id / "print_kit.json")
        base = f"kits/{kit_id}"
        findings = [f for f in kit["printability"]["features"] if f["severity"] != "INFO"]
        folder = path / "kits" / kit_id
        missing = [row["file_stl"] for row in kit["assembly_back_to_front"] if not (folder / row["file_stl"]).is_file()]
        missing += [row["file_step"] for row in kit["assembly_back_to_front"]
                    if row.get("file_step") and not (folder / row["file_step"]).is_file()]
        return {
            "id": kit_id,
            "folder": f"{name}/kits/{kit_id}",
            "base_url": self.url(name, base),
            "missing_files": missing,
            "process_name": kit["printability"]["process"]["name"],
            "stale": kit["source_stack"]["manifest_sha256"] != current_sha,
            "status": kit["status"],
            "cad_problems": kit["cad_problems"],
            "printability": {"status": kit["printability"]["status"], "counts": kit["printability"]["counts"],
                             "process": kit["printability"]["process"], "findings": findings},
            "comparisons": kit["comparisons"],
            "assembly": kit["assembly_back_to_front"],
            "filament_by_color": kit["filament_by_color"],
            "total_stack_height_mm": kit["total_stack_height_mm"],
            "not_included": kit["not_included"],
            "bambu": self._bambu_view(name, base, kit.get("bambu_3mf"), f"/api/projects/{name}/kits/{kit_id}/3mf"),
            "frame": self._kit_frame_view(name, path, base, kit.get("frame")),
            "images": {stem: self.url(name, f"{base}/previews/{stem}.png") for stem in
                       ("assembled_front", "assembled_side", "exploded_labelled", "source_comparison")
                       if (path / base / "previews" / f"{stem}.png").is_file()},
            "maps": [self.url(name, f"{base}/previews/{f}") for f in kit["previews"]["files"]
                     if f.startswith("printability/")],
            "guide_url": self.url(name, f"{base}/PRINT_AND_STACK_GUIDE.md"),
            "manifest_url": self.url(name, f"{base}/print_kit.json"),
            "zip_url": f"/api/projects/{name}/kits/{kit_id}/zip",
            "cad_zip_url": f"/api/projects/{name}/kits/{kit_id}/zip?content=cad",
            "step": self._kit_step_view(name, kit_id, folder, kit),
        }

    def _kit_step_view(self, name: str, kit_id: str, folder: Path, kit: dict[str, Any]) -> dict[str, Any]:
        """in_kit: the layer STEP files are in the kit; ready: made on request and verified (beside the kit);
        on_request: not made yet (nothing is made until a STEP download is asked for)."""

        from ..core.step_export import needs_step, read

        if not needs_step(kit):
            return {"status": "in_kit"}
        out = self._step_ready(name, kit_id, folder)
        if out is None:
            return {"status": "on_request"}
        manifest = read(out)
        return {"status": "ready", "created_utc": manifest["created_utc"], "exporter": manifest["exporter"],
                "urls": {r["layer"]: self.url(name, f"{self.KIT_EXPORTS}/{kit_id}/{r['file']}") for r in manifest["layers"]}}

    def _kit_frame_view(self, name: str, path: Path, base: str, frame: dict[str, Any] | None) -> dict[str, Any] | None:
        if not frame:
            return None
        report = _read_json(path / base / frame["report"])
        return None if report is None else self._frame_report_view(name, f"{base}/frame", report)

    def _bambu_view(self, name: str, base: str, report: dict[str, Any] | None, download: str | None = None) -> dict[str, Any] | None:
        if report is None:
            return None
        check = report.get("bambu_studio_check") or {}
        return {
            "status": report["status"], "printer": report["printer"], "problems": report.get("problems", []),
            "validation": (report.get("validation") or {}).get("level"),
            "check_status": check.get("status"), "check_tool": check.get("tool"), "check_problems": check.get("problems", []),
            "process_preset": report.get("process_preset"), "notes": report.get("notes", []),
            "plates": [{k: p.get(k) for k in ("plate", "plate_name", "filament_slot", "color_hex", "bed_position_mm")}
                       for p in report.get("plates", [])],
            # the download route names the file after the current project name; else the stored file
            "url": (download or self.url(name, f"{base}/{report['file']}")) if report.get("file") else None,
            "frame": report.get("frame"),
        }

    def file(self, name: str, relative: str) -> Path:
        """A file inside the project directory (no escaping it)."""

        root = self.path(name).resolve()
        target = (root / relative).resolve()
        if root not in target.parents or not target.is_file():
            raise AppError(f"no file {relative!r} in project {name!r}")
        return target
