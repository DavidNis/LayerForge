"""Layer STEP files of a 3MF-first print kit, made on request (D-V3-064).

A kit built with ``build_print_kit(step=False)`` holds every checked layer STL (and the 3MF made from them) but no
layer STEP files.  ``ensure_step`` makes them when they are first asked for, from the kit's own saved layers
(``stack/``), and keeps them **beside** the kit: the kit folder is never written to, so its ``checksums.sha256``
stays valid forever.  The STEP export folder carries its own manifest and checksums.

Guarantees, in order:

* the kit is intact (its checksums verify) and its CAD was verified (``CAD_VALID``);
* the libraries and settings that made the kit's CAD (``cad_manifest.json`` -> ``exporter``) are the ones in use
  now; otherwise the request is refused instead of producing other geometry;
* every layer solid rebuilt from ``stack/`` tessellates to the kit's verified STL **byte for byte** before its
  STEP is written, so the STEP is the solid the STL was made from;
* each STEP is reopened and checked exactly as in a full kit (one valid solid, volume within
  ``VOLUME_TOLERANCE_PCT`` of the expected volume);
* the files are written to a private temporary folder and published by one rename; a failure leaves nothing
  behind, and concurrent requests make the files once (lock per folder; a lost rename race reuses the winner's
  files after verifying them).

Files already made are reused after their checksums, their link to this kit and the exporter are verified.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = "layerforge.step_export"
SCHEMA_VERSION = 1
MANIFEST = "step_export.json"
CHECKSUMS = "checksums.sha256"
# Exporter fields that must match the kit's own export (versions and settings that shape the geometry).
COMPARED = ("cadquery", "ocp", "shapely", "opencv", "simplify_mm", "stl_tolerance_mm", "stl_angular_tolerance_rad")

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class StepExportError(ValueError):
    """The STEP files cannot be made (or reused) without breaking a guarantee; nothing was written."""


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _lock(folder: Path) -> threading.Lock:
    key = os.path.normcase(str(Path(folder).resolve()))
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def needs_step(kit: dict[str, Any]) -> bool:
    """True for a kit whose layer STEP files are made on request (3MF-first)."""

    return kit.get("status", {}).get("step") == "ON_REQUEST"


def incompatibility(recorded: dict[str, Any] | None) -> str | None:
    """Why STEP made now could differ from the kit's CAD (None: same exporter and settings)."""

    from .cad import exporter_info

    if not recorded:
        return "the kit does not record the CAD exporter it was made with"
    now = exporter_info(recorded.get("simplify_mm", 0.03))
    diff = [f"{k} {recorded.get(k)} -> {now.get(k)}" for k in COMPARED if recorded.get(k) != now.get(k)]
    return f"the kit's CAD was made with other versions or settings ({'; '.join(diff)})" if diff else None


def _checksums(folder: Path) -> None:
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.name != CHECKSUMS)
    (folder / CHECKSUMS).write_text("".join(f"{_sha(p)}  {p.relative_to(folder).as_posix()}\n" for p in files),
                                    encoding="utf-8")


def verify(folder: Path, kit_dir: Path) -> list[str]:
    """Problems of an existing STEP export folder for this kit ([] = it can be used as it is)."""

    folder, kit_dir = Path(folder), Path(kit_dir)
    manifest_file = folder / MANIFEST
    if not manifest_file.is_file() or not (folder / CHECKSUMS).is_file():
        return ["incomplete STEP export (manifest or checksums missing)"]
    problems = []
    listed = set()
    for line in (folder / CHECKSUMS).read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        listed.add(name)
        target = folder / name
        if not target.is_file() or _sha(target) != digest:
            problems.append(f"{name}: changed or missing")
    extra = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} - listed - {CHECKSUMS}
    problems += [f"{name}: not part of the export" for name in sorted(extra)]
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    if manifest.get("schema") != SCHEMA or manifest.get("schema_version") != SCHEMA_VERSION:
        problems.append("unknown STEP export format")
    if manifest.get("kit_checksums_sha256") != _sha(kit_dir / CHECKSUMS):
        problems.append("made for another kit (or the kit changed)")
    reason = incompatibility(manifest.get("exporter"))
    if reason:
        problems.append(reason.replace("the kit's CAD", "the STEP files"))
    return problems


def read(folder: Path) -> dict[str, Any] | None:
    file = Path(folder) / MANIFEST
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else None


def ensure_step(kit_dir: Path, folder: Path, progress: Callable[..., None] | None = None) -> dict[str, Any]:
    """The verified layer STEP files of a 3MF-first kit, made on the first request (see the module text).
    Returns the export manifest plus ``reused`` (True when nothing had to be made)."""

    kit_dir, folder = Path(kit_dir), Path(folder)
    kit = json.loads((kit_dir / "print_kit.json").read_text(encoding="utf-8"))
    if not needs_step(kit):
        raise StepExportError("this kit already contains its layer STEP files")
    if kit["status"]["cad"] != "CAD_VALID":
        raise StepExportError("the kit's files did not pass their checks; no STEP files are made for it")
    with _lock(folder):
        if folder.is_dir() and not verify(folder, kit_dir):
            return {**read(folder), "reused": True}
        manifest = _make(kit, kit_dir, folder, progress)
        return {**manifest, "reused": False}


