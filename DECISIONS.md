# DECISIONS: dated architectural decisions

## D-V3-001 | 2026-10-16 | Layer-first, not object-first

**Status:** ACCEPTED USER REQUIREMENT.

The primary product is a physically ordered stack of printable 2.5D sheets. Semantic source objects are optional aids in segmentation, not CAD output units. An object might span layers; one layer can contain several visible regions or cutouts.

## D-V3-002 | 2026-10-16 | No required frame or glue graph

**Status:** ACCEPTED USER REQUIREMENT.

The user will decide on frame/slots/stand independently. Only create the layers first. Registration, dimensions, printed integrity and print-space / assembly-space coordinates remain mandatory; frame/stand/adhesion machinery must not be a gate for L-1.

## D-V3-003 | 2026-10-16 | One filament color per physical layer for V1

**Status:** CHOSEN MVP CONSTRAINT, not universal fact.

The two more detailed `.3mf` references show layer-wise single-filament printing as their workflow. Same color may be repeated at different layer depths. Future expansion may support multi-material in one layer, but not now.

## D-V3-004 | 2026-10-16 | Mask and layer planning require review

**Status:** ACCEPTED ENGINEERING SAFEGUARD.

Segmentation can be automated to create proposals, but original 2D pixels do not determine a unique 3D stack or hidden geometry. Never present choices as proven historical construction of reference art.

## D-V3-005 | 2026-10-16 | Fresh implementation of minimal CAD proof

**Status:** PROJECT SETUP CHOICE.

This is a new repository with no V2 source code. Build only the tested CAD functionality needed for L-1. Historical prototype output is not evidence of V3 success.

## D-V3-006 | 2026-10-16 | Real layer-solid parity

**Status:** ACCEPTED ENGINEERING SAFEGUARD.

Every view is produced from the same layer solids as STEP and STL. An AI mockup or artist's render cannot pass geometric verification.

## Decisions requiring user confirmation, NOT ASSUMED

- **Q1:** Preferred final layer physical dimensions, and whether each layer must share exactly the same outer outline or just the same coordinate frame. V3 proof can use documented sample settings pending user preference.
- **Q2:** How should disconnected islands be handled by default: connected temporary carrier/web, separate subparts, or automatic failure requiring review?
- **Q3:** Should a layer rim be enabled by default or only when needed? The sample 3MF contains edge-height variation but that does not establish universal intended function.
- **Q4:** Desired allowable palette / max layer count for user's typical art. A layer count is not equivalent to a unique color count.
- **Q5:** Whether user wants all layers to fit one bed and be printed one at a time or supports multi-bed subdivision. Do not enforce without asking.

The implementation should **not block the controlled L-1 experiment** on these choices. It should expose them as parameters, use transparent experiment-only defaults for L-1, and request clarification before fixing a final product policy.

## D-V3-007 | 2026-10-16 | Controlled L-1 fixture and experiment-only dimensions

**Status:** VERIFIED FEASIBILITY DECISION; not a final product default.

`orbit_bloom_v1` uses a 100 x 80 mm common canvas, six physical layers, 1.2 mm
nominal bases, 0.4 mm proposed display gaps, and a 220 x 220 mm software bed
envelope. The source is original project artwork under CC0-1.0. These values were
selected to exercise the gate and remain user-configurable policy questions.

## D-V3-008 | 2026-10-16 | Reviewed hidden web for the multi-region sheet

**Status:** VERIFIED FIXTURE-SPECIFIC DESIGN CHOICE.

The two intended visible regions on `layer_02_gold_regions` are one connected
physical sheet through a deliberately authored 4 mm web. The higher coral ring
occludes most of that web. Read-back confirms one watertight component. This is
not an automatic default for future disconnected regions; unresolved islands
must still fail or receive explicit review.

## D-V3-009 | 2026-10-16 | Exported STL read-back is the preview projection source

**Status:** VERIFIED IMPLEMENTATION DECISION FOR L-1.

CadQuery/OCP generates the BRep solids and true STEP/STL exports. Individual,
assembled-front, side and exploded views project the reopened exported STL
triangles, while STEP is independently reopened and validated. This provides
evidence that visible previews correspond to the exported CAD geometry rather
than to a separate decorative rendering pipeline.

## D-V3-010 | 2026-10-16 | Software pass does not complete L-1

**Status:** ACCEPTED GATE APPLICATION.

L-G01 through L-G09 pass for the controlled fixture. L-G10 remains PENDING for
real slicing, printing, temporary registration, shadow/appearance inspection and
explicit user approval. State is `AWAITING_PHYSICAL_TEST`; later milestones stay
blocked.

## Decision log protocol

Append immutable decisions with: ID, date, question, chosen option, evidence vs assumption, impact, status. Do not silently replace historical entries or turn open questions into requirements.

## D-V3-011 | 2026-10-19 | Exact-prefix geometry feedback scope

**Status:** VERIFIED EXPERIMENTAL EVIDENCE; not a product approval.

For the fixed-depth global planner, a cumulative physical mask is determined by
the exact set of source regions assigned at or before that depth. When that mask
fails the unchanged physical validator, a no-good cut excluding only that exact
region-set/depth pair is sound; it does not exclude different assignments or
orders. In the bounded turtle recovery run, 166 such cuts across 20 assignments
did not yield a valid stack. This is an `UNKNOWN` bounded result, not proof of
geometric infeasibility. The current backend's `fixed_layers=12` means exactly
12 non-empty layers, not an up-to-12 ceiling, and connected visible regions
cannot yet be split across depths.

## D-V3-012 | 2026-10-20 | Thin geometry requires role-separated evidence

**Status:** PROPOSED FOR USER REVIEW; production behavior unchanged.

Direct mesh analysis of the Pikachu reference verifies three different cases:
terminal retained features below 1.2 mm, narrow negative openings, and narrow
sole attachments that produce orphan structural cores. The current erosion
validator correctly detects the third case but does not separately report thin
terminal branches embedded in a larger connected component, and it intentionally
does not evaluate opening printability. The proposed next checkpoint is a
diagnostic core-and-connector role graph alongside the current validator. The
1.2 mm rule remains unchanged unless the user later approves a policy change.

## D-V3-013 | 2026-10-20 | Automatic width repair may use hidden additions only

**Status:** VERIFIED EXPERIMENTAL POLICY; turtle result unresolved.

A fixed-stack retained-width repair may add material only where an already
existing more-forward physical sheet occludes that addition. The implementation
locates actual narrow attachment paths within retained material and widens those
paths; it does not globally dilate a sheet, change a reported measurement, or
bridge an opening. The 200 mm turtle stack has zero such unused hidden pixels
because its masks are cumulative and maximally filled under their foreground
prefixes. Consequently, the exact-preserving attempt cannot repair its seven
remaining failures. The visual-change proposal is evidence of repair mechanics,
not an approved target or valid exact stack.

## D-V3-014 | 2026-10-20 | Explicit contour normalization may change pixels

**Status:** USER-REQUIRED; proposal still awaiting revision and approval.

Exact equality to the original indexed illustration is not mandatory when the
user explicitly authorizes widening visible contours to a physical minimum.
Such changes must be measured at final print scale, visually reviewed, and
preserved as a distinct proposed normalized target. Positive retained contours
and negative openings exposing darker backing material require separate width
measurements. The current turtle proposal is not accepted because it leaves
sub-threshold visible details and includes non-dark structural changes beyond
clean contour normalization.

## D-V3-015 | 2026-10-20 | Visual contours normalize before physical construction

**Status:** VERIFIED EXPERIMENTAL METHOD; candidate requires user revision/review.

Visible contour normalization is a visual-target operation, separate from both
retained-material repair and opening printability. The experimental operator
traces complete centerline graph segments, measures them at the specified print
scale, preserves filled dark regions, and applies only the existing contour
color. It rejects any widening that would merge a distinct dark component or
change another palette color's component topology. On the turtle target this
prevents the asymmetric structural-repair bulges but leaves four topology
conflicts and four thin micro-junctions unresolved; therefore the candidate is
not automatically adopted and L1 remains unapproved.

## D-V3-016 | 2026-10-20 | Tiny-region cleanup requires spatial evidence

**Status:** VERIFIED EXPERIMENTAL METHOD; candidate awaits user review.

A tiny indexed component is not noise merely because its area is small. The
pre-layer cleanup only reassigns a component to an already touching color when
area, extent, boundary-contact dominance, and feature role all support the
change. Dark contour/detail components are protected, and ambiguous components
remain unchanged. On the turtle checkpoint, seven one-pixel non-dark islands
embedded in black boundaries were merged into that existing black color; no
palette entry, semantic object, or intentional filled detail was removed.

## D-V3-017 | 2026-10-20 | Final contour fixes are bounded reviewed-path edits

**Status:** VERIFIED EXPERIMENTAL METHOD; candidate awaits user approval.

When a global preprocessing candidate has already passed visual review, a final
contour fix must match the recorded centerline path and confine added pixels to
that reviewed local neighborhood. For turtle IDs 1 and 108, the operator uses
the existing contour color, preserves the centerline, applies a rasterization
allowance on a 4x physical measurement grid, and verifies the narrowest result
after returning to 512 x 512. This checkpoint does not authorize changes to
other normalized paths, palette entries, tiny-region decisions, or layer plans.

## D-V3-018 | 2026-10-20 | Bounded fixed-K scans do not prove global infeasibility

**Status:** VERIFIED EXPERIMENTAL EVIDENCE; no valid turtle stack found.

The experimental backend represents exactly K non-empty layers and assigns each
connected visible source-color region wholly to one depth. An ascending bounded
scan may compare several fixed K values under one shared deadline, but timeout,
candidate-cap, or oracle-rejection results remain `UNKNOWN` outside the tested
assignments. The corrected turtle run proved only K=9 infeasible within this
representation. Its repeated broad orphan-core failures support future work on
sound minimal geometry conflict cuts; they do not prove that the artwork itself
is impossible or that connected-region splitting is required.

## D-V3-019 | 2026-10-20 | Retained-width validation needs physical supersampling

**Status:** VERIFIED DIAGNOSTIC FINDING; production validator unchanged.

Binary polarity, perimeter anchoring, cutout exclusion, and four-neighbor sheet
connectivity are correct on the saved turtle masks. Native odd-kernel rounding,
however, maps the 1.2 mm threshold to a coarse 5x5 footprint and falsely rejects
one two-core sheet. A 4x nearest-neighbor diagnostic of the unchanged erosion
rule clears that sheet while confirming near-threshold bottlenecks on six other
sheets. Future acceptance should retain 1.2 mm but evaluate it on a calibrated
supersampled or vector mask before geometry failures constrain the planner.

## D-V3-020 | 2026-10-20 | Post-layer width repair may change the visible target only with review

**Status:** USER-AUTHORIZED EXPERIMENT; visual result not approved.

Retained geometry below 1.2 mm is widened on the actual physical masks after
planning. The operator follows existing retained paths, uses already occluded
space first, and records unavoidable visible additions separately. At the
turtle's 512 px / 200 mm artwork mapping, the existing perimeter makes the
outer sheet 225 mm. A 4x physically calibrated audit is authoritative for this
checkpoint. Passing structural validation does not approve the 6,336 changed
visible pixels; the repaired composite remains subject to user review.

## D-V3-021 | 2026-10-20 | Visible contour width uses complete centerline reconstruction

**Status:** VERIFIED EXPERIMENTAL METHOD; candidate awaits visual approval.

Local dilation of validator bottleneck paths is forbidden for visible outline
normalization because it creates bulges and blobs. Visible black and navy
strokes are instead split into coherent centerline paths, assigned a stable
path-local intended width, and re-rasterized on a 4x grid at no less than
1.2 mm. Added color is propagated consistently through cumulative retained
masks and foreground cutouts. Structural hidden-support repair remains a
separate concern and may not alter the visible stroke geometry.

## D-V3-022 | 2026-10-21 | Experimental per-cell reveal-closure planner

**Status:** EXPERIMENTAL; one final turtle run interrupted (host memory); not approved.

`src/layerforge_l1/reveal_planner.py` assigns depth per *cell* (source regions
cut by a 10 px tile grid), so one connected color region may span several
sheets. Each sheet is planned front to back. Its material is the structurally
reachable part of the covered set (erosion by the existing validator kernel,
4-connected anchoring to the perimeter, dilation back). Extra checks align it
with the existing validator's 4-connected orphan-core rule, plus visible nubs
up to 0.5 mm. Thin hidden material is never carried. Feasibility is decided by
an order-independent monotone closure; a bounded beam searches sheet counts.
The existing validator is reused unchanged for acceptance (OBSERVED_IN_FILE:
the planner applies a stricter visible-support rule than the validator's
thin-decorative warnings).

## D-V3-023 | 2026-10-24 | L0 core wraps the accepted reveal-planner engine without changing it

**Status:** IMPLEMENTED; awaiting user review (L0 READY_FOR_USER_TEST).

- OBSERVED_IN_FILE: the latest validated stack (van_gogh option B, commit
  `789b02a`) was produced by `reveal_planner.RevealPlanner` through
  `scripts/run_turtle_reveal_planner_poc.py` and exported by
  `scripts/export_reveal_stack_cad.py`. It is the L0 regression baseline.
- DESIGN_CHOICE: the reusable core is the new subpackage
  `src/layerforge_l1/core/`. It calls the existing planner, validators and
  CadQuery extrusion unchanged; only `mask_to_geometry` was moved (verbatim).
  Experimental planners stay in place and are not called by the core.
- DESIGN_CHOICE: the persisted stack is mask-based (`layerforge.sheet_stack`
  1.0.0: JSON + binary PNG masks with decoded-bit SHA-256). The vector
  `LayerStack` of the orbit_bloom fixture is a different, older format and
  keeps its own `build` command; no conversion between them is claimed.
- DESIGN_CHOICE: CAD read-back and previews are derived from the reopened STL
  (union of upward-facing triangles, 4x supersampled majority raster), so the
  previews show the exported geometry. The earlier ad hoc re-validation
  re-rasterized traced polygons; that check is preserved as
  `geometry_px_diff_from_mask`.
- USER_REQUIRED: L0 started under an explicit gate exception; L-G10 physical
  validation remains PENDING.

## D-V3-024 | 2026-10-25 | Test suite no longer depends on deleted experiment artifacts

**Status:** IMPLEMENTED; awaiting user review with L0.

- USER_REQUIRED: the historical experiment reports deleted in `2c375e5` are not needed
  and must not be restored just to make tests pass.
- OBSERVED_IN_FILE: all 51 failures were missing-artifact errors; none was a genuine
  algorithm failure. A further 15 passing tests were vacuous. Four asserted "no CAD
  in <deleted folder>", and 11 `return`ed early when their folder was missing.
- DESIGN_CHOICE: there were 58 report-reading or vacuous tests of superseded experiments
  (43 failing + 4 + 11). They were removed and listed with justification in
  `tests/REMOVED_TESTS.md`; the code remains in git at `789b02a`. Eight valuable tests
  now regenerate their inputs: orbit_bloom CAD is built into a temp folder, and the
  l1_auto manifest is generated from the committed PNG. One synthetic test replaces the
  fox "diagonal-only orphan" report check.
- OBSERVED_IN_FILE: `pipeline._guide` hard-coded `DEFAULT_OUTPUT`, so `build()` into any
  other folder crashed. It now uses the actual output root. Report text only; no geometry change.
- DESIGN_CHOICE: `stack-reference --from-accepted` performs the focused L0 regression at
  full size without re-planning. It loads the committed accepted masks, then runs
  validation, the independent pre-refactor baseline comparison, STEP/STL export and
  read-back, the STL footprint comparison against the accepted CAD, and STL-derived
  previews. Justification: `reveal_planner.py` and every helper it imports are
  byte-identical to `789b02a`, and planner equivalence and determinism through the core
  are tested on the synthetic fixture. UNVERIFIED: a full-size re-planning run through
  the core has still not completed on this host.

## D-V3-025 | 2026-10-25 | L1 automatic proposal wraps the approved planner; no art edits

**Status:** IMPLEMENTED; criterion 3 resolved by the user decision in D-V3-026.

- DESIGN_CHOICE: L1 automates the manual van_gogh preprocessing with the same functions
  (`fullres_flatten.extract_palette`, `snap_to_palette`, aspect-preserving fit, frame padding)
  and calls the unchanged `plan_stack` once per existing beam score (`area`, `colors`). No new
  layering algorithm. Code: `core/intake.py`, `core/propose.py`, CLI `stack-propose`.
- DESIGN_CHOICE: palette minimum is a physical area (2 mm2), not `extract_palette`'s 0.1 %
  share. On a 200 mm artwork that share is 40 mm2, and it dropped the eye highlights of the
  development image. The k-means seed is fixed (0) for reproducibility.
- DESIGN_CHOICE: pixels count as unmatched only if they are far from every two-color blend.
  Anti-aliased edges are not new materials (IMAGE_INPUT_CONTRACT). Unmatched regions of at
  least 2 mm2 are flagged, which catches a dropped color.
- DESIGN_CHOICE: when no candidate is valid, the result is `NEEDS_USER_DECISION` with the
  planner's obstruction map. `PlanningError` now carries that map (report-only change in
  `core/planning.py`). No bridges, depth or color edits are invented.
- OBSERVED_IN_FILE: evaluation code was frozen (`artifacts/l1_eval_v1/freeze.json`) before the
  two held-out images were run. Two post-evaluation fixes followed, both disclosed: unused
  blend clusters are dropped from the reported palette, and other beam scores are skipped
  after an infeasible closure (closure does not read the beam score). A bear re-run after the
  fixes gave a bit-identical target and masks.
- UNVERIFIED_INFERENCE: the held-out images are of unrecorded external origin (likely
  AI-generated cartoons). Their outputs are kept private (git-ignored).

## D-V3-026 | 2026-10-25 | L1 scope: stop with evidence on unresolved art; no automatic simplification

**Status:** USER_REQUIRED (decided by the user, 2026-10-25).

- USER_REQUIRED: the bear proposal is accepted as the successful automatic-conversion example;
  no further visual corrections are required (the unflagged bow-knot outline loss stays a
  recorded limitation).
- USER_REQUIRED: for art the approved planner cannot support (e.g. the octopus held-out case),
  `NEEDS_USER_DECISION` with the obstruction map is correct L1 behaviour. Automatic image
  simplification is not required in L1. The octopus run is kept as a documented negative
  evaluation and is not re-planned.
- USER_REQUIRED: L1 approved by the user on 2026-10-25 on the reported results and the accepted
  bear output. L-G10 physical printing remains PENDING.

## D-V3-027 | 2026-10-25 | L2 editor: explicit mask edits, replayable log, same manifest

**Status:** IMPLEMENTED; awaiting user review.

- DESIGN_CHOICE: edits operate on a loaded `SheetStack` (L1 candidate or saved project) with
  the existing Boolean mask model: `add` = union, `subtract` = difference with a region
  (`geometry.shape_from_spec` primitive in sheet mm, a `bar` bridge, or a mask PNG),
  rasterized with `cad.rasterize_geometry`. Other ops: reorder/move, recolor, thickness, rim,
  fill_hole, remove_island, bridge, merge, split, accept_artwork. The planner is never re-run.
  Code: `core/editing.py` (operations), `core/review.py` (project), CLI `stack-edit`.
- DESIGN_CHOICE: no second format. `layerforge.sheet_stack` 1.1.0 adds an optional per-sheet
  `rim` and a top-level `review` block (base reference with the source provenance and
  manifest hash, ordered edit log with each change summary and validation result, current
  status). Stacks without either are still written as 1.0.0; 1.0.0 stays loadable.
- DESIGN_CHOICE: saved masks are authoritative; `review/base/` holds the unedited stack and
  mask operands are copied into `review/operands/`, so the log replays deterministically.
  Undo/revert replay a prefix of the log; `verify` checks that replay reproduces the saved
  geometry bit for bit.
- DESIGN_CHOICE: visible masks are re-derived after every edit with the rule the planner
  output satisfies (frontmost material in the artwork, frame excluded); verified identical
  on the bow-face, bear and van_gogh accepted stacks.
- DESIGN_CHOICE: each edit is classified as `visible_artwork`, `artwork_reference`,
  `hidden_geometry`, `physical_parameters` or `no_change` by comparing the front view before
  and after. Validators and thresholds are unchanged. Invalid geometric edits are applied,
  saved as `DRAFT_INVALID` and reported, never repaired. An intended visible change only
  validates after an explicit `accept_artwork` edit, which records the new front view as
  the reviewed target; the source artwork stays in the base and the deviation is reported.
- DESIGN_CHOICE: rim = raised band on the shared outer perimeter (width within the band,
  total height above the sheet), fused like `geometry.build_layer_solid`. The next sheet
  rests on it, so assembly z uses the rim height. Rims around internal cutouts are not offered.
- DESIGN_CHOICE: invalid drafts are refused by `stack-edit export` and by `stack-export`
  (for stacks with a review block); plain L0 stacks export as before.
- UNVERIFIED_INFERENCE: whether a perimeter rim aids alignment or spacing physically is
  untested (L-G10 pending).

## D-V3-028 | 2026-10-25 | L2 refinement: hybrid vector edits, explicit optional rim, export names

**Status:** IMPLEMENTED; awaiting user review. Requested by the user before L3.

- DESIGN_CHOICE: hybrid precision without a new geometry engine. The planner and raster
  sheets are unchanged. A sheet gets an exact planar `geometry` (shapely, sheet mm) on its
  first vector edit: its mask traced exactly as CAD already traces it (`mask_to_geometry`,
  0.03 mm; verified raster-lossless on all 17 accepted bear and van_gogh sheets), then the
  Boolean operation with the exact shape. Later geometric edits of that sheet (add, subtract,
  bridge, fill_hole, remove_island, merge, split) work on the geometry; mask operands enter
  as exact pixel-edge polygons. `retained` becomes the grid raster of the geometry and is
  used only for the raster validators, front view and target comparison.
- DESIGN_CHOICE: CAD extrudes the exact geometry of vector sheets (no re-rasterizing, no
  simplification). `revalidate_cad` additionally compares each vector sheet's reopened STL
  footprint with its geometry (mean boundary deviation <= 0.001 mm) and runs the vector
  checks on that footprint.
- DESIGN_CHOICE: `validation.vector_sheet_checks` evaluates the existing sheet rules on exact
  geometry with the existing 1.2 mm width (0.8 nominal + 0.2 + 0.2 safety from
  `DEFAULT_OPTIMIZATION_CONFIG`): one connected part, full perimeter band, nothing outside
  the sheet, every 0.6 mm-eroded core connected to the perimeter. A vector sheet must pass
  both these checks and the unchanged raster checks of its grid raster. No threshold changed.
- DESIGN_CHOICE: edits record `"precision"`. New shape-based edits (add/subtract with a
  shape, bridge, split by shape) default to `vector` in a review project and the value is
  written to the log; logged edits without the key replay as raster, so L1 stacks and
  earlier L2 projects load and replay unchanged (verified on the earlier bear project).
- DESIGN_CHOICE: front-view comparison stays on the grid (the target's resolution);
  changes below the grid are reported explicitly per edit as exact changed area and exact
  visible area (`visible_subgrid_geometry` when only sub-grid visible area changed).
- DESIGN_CHOICE: rim stays optional and is never added automatically; `rim` edits take
  `enabled` and either dimension per sheet (`remove: true` still replays).
- DESIGN_CHOICE: exported STEP/STL/preview names and assembly rows use
  `layer_<order>_<color>` from the current order and color (`SheetStack.export_names`);
  `Sheet.id` stays the stable identity used by the log, undo and replay, and is recorded
  next to the name. For unedited planner stacks names equal ids, so L0/L1 outputs keep
  their file names.
- USER_REQUIRED: L2 approved by the user on 2026-10-25 including these refinements; L-G10
  physical printing remains PENDING.
- OPEN_QUESTION (for L3): exact sub-pixel geometry is not necessarily FDM-printable. Minimum
  printable openings and negative features are not validated; only the 1.2 mm positive width is.
- Schema `layerforge.sheet_stack` 1.2.0 adds per-sheet `geometry` (WKB file + hash; the
  mask is checked to be its raster on load) and `export_name`; 1.0.0/1.1.0 still load.

## D-V3-029 | 2026-10-26 | L3 print kit: three separate status levels, process-based FDM estimate

**Status:** IMPLEMENTED; APPROVED by the user on 2026-10-26 (L-G10 physical print PENDING;
FDM thresholds remain generic assumptions until a print calibrates them).

- DESIGN_CHOICE: `core/printkit.py` + CLI `stack-kit` reuse validate -> export -> revalidate ->
  previews unchanged and write one self-contained kit: `cad/` STEP+STL (+ manifests), `stack/`
  (exact stack the kit was built from), `previews/` (from reopened STL, plus true-scale side
  section from STL plane sections, labelled exploded view, per-sheet printability maps),
  `print_kit.json`, `PRINT_AND_STACK_GUIDE.md`, `checksums.sha256`. Geometry is never altered.
- DESIGN_CHOICE: three status levels, never merged: `cad` (CAD_VALID only if validators PASS,
  every STEP is one valid solid, every STL one watertight component, STEP and STL volumes
  within 0.01 % of area x height, reopened geometry equals the reviewed masks / exact
  geometry, rim heights match, front view from STL equals the artwork); `fdm_estimate`
  (NO_RISKS_FOUND / RISKS_REPORTED / UNSUPPORTED_FEATURES); `physical` (always NOT_VERIFIED;
  L-G10 needs a real print). An invalid stack is refused; an UNSUPPORTED finding still writes
  the kit but the CLI exits 1.
- DESIGN_CHOICE: FDM estimate is driven by a `PrintProcess` (nozzle, line width, layer and
  first-layer height, min opening, min positive feature, build volume, filament density) read
  from JSON; defaults are labelled ASSUMPTION (generic 0.4 mm nozzle: opening < 0.4 mm
  UNSUPPORTED, < 0.8 mm RISK; material < 0.42 mm UNSUPPORTED, < 0.84 mm RISK; 256 mm bed).
  Measured on the exported planar geometry (exact for vector sheets): every cutout's
  inscribed diameter; narrow slots/necks by morphological opening (residues under w^2/2 are
  treated as corner/staircase artefacts: a heuristic, stated in the code); thin material the
  same way; build volume; layer quantization of sheet and rim heights. A finding hidden
  behind the sheets in front is downgraded to INFO with that reason. Prismatic sheets
  printed flat have no overhangs.
- DESIGN_CHOICE: print placement is "as exported": back face on the bed, no rotation; colors
  are carried by file name and manifest (STL has no color); filament mass is an estimate.
- DESIGN_CHOICE: 3MF is not produced. The milestone allows it "only when proven"; plate,
  color and object semantics could not be verified in a slicer here.
- OBSERVED_IN_FILE: STEP files differ between runs only in the header timestamp and
  OpenCASCADE's per-process product counter; STL bytes and `print_kit.json` are identical.

## D-V3-030 | 2026-10-26 | L4 application: local web UI on the standard library, core as the only engine

**Status:** IMPLEMENTED; awaiting user review (L4 READY_FOR_USER_TEST).

- DESIGN_CHOICE: `python -m layerforge_l1 app` serves a single-page UI (`src/layerforge_l1/app/static/`:
  plain HTML/CSS/JavaScript, no build step) and a small JSON API from `http.server.ThreadingHTTPServer`
  on 127.0.0.1. FastAPI/React/Three.js (considered in MILESTONES) were not adopted: the workflow needs
  file upload, job progress, images and forms, which the standard library covers without new pinned
  dependencies or a Node toolchain; every view is a real pipeline image (no 3D mock-up).
- DESIGN_CHOICE: `app/workspace.py` only calls the approved core: `propose` (L1), `review.start_review /
  apply_to_project / undo / revert / verify_project / inspect_project / preview_project` (L2),
  `validate_stack`, `assess_printability` + `printability_maps` and `build_print_kit` (L3). No planning,
  editing, validation or CAD logic is duplicated. The L2 review project is the save format; the app adds
  `project.json` (settings, chosen candidate, kit list) and cached views (`draft/state.json`).
- DESIGN_CHOICE: long operations run on one background worker thread (`app/jobs.py`), one at a time
  (memory), one per project (409 otherwise); progress events are the core's own `progress(...)` stages;
  the page polls the job. Core errors (`StackError` and subclasses) are shown with their message;
  anything else is reported as an unexpected error with the traceback on the server console.
- DESIGN_CHOICE: after a passing edit the app reuses the validation `apply_to_project` already ran
  instead of validating twice; per-check details are recomputed only for invalid drafts (marked
  `details_recomputed: false` otherwise). Undo/revert/start reuse the validation the core returns.
- DESIGN_CHOICE: three status levels in the UI, never merged: geometry/CAD (validators; CAD only from a
  kit that matches the current draft), FDM estimate (labelled estimate; from the current kit or draft
  estimate; out-of-date results are marked), physical (always NOT VERIFIED; no control can change it).
- DESIGN_CHOICE: mask-file edit operands stay CLI-only (the UI never sends file paths); every other
  L2 operation is available, plus a raw JSON edit field for the documented edit format.

## D-V3-031 | 2026-10-26 | L4 portable Windows build: PyInstaller one-folder app with a launcher window

**Status:** IMPLEMENTED; awaiting user review (L4 READY_FOR_USER_TEST).

- USER_REQUIRED: double-click EXE, no terminal, no Python installation, project files outside
  application folders, portable build first (no installer).
- DESIGN_CHOICE: PyInstaller one-folder bundle, not one-file: the CAD stack (OCP, VTK) is about
  650 MB and a one-file exe would unpack it into a temporary folder on every start. The folder
  build is serving about 0.6 s after start.
- DESIGN_CHOICE: windowed exe with a small tkinter control window (status, address, projects
  folder, Open / Projects folder / Quit). The window is the visible "app is running" signal and
  the clean way to stop; closing a browser tab does not stop the server. tkinter is in the
  standard library (no new runtime dependency); `MPLBACKEND=Agg` keeps matplotlib off it.
- DESIGN_CHOICE: projects default to `Documents\LayerForge` (known-folder lookup, follows
  redirection); log, cache and instance records in `%LOCALAPPDATA%\LayerForge`. A projects
  folder inside the application folder is refused. The exe writes nothing into its folder
  (snapshot check in `tests/test_windows_build.py`).
- DESIGN_CHOICE: one instance per projects folder (file lock in `%LOCALAPPDATA%`); a second
  launch opens the browser on the running instance. Port: preferred 8765, then the next 19,
  then any free port; Windows binds are exclusive (`SO_EXCLUSIVEADDRUSE`), fixing silent port
  sharing in the existing server.
- DESIGN_CHOICE: `--headless` (no window; stops when stdin is closed, detected by polling, never
  a blocking read) exists so the packaged exe can be driven by the existing L4 tests.
- DESIGN_CHOICE: `ortools` excluded from the bundle (CLI-only CP-SAT experiment, never reached
  from the app); VTK/casadi/nlopt stay because cadquery imports them.
- OPEN_QUESTION: behaviour on a clean Windows install (system DLLs, SmartScreen for the
  unsigned exe) is unverified.

## D-V3-032 | 2026-10-26 | L4 Review screen: artwork-first layout with contextual editing

**Status:** IMPLEMENTED; awaiting user design review.

- USER_REQUIRED: assembled artwork as the main focus, compact selectable layer list, contextual
  editing controls, collapsible technical details, easy next actions, all features and warnings kept.
- DESIGN_CHOICE: the canvas defaults to the assembled front view; edits still target the selected
  layer, and picking an edit tool switches the canvas to that layer so the user sees what changes.
- DESIGN_CHOICE: "Save" is shown as "saved automatically" (every edit is already persisted); the
  explicit check is Verify save/reload. "Build print kit ->" opens the kit tab, where the build runs.
- DESIGN_CHOICE: problems are never hidden: an invalid draft or islands force the Validation section
  open, a visible-change edit opens its change panel, and the draft banner stays above the stage.

## D-V3-033 | 2026-10-28 | Optional Bambu Studio multi-plate project (.3mf) in the print kit

**Status:** IMPLEMENTED; checked with Bambu Studio 02.08.02.61; awaiting user test (READY_FOR_USER_TEST).

- USER_REQUIRED: one Bambu Studio project, one plate per sheet in assembly order, flat with the
  correct face down, exact geometry, colors/filaments, printable-area check, no AMS assumption,
  STEP/STL unchanged, option in the existing kit UI, real Bambu Studio validation.
- OBSERVED_IN_FILE (projects saved by Bambu Studio 02.05-02.08): `3D/3dmodel.model` with
  production-extension components -> `3D/Objects/object_<n>.model`; `Metadata/model_settings.config`
  holds objects (name, extruder), `<plate>` entries (plater_id, plater_name, model_instance) and
  `<assemble>`; `Metadata/project_settings.config` holds the full flattened presets (563-581 keys).
- OBSERVED (Bambu Studio 02.08.02.61 CLI): a project with partial settings, or none, crashes the
  loader (0xC0000005), also with `--uptodate`; `--load-settings` with system profile files does not
  resolve `inherits` (it produced a 200 x 200 mm bed and generic start G-code); without an
  `Application` value starting `BambuStudio-` the plates are ignored ("plate empty").
- DESIGN_CHOICE: settings are flattened at export time from the *installed* Bambu Studio system
  presets (`BBL.json` index, `inherits` + `include`; the newer of the user-profile copy and the install
  folder), printer + matching-layer-height system process + one "Generic PLA" slot per distinct sheet
  color, unmodified. No Bambu profile data is stored in the repository; without Bambu Studio no project
  is written (reported). The `Application` marker is a format requirement; the file description and
  the kit report state that LayerForge wrote it.
- DESIGN_CHOICE: plate layout reproduces Bambu Studio's grid (columns = rounded square root, plates
  one bed + 20 % apart, rows towards -y; confirmed by the CLI slice report). Each sheet is translated
  only (no rotation/scale; back face z = 0 on the bed, rim on top) to the free spot nearest Bambu's
  preferred position, outside bed-exclude / wrap-detection zones with 1 mm clearance. If any sheet does
  not fit, no project is written and every sheet is listed.
- DESIGN_CHOICE: no AMS: only `filament_map` = extruder 1 is written, no AMS slot mapping; each plate
  uses exactly one filament (0 filament changes, verified by slicing).
- Verification: every export reopens the package (same triangles/volume as the STL, plate count,
  placement, filament colors); when `bambu-studio` is installed it loads and slices all plates and the
  report is compared with the plan (objects, filament ids, sizes and positions to 0.01 mm, triangle
  count, 0 filament changes) -> `BAMBU_STUDIO_CLI_VERIFIED`; otherwise
  `EXPERIMENTAL_NOT_OPENED_IN_BAMBU_STUDIO`. The GUI was opened once by hand-run test on the sailboat
  P1S project: 7 named plates, 6 colored Generic PLA slots, presets shown as unmodified system presets.
- USER_REQUIRED (2026-10-28): exact reviewed sheet colors as project-level virtual filaments, shared by
  identical colors, independent of the AMS; AMS mapping only at print time. Written as `filament_colour`
  = `filament_multi_colour` (OBSERVED_IN_FILE: Bambu 02.08 stores both) and verified per plate from the
  `Metadata/plate_<n>.json` Bambu Studio writes after slicing and re-saving.
- UNVERIFIED_INFERENCE (Bambu): GUI behavior on other printers and Bambu Studio versions; sending to a printer;
  physical prints (L-G10 still PENDING). Dual-nozzle printers (H2D, X2D, H2C) are not offered.

## D-V3-034 | 2026-10-28 | L4 Print Kit section: ready state, collapsible details, kit deletion

**Status:** IMPLEMENTED; awaiting user review (READY_FOR_USER_TEST).

- USER_REQUIRED: compact collapsible layout (Files & Exports, Assembly & Layers, Validation &
  Printability, Technical details), a prominent ready state with one primary download, guide as
  secondary, print_kit.json and checksums under Technical, deletion of a kit with confirmation that
  removes its files and record entry and never anything else.
- DESIGN_CHOICE: warnings (out of date, CAD problems, missing files, RISK/UNSUPPORTED counts, Bambu
  project problems) and the CAD / FDM / Physical cards stay visible; details are collapsed by default
  and the open state is remembered per kit and section.
- DESIGN_CHOICE: deletion is a direct request (not a job), refused while any job of the project runs,
  limited to `kits/<id>` with `id` matching `kit_YYYYMMDD_HHMMSS[x...]`; links (symlinks, junctions) are
  removed as links; `print_kit.json` is removed last and only when everything else went, so an
  interrupted delete leaves a listed, retryable kit marked incomplete. `build_kit` re-reads the record
  before appending, so a delete during a build cannot be undone by it.
- DESIGN_CHOICE: "Open Kit Folder" exists only in interactive desktop sessions (launcher window or
  `app` with a browser on localhost), opens only a verified kit directory, and is a POST behind the
  existing same-origin check; headless runs and tests report it as unavailable.

## D-V3-035 | 2026-10-28 | Local cell refinement, intake detail decisions, exact one-pixel tails

**Status:** IMPLEMENTED; evaluation incomplete (stopped by low memory).

- OBSERVED: the couple's infeasible closure was a cell-granularity deadlock (every blocked cell is
  supportable with all others in front; 1.2 mm / 0.3 mm2 cells plan and validate). Refinement only
  re-cuts blocked cells (then neighbors); physical rules unchanged; feasible images untouched.
- OBSERVED: minimal local refinement gave 16 sheets / 239 mm seams; +4 rings 12 / 142 mm; whole artwork
  13 / 96 mm. DESIGN_CHOICE: no single best: the wider refinements are offered as candidates; selection
  key (sheets, split regions, seam length); the user may review any candidate.
- USER_REQUIRED: no silent discarding: intake reports details it recolors or erases, with comparisons
  and preserve/remove/adjust; small removed pieces are preserved by default; size notes are info only.
- OBSERVED: `mask_to_geometry` dropped one-pixel tails (zero-width spikes removed by buffer(0)).
  DESIGN_CHOICE: correct only the pixels where the traced raster differs from the mask (iterated, at
  most 4 passes); geometry that already matched is returned unchanged; validators unchanged.

## D-V3-036 | 2026-10-28 | Pixel upscaling of a failed proposal: separate, secondary, evidence-gated

**Status:** IMPLEMENTED (paused by the user, then kept as a secondary option).

- DESIGN_CHOICE: "Upscale & Retry" raises only the planner `scale` (pixels per mm); sheet size, aperture,
  perimeter, artwork placement and every mm threshold are unchanged (9 boundary checks). Resampling is the
  existing intake (area / bicubic); no AI upscaling. Offered only after a failed proposal.
- USER_REQUIRED: a preview first; listed visible changes need approval; the failed proposal is archived
  under `attempts/`. DESIGN_CHOICE: when the finer grid changes nothing visible, the preview is
  `NO_DEMONSTRATED_BENEFIT` and no retry is offered (higher resolution only when it demonstrably helps).
- OBSERVED: full couple proposal at scale 2 peaked at 1.03 GB (CAD re-validation), 706 s under load
  (364 s unloaded). Linear extrapolation: scale 4 ~3.8 GB, scale 8 ~15 GB (refused on this 16 GB
  machine). UNVERIFIED_INFERENCE: the extrapolation; scale 4 was not measured to completion.
- LIMITATION: the couple 2x preview lists 52 changes with the 1-previous-pixel jitter filter (8 with a
  2-pixel filter); the filter may be too sensitive for review.

## D-V3-037 | 2026-10-28 | Physical resizing to clear printability findings (user approval, same project)

**Status:** IMPLEMENTED; READY_FOR_USER_TEST.

- OBSERVED: every printability threshold is in mm (planner 1.2 mm structural width; process nozzle, line
  width, min opening, min material). DESIGN_CHOICE: required factor per finding = threshold / (measured
  width - half a pixel); necks without a width, build-volume and other findings are "not size-related".
- DESIGN_CHOICE: usable sheet = process bed, and for a chosen Bambu printer the largest square clear of the
  keep-out zones (`place_on_bed`, 1 mm clearance). Smallest useful size = smallest whole mm that clears the
  most UNSUPPORTED findings any fitting size can clear; "fewest risks" offered separately.
- DESIGN_CHOICE: resizing keeps the pixel grid (scale) and changes mm per pixel: no memory-heavy upscaling.
  Preview re-runs intake at the new size (intake filters are in mm, so details can change) with 9
  proportional checks (larger, fits printer, aperture/perimeter scaled, same pixels, placement, aspect,
  inside aperture, outline) and lists visible changes for approval. Size approval is always required.
- DESIGN_CHOICE: retry plans into a staging folder, then archives proposal, review, draft, printability and
  the size analysis under `attempts/`; kits stay listed (out of date). The planner (with its local cell
  refinement) is unchanged; the FDM estimate is re-run on the new selected candidate (`resize_check.json`).
- DESIGN_CHOICE: failures that widths cannot predict (beam search at its sheet limit) get trial planning:
  largest fitting size first, then bisection to 10 mm (one beam score, no CAD).
- OBSERVED (couple, 150 -> 198 mm, P1S 236 mm usable): predicted 0 UNSUPPORTED, measured 7 (new slits
  around the newly kept red lips and two others); 11 sheets instead of 12; RISK 98 -> 64; CAD PASS. The
  remaining 7 would need >= 307 mm. Prediction is an estimate; only the re-measurement counts.
- OBSERVED (sailboat 60 -> 72 mm): RISK 4 -> 2 (predicted 0); 6 sheets. Octopus (held-out, 12 colors):
  fails at 100/150/200 mm and at 236 mm (trial): resizing alone does not resolve it.
- No result is a physical verification; geometric validation does not guarantee a successful print.
- 2026-10-29 additions (user review): predictions are labelled "estimate, not a result" everywhere and the
  measured result after re-planning is shown beside them with a warning when more UNSUPPORTED were measured
  than predicted. DESIGN_CHOICE: the retry refuses to swap in a plan whose intake target differs from the
  approved preview target (pixel-exact), so no unapproved visible change can reach the project. Remaining
  UNSUPPORTED findings are saved with sheet, location and maps (`proposal/resize_maps/`); after "Review this
  candidate" each has Locate into the existing editor (Cut slot / Cut rectangle / Fill cutout).