def _make(kit: dict[str, Any], kit_dir: Path, folder: Path, progress: Callable[..., None] | None) -> dict[str, Any]:
    import cadquery as cq

    from .cad import STL_ANGULAR_TOLERANCE, STL_TOLERANCE_MM, build_sheet_solid, exporter_info, step_is_valid
    from .model import load_stack
    from .printkit import VOLUME_TOLERANCE_PCT, verify_checksums

    changed = verify_checksums(kit_dir)
    if changed:
        raise StepExportError("the kit's files changed after it was built (" + ", ".join(changed[:5]) + "); "
                              "no STEP files are made from it")
    cad_manifest = json.loads((kit_dir / "cad" / "cad_manifest.json").read_text(encoding="utf-8"))
    reason = incompatibility(cad_manifest.get("exporter"))
    if reason:
        raise StepExportError(f"{reason}: STEP files made now could differ from its verified STL. "
                              "Build a new kit to get STEP files.")
    simplify = cad_manifest["simplify_mm"]
    stack = load_stack(kit_dir / "stack")
    rows_by_layer = {r["layer"]: r for r in cad_manifest["layers"]}
    folder.parent.mkdir(parents=True, exist_ok=True)
    work = folder.parent / f".{folder.name}.tmp-{uuid.uuid4().hex[:12]}"
    (work / "step").mkdir(parents=True)
    started = time.perf_counter()
    try:
        rows, problems = [], []
        for index, name in enumerate(stack.export_names()):
            t0 = time.perf_counter()
            solid, _ = build_sheet_solid(stack, index, simplify)
            # The rebuilt solid is the one the kit's verified STL came from: same STL bytes.
            check = work / "_rebuilt.stl"
            cq.exporters.export(solid, str(check), exportType="STL", tolerance=STL_TOLERANCE_MM,
                                angularTolerance=STL_ANGULAR_TOLERANCE)
            same = _sha(check) == _sha(kit_dir / "cad" / "stl" / f"{name}.stl")
            check.unlink()
            if not same:
                raise StepExportError(f"{name}: the layer rebuilt from the kit's saved layers does not reproduce its "
                                      "verified STL; no STEP files are made. Build a new kit to get STEP files.")
            step_path = work / "step" / f"{name}.step"
            cq.exporters.export(solid, str(step_path), exportType="STEP")
            shape = cq.importers.importStep(str(step_path)).val()  # reopened, as for the kit's own files
            expected = rows_by_layer[name]["expected_volume_mm3"]
            volume = float(shape.Volume())
            row = {"layer": name, "file": f"step/{name}.step", "sha256": _sha(step_path),
                   "stl_reproduced_byte_for_byte": True, "step_solids": len(shape.Solids()),
                   "step_valid": step_is_valid(shape), "step_volume_mm3": round(volume, 4),
                   "expected_volume_mm3": expected,
                   "step_volume_vs_expected_pct": round(100 * (volume - expected) / expected, 4),
                   "seconds": round(time.perf_counter() - t0, 2)}
            if not (row["step_valid"] and row["step_solids"] == 1):
                problems.append(f"{name}: STEP is not one valid solid")
            if abs(row["step_volume_vs_expected_pct"]) > VOLUME_TOLERANCE_PCT:
                problems.append(f"{name}: step_volume_vs_expected_pct = {row['step_volume_vs_expected_pct']} %")
            rows.append(row)
            if progress:
                progress("STEP_LAYER_EXPORTED", layer=name, step_valid=row["step_valid"], step_solids=row["step_solids"])
        if problems:
            raise StepExportError("the STEP files did not pass their checks: " + "; ".join(problems))
        manifest = {
            "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "kit": kit_dir.name, "kit_name": kit["name"],
            "kit_checksums_sha256": _sha(kit_dir / CHECKSUMS),
            "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "exporter": exporter_info(simplify),
            "source": "the kit's saved layers (stack/); each solid reproduces the kit's verified STL byte for byte",
            "checks": "each STEP reopened: one valid solid, volume within "
                      f"{VOLUME_TOLERANCE_PCT} % of the expected volume (as in a full kit)",
            "layers": rows, "seconds": round(time.perf_counter() - started, 2),
        }
        (work / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _checksums(work)
        _publish(work, folder, kit_dir)
        return read(folder)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _publish(work: Path, folder: Path, kit_dir: Path) -> None:
    """Move the finished export into place in one step.  An older, unusable export is moved aside first; if
    another process published meanwhile, its verified files are kept and ours are dropped."""

    if folder.exists():
        if not verify(folder, kit_dir):
            return
        aside = folder.parent / f".{folder.name}.replaced-{uuid.uuid4().hex[:12]}"
        os.replace(folder, aside)
        shutil.rmtree(aside, ignore_errors=True)
    try:
        os.replace(work, folder)
    except OSError:
        if folder.is_dir() and not verify(folder, kit_dir):
            return  # another process won the race with a valid export
        raise


__all__ = ["StepExportError", "ensure_step", "incompatibility", "needs_step", "read", "verify"]