- RISK (OBSERVED in scratch only): archiving adds ~30 characters to paths; a very long workspace path can
  exceed the Windows 260-character limit (the default Documents\LayerForge stays at ~160).

## D-V3-038 | 2026-10-29 | Delete Project (L4)

**Status:** IMPLEMENTED; READY_FOR_USER_TEST.

- OBSERVED: a project is only its folder `<workspace>/<name>` (the list scans for `project.json`; no other
  record exists), so deleting the folder removes it from the UI and after restarts.
- DESIGN_CHOICE: `POST /api/projects/<name>/delete` (same-origin; 409 while a job is queued/running) ->
  `Workspace.delete_project`: plain project name only, folder directly in the workspace with an app
  `project.json`, a project folder that is itself a link is refused; contents deleted bottom-up with links
  removed as links (never followed); `project.json` last, so a partial failure (file open elsewhere) keeps
  the project listed and deleting again retries; failures reported per file. The imported image was copied
  into `source/` at import; the original file elsewhere is never touched.
- UI: "Delete…" per row in the project list and "Delete project…" on the project screen (any stage,
  including failed proposals); inline confirmation naming the project and folder, stating it is permanent;
  afterwards the project list/import screen with a result notice.

## D-V3-039 | 2026-10-30 | Region-based artwork recoloring (L4)

**Status:** IMPLEMENTED; READY_FOR_USER_TEST.

- USER_REQUIRED: recolor one connected color region of the processed flat-color artwork (not every area of
  that color, not a sheet, never the source image), with highlight, palette/picker/eyedropper colors,
  before/after preview, Apply/Cancel, undo and persistent save; available before planning, after a failed
  proposal and in Review & edit; explicit re-planning only, keeping the previous attempt.
- DESIGN_CHOICE: a region is one 4-connected component of one exact target color (the connectivity intake
  reports as `source_regions_4`). An optional **limit box** restricts the component to the part inside the
  box, for one of two connected parts (e.g. one trouser leg; the couple's trousers are one region).
- DESIGN_CHOICE: `core/artwork.py` keeps an edit log in `<project>/artwork/` (`base.png` copy, `current.png`,
  `edits.json`). Each edit stores the replaced color and a hash of the exact changed pixels; replay from the
  base must reproduce `current.png` bit for bit (Verify), undo/revert replay a prefix. Apply must name the
  preview id computed from the current artwork hash and the op, so only a previewed edit can be applied.
  The eyedropper color must still be present at the sampled point. The frame color is refused.
- DESIGN_CHOICE: the artwork basis is the review's reviewed artwork when a review exists, else the
  proposal's intake target. While the edited artwork differs from the one the sheets were planned from,
  the status strip says so and **print-kit export is refused** (server and UI); review sheet edits and the
  FDM estimate still work on the old stack, labelled as such. Undoing all artwork edits lifts the block.
- DESIGN_CHOICE: re-planning (`POST .../artwork/replan`, a job; refused up front when nothing changed)
  re-runs `propose` with the same source, settings and detail choices; `intake.use_edited_target` swaps in
  the edited target only if grid and frame padding are identical and the frame color is unused, and
  re-measures palette, regions, areas and thin features. The planner is unchanged. The previous proposal,
  review, draft, estimate and size check are archived as `attempts/attempt_NN_artwork`; the log moves to
  `proposal/artwork_edits/`; `proposal/artwork_check.json` records palette size and the **measured** sheet
  count before/after. No sheet reduction is promised. Flag `ARTWORK_EDITED` (INFO) discloses user edits.
- DESIGN_CHOICE: import option "Edit artwork colors before planning" (`plan=0`) runs intake only
  (`ProposalConfig.plan=False`, status `ARTWORK_READY_NOT_PLANNED`); planning starts only from the button.
- LIMITATION: re-running intake (detail choices), Upscale & Retry and resize retry start again from the
  source image, so they are refused while unplanned artwork edits exist or after planning from edited
  artwork (message says why); artwork edits are not carried across a change of processing grid.
- 2026-10-30 refinements before approval (user instruction):
  - DESIGN_CHOICE: after an applied color change the re-planning action is **Try Again**, shown in a callout
    where the Apply button was (scrolled into view) and in the "artwork edited" banner; "Plan sheets from this
    artwork" remains only for an intake-only project with no edits.
  - DESIGN_CHOICE: Physical Resize & Retry keeps region recolors. With unplanned edits or a proposal planned
    from edited artwork, the size analysis basis includes the artwork hash (any artwork change makes the
    analysis/preview out of date), the preview and trial planning use the edited artwork pixel for pixel
    (`resize.preview_resize(..., edited=)`, `trial_plan(..., edited=)`); intake still runs at the new size
    only for grid/placement/frame and boundary checks. `use_edited_target(..., edited_frame=)` re-maps the
    never-visible frame padding when intake picks another frame color at the new size (same pixels
    required). Size approval is still required; the previous attempt is archived; the edit log moves to (or
    is copied into) the new `proposal/artwork_edits/`. LIMITATION: details a larger sheet could keep from the
    source are not re-detected on the kept artwork.
  - LIMITATION kept: Upscale & Retry (finer pixel grid; recolors are exact regions of the current grid and
    re-mapping is not implemented) and intake re-runs with other detail choices stay refused while region
    recolors exist; the UI shows the reason in place of the buttons (`ARTWORK_LIMITS`).
  - Tests: memory decisions in upscale tests are pinned with `tests/resource_guard.py` (fixed probe values);
    explicit just-below/just-above threshold rejection tests; real work that needs real memory skips with a
    `RESOURCE:` reason instead of failing. `core/upscale.resource_check` and its headroom are unchanged.
- 2026-10-30 zoom/pan and multi-region selection (user instruction):
  - DESIGN_CHOICE: the artwork sits in a square viewport; a stage sized artwork pixels x zoom is translated
    inside it (pixelated rendering), and the overlay canvas covers only the viewport. Hit-testing, the limit
    box and the eyedropper map pointer positions through the image's on-screen rectangle, so they resolve
    the same artwork pixel at every zoom and pan. Zoom: +/- (x1.5), Fit (reset), 100% (1 screen px per
    artwork px), Ctrl+wheel around the cursor; range Fit..3200 %. Pan: Space + left drag or middle drag;
    pan never edits anything.
  - DESIGN_CHOICE: a selection is a list of regions `{at_px, box_px?}`; click replaces it, Shift+Click
    toggles on the server (`artwork.toggle_region`: the selected region containing the point is removed,
    otherwise the region there is added, within the active limit box). Regions may have different colors;
    a region listed twice counts once.
  - DESIGN_CHOICE: new op `recolor_regions` recolors the union of all selected regions in one step and is
    logged as ONE edit (one undo step) with the union pixel hash; only selected pixels change (verified
    against the union mask). Regions already in the new color are left as they are; if every one is, the
    edit is refused. The single-region op `recolor_region` is unchanged and old logs still replay.
- 2026-10-30 user correction: the post-edit planning action is named **"Plan sheets from this artwork"** again
  (the "Try Again" rename is reverted everywhere: buttons, banners, job label, server message, README, Hebrew
  guide HTML). The box shown right after Apply stays, with that button. The Artwork colors section (with New
  color) is open by default in every tab; the user can still fold it.
- 2026-10-30 Artwork colors panel polish (user instruction; this panel only, no backend change):
  icon tool buttons with short labels (Select, Box); the eyedropper is a pipette icon "Sample color" in the
  color row; the color input itself is the "Custom" control and applies its color on change (the "Use
  picker color" button is gone); chosen color shown as a swatch with a ring; Clear selection is a neutral,
  13 px semibold button with a 32 px target; secondary explanations moved into "i" tooltips that show on
  hover and on keyboard focus (CSS `data-tip`, `aria-label` for icon-only controls); Apply (blue, check icon)
  and Plan sheets from this artwork (green, play icon) as the two primary actions; keyboard focus inside the
  panel is kept across re-renders. The user-chosen button name "Plan sheets from this artwork" is kept.
- 2026-10-31 application-wide UX cleanup and image zoom (user instruction; UI only, no change to planning,
  validation, CAD, project data or export):
  - Workflow stepper replaces the four tabs: Import -> Edit artwork -> Plan -> Review layers -> (Check
    printability, minor) -> Export; each step shows its state and opens the existing tab (tab ids unchanged).
  - One primary action per stage; secondary actions quieter; long explanations moved into "i" tooltips (hover
    and keyboard focus); diagnostics folded: candidate table, proposal notes + CAD check line, Physical size,
    Details changed by intake, previews, printer/process forms, printability maps. They open automatically
    when they matter (failed proposal, findings present, a size analysis exists). Blocking flags, required
    approvals (Accept front view highlighted when the front view changed), artwork-change and export
    restrictions, and NOT VERIFIED stay visible.
  - Zoom (Artwork colors and Review & edit): one shared viewport implementation; plain mouse wheel zooms toward
    the cursor (point under the cursor measured on the rendered image and kept exact); the page does not
    scroll while the wheel is over the image and scrolls normally elsewhere; middle drag or Space + drag pans;
    compact Fit button + percentage replace the +/-/100% buttons; with the viewport focused: + / - zoom, 0
    fits, arrows pan; zoom range fit .. 40x fit; viewport resize keeps the same centre. Viewport only: pixel
    data, resolution, physical dimensions and geometry are untouched; hit-testing maps through the image's
    on-screen rectangle.
- 2026-10-31 Line / Curve connectors replace the rigid Bridge tool in the editor (user instruction):
  - DESIGN_CHOICE: new shape `stroke` in `core.editing.shape_geometry`: `path` "line" (2 points) or "cubic"
    (start, control 1, control 2, end), `width_mm`, `cap` round | flat; the centre line (cubic sampled with a
    fixed 64 segments, so replay is bit-exact) is buffered by half the width with round joins. It is committed
    with the existing `add` op (union with the selected sheet, exact vector precision by default), so
    validation (4-connectivity, 1.2 mm width incl. the exact vector check), the visible-change approval
    (Accept front view as artwork), undo/revert/replay and CAD export are the existing machinery.
  - The `bridge` op is unchanged: saved Bridge edits replay identically; the Bridge button is removed from the
    toolbar (Add: circle, rectangle, Line, Curve).
  - UI: a drag creates an editable pending connector; drag the ends, the two Bezier handles (curve; an end
    carries its handle) or the body (move); Shift snaps a line to 15 degree steps; numeric width (live), ends,
    angle and length (line), arc length + Straighten (curve). The preview draws the real material (width,
    caps, sheet color), not a guide line. A dry run (`POST .../edit/check` -> `review.check_edit`, nothing
    saved) reports hidden vs visible change and the validation result before Apply.
- 2026-11-01 Artwork painting operations in Artwork colors (user instruction: fill, line, close gap, replace, brush):
  - Fill by clicked region and Replace a region's color are the existing region recolor (`recolor_region` /
    `recolor_regions`); a new Fill tool previews on the click with the chosen color (no separate Apply flow).
  - DESIGN_CHOICE: new artwork ops `paint_stroke` (points_px [row, col], width_mm, optional `clip_regions`) and
    `close_gap` (two end points, width_mm, `snap_color` defaulting to the paint color). Rasterization is our own
    exact per-segment distance test (pixel centre within width/2 of the polyline, round ends/joins), so replay is
    bit-exact without a drawing library. Frame pixels are never painted; the frame color is refused.
  - Brush = `paint_stroke` with `clip_regions`: the stroke mask is intersected with the selected regions (the same
    `select_regions` resolution as a batch recolor), so nothing outside them can change.
  - Close gap: each click snaps to the nearest pixel of `snap_color` within 2 mm (ties: lowest row, then column);
    no such pixel, or both ends on one pixel, is an error, never a guess.
  - A stroke thinner than 1.2 mm is allowed and labelled (the planner may only show it through cutouts or report
    it); planner and validators unchanged; sheets change only via Plan sheets from this artwork.
  - Each stroke is one logged, previewed, undoable edit; replay checks its pixel mask hash like a recolor.
- 2026-11-01 Artwork editor (user instruction: dedicated artwork editor with Line, Curve, Fill, Close gap,
  region-restricted painting; reuse the Artwork colors infrastructure):
  - The Artwork colors panel becomes the "Artwork editor" (same log, selection, palette, undo/history, planning
    flow); it edits only the flat-color artwork, never sheets.
  - DESIGN_CHOICE: strokes take an optional `path: "cubic"` (start, control 1, control 2, end; sampled with a
    fixed 64 segments, so replay is bit-exact); `close_gap` may be cubic too (only the two ends snap, the
    control points stay). Straight strokes keep the earlier op form (no `path` key).
  - DESIGN_CHOICE: the minimum stroke radius is sqrt(2)/2 px (0.7072), not 0.5 px. A thinner stroke steps
    diagonally and is not 4-connected, so a thin diagonal line would neither be one region nor split the region it
    crosses under the planner's 4-connectivity. With this minimum every line/curve is one 4-connected region and
    separates the regions on its two sides (tested for horizontal, diagonal and steep 1 px lines; the tests fail
    with the old 0.5 px minimum). Line, curve and gap strokes made earlier today with < 1.42 px thickness would
    replay differently; none were committed.
  - One Line tool and one Curve tool: there is no separate "region-creating" line; any stroke that crosses a region
    splits it (pixels only, no hidden boundary data). Line, Curve and Close gap stay pending and editable until
    Apply (drag ends / control points; thickness; angle and length for straight shapes; Straight/Curved for a gap;
    Straighten for a curve); every change is previewed with the exact pixels. Nothing is applied without Apply.
  - Pixels are painted or not (no anti-aliasing); the only new palette entry possible is the chosen color.
  - The planning button keeps the user-approved label "Plan sheets from this artwork" (the user reverted the
    earlier "Try Again" rename on 2026-10-30); it is the Try Again workflow (explicit, archives the attempt).
- 2026-11-01 Artwork editor release fixes:
  - Correction to the entry above: strokes with the 0.5 px minimum radius were not committed, but the exe built
    2026-11-01 16:11 shipped them, so a user's saved projects can contain them. DESIGN_CHOICE: every new stroke
    records `stroke_raster: 2` (minimum radius 0.7072 px); a saved stroke without the key predates the version
    and replays with `stroke_raster: 1` (0.5 px), so replay, verify and undo reproduce its original pixels.
    Saved records are never rewritten. Regression test pins the old geometry exactly and fails without the
    rule (mutation check).
  - OBSERVED: the server traceback in the test run was `POST /edit/check` (the layer editor's connector dry run)
    answered after the browser drive had already killed the browser: the reply hit a reset socket
    (ConnectionResetError), the catch-all then logged a false 500 and tried to send it on the same dead socket,
    and socketserver printed the second error. The check itself succeeded; no data was affected. Fix: a client
    disconnect while replying is closed quietly (no 500, no traceback); real errors are still reported.
    Regression test through the real server (fails without the fix).
  - OBSERVED: test_l4_app failed intermittently (test_kit_delete..., a cross-origin POST): the server answered 403
    without reading the request body, and on Windows closing a socket with unread data resets it, so the client
    sometimes lost the reply (ConnectionAbortedError). Pre-existing, not from the artwork editor. Fix: any error
    reply first reads an unread request body (up to the upload limit; larger: the connection is closed).
    Regression test sends 120 refused requests with bodies (failed 2 of 3 runs without the fix, 5 of 5 pass with it).
- 2026-11-02 Artwork editor working session (user instruction: batch editing with one Save Changes):
  - DESIGN_CHOICE: unsaved edits live in a server-side session (`artwork/session/session.json` + `current.png`)
    on top of the saved `current.png`. Every completed edit (Fill, Line, Curve, Brush, Close gap, region
    recolor) is added at once and the next edit works on the result. The session is on disk, so a reload or
    restart recovers it (shown as "recovered"). It is never read as saved or planned artwork.
  - Save Changes replays every unsaved edit on the saved artwork, checks each against its recorded pixels and
    appends them to `edits.json` as ordinary entries with one `batch` id (`save_NNN`) in one write. The log
    format is unchanged apart from the optional `batch`/`saved_utc` keys, so earlier projects load, replay
    and undo as before (no migration).
  - Undo/Redo step through single unsaved edits (redo must change exactly the same pixels); a new edit ends
    the redo chain. Discard drops the session after an inline confirmation; the saved artwork is untouched.
  - While unsaved edits exist the server refuses print-kit export, planning, physical resize, re-running
    intake, Upscale, a direct single-edit apply and undo of saved edits ("save or discard first"); the UI
    disables Plan sheets from this artwork and Build print kit with the same reason. After Save the planning
    button is enabled; planning never starts by itself.
  - Line, Curve and Close gap stay editable (points, thickness, angle/length, straight/curved) until Done
    (or Enter); starting the next shape, changing tool or Save Changes finishes the pending shape first,
    Remove/Escape drops it. A finished shape is an unsaved edit, not a saved one.
  - The page asks before leaving the project or closing/reloading while unsaved edits exist (confirm /
    beforeunload); the edits stay recoverable either way.
  - The earlier preview + Apply panel for routine edits is gone; the server's preview/apply API is kept
    for compatibility (apply is refused while a session has edits).
- 2026-11-03 Visual Issue Inspector (user instruction: visual, actionable diagnostics):
  - `core/issues.py` + `GET /api/projects/<p>/issues`: every issue comes from an existing check, evaluated by the
    same functions and thresholds; nothing decides PASS/FAIL or edits geometry. Sources: the review draft's sheet
    validation (else the selected candidate's), the latest FDM estimate, and the proposal's obstruction map and
    unmatched-region map. Results are cached per input file state and recomputed only from new validation results.
  - Localized precisely (OBSERVED in tests): floating material (4-neighbor pieces not reaching the perimeter);
    material held by a too-narrow connection (`audit_connection_width` orphan cores: highlight = the affected
    material, i.e. the orphan core dilated by the audit kernel within the material, not the neck itself; measured =
    the audit's discrete widest passing kernel, threshold = the required kernel on this grid, nominal 1.2 mm);
    thin visible decorative material (warning only); perimeter gaps; visible pixels outside the material;
    front-view vs artwork mismatch (exact pixels); FDM openings that may close, narrow parts of openings, openings
    with a narrow neck and thin material (exact polygons, the estimate's own process thresholds); planner-blocked
    features of a failed closure (exact obstruction pixels; width = the existing resize estimate); unmatched intake
    regions (exact pixels).
  - Not localized (listed under "diagnostics without a location", never placed approximately): build volume, layer
    quantization and rim steps (whole-sheet facts), proposal flags without a map (NOT_FLAT_COLOR, SNAP_CHANGED_PIXELS,
    NEAR_DUPLICATE_COLORS, SUB_WIDTH_FEATURES, depth order, INTAKE_DETAILS_CHANGED: shown in Details), INVALID
    candidates' failure texts, and neck widths (not measured by the estimate).
  - Spatial evidence added: the FDM estimate now saves each finding's exact outline (`outline_mm`); estimates saved
    earlier show the reported bounding box, labelled "bounding box only". Outlines are not sent with the project state.
  - Destination: sheet-geometry issues open the sheet editor (layer selected, marker, zoomed); artwork-level issues
    open the Artwork editor (focus box, zoomed); a sheet issue visible in the front view also offers Edit artwork
    as a secondary route. Layer editing needs a review; a failed proposal offers artwork editing only.
  - Staleness: the FDM estimate is stale when the sheets changed after it; proposal-level issues are stale when the
    artwork was edited (saved or unsaved) after the proposal; validation issues are always current.
  - A focused view may pan past the image edge so an issue near the border is centred; Fit ends that.
- 2026-11-03 Issue inspector fix: problems highlighted on the physical sheets (user report: "none located" on a
  project with real narrow openings):
  - Root cause (OBSERVED on the user's Oscariko project): the proposed candidate passes sheet validation and no
    printability estimate had been run (no review yet), so the only spatial sources were empty; the FDM geometry
    check (`printkit.assess_printability`) had never run on those sheets. Run on them it finds 11 narrow-opening
    RISKs on layers 01/03/04/05. The two warnings shown were proposal flags (UNMATCHED_COLOR_REGIONS,
    INTAKE_DETAILS_CHANGED), listed as text.
  - Fix: when no current saved estimate exists, the inspector runs the same `assess_printability` on the shown
    sheets (review draft, else the proposed candidate), with the process of the last estimate if there is one,
    else the generic default (disclosed as an assumption). A current saved estimate is used as before; a stale one
    is marked out of date and its old locations are not drawn. Nothing is saved; validators and thresholds unchanged.
  - Narrow connections are now highlighted at the neck itself: retained material the structural opening of the
    same audit does not reach, in pieces touching both the held material and the rest; the held piece is a dashed
    secondary outline. Measured/threshold stay the audit's own values (discrete widest passing kernel vs the
    required kernel on this grid; nominal 1.2 mm shown).
  - Intake: INTAKE_DETAILS_CHANGED details are located on the artwork (the saved detail box; intake saves no
    detail mask, so "bounding box only"), with the saved original | default | planned crop. Intake and planner
    findings are never drawn on a sheet. An UNMATCHED_COLOR_REGIONS flag whose saved map holds no qualifying region
    is listed without a location (no invented coordinates).
  - UI: one image at a time chosen in a layer strip (L1..Ln front first, Front view, Artwork) with per-tab counts;
    outlines with a dark halo (no fill except a light one on the selected issue, so holes and thin features stay
    visible), dashed rings around features too small to see, numbered markers beside the feature; a layer with no
    issue says so and names the checks and thresholds that ran. Edit layer on a candidate's issue starts the review
    of that candidate (the existing job) and then opens the editor there.
  - Staleness: issues carry the basis they were computed for (draft update time or candidate); after a layer edit
    the old locations are drawn grey/dashed with a "re-checking" banner until the new result arrives.

## D-V3-040 | 2026-11-04 | Fit Artwork to Canvas: a logged artwork edit inside the same aperture

**Status:** IMPLEMENTED; READY_FOR_USER_TEST.

- USER_REQUIRED: enlarge and centre a subject that occupies only part of the canvas, aspect kept, configurable
  margin (default 8 %), manual scale and X/Y, before/after preview, palette kept (no anti-aliasing), source
  unchanged, sheet size and perimeter unchanged, available before planning and for existing projects through
  explicit re-planning, undo/save/reload/history kept, existing sheets never scaled silently, ambiguous
  backgrounds and separate pieces framed manually instead of guessed. Planner and validators unchanged.
- DESIGN_CHOICE: the fit is a new artwork op `fit_composition` in `core/artwork.py` (source box, ONE scale
  factor, offset, background = palette color or the never-visible frame). It uses the existing preview /
  working session / Save Changes / replay-hash / undo / revert / verify machinery, so it is one undoable edit in
  the history and replays bit for bit. Nearest-neighbour inverse mapping: every output pixel copies one input
  pixel, so no new color can appear; with a factor >= 1 every box pixel becomes a non-empty block, so the
  4-connected regions of every color in the box keep their count (tested). Below 100 % (manual only) pixels can
  drop out and the preview warns.
- DESIGN_CHOICE: the canvas is the whole artwork aperture (the 512*scale px square inside the shared perimeter),
  including intake's frame padding (side strips of a portrait image): those strips become background when the
  background is a color. Sheet mm, grid, perimeter and mm-per-pixel are untouched.
- DESIGN_CHOICE: background detection, no guessing: if the artwork outline is irregular (transparent source)
  the frame is the background; else a color covering >= 90 % of the artwork's outer border is the background;
  else AMBIGUOUS_BACKGROUND (no automatic fit; the user drags a Box and picks the background). Foreground = every
  artwork pixel that is not the background; background-colored pixels inside the subject stay because the whole
  subject box is copied. More than one 8-connected foreground piece = MULTIPLE_FOREGROUND_REGIONS: the box
  covering all pieces is offered as a manual starting point, nothing is applied automatically. A subject that
  touches the artwork edge (cut off by the original image border) is reported; "Keep cut edges on the border"
  anchors those sides (no margin there) instead of centring (option, off by default).
- DESIGN_CHOICE: automatic fit = the largest single factor that keeps the subject box inside the canvas minus the
  margin on every side (fraction of the canvas side), centred; it is offered only when it enlarges (>= 0.05 %),
  else ALREADY_FITTED.
- DESIGN_CHOICE: re-planning: `intake.use_edited_target(..., composition_ops=...)` accepts a changed frame layout
  ONLY when the artwork's fits are passed (ordinary recolors still may not move the frame); the edited artwork's
  own frame pixels define the frame (none when the background is a color), and the intake's unmatched-region map
  and detail boxes are moved through the same fits. `proposal.json` records `composition_ops` (every fit since a
  fresh intake of the source), so a later re-plan or physical resize re-applies the whole chain; flag
  ARTWORK_RECOMPOSED (INFO). Kit export stays refused while the fitted artwork is not planned (existing rule).
- LIMITATION: a subject cut off by the original image border shows that straight cut when centred with a margin
  (the dog's front paw); the anchor option keeps it on the border. Detail crops saved by intake still show the
  source framing. Upscale & Retry stays refused while artwork edits exist (as for recolors).
- 2026-11-04 Fit card simplified to mouse-only framing (user instruction; UI only, no core change):
  - The card shows a status badge, the Before image, a live After canvas and only "Fit automatically" and "Apply
    fit" (plus Close). Margin, scale, top/left fields, Centre/Largest, the subject-box text, long explanations and
    the measurement summary are removed (the automatic fit uses the default 8 % margin; the cut-edge anchor
    option is no longer shown).
  - Drag inside the dashed framing box moves the subject; the square handle at its bottom-left corner resizes it
    with one factor (aspect ratio locked, top-right corner fixed). The canvas is redrawn live from the artwork's
    own pixels without smoothing; on release the unchanged server check (`/artwork/fit` manual) returns the exact
    edit, and Apply fit adds only an edit that matches what is shown. Moving and resizing are clamped so the
    subject never leaves the artwork aperture (no cut-off pixels). A background picker appears only when the
    background is ambiguous (it cannot be chosen with the mouse otherwise).
  - Still an artwork edit only: Apply adds one unsaved change; planning only via Plan sheets from this artwork.
- 2026-11-04 Fit clipping report corrected (user-reported false "36,904 subject pixels fall outside the canvas"):
  - OBSERVED_IN_FILE root cause: `compose()` counted every subject pixel of the source box that the
    nearest-neighbour mapping never samples as `foreground_cut_px`, and the app worded it "fall outside the canvas".
    Below 100 % the reduction skips whole source rows/columns, so a subject fully inside the canvas was reported as
    clipped (dog, fully inside: 95 % -> 24,635, 90 % -> 47,874, 75 % -> 110,223 px). Canvas clipping itself was
    never measured separately. While dragging, the previous server warnings also stayed on screen until the next
    check returned.
  - DESIGN_CHOICE: `subject_loss()` measures three things on the same `_full_mapping` the edit uses: new clipping
    (`subject_clipped_px` = transformed subject pixels off the canvas, `subject_clipped_source_px` = source pixels
    with no copy left, `clipped_edges`, plus an exact source-grid mask), downscale skipping (`subject_skipped_px`,
    worded as "inside the canvas, not cut off", warned only when the scale is below 100 %), and subject pixels on the
    original rectangular artwork's own edge (`source_cropped_edges`, a note, not caused by the fit; not reported
    for transparent artwork, whose outline is the subject).
  - New clipping needs explicit approval: `accept_clipping: true` in the op (written only when true, so existing
    ops and replay hashes are unchanged); `session_add` and `apply` refuse an unapproved clipping fit (replay of
    saved logs never refuses). The card shows the lost source pixels in red over Before, red bands on the clipped
    canvas edges, and an "Approve cutting off the red pixels" button only while clipping exists; Apply stays
    disabled until then. Mouse framing is still clamped to the canvas, so this path is reached only by API/manual
    ops today. Warnings, overlay and Apply are shown only for the checked framing on screen (hidden from the first
    pointer move until the server check of the new framing returns).
  - Found, NOT changed (would alter saved fit edits): at non-integer scales >= 1 the floor of the scaled size can
    leave the last source row/column unsampled (dog at 139 %: 29 px). Reported in `subject_skipped_px`, not warned.
- 2026-11-05 Review Layers becomes a read-only inspection workspace (UX Stage 1; user instruction and choices):
  - USER_REQUIRED: the sheet-geometry editing toolbar is removed from the UI (Add circle/rectangle, Cut
    circle/rectangle/slot, Line, Curve, Fill cutout, Remove island, Split region), with Merge, the island
    "Remove..." buttons and the raw edit request (Advanced). The edit backend, its operations and the edit log
    are unchanged; projects holding such edits load, validate, replay and undo as before (also reachable by API).
  - USER choice: the Artwork editor moves out of Review into its own tab (`#/<project>/artwork`, the existing
    "Edit artwork" step); before a review exists it stays on the Plan page as before. Review has no artwork editor.
  - USER choice: physical parameters stay, collapsed, as "Layer settings" in the layer panel (color, thickness,
    order, optional rim); Undo last edit, Revert here / Revert to base and Verify save/reload stay for earlier
    edits. "Accept front view as artwork" is shown only when the front view differs (earlier visible edits).
  - Layout: layer list | large preview (Assembled / Layer / changes views, wheel zoom, drag to pan when zoomed,
    click marks a point) | layer facts. Issues (with their overlays) come before the text validation; the
    last-edit details are collapsed. The issue card's layer action is "Show on layer" (opens the issue on its
    layer in Review); for sheet issues that also have artwork pixels it says the artwork may or may not fix
    them. Validation hints name what can be done (undo, change the artwork or plan settings and plan again)
    instead of pointing at removed tools. Clicking a layer shows that layer.
  - OBSERVED_IN_FILE: the app has a light scheme and a dark scheme (prefers-color-scheme); only existing CSS
    variables are used, no new framework. Other screens unchanged except text that pointed at the removed
    "Review & edit -> Artwork editor" location (Plan note, Export notes) and the shared issue card button label.
- 2026-11-05 Correction (user, after testing the exe): the Artwork editor stays in Review Layers, directly below
  the Issues, as before; only the page was to be cleaner. The separate artwork tab is removed again; the "Edit
  artwork" step opens Review and scrolls to the editor (Plan page before a review exists, unchanged). The rest of
  the Stage 1 cleanup (no sheet-geometry tools, collapsed Layer settings, layout) stays.
- 2026-11-06 Intake speckle cleanup: merge color regions whose shared boundary the source does not draw.
  - OBSERVED_IN_FILE (Happy_Cream_Dog_Avatar, read-only): the collar/outline patches exist already in the intake
    target; planning, CAD and previews reproduce it exactly (stack mismatch 0). k-means put three centers on the
    one grainy dark outline tone (#000000, #18130D, #281F17, 16.3-16.6 Lab apart, above merge_delta 14) and
    per-pixel snapping let the grain choose between them: 122 regions instead of 21, 8 of 19 sheets near-black.
  - Measured on the four workspace images whose target is aligned with the source (dog, turtle_on_leaf, US,
    vaporion): across a drawn edge the source changes by >= 0.75 of the palette difference; across the grain
    splits by 0.13-0.48. A larger merge_delta was rejected (tested: tongue merged with ear, outline still split).
  - DESIGN_CHOICE: after snapping, touching regions are merged when the median source step across their boundary
    (smoothed Lab, one pixel beyond each side) is < 0.4 x the palette difference, the difference is <= 40 and the
    boundary is >= 6 px; a merged group takes its member color closest to its mean. Drawn details keep their
    edges whatever their size. 0.5 chained the dog's outline to the black background (outline became black);
    0.4 keeps them apart. Result: dog 208 -> 71 regions; turtle and US unchanged; vaporion 5 tiny pieces.
  - Merged pieces are not reported as intake details (they had no drawn edge). snap_changed_fraction excludes
    them; the cleanup is reported as COLOR_SPECKLES_MERGED (INFO) with before/after region counts.
  - USER-facing: on by default (project setting `clean_speckles`; older projects get it on their next intake
    run). Plan page: a collapsed "Color cleanup" section (one line: regions before -> after), one image with
    After/Before, one switch with Re-run. "Before" is exactly the intake with the cleanup off.
  - LIMITATION: very strong grain (synthetic: 9 RGB units at 1.5 px correlation) is merged only partly; smooth
    gradients meant as printed bands are flattened unless the switch is turned off.
- 2026-11-07 Performance Step 2: the proposal no longer exports or verifies STEP; the print kit does (user approved).
  - OBSERVED_IN_FILE (golden baselines, 5 projects): the print kit's CAD files were identical to the proposal's in
    every project, and STEP read-back (importStep + isValid) was 82-89% of each CAD stage, so the proposal repeated
    the kit's most expensive work.
  - DESIGN_CHOICE: `export_stack(step=False)` writes and reopens the STL only (same solids, same STL bytes);
    `ProposalConfig.export_step` (default False) controls it; True reproduces the earlier proposal byte for byte
    (verified on all 5 golden baselines). The proposal records `cad.step_verification = PENDING_PRINT_KIT`,
    `all_step_valid_single_solid = null`, and an INFO flag STEP_VERIFICATION_PENDING; the Plan screen says
    "STEP check: done when you build the print kit". Kit export, STEP read-back and every kit verdict are unchanged.
  - Not changed: planner, candidate selection, intake, STL previews and pixel revalidation, kit.
- 2026-11-07 Performance Step 3: the print kit's STEP validity check runs OCCT's BRepCheck_Analyzer in parallel mode.
  - OBSERVED (scripts/perf_step3_check.py, golden kit STEP files): 40 of 62 layers (Oscariko, US, vaporion, 10 of
    15 turtle) compared; verdict and every per-subshape status (incl. statuses in parent context) identical; 3
    defective shapes reported invalid by both modes with identical statuses. Check time 976 s serial vs 229 s
    parallel (4.3x, on battery power); the remaining 22 layers (5 turtle, 17 dog) were not compared (stopped by user).
  - DESIGN_CHOICE: `cad.step_is_valid` (geometric controls on, `theIsParallel=True`); `cad.STEP_CHECK_PARALLEL =
    False` restores the serial `cq.Shape.isValid`. Same checks, same verdict field; geometry and exports unchanged.
  - OBSERVED, not changed: STEP import heals some defects (a bow-tie face, an open shell, a vertex moved 3 mm all
    reopen as valid), so the read-back validity check alone does not catch them; reported to the user.
- 2026-11-07 Performance Step 5: three small clean-ups, each measured separately (scripts/perf_step5_check.py on the
  Oscariko golden kit, 10 sheets, 1152 px grid; AC power; one run per state). All 46 output hashes/flags (outlines
  as WKB, rasters, validation, STL revalidation, printability) identical before and after each change, and the
  revalidation and printability equal the golden kit files.
  - Downsample: `cad._downsample` sums the 4x4 blocks with uint8 slice additions (max 16, no overflow) instead of
    numpy's strided multi-axis sum; `_downsample_reference` keeps the original rule and the tests compare both
    (random rasters, every block count 0..16 incl. the 8/16 tie, real outlines). 186 -> 41 ms per call; one
    tracing pass 1.9 -> 0.7 s; STL revalidation 20.7 -> 14.0 s; printability 3.9 -> 2.1 s.
  - Traced outlines: `cad.mask_to_geometry` reuses an outline (in-process LRU, 64 entries, thread-safe) only for
    an identical mask (shape, dtype, sha256 of the bytes) and identical mm/pixel and simplification. A kit traced
    each sheet three times (export, revalidation retrace, printability); the retrace now rasterizes the outline
    that was actually extruded. Revalidation 14.0 -> 10.6 s, printability 2.1 -> 1.1 s. `TRACE_CACHE = False`
    traces every time.
  - Validation reports: `validate_stack` reuses a report (copy; in-process LRU, 16 entries) when
    `validation_key` matches: grid (4 fields + PocConfig), DEFAULT_OPTIMIZATION_CONFIG, opening/area tolerances,
    the identity of each validator function, target RGB bytes, frame color, and per sheet id, color, thickness,
    rim, retained and visible bytes and exact geometry WKB. Tests: the key changes with each of these (and with
    order and sheet count); a saved and reloaded stack (incl. a vector sheet) has the same key; a failing edit is
    never answered with a stored PASS. The app validates the same stack at proposal, review start and kit build;
    a repeated validation of an unchanged stack 12.5 -> 0.75 s (mostly reloading the masks). `VALIDATION_CACHE =
    False` validates every time. The first validation of a stack is unchanged (about 11 s here).
  - Not changed: planner, candidate selection, validators, Final Review, masks, geometry, exports.
  - Open issue recorded in TASKS.md (not addressed): STEP import auto-repairs some defects (Step 3 finding).
- 2026-11-07 Performance Step 6: candidates of one proposal share repeated planner evaluations.
  - OBSERVED (scripts/perf_step6_plan.py --count-calls, Oscariko, planning only): candidates build separate
    planners over the same cells; 136 of 648 `maximal_reveal` calls repeated an identical evaluation (118 of them
    from an earlier candidate: the closure, the first beam depth, common later states), 20.2 s of ~82 s planning.
    `eliminate_sheets` repeats were negligible (0.5 s) and are not shared.
  - DESIGN_CHOICE: `RevealPlanner.maximal_reveal` reuses a result inside `reveal_planner.shared_evaluations(store)`;
    the key is the planner physics (sha256 of cell map, cell colors, perimeter incl. frame cells, width kernel, nub
    steps: everything the evaluation reads besides its arguments), the exact covered-cell bits and the color. The
    stored value is exactly the computed result (bit-packed). `propose` keeps one store per proposal and wraps each
    `plan_stack` call; the store is dropped after the candidate loop; a ContextVar keeps app jobs (threads) apart.
    `reveal_planner.SHARE_EVALUATIONS = False` computes every evaluation. The search, scores, tie-breaking,
    refinement, elimination and the physical rules are unchanged.
  - OBSERVED, planning only, compared with the golden run: Oscariko all 46 candidate files, scores, flags and the
    selection identical; dog all 168 candidate files identical, 4 candidates VALID, same selection
    (beam_area_refine_all). Timing: Oscariko planning 98.4 / 96.0 s off vs 72.4 / 72.8 s on (alternating runs,
    -25%); dog one pair 1293 s off vs 701 s on (-46%). Peak working set 266 -> 267 MB (Oscariko), 371 -> 389 MB (dog).
    The CPU ran at base clock without turbo during these runs, so absolute times are 2-3x the golden ones.
- 2026-11-07 Performance Step 7: support checks reuse intermediate results (prototype, then integrated).
  - OBSERVED (scripts/perf_step7_profile.py, 200 captured Oscariko states, 1152 px grid): 77.6 ms per
    `unsupported_pixels`; 60% in four full-grid connected-component passes (`_anchored` x3 + final orphan check);
    the bridge and cut repair loops ran once each and repaired nothing in all 200 states.
  - DESIGN (src/layerforge_l1/support_reuse.py): exact reuse rules with preconditions and the original
    computation as fallback. R1: first bridge check orphans = erode(support) & ~A (A = anchored covered core;
    closing is extensive for a point-symmetric kernel, checked); R2: the first cut check reuses the bridge loop's
    last check when support is unchanged; R3: the final orphan check of support|visible labels only the new core
    pixels (a new component is an orphan iff it is not 4-adjacent to the fully anchored core and has no perimeter
    pixel; requires the last check to have found no orphans and core containment, else full check); plus a memo
    of covered_mask for the same covered cells. No assumption that only changed pixels change support.
  - OBSERVED: bit-identical support masks, orphan cores and unsupported pixels on the 200 real states and in 9
    tests (narrow bridges at the width threshold, a bridge removal disconnecting a distant island, diagonal-only
    contact, enclosed cutouts with islands and spokes, frame contact, random shapes for 4 footprint sizes, random
    cell sets of the bow-face planner, asymmetric kernel disabling R1, 78 cuts / 4 bridges / R3 after 52 cuts).
    Support-check time 118 -> 63 ms (1.87x, alternating). Planning only, prototype patched in by the harness:
    Oscariko 80.3 -> 40.9 s and 55.1 -> 32.4 s (alternating pairs), 46/46 candidate files identical; dog 287 s
    with 168/168 candidate files identical and the same selection (no controlled dog baseline). Peak memory
    unchanged (Oscariko 266 MB; dog 410 MB vs 389 MB in the Step 6 run).
  - INTEGRATED (user approved): `RevealPlanner.unsupported_pixels` uses `support_reuse.ReuseChecks` when
    `reveal_planner.SUPPORT_REUSE` is True; False runs the original, kept as `_unsupported_pixels` (also the
    reference of every test). `structural_support`, `sheet_mask`, the search, scores, refinement and elimination
    are unchanged. Oscariko planning only, alternating: 100.2 / 90.2 s off vs 56.5 / 48.6 s on (about 1.8x); peak
    267 vs 266 MB; all 46 candidate files, scores, validation and the selection identical to golden. Other
    projects not run (user instruction).

## D-V3-041 | 2026-11-08 | Issue Visual Inspector: processed image beside the layer, cause, same place, review states

**Status:** IMPLEMENTED; READY_FOR_USER_TEST. Not committed. Checks, thresholds, planner and geometry unchanged.

- USER_REQUIRED: two synchronized zoomable views (the approved processed flat-color image used for planning, not
  the upload, and the affected layer's material/cutouts); the exact problem region highlighted in both, with the
  revealed color/region on the processed image; image detail vs planner-made issues told apart; type, severity,
  measured vs threshold, layer, other layers with the same feature; repeated issues grouped by place with each
  layer's own measurement; review states Needs review / Fix later / Accept risk, persisted by stable id and
  revalidated when artwork, geometry or print settings change; Accept risk keeps geometry and warning.
- DESIGN_CHOICE (`core/issue_review.py`, new; `core/issues.py` unchanged):
  - Processed image = the stack's own target (review/target.png, else proposal/intake/target.png), shown padded
    with the perimeter band (grey) so it spans the same sheet extent as the layer images; one sheet-mm mapping
    serves both views. Views are synchronized in image fractions (zoom and centre), so differing preview
    resolutions (layer previews are rendered at 2x) do not matter.
  - Attribution for width-type sheet findings only (opening_may_close, narrow_slot_or_gap, narrow_neck_in_opening,
    thin_material, narrow_connection, thin_visible_detail). Opening in layer k: revealed = issue pixels open in k
    and shown (front view) by a layer behind k; hidden = open pixels under layers in front. Material: the layer's
    own visible pixels. Each revealed 8-connected one-color image region is measured by local thickness (largest
    inscribed disk covering a revealed pixel, odd pixel diameters; even widths read 1 px less, precision 1 px).
    cause = "image" if some revealed region is narrower than the issue's own threshold there, else "planner"
    (region wide enough, e.g. one color split across layers, or nothing visible). Review drafts with edits say
    "the layer planner or a layer edit". Other kinds are not classified (no claim made).
  - A first version measured the widest point near the issue and called tapering stroke tips "planner"; OBSERVED
    wrong on chupa Layer 7 (pixel dump: the opening equals the tapering image stroke). Replaced by local thickness.
  - Grouping: sheet issues whose footprints are within 3 px (union-find), any kind, across layers; members keep
    their own measurements. Artwork/intake findings are not grouped.
  - Stable key: kind + stable sheet id + bounding box rounded to 0.25 mm (+ intake detail id). Fingerprints (each
    separately, so a lapse names what changed): processed image and layer geometry (retained, visible, color,
    thickness, rim) in the bounding box + 2 mm, print settings/grid (the checks' thresholds and process), the
    issue's measurement/severity/threshold. Decisions in `<project>/issue_reviews.json`; Needs review deletes a
    decision. A decision applies only while all fingerprints match; otherwise "review again" with the reason; a
    vanished key lapses onto an overlapping issue of the same kind and layer ("moved"), else it is counted as
    matching no issue. Decisions never change severity, counts, geometry or which issues exist.
  - API: `POST /api/projects/<p>/issues/review {keys, state}` (refused during a job; unknown keys/states 400).
  - UI: Issues panel keeps chips, filters (+ review status), list, Prev/Next, Show on layer / Edit artwork. Sheet
    chips show the processed image | layer side by side (stacked on narrow panels, card beside them only on wide
    ones: container queries); switching layer keeps the view; Fit resets both. Processed image: revealed pixels
    hatched (thin black/white stripes), small image regions dashed black/white; large regions are not outlined
    (only measured near the issue). Card: cause tag + text, revealed colors with widths and the layers showing
    them, "Same place" chips per other layer with its measurement (one click), review segmented control with
    "Same for all N layers here", lapse notice. Rows: accepted / later / review again / xN tags.
  - Bug fixed (pre-existing, all zoom views): a viewport measured 0 x 0 (page capture, closed section) stored a
    zero scale as the last view, and the next pan became NaN / (0, 0). `viewGeometry` now ignores such viewports.
- Thresholds unchanged (OBSERVED in code): openings 0.8 mm (`PrintProcess.min_opening_mm`, unsupported below the
  0.4 mm nozzle); connection width 1.2 mm (`minimum_width_mm`). OPEN_QUESTION: the FDM thin_material check uses
  `min_positive_feature_mm` 0.84 mm, not 1.2 mm; the user's "minimum retained-material width 1.2 mm" matches the
  structural connection rule only. Not changed without approval. All measurements use the planning grid pitch
  (aperture mm / artwork pixels = outer mm / outer pixels); the card states the position within the aperture.

## D-V3-042 | 2026-11-08 | Cutout widening into hidden material (post-planning, optional, logged edit)

- Context (OBSERVED, Chupa investigation): many risky cutouts under 0.8 mm in intermediate layers sit next to
  material that layers in front already hide; removing that material cannot change the front view.
- Decision: `core/widening.py` `widen_openings(stack)`. Per raster sheet: narrow = opening minus its opening by
  a 0.8 mm disk; candidates = (opening dilated by 0.35 mm = 2 px at 0.1736 mm/px) & hidden material (not
  visible on this sheet, not perimeter, not frame, covered by a sheet in front) & within (grow + 3 px) of a
  narrow part. DESIGN_CHOICE (requirement 4): added pixels that no 0.8 mm disk reaches in the widened opening
  and that are not next to the existing narrow part are kept as material (they would only form new tips).
  Spots (8-connected) are removed largest first; each must keep the sheet validator's pass criterion
  (one 4-neighbour component, every 1.2 mm structural core connected to the perimeter): first a windowed
  local check (sufficient condition: new core/material pieces reach the window ring or perimeter, anchors
  connected before stay connected, no anchor changes), whole-sheet check only when the window cannot decide.
  Failing spots stay material. Final gate: full `validate_stack` (incl. reconstruction) + identical visible
  masks, front view, sheet ids/order/colors/thickness/rims, material only removed, perimeter complete;
  otherwise the original sheets are returned (`RESTORED_ORIGINAL`). Invalid plans and vector-geometry sheets
  are not widened.
- Integration: a logged review edit `widen_openings` whose operands are the removed-pixel masks (replay, undo,
  verify subtract exactly those pixels; masks reaching visible/perimeter/frame/uncovered material are refused).
  App: project setting `widen_openings` (default ON; checkbox beside "Review this candidate"); when on, the
  reviewed candidate is widened as edit 1 when the review starts (only that candidate; before any edit, CAD
  export or kit). Never re-applied automatically after manual edits: the "Cutout widening" panel shows what was
  done (removed area, spots kept, risky cutouts before -> after with the default process) and offers "Widen
  again" (refused when the last edit already is a widening). `POST /api/projects/<p>/widen`; CLI
  `stack-edit widen`. Issue decisions are re-checked by the existing geometry fingerprints.
- Not changed: planner, depth assignment, candidate selection, validators, the printability checker and its
  small-residue filter, thresholds (0.8 mm opening, 1.2 mm structural width), the proposal.
- Performance: `SheetStack.frame_mask()` returns at once when there is no frame color (same result; it indexed
  the whole target, ~1 s per call, several calls per edit).
- Evidence (Chupa scratch copy; original hashed unchanged): 106 -> 20 risky cutouts, 27 -> 19 places, narrowest
  0.444 -> 0.463 mm, 14 layers, validation PASS, 0 px reconstruction / visible / front-view differences,
  replay identical, print kit CAD_VALID (14 single valid STEP solids, watertight STL, 0 px read-back
  differences). Physical printability NOT verified.
- Amendment (2026-11-08, review feedback):
  - Repeated widening: a run receives every earlier widening of the draft (`review.widened_so_far`, the logged
    masks). Openings are measured and grown as they were before those widenings, and pixels an earlier
    widening removed are never candidates again (still open: done; material again: put back by an edit). A
    re-run on unchanged sheets is NO_CHANGE (the rejected spots are tried again and fail again: removing
    material never restores connectivity or width); after edits only what the edits made new is widened; a
    widened opening is never grown a second time; undo/revert drop the record with the edit.
  - Existing projects: `widen_openings` missing from the project record means "not chosen"; such projects
    are never widened automatically (the review-start checkbox starts unticked; the choice made when the
    review starts is saved). New projects default to on. Existing reviews and their history are untouched;
    "Widen narrow cutouts" stays available in the review.
  - Performance (results unchanged): loaded stacks are passed on instead of reloaded (start, widen, log,
    refresh); the planned sheets' geometry check starts while the review is created; geometry-check reports
    are shared by content between the widening summary and the issue inspector (in-flight checks shared);
    `SheetStack.target_labels()` is memoized by target content (copies returned). The final `validate_stack`
    of the widened sheets and the exact-reconstruction gate are unchanged.
  - Found while validating on other projects and fixed: (a) the growth could reach hidden pixels that touch
    an opening only at a corner or lie past visible material; removing them made a new separate 1 px hole
    (vaporion: an UNSUPPORTED 0.169 mm "opening may close"). Removed material must now join an opening edge
    to edge (4-connected), and the final gate also requires that no sheet gains a separate cutout.
    (b) A spot refused early can pass once later spots are removed (thinning hidden material until its
    structural core vanishes removes an orphan core), so a second run on unchanged sheets still found
    something (US). Refused spots are retried in further passes until a pass accepts none; the result is a
    fixed point and a re-run on unchanged sheets is NO_CHANGE.
- Amendment (2026-11-08, final audit before commit; user-approved feature, default ON for new projects):
  - Finding: widening could leave hidden material narrower than the 1.2 mm structural width. The structural
    rule (`audit_connection_width`) only requires every 1.2 mm core to reach the perimeter; it allows thin
    material hanging off a core. Measured with the checker's own thin-part measure at 1.2 mm on the traced
    geometry, before -> after: Chupa 0 -> 3 new parts, Oscariko 0 -> 4 (one RISK at the default 0.84 mm, partly
    visible), turtle_on_leaf 2 new, US 3 new, vaporion 1 new (0.75-1.17 mm2 each); visible components without a
    structural core ("thin decorative" warnings) US 3 -> 4, vaporion 2 -> 4.
  - Fix (widening only; validators, checker and thresholds unchanged): every spot must also pass
    `_ThinGuard`: material a disk of the 1.2 mm structural kernel cannot reach (opening of the material without
    the perimeter band, as the checker measures it) may not appear or grow by w**2/4 or more in any region
    (thin pixels within 1 px of each other are one region), and no visible component may lose its structural
    core. Windowed check, whole sheet when a region reaches the window edge. The allowance is half the checker's
    own w**2/2 corner-rounding floor because traced CAD outlines of small thin parts measured up to ~1.5x their
    raster area. The final gate repeats the whole-sheet count (`no_new_thin_material`).
  - Result (scratch copies; traced geometry, checker measure at 1.2 mm): 0 new thin parts on all five projects;
    thin decorative warnings unchanged; unsupported openings 0 -> 0 everywhere; validation PASS, 0 px
    reconstruction mismatch. Cost: a few more spots kept as material: risky cutouts Chupa 106 -> 22 (was 20),
    Oscariko 7 -> 6, turtle_on_leaf 28 -> 16 (was 12), US 29 -> 12 (was 11), vaporion 49 -> 13.
  - Explained measurement differences: some RISK slots report a smaller width after widening (e.g. Oscariko
    0.638 -> 0.463 mm). No cutout pixel became narrower (local opening width at every original cutout pixel
    is equal or larger: material is only removed). The checker reports the inscribed width of the *residue*
    piece of a slot (the part a 0.8 mm disk cannot reach); widening consumes most of that piece and the small
    remainder has a smaller inscribed disk. One Chupa slot (0.463 mm) appears as "new" because its residue grew
    from 0.299 to 0.329 mm2, crossing the checker's 0.32 mm2 reporting floor; it existed before.
  - Thresholds clarified (OBSERVED in code; nothing changed): 1.2 mm = the defined minimum retained-material
    width = structural connection width (0.8 nominal + 0.2 vectorization + 0.2 CAD safety), enforced by the
    validators as connectivity of 1.2 mm cores and now also by widening as "no new thinner material". 0.8 mm =
    cutout threshold (`PrintProcess.min_opening_mm`). 0.84 mm = `PrintProcess.min_positive_feature_mm`, the
    generic FDM estimate's thin-material RISK level (2 x the 0.42 mm line width, ASSUMPTION, D-V3 L3 print
    kit); it reports thin material, it does not validate structure. Physical suitability open until a print.


- Amendment (2026-11-09, UI only; user request): the Cutout widening panel is outcome-first. Collapsed line:
  Applied + risky cutouts before -> after (reduction). Open: what it did, four facts (risky cutouts, % fewer,
  layers changed, front view), "Structural checks passed/failed" stated separately from "N risky cutouts remain"
  (print risks, not validation errors) with a link to Issues, changed layers as "Layer N" chips (front first,
  removed area in mm^2, click selects the layer), "Show changes on the preview" when the view shows exactly this
  widening, Undo widening (or Revert to before widening when later edits exist), re-run. Ids, mask files, pixel
  counts, settings and check counts moved to a collapsed Technical details section; the generic "Edit #n" change
  panel is not shown for widening edits. Numbers come from the logged edit and its stored geometry-check counts;
  `review.inspect_project` now passes on each edit's logged `retained_changed_px` (display only). Unrecorded values
  show "-". "Revert to before widening" deletes the later edits too (layer edits have no redo), so it asks for
  confirmation first, naming the edits that are lost; Cancel changes nothing. Algorithm, planner, geometry,
  thresholds and validation unchanged.

## D-V3-043 | 2026-11-09 | Artwork editor responsiveness: same results, computed once; one request at a time with local feedback

- OBSERVED_IN_FILE (measured, Chupa 1024 x 1024, HEAD code): a line took ~3 s to preview and ~3 s to add
  (server time; the browser's own rendering was ~20 ms and state/issue/image fetches 10-40 ms); undo 5.3 s, save
  5.5 s, verify 5.5 s. Profile: ``np.unique(pixels, axis=0)`` (a row sort of every pixel, ~0.7 s) ran 5 times per
  edit in ``change_summary`` / ``palette_summary`` - ~85 % of the time; adding a previewed line recomputed the
  preview; every replay (undo, redo, save, verify) recomputed change summaries it does not use. No visible
  feedback between releasing the mouse and the server's preview; a second edit could be sent meanwhile.
- DESIGN_CHOICE (results unchanged): ``unique_colors`` packs RGB into one uint32 and sorts 1-D (same rows, same
  order as the row sort; tested against it); ``plan_edit(summarize=False)`` for replays (they check only the
  selection and region hash, as before); the drawing preview keeps its ``planned_edit`` and the following add
  reuses it only for the same op on the same pixels (rgb hash), frame and scale - otherwise it is computed again.
  The log entry, replay checks, preview images and API responses are as before.
- DESIGN_CHOICE (UI): one artwork request at a time. While it runs the save bar shows what is being done
  ("Previewing line...", "Applying Line 2 mm...", "Undoing..."), the drawn stroke stays on the canvas as a
  translucent local preview (the artwork image only ever shows the server's pixels), and edit controls / new
  strokes are disabled; zoom, pan and the rest of the page stay usable. A server preview is labelled "Preview, not
  applied yet"; an applied edit shows a check and the unsaved count. A failed edit leaves the artwork as on the
  server and previews the pending shape again; a failed preview leaves no stroke.
- Amendment (2026-11-09, user request: no layout shift). OBSERVED: the Issues panel sits above the editor and
  grew from its one-line placeholder (~44 px) to ~1036 px when its first check finished, moving the canvas
  under a stroke in progress (the page is rebuilt on every render, so the browser's scroll anchoring cannot
  help). DESIGN_CHOICE: (1) a background Issues update (first load, re-check, new result) replaces only the
  Issues panel, never the editor's canvas; (2) while the user works in the editor (it is at least half on screen
  and the last pointer / key / wheel input was in it, or there was none yet) any height change above it is
  cancelled by scrolling the page by the same amount, on partial and full re-renders. After input elsewhere
  (e.g. in the Issues panel) nothing is anchored, so the panel the user works in does not move. Zoom, pan,
  tool and the user's own scrolling are untouched. This replaces the earlier "re-render after the drag" delay.
- Initial-load contention (measured, Chupa): the first Issues check of a project takes 7-12 s (sheet-validation
  diagnostics ~5.6 s, geometry check ~4.5 s, review load ~0.9 s) in a server thread. In-process, a line preview
  during it takes median 0.58 s vs 0.48 s alone (max 1.4 s): the check releases the interpreter lock regularly
  except for two long holds - the first CadQuery/OCP import (~0.5-1.4 s) and ``np.unique(axis=0)`` in
  ``experimental_global_planner.exact_index`` (0.73 s; memoized per artwork). DESIGN_CHOICE: import the CAD
  stack once in a background thread when the server starts (``server._preload_cad``; nothing computed).
  OPEN_QUESTION (needs approval, planner module): the same identical-output packed unique in ``exact_index``.
  Not done: running the check in a separate process (removes contention but adds a second ~300 MB process and
  start-up/packaging complexity; not justified for a few seconds after opening a project, with feedback already
  immediate).
- Not changed: planner, validators, edit-log format, replay rules, selection semantics, Issues content.

## D-V3-044 | 2026-11-09 | Simplify tiny tips: a conservative, reviewed artwork suggestion (Artwork editor)

- OBSERVED (read-only Chupa experiment, user approved): 58 of 79 risky cutouts (19 of 24 places) were caused by
  narrow pointed tips in the image; shortening 14 tips (187 px, 0.0178 %) gave 79 -> 37 risky cutouts and
  24 -> 13 places in one planner run, 13 sheets both, structurally valid. Experimental, not a guarantee.
- DESIGN_CHOICE (``core/tips.py``): only at the places the issue inspector reports a cutout narrower than the
  process minimum with cause "image"; the part of the revealed color narrower than a disc of that minimum
  (from the artwork's mm/px) is a candidate.  Changed only if it is a tip of a wider shape (never a whole
  thin line), 3 px .. 1.8 mm^2, not part of a shape under 10 mm^2 (pupils, small eyes, catchlights, freckles)
  nor more than 1/4 of its shape, and at least 85 % surrounded by ONE other color, which fills it.  A tip
  between two other colors (three-color junction) is left unchanged with its reason - not decided
  automatically.  Each tip is computed on the unchanged artwork and kept clear of the others, so any can be
  left out; before showing (and for every selection) a local check refuses new or lost regions, new narrow
  parts and colors leaving the palette.  No AI, blur or quantization; the planner is not run.
- The accepted tips are one logged artwork edit ``simplify_tips`` with each tip's exact pixels, color and
  fill: replay checks every pixel still has its color (else refused) and sets the fill, so it reproduces the
  approved artwork independent of later changes to the suggestion rules.  Undo / redo / save / verify /
  replay as for every artwork edit; planning only on the user's explicit request.
- UI: "Simplify tiny tips" beside "Fit artwork to canvas" (offered once sheets are planned).  The card lists
  the numbered tips (from -> to color, px, issue number, Show = zoom), After / Before / Changes in the zoomable
  artwork view (Changes: every changed pixel in magenta, drawn from the tips' pixels), a checkbox per tip,
  the places left unchanged with reasons, Apply N changes / Cancel.  Drawing waits while the card is open.
- Not changed: planner, candidate selection, widening, width thresholds, validation rules.
- Amendment (2026-11-09, user request). (1) Concurrent issue checks: the first request for a project's
  issues computes; another request for the same input files waits for that result instead of computing
  again (an error reaches every waiting request; nothing is cached on error; the cache key is unchanged).
  Measured on Chupa when opening the project (Issues panel, then Simplify tiny tips 0.5 s later): 2 full
  checks -> 1; issues ready 7.5-10.2 s -> 5.5-7.7 s; suggestion ready 8.8-11.2 s -> 6.5-8.7 s.
  (2) Stale planning: the suggestion compares the working artwork (saved and unsaved edits) with the artwork
  the sheets were planned from (hash; the planned image is read only when they differ, cached per file
  stamp). When they differ the card says it is based on the cutouts of the sheets planned before the latest
  edits (with the pixels changed since) and asks to plan again; tips near pixels edited since planning are
  marked. Every proposed pixel is still checked against the working artwork, and applying stays the user's
  explicit choice. The card never states a printability improvement; that is known only after planning.

## D-V3-042 amendment | 2026-11-10 | Cutout widening: no new reported thin-material issue

- OBSERVED (Chupa, scratch copy): the raster 1.2 mm guard limits how much thin material may grow, but a few new
  pixels could still turn an unreported thin part into a reported one (the brown iris tip: 5 px, 0.44 mm2).
- DESIGN_CHOICE (`core/widening.py`, `_ReportableThin`): a removal is refused when, after it, a thin part as the
  printability geometry check reports it (same traced outline minus the perimeter band, same `_narrow_parts` at the
  process's minimum material width, same visibility rule) appears near the spot and overlaps no reported part of
  the sheet before.  Checked on a crop around the spot that doubles up to the whole sheet when a part reaches the
  crop's edge; the final gate re-checks every removal.  Same thresholds; not a widening threshold.

## D-V3-045 | 2026-11-10 | Switching candidates after a review has started

- USER_REQUIRED: compare and switch candidates of the same planning run without re-planning and without losing
  review work.  DESIGN_CHOICE: "Review this candidate" on another candidate parks the current review (review,
  draft, printability, artwork, issue reviews) under `reviews/<candidate>/` with `parked.json` tied to the
  proposal's SHA-256, then restores that candidate's parked review or starts a new one.  Refused with unsaved
  artwork changes or a parked review of another planning run; a failed switch puts both back.  Re-plans archive
  `reviews/` with the attempt.  UI: buttons in the existing Compare candidates table ("Review this candidate" /
  "Resume saved review", a "saved review" badge), "Compare candidates" in the review bar; kits record their
  candidate.  Planner and candidate scoring unchanged.

## D-V3-046 | 2026-11-10 | Windows-safe review saving

- OBSERVED (reproduced on the previous code): while another handle reads `review/target.png` (a page request),
  Windows refuses unlink (WinError 32) and replace (WinError 5); the save failed half way and the review no longer
  loaded.  DESIGN_CHOICE (`core/model.py`, `core/review.py`): files are written as staged partial files and swapped
  in only after all are written (manifest last); unchanged files are not rewritten; a failed swap restores the old
  bytes; replace and read retry transient sharing errors for at most 2 s; one lock per project serialises saving,
  loading and review moves.  Edit cost +1-5 %.  Deterministic tests hold the files open.

## D-V3-047 | 2026-11-10 | Physical size: smaller and rectangular sheets (width x height)

- USER_REQUIRED: the existing Physical size workflow changes the sheet to any width x height, each side at least
  100 mm (the previous 22 mm floor is removed), larger or smaller, square or rectangular, after a review too.
- DESIGN_CHOICE, grid: pixels stay square; the longer side has the square grid's pixel count, the shorter side
  whole native pixels; the perimeter band is the same number of pixels (same mm) on every side.  Square projects
  use the unchanged code paths and saved fields (the height is stored only for rectangular sheets); square plans,
  CAD, previews and print kits are identical to the previous code (compared file by file).
- DESIGN_CHOICE, exact outer size: the outer sheet is exactly the requested width x height; the shorter side's
  raster can differ by less than half a native pixel, and that difference is added to or trimmed from the solid
  perimeter band in CAD only (`cad.physical_outline`, at most a quarter native pixel per edge), then the CAD is
  shifted to span 0..W x 0..H.  Proven by tests: the corrected outline still rasterizes to the planned mask, the
  inverse (`raster_outline`) restores it exactly, nothing inside the band changes; the STL/STEP read-back fails
  if an outline is not the requested size.  The band stays far above 1.2 mm (at least 5.5 mm at 100 mm).
- DESIGN_CHOICE, artwork: with the same proportions the artwork keeps its pixels.  With other proportions the
  source is fitted into the new aperture again (aspect kept, padded with the frame color, never stretched or
  cropped): the preview shows both images and the retry needs the user's approval of the new artwork; detail
  choices are not carried.  Region recolors move with the artwork only when its placed size is unchanged (only the
  padding changes); otherwise the preview is refused (never re-applied approximately).
- DESIGN_CHOICE, printer: the full outer sheet must fit the usable area as placed or turned 90 degrees.  Nothing is
  rotated: STL/STEP keep the planned orientation; the FDM estimate adds an INFO note; a Bambu Studio project is not
  written when a sheet fits the plate only turned (status NEEDS_MANUAL_ROTATION, with the reason), so no
  ready-to-print plate is claimed.
- Re-planning always runs from the approved artwork at the new size (planner, validators, 1.2 mm / 0.8 mm
  thresholds unchanged); attempts, saved reviews and kits are kept as before.
- LIMITATION: the analysis table lists larger sizes at the current proportions only (other sizes are typed);
  imports stay square (a rectangular sheet comes from Physical size); Upscale & Retry and trial planning on a failed
  rectangular proposal are untested; the resize panel's manual-correction tip still names sheet tools that Review
  layers no longer has (pre-existing text).

## D-V3-048 | 2026-11-11 | Windows launcher without a window

- USER_REQUIRED: double-clicking LayerForge.exe starts the local server in the background and opens the default
  browser; no launcher window, tray or new window.  Only a startup failure shows a window (the existing message box).
- DESIGN_CHOICE: the server keeps running when the browser closes; launching again reopens the browser on the
  running copy (unchanged single-instance lock).  "Stop LayerForge" in the page footer stops it (`POST /api/stop`,
  offered only when started by the launcher, refused from other origins by the existing check); running steps are
  named and need a second confirmation, as the window's Quit did.  `--headless` (packaged tests) is unchanged.

## D-V3-049 | 2026-11-12 | One accepted plan (rollback checkpoint); re-plans no longer add attempts

- USER_REQUIRED: keep the last accepted plan beside the working plan; experiments (artwork edits, re-plans,
  Physical size, Upscale & Retry) never write it; Restore brings it back without planning; accepting again
  replaces it; rejected experiments do not accumulate.  No version history; minimal UI.
- DESIGN_CHOICE, storage: one folder `attempts/accepted` (existing Earlier attempts storage) holding a copy of the
  working plan's parts - `proposal/` (candidates, planned artwork and its edit log), `review/` (layer masks,
  review edits, widening), `reviews/` (saved reviews of other candidates), `draft/`, `printability/`, `artwork/`,
  `issue_reviews.json` - and `checkpoint.json` (plan settings: proposal settings, candidate, processing scale,
  sheet width/height, detail choices; a fingerprint; size and SHA-256 of every copied file).  Source image, kits
  and earlier attempts are never copied or touched.
- DESIGN_CHOICE, accept: refused with unsaved artwork changes or when the artwork differs from the planned sheets,
  and when the plan files disagree with the settings (size, scale, reviewed candidate); allowed with failing or
  warning validation, whose status is shown; it never claims printability.  The copy is written to
  `accepted.next`, verified file by file, then swapped in (the previous checkpoint is renamed aside and deleted
  only after the swap).
- DESIGN_CHOICE, restore: the checkpoint is verified (hashes) first, copied to `restore.next` and verified; a
  journal (`restore.json`) records the working plan's settings; the working parts (and the size/upscale previews)
  move aside, the copy moves in, the settings are restored, and the result must equal the accepted fingerprint.
  Any failure puts the working plan back; a crash is undone when the app starts again.  The checkpoint is kept.
- DESIGN_CHOICE, retention (user decision 1): a successful re-plan (artwork, Physical size, Upscale & Retry)
  discards the outgoing working plan after the new one is in place, instead of archiving `attempt_NN`; the
  planning, its staging and its failure handling are unchanged.  Existing `attempt_NN` folders and record entries
  are left untouched and still listed (decision 2).  Before a re-plan the UI warns when the replaced sheets are not
  the accepted plan and offers Accept (decision 4).
- LIMITATION: the checkpoint is a full copy (0.5 MB for the sailboat; a proposal of 5-170 MB in the user's
  projects is copied whole); the failed proposal's diagnostics are no longer kept after Upscale & Retry unless it
  was accepted; re-running intake (no review yet) still replaces the proposal directly, as before.

## D-V3-050 | 2026-11-13 | The desktop app stops when its last tab is closed

- USER_REQUIRED: closing the last LayerForge tab stops the local app when it is safe; closing one of several tabs,
  a reload or in-app navigation does not; running planning / saving / export is never interrupted; a crashed
  browser is handled; an explicit Exit remains; no tray, no launcher window.  Replaces D-V3-048's "the server keeps
  running when the browser closes".
- DESIGN_CHOICE, presence: each page (tab) posts a heartbeat (`POST /api/presence {"tab"}`, every 15 s, at once
  when it becomes visible) and a `sendBeacon` "leaving" message on `pagehide` (close, reload, navigating away).
  Heartbeat-only, no long-lived connection: an EventSource per tab would use one of the browser's six connections
  per host, so several tabs could starve the page's own requests.
- DESIGN_CHOICE, rules (`app/lifecycle.py`, pure logic, clock injectable): the launcher closes when no tab is open
  (all left, or none heard from for 30 min), the last request of any kind is >= 10 s old (a reload checks in well
  within it), no job is queued or running, and no request is being handled.  After a start, or a second
  double-click (`GET /api/info?launch=1`), it waits up to 180 s for the first page.  Deciding and refusing new
  requests (503 "LayerForge is closing") happen under one lock; stopping waits up to 30 s for requests being
  answered.  A second start while the first copy is closing waits up to 20 s for its lock and then starts normally.
- DESIGN_CHOICE, sleeping tabs (Phase 0 review, 2026-11-13): hidden tabs keep sending about one heartbeat a minute;
  only a frozen tab (Edge sleeping tabs, Chrome freezing) goes silent.  Its `freeze` event posts
  `{"tab", "sleeping": true}` and the tab then counts as open for 8 h; `resume` sends a heartbeat again.  The
  silent-tab timeout was raised from 150 s to 30 min (it now only matters for a crashed or killed browser), so a
  tab frozen without notice is not given up early either.  Closing the last tab still stops it within ~10 s.
- DESIGN_CHOICE, Exit: moved from the footer link "Stop LayerForge" to an "Exit" button in the top bar (same
  confirmation, same second confirmation when a step is running).  A page whose app has stopped (Exit in another
  tab, or auto-stop) replaces itself with "LayerForge has stopped" after two failed heartbeats instead of leaving
  dead buttons.  Only the desktop launcher stops by itself; `python -m layerforge_l1 app` and `--headless` are
  unchanged.
- LIMITATION: a crashed browser leaves the app running for 30 min; a browser closed while its only LayerForge tab
  sleeps (no unload event) leaves it running up to 8 h.  A tab the browser discarded (not just froze) reloads when
  reopened; if the app has stopped by then the browser shows its own "cannot connect" page.  Navigating the last tab
  to another site and coming back after more than 10 s finds the app stopped.  Packaged exe not rebuilt yet.

## D-V3-051 | 2026-11-13 | First-time-user wording and visibility (UX Phase 1); Phase 0 fixes

- USER_REQUIRED: approved UX audit, Phase 0 (investigate and fix confirmed issues) then Phase 1 quick wins only:
  plain labels instead of internal codes, diagnostics behind Technical details, no duplicated status summaries or
  empty tables, unavailable controls hidden, correct Issues messages, clearer action and navigation labels, easy to
  find accepted-plan controls, accurate current stage.  No functionality removed, no planning / image-processing
  change, no new screen, no long text.  Phases 2-4 not started.
- OBSERVED_IN_FILE (Phase 0): the Artwork editor listed "0 colors · Shown after the first selection" once a review
  existed (the review's artwork has no edit log until the first click, and only the proposal-stage palette was
  computed).  Fixed: the review artwork's palette is computed with `artwork.palette_summary` (cached by file stamp),
  the same rows the log reports after the first selection.
- OBSERVED_IN_FILE (Phase 0, found in the after-screens): the Issues panel was permanently "out of date" before the
  first plan because the server wrote the basis `candidate:None` and the page `candidate:null`.  Both now write an
  empty value.
- UNVERIFIED_INFERENCE (Phase 0): the single 404 seen in the audit (`draft/previews/sheets/layer_05_1c478d.png`) used
  the version stamp of the beam_area draft that the following candidate switch moved to `reviews/beam_area`; the
  page most likely requested an old image while or after the switch moved the folder.  Not reproduced in two
  targeted replays (Restore -> switch from Review and from Plan); effect a momentary broken image, no data
  involved.  Not changed.
- DESIGN_CHOICE, wording (`app.js` only): `statusText` maps status codes to words (Ready for review, Not planned
  yet, Valid / Invalid, Files verified, Checks pass ...), the code stays in the tooltip; candidates are shown as
  "Candidate N" (planner name in the tooltip and `data-candidate`); layers as "Layer N" counted from the front
  (export file name in the tooltip / inspector); times in local time; job progress as a sentence with the raw events
  under Technical details; note codes under Technical details.
- DESIGN_CHOICE, visibility: the status row is shown once a review exists or the artwork needs attention, and not
  on Export while the current kit's own cards say the same; the "before / after 0 artwork edits" table only when
  artwork edits were planned; the Bambu printer list only when the Bambu project is ticked; printability maps front
  first and named by layer; a disabled primary button looks disabled.
- DESIGN_CHOICE, navigation: "Edit artwork" is the current step until a plan exists; "Continue to Review layers →";
  Printability offers "Build print kit →"; "Previous attempts" is now "Accepted plan" (state in the summary: accepted
  / not accepted / nothing yet, open by default) and Review layers shows "Accept this plan" or "accepted plan" in its
  header (same confirmation and API).
- LIMITATION: issue guidance (what to do about a risk), required vs optional, the long Plan page and candidate
  thumbnails are Phase 2-4 work.

## D-V3-052 | 2026-11-13 | Plan screen action first; one consistent Artwork-editor place (UX Phase 2)

- USER_REQUIRED: simplify the Plan screen (primary next action near the top, no duplicated artwork previews or
  primary buttons, advanced controls collapsible, warnings visible); one consistent Artwork-editor location
  reachable from Plan and Review with the editing context, undo/redo, unsaved edits and history preserved and no
  automatic re-plan; clear stage and next action.  Launcher / lifecycle / Exit untouched.  No new screen, no
  algorithm change.
- USER choice (this session, confirming 2026-11-05): the editor stays directly below the Issues of the current stage
  (Plan before a review exists, Review layers after); no separate artwork tab, no move.  Made consistent instead:
  every entry - stepper "Edit artwork", an "Edit artwork" button in the Plan card and in the Review header (with
  "N unsaved" / "not planned"), the issue card's Edit artwork - opens that one place, unfolded and scrolled to.
  The editing context is the server's (`artwork_basis`), so it is the same whatever entry is used.
- DESIGN_CHOICE, Plan card: one next action at the top - "Plan sheets from this artwork" (not planned), "Plan sheets
  from the edited artwork" (artwork changed after planning; held while changes are unsaved), "Review this
  candidate", or "Continue to Review layers →" - beside "Edit artwork"; the replace warning shows there.  The
  editor's own plan buttons stay where editing ends but are secondary; on Plan the replace warning is not repeated
  in the editor.  The info banner "artwork ready; no sheets planned" is replaced by the next action's line.
- DESIGN_CHOICE, folding: the editor is open while editing is the task (nothing planned, unsaved or unplanned
  changes) and folded once the sheets match the artwork; Issues are folded only while the artwork is not planned yet
  (their image is the same artwork as the editor's; counts stay in the summary) - a failed plan keeps them open.
  Below the card: Issues, editor (before a review), Accepted plan, then "More options" (Physical size, Upscale,
  cleanup, details changed by intake, Previews).  The user's own open/closed choices still win.
- DESIGN_CHOICE, Review: header "Edit artwork"; when the saved artwork differs from the planned sheets the header's
  primary action is "Plan sheets from the edited artwork" and Build print kit steps back (it is disabled then).
  761-1180 px: the selected layer's panel sits under the layer list beside the preview instead of below the page.
- Tests changed for the new defaults (no threshold): recolor (next-action text instead of the banner), artwork
  stable (a planned project, editor opened by the driver, so Issues still grow above it), rectangular review (opens
  the folded editor with Edit artwork).  New: tests/test_workflow_ui.py (Chrome).

## D-V3-053 | 2026-11-13 | Compact issues, export readiness row, less prose (UX Phase 3)

- USER_REQUIRED: reduce visual and cognitive clutter (no tutorials, help panels or explanatory paragraphs); issue
  rows with a short name, measurement, severity and one relevant action, decisions in a compact control, technical
  details on demand; existing severity / export rules only (nothing called blocking that is not, no fix promised);
  one compact pre-export readiness row linking to existing controls; redundant text removed from Plan, Issues,
  Printability and Physical size.  No planner / CAD / validation change, thresholds and risk decisions unchanged.
- DESIGN_CHOICE, issue card: line 1 number · name · measurement · severity word (code in the tooltip) · the existing
  actions (Show on layer / Edit artwork, the destination's one primary); line 2 layer · Needs review / Fix later /
  Accept risk (same buttons, same API) · same-place layers.  Threshold, cause, reveals, the intake evidence image and
  the technical block are under one collapsed "Details".  Removed lines: "A sheet problem: changing the artwork may
  or may not remove it", "Show on layer starts the review…" (now the button tooltip), "Click a highlighted area or
  a row", the accepted-risk sentence (screen-reader text) and the lapsed sentence (tooltip on "review again").  Rows
  gain the severity word; filters and previous/next share one area; the no-issue line keeps its thresholds.
- DESIGN_CHOICE, Export: one row of chips beside Build print kit - layers valid, artwork saved and planned (the same
  rules that enable Build), and located FAIL / UNSUPPORTED / RISK issues still "Needs review" (informative: decisions
  never block) - each non-ok chip links to its existing control.  The three long messages under the button and the
  status row on Export are gone (the chips and the kit card say it); the Bambu printer field is rendered only when
  the Bambu project is ticked (the Phase 1 `hidden` attribute was overridden by CSS).
- DESIGN_CHOICE, text: Plan next-action explanations and the STEP-check line removed; the replace warning is one
  sentence (+ Accept); Printability's restated heading and "shown in Issues below" removed; Physical size prose moved
  into its info tips.  Nothing new was added in their place.
- Tests changed (wording / folding only): issue drivers read folded fields with textContent + tooltip; severity
  badge text "risk"; "also L2" instead of "1 other layer"; the recolor test no longer looks for the removed sentence.

## D-V3-054 | 2026-11-13 | Candidate thumbnails, widening as an automatic adjustment, final cleanup (UX Phase 4)

- USER_REQUIRED: compact candidate thumbnails from existing saved previews, easy differences, no unnecessary
  columns, current and recommended clearly marked, a concise confirmation after switching (review states and
  switching unchanged); widening shown apart from user edits and not counted as one, an accurate summary instead of
  "1 → 1 risky cutouts" (undo / redo / widening behaviour unchanged); narrow status cards, Save Changes distinct
  from the workflow's primary action, issue navigation consolidated, redundant text removed.  No new screen, no
  planner / CAD / validation change.
- OBSERVED_IN_FILE: a candidate has no assembled preview of its own (only the selected one), and every valid
  candidate reproduces the artwork exactly, so a front view would look the same for all.  What differs is how the
  colors are split into sheets: each candidate saves its sheets' material masks
  (`proposal/candidates/<c>/stack/layers/*/retained_material_mask.png`).
- DESIGN_CHOICE, comparison: the proposal view lists those masks front first (`sheet_masks`) and a digest of them;
  the table shows each candidate's sheets as a strip of thumbnails tinted in the sheet color (CSS luminance mask:
  no image is rendered or computed), "same sheets as recommended" when the digests match, the sheet count, and the
  split-colors / front-view columns only when some candidate differs there.  Status is a badge only when not valid.
  "in review" (accent bar) and "recommended" are badges in the name cell.  After a switch the Review header says
  "✓ Switched from Candidate N (its review is saved)" until the next job.
- DESIGN_CHOICE, widening: still one entry in the edit log (undo, revert, replay unchanged), but the review bar and
  Edit history count only user edits ("cutouts auto-widened" / "auto-widened" when present), the history row reads
  "cutouts widened · automatic", Undo is labelled "Undo widening" when the widening is the last entry.  Summary:
  badge "Automatic" (run at review start) or "Applied", then "N places widened · <left>" where left is "no risky
  cutouts left", "risky cutouts B → A" or "A risky cutouts still narrow"; the "% fewer" fact became "places widened".
- DESIGN_CHOICE, cleanup: Save Changes is an outlined accent button (filled ring while there are unsaved changes);
  status-card notes wrap below 1180 px (one column below 760 px); issue filters and previous/next share one grid row.
- Tests changed: widening headline / facts assertions (same numbers, new wording).

## D-V3-055 | 2026-11-14 | Stop for planning jobs; the visible launcher window again (replaces D-V3-050)

- USER_REQUIRED: a real Stop for long planning (first plan, re-plan from edited artwork, physical-resize re-plan),
  cooperative, reusing the job runner; never publish partial results; previous plan, artwork, reviews and accepted
  checkpoint unchanged; staging cleaned; planning again possible at once; report what cannot be interrupted.  And:
  restore the original visible launcher window, keep the server running when tabs close, remove the tab-heartbeat /
  inactivity / sleep stop, a clear "Stop LayerForge", safe with running jobs and unfinished saves, no duplicate
  instance, no tray.  Cancellation kept separate from shutdown.  No planner / geometry / validation / CAD change.
- OBSERVED_IN_FILE: jobs run one at a time on one worker thread; planning has no subprocess or process pool.  The
  re-plans (artwork, resize, Upscale & Retry) already plan into `proposal.next` and remove it on any exception; the
  first plan (`propose`) deleted the current proposal before planning.
- DESIGN_CHOICE, cancellation (`core/cancel.py`, `app/jobs.py`): each cancellable job has an event bound to the
  worker thread; work that may stop runs inside `cancel.interruptible()` (only the planning call itself), where
  `check()` raises `JobCancelled` (a BaseException, so no `except Exception` turns it into a failure).  Checks: every
  progress event, the start of every planner evaluation (`maximal_reveal`), and step boundaries in intake, cell
  building, sheet materialization, per-sheet validation, candidate saving, previews and the CAD export.  Outside
  `interruptible()` (publishing a finished plan) a check does nothing.  The callers' existing `except BaseException`
  clean-up removes the staging folder; the job is reported "cancelled" only after that.  A queued job never starts.
  `propose` now plans into `proposal.next` too and replaces the proposal, upscale previews, artwork log and record
  settings only after success.  Cancellable kinds: propose, artwork_replan, resize_retry, upscale_retry,
  resize_search; others (review start, widening, kits, accept/restore, previews, analyses) run to the end.
  API `POST /api/jobs/<id>/cancel`; the progress bar shows Stop ("Stopping…"), then "…: stopped. Nothing was changed."
- DESIGN_CHOICE, launcher: `run_window` restored from 5f5171e (Open LayerForge, Projects folder, the Quit button now
  "Stop LayerForge", closing the window stops).  With steps running it names them and asks; planning steps are then
  stopped through their cancellation (up to 20 s) before the server closes; requests being answered finish (30 s);
  a non-cancellable step is still abandoned at exit as before.  Startup failures close the window and show the
  existing error box.  Removed: tab heartbeats, leaving / sleeping beacons, the automatic stop, `?launch=1`, the
  page's Exit and `POST /api/stop`.  Kept: one instance per projects folder, the wait for a copy that is stopping.
- LIMITATION: a few steps are single library calls that cannot be interrupted from Python (at scale 2 on the
  sailboat: the exact color index of the target ~4 s each, the stack reconstruction comparison ~4.5 s, the end of
  intake ~4 s, one CAD sheet export); a Stop takes effect right after such a call.  Measured stop times in the app
  0.03-0.46 s at six points of a scale-2 plan.

## D-V3-056 - "Review this candidate" can be stopped (2026-11-14)

- USER_REQUIRED: the Stop button also for opening a review ("i need to have the chance to stop it").
- DESIGN_CHOICE: `start_review` joins the cancellable job kinds (same runner, same Stop button).  The whole review
  start runs inside `cancel.interruptible()`.  A review started from the plan: on a stop, `review/` and `draft/`
  are removed and `project.json` is written back as read before the job (candidate, widening choice).  Switching
  candidates: the existing switch rollback puts the parked review back (now also removing an empty `reviews/`).
  Check points are the existing ones (job progress events, validation and preview loops); nothing new in review,
  widening or geometry code.  Other review-side jobs (Widen, edits, verify, printability, kits) are not stoppable.
- LIMITATION: inside the automatic widening (scale 2 sailboat ~3.7 s) and the geometry check there is no check
  point; a Stop takes effect at the next step (validation / previews).

## D-V3-057 - Targeted refinement of cells deferred by the cell size (2026-11-20)

- OBSERVED_IN_FILE (oski paw investigation, 2026-11-19): with 3.9 mm cells, `_maximal_reveal` drops a whole cell
  when any pixel in it is unsupported, so open surface next to a sub-1.2 mm gap was moved to a deeper sheet of the
  same color (rectangular holes on the front sheet, 61.1 mm seams, ~108 mm2 pushed deeper only by the cell size).
  The existing refinement ran only when the closure was infeasible.
- DESIGN_CHOICE: after a complete plan (`plan_stack`, `PlanningConfig.refine_deferred`, default on),
  `RevealPlanner.deferred_cells` finds cells shown deeper than an earlier sheet of their color that is not
  wholly unsupported for them (one support check per such sheet, the planner's own rule); if they could bring at
  least `DEFERRED_MIN_GAIN_MM2` (3 mm2) forward, they and one neighbor ring are re-cut with the existing first
  refinement level (1.2 mm / 0.3 mm2, `refine_cells`) and the same color order is replayed with maximal reveals
  (`refine_deferred`): no reordering, no added sheet, emptied sheets dropped.  Kept only if: the replay covers
  every cell, sheets not more, >= 3 mm2 of visible surface moves forward, surface moved back <= 10 % of that
  (measured 0 in every case), `validate_stack` PASS and exact front-view reconstruction; otherwise the original
  plan is returned unchanged.  Skipped (0.2-0.4 s) when the deferred cells are already at 1.2 mm.  Width, cutout
  and connectivity rules are untouched; the whole artwork is never refined by this step.  Report key
  `deferred_refinement`.
- Evidence (scratch evaluation, off/on, fresh process each): oski 8/8 sheets, seams 61.1 -> 23.2 mm, deferred
  surface 122.3 -> 20.9 mm2; reference projects oscariko, us, vaporion, turtle, dog, van_gogh_optB and the sailboat
  all PASS with 0 mismatched pixels, sheet counts equal or lower (dog 20 -> 18, 21 -> 18), no surface moved back,
  +0.5-4 s planning, +15-80 MB peak memory.  Not user approved; not physically tested.
- UNVERIFIED_INFERENCE corrected by experiment: finer cells are not guaranteed to reveal at least as much (the nub
  and orphan-core checks are not monotone).  With 0.8 mm / 0.1 mm2 the replay failed to cover every cell on `us`
  (both tried candidates; correctly rejected, ~20 s spent).  Never observed at 1.2 mm.
- OPEN_QUESTION: 0.8 mm single pass gave less deferred surface on the other projects (oski 5.9 mm2, seams 13.3 mm)
  at similar time; 1.2 then 0.8 gave the least everywhere (oski 5.2, dog 20.8, turtle 11.0 / 8.5 mm2) but up to
  +32 s (dog).  Not adopted; 1.2 mm kept as requested.

## D-V3-058 - User-configurable minimum material and cutout widths (2026-11-20)

- USER_REQUIRED: per project, a minimum material width (default 1.2 mm) and a minimum cutout width (default
  0.8 mm), independent, both settable below the defaults (e.g. 0.8 / 0.5 mm); the defaults are not lower limits.
- DESIGN_CHOICE: `geometry_thresholds.Thresholds` (package level, so `reveal_planner` can import it without
  `core`).  The material width is the *enforced* width of the existing connection audit: the default is the
  unchanged `DEFAULT_OPTIMIZATION_CONFIG` (0.8 nominal + 0.2 + 0.2); another value replaces that sum as a whole
  (no safety added on top).  The only hard bound is technical: >= 2 pixels of the project grid (the odd raster
  kernel `ceil(w / mpp)` must reach 3 px, else it erodes nothing and the rule silently switches off) - 0.39 mm at
  scale 2, 0.78 mm at scale 1, 0.20 mm at scale 4.  Lower values only add warnings (fragile, below two 0.42 mm
  lines, openings may close, below the nozzle).
- Grid rounding is shown, not hidden: the panel shows the widths the raster tests actually apply on the
  project grid (`geometry_thresholds.tested`): the width audit and the narrow-opening count use an odd kernel of
  `ceil(w / mpp)` px; widening keeps its earlier `round(w / mpp) | 1` px disk, shown separately when it differs
  (at the default 0.8 mm on the 225 mm grids, scales 1-4, both are equal).  Example: 0.3 mm at scale 4 is
  tested as 0.488 mm, the same as 0.4 mm.
- Nozzle limit, documented: a cutout width below the 0.4 mm nozzle is applied as set by the narrow-opening
  count, widening, intake notes and the Simplify-tips fallback.  The ONLY check that enforces the nozzle is the
  printer geometry check (`printkit.PrintProcess`, which requires `min_opening_mm >= nozzle_diameter_mm`):
  `project_process` then uses the nozzle as its min opening and says so in its `source`, and the inspector's
  "no issues" line shows the project cutout width next to the printer value.  Below the nozzle is a separate
  warning, never a block.
- Propagation: project record `proposal_settings.material_width_mm / cutout_width_mm` (absent = default, so old
  records read as defaults) -> `PlanningConfig` -> `RevealConfig.material_width_mm` (planner kernel; it is in
  `physics_key`) and `IntakeConfig` (structural-width measurement, detail notes) -> the planned `SheetStack.thresholds`,
  saved in `sheet_stack.json` as `physical_thresholds` only when not default (default manifests and planning
  reports are byte-for-byte as before) and carried through edits and widening.  From the stack: `validate_stack`
  (raster width audit, vector checks, narrow-opening diagnostic; cache key), widening (narrow openings widened,
  structure and thin guards), the issue inspector (width findings, "no issues" thresholds) and the project's
  default geometry check (`project_process`: min opening = the cutout width, not below the 0.4 mm nozzle, since
  narrower gaps are UNSUPPORTED for that printer anyway).
- Staleness: the thresholds a proposal was planned with are its `planning_config`; when the project's values differ,
  the state shows `thresholds.stale`, and starting a review, accepting the plan and building a kit are refused with
  the planned and current values.  "Plan again with these limits" runs `artwork_replan`, which now also accepts a
  change of limits alone and plans the artwork the sheets show (recolors, fits and their log kept).  Restoring an
  accepted plan restores the limits it was planned with (they are part of `proposal_settings`).
- Unchanged: connectivity (one 4-connected part reaching the perimeter), the nub tolerance, the adaptive cell
  refinement sizes (`REFINEMENT_ROUNDS`, D-V3-057), the printer-process thresholds of an explicitly chosen process
  in the printability estimate and kit (`PrintProcess.min_opening_mm`, `min_positive_feature_mm`).
- OBSERVED_IN_FILE (tests/test_physical_thresholds.py): a 1.17 mm white ring and spoke cannot be the front sheet at
  1.2 mm and is at 0.8 mm (both PASS); a disk on a 1.17 mm neck is an orphan core at 1.2 mm and passes at 0.8 mm;
  a 0.59 mm slot counts as a narrow opening and is widened at 0.8 mm, not at 0.5 mm (only its two square ends remain
  candidates).  Not user approved; not physically tested.
- OPEN_QUESTION: should the project cutout width also prefill the "Min opening" of the printer process in the
  printability estimate and kit dialog (today the process value is used there)?

## D-V3-059 - Optional display frame: slide-in shadow-box frame sized from the layers (2026-11-22)

- USER_REQUIRED (2026-11-22): an optional Frame Generator, styled after a user-supplied reference image (white
  frame, rounded outer corners, soft front edge, recessed window, wider bottom bezel with optional centred text):
  the layers slide in through the top, held by side guides, a bottom stop, a front retaining lip and no screws
  or glue; optional removable top cap; cavity from the real sheet size and the layers' real thicknesses; checks for
  fit, collisions, walls, manufacturability and the build volume; a 3D assembly view with a section/exploded
  inspection.  This is the user's decision on frames that D-V3-002 left open; frames stay optional and never gate
  a kit.  Artwork, sheets and the planner are not changed.
- DESIGN_CHOICE (`core/display_frame.py`): window = exactly the project's artwork area, whatever size and proportions
  the user set (e.g. 200 x 200 mm on a 225 mm sheet, 150 x 100 mm on 175 x 125 mm);
  cavity = shared outer sheet + side clearance (default 0.4 mm), depth = sum of `stack_height_mm` (rims included)
  + interlayer spacing x (n - 1) + depth clearance (default 0.6 mm); seven 1.4 mm layers -> 9.8 + 0.6 = 10.4 mm.
  The front lip is the front plate around the window (it hides the sheet's perimeter band minus the clearance);
  the back holds the sheets with a ledge (`back_lip_mm`, 45-degree chamfer) on the left, right and bottom; the
  cavity runs out through the top face (the insertion opening).  A larger requested depth thickens the back, not
  the cavity.  Defaults: automatic bezels (see the correction below), corner radius 6 mm, front plate 4 mm, front
  bevel 2.5 mm, window bevel 2 mm, back 3.6 mm, minimum wall 1.6 mm, no text, no cap.
- DESIGN_CHOICE (manufacturability): the body prints on its front face; the outer front edge, the window bevel and
  the back ledges are 45-degree chamfers, so no supports and no bridges.  Rounded front edges would overhang at the
  bed, so the "soft" front edge is a chamfer; the vertical corners are rounded.  Engraved text prints without
  supports; embossed text faces the bed and is reported (WARN), not refused.  The cap prints on its flange.
- Checks (analytic plan, `plan_frame`): depth, side walls, bottom stop, top-corner wall (the opening meets the
  rounded corner: side wall - radius), bottom-corner wall, front lip, back ledge, lip overlap over the sheet edge
  and back-ledge overlap (with the sheet pushed to one side), insertion opening, flat front face, cap plug length /
  thickness / flange, text fit on the flat bezel, engraving depth, approximate letter stroke (WARN), build volume
  (also turned 90 degrees).  Any FAIL refuses the preview and the kit before anything is written.
- Checks (CAD, `export_frame`): each part exported as STEP + STL in print placement, reopened: one valid STEP solid,
  one watertight STL part, STL vs STEP volume within 0.5 %, on the bed, body size = frame size; collisions =
  boolean intersection volumes of the reopened STEP solids (moved back to frame coordinates) with every sheet's
  envelope in place, the swept insertion path of all sheets from above the top, and the cap with the frame and
  each sheet (tolerance 1e-3 mm3).  Section images from the reopened STL (frame and the kit's sheet STL).
- App: frame settings in the Print kit form ("Add a display frame"), sized live by `POST .../frame`; "Preview in 3D"
  (`POST .../frame/preview`, a job) writes `frame_preview/run_<n>` with the frame and the current sheets' STL
  (`export_stack`, STL only; reused while the reviewed stack is unchanged).  The 3D view is a small WebGL viewer in
  app.js (no library): the real STL files placed with the report's print -> frame matrices, drag/zoom, a half
  cut-away and a "slide the layers out" control along the insertion direction.  Kits built with the frame carry
  `frame/` (STEP, STL, report, section image), a guide section and checksums; the Bambu .3mf does not include it.
- OBSERVED_IN_FILE (tests/test_display_frame.py): sizing, validation, every failure kind, export and read-back,
  zero collisions, a deliberately wide or thick layer detected, embossed text one part, rigid transforms; the app
  flow through the HTTP server (plan, preview, kit zip contents, refusal); the browser flow (tests/e2e/drive_frame.mjs).
- Physical fit: NOT_VERIFIED.  Clearances and the minimum wall are assumptions until a print.
- Correction (2026-11-22, user): no LayerForge project size is universal; 200 x 200 mm was only the size of earlier
  projects.  Audit of the frame code, previews, exports, collision checks, guide and tests for project-specific
  sizes, and fixes:
  - OBSERVED: sizing already read the stack's own grid (outer sheet, artwork aperture, band, stack heights); no
    200 / 225 / 244 / 254 literal in the frame module, app, kit or guide.
  - INCORRECT ASSUMPTION (fixed): fixed default bezels (22 / 32 mm) were tuned to the 225 mm sheet.  The perimeter
    band scales with the sheet's long side (12.5 mm at 225 mm, 22.2 mm at 400 mm), so on large sheets the default
    left no side wall (FAIL), and on small ones the bezel was out of proportion.  `border_mm` / `bottom_border_mm`
    now default to automatic (None): side = max(0.11 x the window's shorter side, sheet band + side clearance +
    minimum wall + corner radius, flat-face minimum, band above the artwork + cap plug + clearance when the cap is
    on); bottom = max(side x 32/22, bottom band + wall + radius, text height + bevels + margins); rounded up to
    0.5 mm.  On a 225 mm sheet this gives exactly the earlier 22 / 32 mm (244 x 254 mm frame).  Typed values are
    used as typed; the plan reports `bezel_mm` (values, auto flags, structural minimum) and the UI shows the
    automatic value as the field's placeholder.
  - INCORRECT ASSUMPTION (fixed): section-image detail panels used fixed spans (x <= 32 mm for the side guide, the
    top 30 mm for the opening); they now follow the geometry (window edge + 8 mm, sheet top - 8 mm, window bottom
    + 8 mm).
  - UNVERIFIED ASSUMPTION (now checked): the collision check uses sheet envelopes, and the exported sheet STLs were
    placed assuming their CAD spans 0..width x 0..height of the outer sheet (true per `cad.physical_outline`).  Each
    placed sheet STL is now checked to lie inside its envelope (`sheet_containment`, 0.01 mm; outside = FRAME_INVALID).
  - Wall checks (side, bottom, corners) accept a value equal to the limit within 1e-9 mm (float rounding), as the
    depth check did.
  - Tests no longer assume a project size: expectations come from the fixture's or the project's own stack.  New:
    real planner grids (120-400 mm square, 200 x 150, 150 x 250, 300 x 120, 160 x 320 mm), a non-square CAD export,
    and the HTTP flow on a real project at 200 mm square then resized to 200 x 150 mm (preview with the real sheet
    STLs, containment and collisions).  The browser driver reads the sizes from the page.
  - Outside the frame (reported, not changed): two UI texts say "12.5 mm" (the import note "the artwork fills the
    sheet minus a 12.5 mm border" and the rim tip "shared 12.5 mm perimeter band"); true only for 225 mm sheets.

- Addition (2026-11-22, user request): the display frame in the Bambu Studio project.  Replaces "the Bambu .3mf
  does not include it" above.  `bambu3mf.plan_project` adds the frame body and the optional top cap after the
  sheet plates, one object per plate (plates "frame", "frame top cap"), from `frame/stl` exactly as exported
  (support-free print orientation: body on its front face, cap on its flange; translated only, never rotated),
  placed with the same `place_on_bed` keep-out logic, in the frame color as its own filament slot (reused if a
  sheet has the same color).  Sheet plates, their meshes, colors, slots and the project settings are unchanged
  (DESIGN_CHOICE: the cap gets its own plate, so every plate keeps exactly one object and the existing
  reopen and Bambu Studio slice checks apply unchanged; it can be moved onto the frame plate in Bambu Studio).
  A frame part that does not fit the printable area (keep-out zones and clearance excluded), is too tall, or a
  frame that is not FRAME_VALID: the frame is left out, the reason is in `bambu_3mf.frame.problems`,
  `not_included.frame_in_3mf`, the guide and the kit's Files section, and the sheets' project is still written.
  OBSERVED: the 225 mm sheet's frame (about 244 x 254 mm) fits no 256 mm Bambu bed with its keep-out corner
  (only the H2S); a 180-200 mm sheet's frame fits.  Assembly view: frame parts are placed beside the stack as
  printed, not posed around the sheets.

## D-V3-060 - UX simplification, stage 1: the Export / Print kit screen (2026-11-22)

User-approved audit (priorities 1-3, decisions A-E); this stage changes the Export screen only.  UI only: exports,
validation, geometry and file contents are unchanged (same endpoints, same kit files).

- One place per action.  The hero has the only "Download print kit (.zip)" (primary), the only Bambu Studio file
  ("Bambu Studio project (.3mf)", a download: nothing launches Bambu Studio, so it is not called "Open in"), the
  only "Assembly guide" and "Open folder".  Removed duplicates, verified identical before removal: "Whole kit (.zip)"
  (same `zip_url`), "Download .3mf" (same `bambu.url`), "PRINT_AND_STACK_GUIDE.md" (same `guide_url`).
- One row of checks replaces the three status cards and the repeated warnings: files verified, printability
  estimate (opens Checks & reports), physical print not verified.  Problems not said there stay as warning lines
  (file problems, Bambu project not written / check failed / not checked, frame left out of the .3mf).
- Sections: "Layers & files" merges the old Files and Assembly tables (one row per layer with color, height, rim,
  stack position, filament, STL/STEP) and adds the frame parts' STL/STEP rows (before: only inside Display frame);
  the Bambu plates fold below it.  "Assembly views" (images), "Display frame" (3D view, section views; no second file
  list or physical badge), "Checks & reports" (validation, the kit's printability findings and maps, print_kit.json,
  checksums, process values, not-included notes; replaces Validation & Printability and Technical details).
- Build form: on top while a kit is needed (none, out of date, problems; Build is the primary action and the old
  kit's zip is not); otherwise folded below the kit as "Build a new print kit" (replaces "+ New Print Kit").
- Decision C: one "Printer" choice in the build form.  A Bambu printer turns its Bambu Studio project on by default
  and is the bed for the kit's printability estimate, the frame's build-volume check and the .3mf (bed fields
  read-only in Printer settings); "Other printer" uses the bed typed in Printer settings.  Nothing is preselected
  from installed software; the last choice is remembered in this browser only (localStorage).
- Decision E: earlier kits are compact rows (status, .zip, .3mf, Details); the details (sections, delete) open below
  the row.
- Planning limits vs printer estimate: the process fields are named "Narrowest printable gap" / "Thinnest printable
  wall" (were "Min opening" / "Min material width", the planner's limit's name); a tip says they only feed the estimate.
- Labels in sentence case on this screen ("Print kit ready", "Download print kit (.zip)", "Open folder").

## D-V3-061 - UX simplification, stage 2: Review layers (2026-11-23)

User-approved audit, decisions A and B applied to Review layers.  UI only: checks, estimates, edits, geometry and
files are unchanged (same endpoints).

- Decision A: printability lives in Review layers -> Issues (and in the kit's Checks & reports).  A "Printability"
  line at the top of Issues shows the saved estimate (status, process, time) or, without one, that the locations are
  measured on these layers; "Check printability" / "Check again" runs the same estimate for the printer chosen on
  Export (its bed; "change printer" opens the Export build form); the estimate's layer maps fold below; "Try another
  sheet size" when there are risks.  The separate Printability page, its stepper step and "Printability ->" are gone;
  an old `#/<project>/printability` link opens Review layers with Issues open.
- Decision B on this screen: the status strip shows only for a warning or blocker (the review bar says Valid).
- Review bar: no repeated "N layers · X mm stack · cutouts auto-widened" (the Layers panel and Cutout widening say
  it); the undo is always "Undo last edit" with a tooltip naming the edit.  Verified distinct before keeping both: the
  Cutout widening panel's "Undo widening" equals it only while the widening is the last edit, and otherwise reverts
  past later edits (with a confirmation).
- Issues: type / severity / status filters only when they can narrow the list (more than one type, severity or
  status among the shown issues, or a filter already set); the previous / next arrows only with more than one issue.
- "Verify save/reload" (Edit history, Artwork editor) moved under Technical details; the layer inspector's
  "Details" is "Technical details".
- Artwork editor: one "Plan sheets from this artwork" (the callout's) instead of two in the same panel; "Save
  changes" / "Discard changes" in sentence case.
- Accuracy: the Validation hint and per-layer table, and the Cutout widening texts, show the project's own minimum
  widths (D-V3-058) instead of fixed 1.2 / 0.8 mm; user texts say "layer" for the physical sheets.

## D-V3-062 - UX simplification, stage 3: Plan (2026-11-23)

User-approved audit, decisions B, C and D applied to Plan.  UI only (same endpoints and planning).

- Decision B complete: the status strip shows on any screen only for a warning or blocker.
- Decision D: Planning limits, Physical size, Color cleanup, Details changed by intake, Accepted plan and Previews
  form one compact "More options" list below the plan, folded while the plan is valid; each keeps its own rule for
  opening itself when a problem concerns it (limits changed, failed plan, unapplied choices).  Upscale & Retry exists
  only after a failed plan and stays above the list.  Accepted plan is folded by default (open after a recovery); the
  review bar keeps "Accept this plan".
- Decision C: Physical size checks other sizes with the printer chosen on Export (its bed and keep-out zones); its own
  "Usable area of" list and printer/process form are gone ("change printer" opens the Export choice).
- Planning limits vs printer: "Physical limits" is "Planning limits" (minimum material / minimum cutout), with a tip
  that the printer's values are in the Export printer settings.
- Removed the "compare or switch candidates" link that opened the Compare candidates section right below it.
- Details changed by intake, once locked by a review: a neutral count and smaller images.
- Plain words: "Planning the layers: ..." instead of "The L1 proposal is running ..."; "Plan layers" instead of
  "Run the proposal"; "layers" for the physical sheets in the plan summary, candidate table and stepper.
- Stale help fixed: after a resize, unsupported findings point to Edit artwork / another size and to Issues (Review has
  no layer-geometry tools and no Printability page any more).

## D-V3-063 - UX simplification, stage 4: Import (2026-11-23)

User-approved audit item 14; UI only (same import request and values).

- The sheet size, the one physical choice, is shown next to the project name with the border / artwork-size note
  under it; detail (grid scale), layer thickness, max colors and the minimum material / cutout widths are folded
  under "Advanced settings" (was "Settings", which also hid the sheet size).
- The minimum widths are named as on Plan ("Minimum material width", "Minimum cutout width") with one line saying
  they are the planner's limits, not printer settings; the slow-detail warning sits in the Detail option itself.
- One label for the import action: toggling "Edit artwork colors before planning" changed it to "Import and propose
  layers" while the page showed "Import and plan layers"; both now come from one function.

## D-V3-064 - 3MF-first print kits; layer STEP files on request, beside an immutable kit (2026-11-23)

User-approved after the export measurement (bear_face 225 mm scale 2: STEP write + reopen = 13.9 of 27.6 s, STEP
= 25 of 27 MB; the 3MF only uses the STL).

- A kit built in the app with a Bambu Studio project is 3MF-first: `build_print_kit(step=False)` writes and reopens
  every layer STL, runs every STL, artwork, front-view, preview, printability and frame check, and writes the 3MF
  from those STL files; the layer STEP files are not written.  The frame's STEP stays (its collision checks use the
  reopened STEP solids).  Kits without a Bambu project (and the CLI) still contain STEP (`step=True`, unchanged).
- Status is explicit: `status.cad` = every *exported* file reopened and verified; `status.step` = `IN_KIT` (STEP
  among them) or `ON_REQUEST` (STL only).  The app says "STL verified · STEP on request" / "STL + STEP verified".
- STEP on request (`core/step_export.py`, job `kit_step`, POST `.../kits/<k>/step`): made from the kit's saved
  layers (`stack/`) into `<project>/kit_exports/<kit id>/` with its own `step_export.json` and `checksums.sha256`.
  The kit folder is never written to (its checksums stay valid).  Before any STEP is written: the kit's checksums
  must verify, the recorded exporter (`cad_manifest.json` -> `exporter`: CadQuery, OCP, shapely, OpenCV, simplify
  and STL tolerances) must equal the current one (else refused: "build a new kit"), and each rebuilt layer must
  tessellate to the kit's verified STL byte for byte.  Each STEP is then reopened and checked as in a full kit (one
  valid solid, volume within 0.01 %).  Written to a private temporary folder and published by one rename; a lock per
  folder makes concurrent requests produce the files once; a failure leaves nothing.  Verified files are reused.
  OBSERVED: the STEP bodies equal those of a full kit built from the same stack.
- Downloads: the 3MF at once; "STL + STEP" and "Complete print kit" need the STEP files: the app runs the job when
  that format is chosen (opening the menu makes nothing) and then starts the download; the zips refuse (400) until
  they exist.  In the zips the STEP files are `cad/step/` with their own manifest and checksums; the kit's own files
  keep the kit's checksums.  Deleting a kit deletes its STEP export first (the kit stays if that fails).

## D-V3-065 - Project display name (inline rename) (2026-11-23)

User request.  The project's `name` stays its id: folder, URLs, files, plans, print kits and export file names
(the 3MF is still named after it).  The name shown is editable metadata in its own file `<project>/display.json`
(`{"display_name", "updated_utc"}`), written atomically by the existing JSON writer; a separate file so a job that
rewrites `project.json` can never overwrite a rename made meanwhile.  POST `/api/projects/<p>/display-name`
trims the value, collapses inner whitespace, refuses empty / whitespace-only names, names over 120 characters and
control characters (400, nothing written).  `state.display_name` and the project list carry it (the id when never
renamed).  UI: pencil next to the title -> field pre-filled and selected; Enter or the check saves, Escape or X
cancels; a refusal or a failed save shows a small error beside the field and keeps it open.  The title, project
selector, project list, delete confirmation and leave-with-unsaved-changes prompt show the display name.
- Addition (2026-11-23, user request): new exports use the display name.  A kit's Bambu Studio project is named when
  the kit is built: kits built after a rename get `<display name>_<printer>.3mf`, earlier kits keep their files.
  Zips are made when downloaded, so their file name and top folder follow the current display name for every kit
  (`<display name>_<kit id>[_stl_step].zip`).  The display name is made safe for file names with the 3MF writer's
  `safe_file_stem` (characters Windows refuses become "_"; the id when nothing usable is left).  The download header
  carries an ASCII `filename` and the exact UTF-8 name in `filename*` (RFC 6266), so names in any language work.
  Folders, URLs and the files inside kits are unchanged.

## D-V3-066 - Import of an open project: replace the image or change the settings (2026-11-23)

User-approved (history: current behavior; incompatible artwork edits: drop after explicit confirmation; rectangular
projects: width and height in Import).  No new screen: the stepper's Import step opens the usual Import form for the
open project, pre-filled with its settings in use (size incl. resize, detail incl. upscale, thickness, max colors,
minimum widths) and its current image; a new image can be dropped in, or only settings changed.

- Server: POST `/api/projects/<p>/reimport/check` (what changes, what is kept / lost) and POST `.../reimport` (job,
  stoppable; raw image or empty body; settings in the query, empty values kept so an empty height makes the sheet
  square).  It runs the normal intake and planner into `proposal.next` and swaps it in only when finished (the
  re-plans' mechanism); a failure or a stop changes nothing and removes a newly written image file.
  "Edit artwork colors before planning" is honored (`plan=0`: intake only, no planner).
- Artwork edits are planned again pixel for pixel when the change keeps their pixels (thickness, minimum widths, a
  sheet size with the same proportions); otherwise (new image, detail, max colors, proportions) they are dropped.
  They are never replayed on a replacement image.  Losing artwork edits, the user's layer edits (not the automatic
  widening), saved reviews of other candidates, intake detail choices, or a plan that is not the accepted plan needs
  `confirm=1`; the UI shows what is kept and lost before applying.
- A replacement image is written beside the earlier ones in `source/` (never overwritten); `project.json` points to
  the current one.  Square projects get one size field and stay square; rectangular projects get width and height
  and stay rectangular unless changed.
- Accepted plan: it now records its source entry; restoring after a replacement points the project back to that
  image (found in `source/` and checked by sha256; older accepted plans are found by hash), under the existing
  restore journal.  The plan fingerprint is unchanged (no old accepted plan becomes "not accepted").
- Print kits are kept.  A kit built after this change records its image; a kit from an earlier image is shown as
  "Kit from a previous image" (older kits only as out of date: their image is not recorded).


## D-V3-067 - Artwork editor: resize a selected region (2026-11-26)

- DESIGN_CHOICE: new artwork edit `scale_region` {at_px, box_px?, size_px [rows, cols], fill?}, beside
  `move_region`, in the same working session (Undo / Redo / Save / replay).  Only `core/artwork.py`, the Move
  selection response (`outline`, `outline_fill`) and the Artwork editor UI changed; planner and export untouched.
- The region (the 4-connected component Select / Move use, optionally limited by the box) is resized together with
  what it encloses (its holes, e.g. a highlight in a pupil): resizing only the outline would leave a misplaced hole.
- Whole pixels around the centre of its box: new box top/left = old + floor((old size - new size) / 2); every new
  pixel copies the source pixel under its centre, (2i + 1) * old // (2 * new), integers only.  No new color, no
  blending; the browser preview uses the same arithmetic (checked pixel by pixel in a real browser).
- Growing: the region is painted over its neighbours (predictable); neighbours it splits are reported.  Shrinking:
  the part of its old place it no longer covers takes the one color around its outline; with several colors (or
  the frame) around it the user chooses (never guessed).  No fill is needed when the new place covers the old one.
- Refused: a size at which the region breaks into pieces (4-connected), leaves the artwork, covers the frame
  padding, or equals the old size.
- UI: Move tool handles (corners keep proportions; Shift or "Keep proportions" off for free resize, then edge
  handles too), a compact % field (W / H when free), a pending preview with Apply / Cancel (Enter / Esc); nothing
  changes until Apply.


## D-V3-068 - Thin material: the perimeter band is material; parts classified by how they attach (2026-11-27)

- OBSERVED (project_4 issue #42; all 7 workspace projects): every thin-material finding of the FDM geometry
  check (32: 8 in project_4, 24 in project) was the point of hidden material attached to the band's inner edge
  (a shallow ramp where an image region meets the artwork edge).  The check measured `sheet minus band`, so the
  band edge became an artificial free edge; with the band kept none of them exists and no new part appears.
  The CAD validator (`validation.py`) already measured with the band.
- DESIGN_CHOICE (`printkit.thin_material_parts`): the opening at `min_positive_feature_mm` runs on the whole sheet
  (band included); parts inside the band are not features.  Each part is classified by the separate places where
  it joins the wide material (the opening): none - a thin loose piece; two or more - a narrow connection; one - a
  protrusion, or a short tip when its farthest point is no farther than the threshold width from where it is
  attached.  Pieces, connections and protrusions keep their width severities (UNSUPPORTED / RISK, INFO when
  hidden).  A short tip holds nothing up: INFO when visible ("may print rounded"), not reported when hidden
  (counted per sheet as `hidden_short_tips_not_reported`).  Thresholds and the w**2/2 area filter unchanged.
- Widening guards follow the same rule (`_ReportableThin` uses `thin_material_parts` and ignores tips;
  `_ThinGuard` counts the band as material), so widening is never refused for a thin part the check does not report.
- Attribution (`issue_review.attribute`): hidden thin material names its cause: the image when the area the layers
  in front show (plus band / frame) is itself narrower than the threshold there, else the planner (with that width).


## D-V3-069 - Subject tool (development mode): loose lasso + minimum cut along color regions (2026-11-28)

**Status:** ABANDONED and REMOVED (2026-11-28, D-V3-070): selection quality insufficient.  Was implemented in
development mode only and never committed, used by the planner or export.  The record below is kept as history.

- DESIGN_CHOICE (`core/subject_select.py`, weights unchanged from the measured prototype): 4-neighbour pixel pairs;
  a pair split by the selection costs K = 400 when both pixels have the same color, 1 when they differ; a free
  pixel left out costs LAM = 1.  Fixed subject: regions >= 95 % inside the lasso, added regions, add-click seeds.
  Fixed background: outside the lasso, frame padding, the project's confirmed subjects on this artwork, removed
  regions, and enclosed background-colored regions.  Ties go to the background.  No hole filling.
- DESIGN_CHOICE (enclosed background): a region >= 95 % inside the lasso whose color covers >= 25 % of the lasso
  line (the user draws the lasso through the background) is left out unless the user adds it (one click, or
  "Include" for all).  OBSERVED: right on oski, project_2, project_3, project_4 (none flagged); false positives
  on subject details that share the background color (chupa: pupils, black background; project: eyes in the
  dark outline color; US: the shirt in the background cream).  A first rule (colors of regions the line crosses
  that lie mostly outside) wrongly flagged subject colors on oski / project_2 and was replaced.
- OBSERVED (95 % rule): a region that is >= 95 % inside is fixed whole, including its up to 5 % outside the
  lasso (test: a torso 95.9 % inside is taken to the image edge); any separate region fully inside the lasso
  (a decoration) is fixed subject and needs a remove click.
- DESIGN_CHOICE (corrections): add on a region >= 95 % inside or outside the lasso adds the whole region; add on a
  region the lasso line cuts seeds its part inside the lasso connected to the click; remove takes out the whole
  region; a later click on the same region overrides an earlier one.
- DESIGN_CHOICE (computation): pieces (region x 8 px tile) -> coarse cut -> per-pixel band where the cut runs
  through one color (ring 3, grown while the cut touches the band edge).  The max-flow call is one function
  (`MaxFlow`, default SciPy Dinic; OR-Tools measured as a drop-in, not used).  Solved parts are memoized by
  content.  Server caches keyed by the artwork's pixel hash (region index shared with Move; one piece cache
  ~6 MB; 4 coarse graphs; memo <= 512 parts), released when the tool is closed or the project changes.
  Requests carry a counter; a request overtaken by a newer one is answered `stale` and dropped by the page.
- OBSERVED (exactness): identical to the per-pixel reference cut (same pixels, same cost) on 7 artworks x
  initial / add / remove / include-enclosed (24 cases) and on the synthetic tests.  UNVERIFIED_INFERENCE: not
  guaranteed in general - with transposed (wrong) lassos 3 of 20 cases differed (the reference took a background
  chunk through a narrow same-color neck for a 0.01-0.15 % lower cost; the coarse grid could not express it).
- Storage: `<project>/subjects/subjects.json` + `subject_<id>.png` (mask, lasso, clicks, artwork hash); a subject
  made on an earlier artwork is shown as such.  The artwork's pixels and files are never written.

## D-V3-070 - Subject selection abandoned: lasso + minimum cut and pretrained segmentation (MobileSAM) (2026-11-28)

**Status:** USER_REQUIRED decision (2026-11-28): both approaches abandoned for insufficient selection quality;
all code, endpoints, tests and experiments removed.  No alternative subject selection or hybrid printing workflow
is implemented; that waits for the user.

- OBSERVED (lasso + minimum cut, D-V3-069): exact and fast enough, but the color-region model could not tell
  subject details from background that shares their color (chupa pupils, project eyes, the US shirt in the
  background cream) without extra rules; the extra rules (95 % fixed subject, enclosed background colour) gave
  false positives and negatives.
- OBSERVED (pretrained local models, CPU / ONNX Runtime, scratch evaluation only, never in the project
  environment): U2Netp inaccurate (3.6-40 % wrong pixels vs judgment references); EdgeSAM inaccurate and
  non-commercial license; IS-Net Anime good on some artworks but inconsistent, ~1.5 GB RAM, not promptable;
  BiRefNet Lite not measured (stopped by the system for low memory).  MobileSAM (Apache-2.0, 45 MB) was the only
  promptable candidate: analysis ~1.2-1.5 s, 70-150 ms per click, ~+700 MB RAM; good on simple single characters
  but failed on shared-color subjects (US) and ambiguous regions (oski cloud).  A native-only MobileSAM test page
  (clicks, box, segment-everything) was built for the user's own evaluation outside the repository.
- Removed: `core/subject_select.py`; the Workspace subject methods and `subjects/` storage; the
  `/api/projects/<p>/subject/*` endpoints; the server's `dev` flag and `/api/info` "dev" field (only the Subject
  tool used them); the launcher's `LAYERFORGE_DEV` variable; the Subject tool, its lasso icon, overlay, card,
  pointer and keyboard handling in `app.js`; `tests/test_subject_select.py`, `tests/e2e/drive_subject.mjs`; the
  scratch experiments, downloaded models and their isolated ONNX Runtime / OR-Tools installs.  Kept: the
  development launcher (`--dev`, Restart), which predates the Subject tool; the optional `ortools` extra
  (`global-planner`), which belongs to the experimental global planner.  No project held subject data.

## D-V3-071 - Frame name in its own color (2026-12-05)

USER_REQUIRED: the name on the display frame was always the frame color; the user wants to choose its color.

- DESIGN_CHOICE: new frame setting `text_color` ("" = the frame color, unchanged behaviour).  When it differs
  from `color`, the letters and rules become their own CAD part `frame_text` in the body's print placement:
  engraved = an inlay exactly filling the engraving, flush with the front face (printed face down, so the
  colored letters are the first 0.6 mm on the bed); embossed = the raised letters, no longer fused to the body.
  The body stays one solid; `frame_text` is one solid per letter/rule.  STEP/STL are written and reopened like
  the other parts; the collision check adds name-vs-body (touching only, 0 mm3) and name-vs-each-sheet.
- DESIGN_CHOICE (3MF): `frame_text` is a second volume of the frame body's object on the same plate, with its
  own filament slot (no extra plate, no gluing).  The prime tower is turned off in such projects:
  OBSERVED with Bambu Studio CLI, the default tower position conflicts with the 196 x 204.5 mm frame on the
  256 mm P1S bed ("G-code conflicts detected"); with the tower off it loads and slices (frame plate: 2
  filaments, 3 filament changes).  Layer plates are single-filament, so the tower only ever affected the frame
  plate.  The frame plate needs an AMS or a manual filament change; color bleed without a tower is
  NOT_VERIFIED until printed.
- UI: a color picker beside the name field.

## D-V3-072 - Nearest palette color by CIEDE2000; flat shades missing from the palette are reported (2026-12-06)

OBSERVED_IN_FILE (a user's project, read-only; artwork not in the repository): Euclidean distance in OpenCV 8-bit
Lab weighs lightness 2.55 times more than hue.  57 one-to-13-pixel specks of an unrelated mauve appeared inside
brown/orange fur after snapping: anti-aliased cream/outline blends (#8A7966) that match the mauve's lightness
(|dL*| 4.4) but not its hue (|da*| 30).  The cleanup removed them, but the same error kept a drawn dark-green
sweater ribbing (#1F2715) as dark brown inside green, which no cleanup removes.  CIELAB dE76 and CIEDE2000 left
2 and 1 of the 121 speck pixels; blend-aware snapping (edge pixels take an end of their best two-color blend)
erased an iris ring and darkened fur strokes and was not pursued.

- DESIGN_CHOICE: the nearest palette color (``fullres_flatten.snap_to_palette`` and ``intake._nearest_palette``)
  is the CIEDE2000-nearest one on CIELAB rescaled from 8-bit Lab (L* = L8 x 100/255, a* = a8 - 128,
  b* = b8 - 128), computed once per distinct color (``nearest_palette_index``; identical to per pixel: 0 of
  1,048,576 assignments differ on the measured image).  Palette extraction, smoothing, majority filter, fragment
  merge, undrawn-boundary merge, every threshold and every reported distance stay in 8-bit Lab units unchanged.
- DESIGN_CHOICE: with CIEDE2000 the ribbing snaps to the sweater green and would vanish without a report: its
  color lies 5.2 units from the green-outline blend line, so ``color_not_in_palette`` took it for anti-aliasing.
  A flat piece (smoothed Sobel gradient < 40, the existing edge threshold, now ``EDGE_GRADIENT``) farther than
  ``flat_residual_delta`` (20) from every single palette color is reported too.  Such a piece (only found by this
  rule) is reported only: its default, and "adjust" to the color it already has, leave the target exactly as
  snapping made it; nothing is added to the palette without the user's choice.
- DESIGN_CHOICE: details of one kind whose original colors are closer than ``merge_delta`` (14, the threshold at
  which preserved details already share one new color) form a presentation group (``detail["group"]``).  The
  review shows one row per group with one choice for all its pieces and the pieces collapsed below with their own
  choices; decisions stay per detail id.
- Measured on the same image (read-only): intake target identical to the experimental CIEDE2000 run; 17 details
  in 5 groups (6 ribbing strokes, 8 fragments of dark-brown ear shading that stay visible, 3 as before).  Peak
  memory 399 MB (was 490 MB); intake time within the run-to-run spread of the unchanged code (21-35 s vs
  25-41 s, dominated by the unchanged blend-distance check).
- UNVERIFIED_INFERENCE: other images; whether the 8 shading fragments are useful reports or noise to the user.
- Saved detail decisions whose ids change with the new snapping (e.g. a removed piece's top-left moving by a few
  pixels) are refused on re-run with the existing "review the details again" error; the upscale/resize carry-over
  maps them by position as before.
