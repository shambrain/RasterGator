# Changelog

All notable changes to RasterGator are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`).

## [Unreleased]

Planned work is tracked as GitHub issues and summarised in [docs/PROGRESS.md](docs/PROGRESS.md#roadmap). Nothing is merged to `main` without passing the fallback + native test jobs on Windows and Linux.

## [1.4.0] - 2026-12-25

**Theme: AI Restoration Studio, pixel tools, workspace evolution and expanded export.**

### Added

- **AI Restoration Studio (`rastergator/studio_service.py`, new Studio rail tab):** seven explicit Auto Enhance v2 profiles — Natural Correction (legacy calibrated correction only), Photo Restore, Portrait Restore, Low-Light Recovery, Old Photo Repair, Product Cutout and Illustration Upscale. Each exposes a read-only diagnosis + stage plan, a non-mutating proxy preview and an apply operation that commits one reversible revision through persistent history. Stages are independently selectable, texture preservation stays locked on, face detail is opt-in/disabled without a face, and every stage records its real method. Legacy `/enhance/*` endpoints and the single `auto_enhance` layer remain compatible.
- **Background & transparency tools:** GrabCut subject matte plus opt-in BiRefNet Lite ONNX matte, real alpha state (`alpha` mask + `background` spec), transparent/solid/gradient/uploaded-image backgrounds with scale/offset, alpha-aware PNG/WebP rendering (JPEG/preview flattening over a chosen colour), alpha-aware preview loading and export. Background-removal/restore tests verify transparency in corners and subject opacity.
- **Cleanup and pixel tools:** explicit-selection object/text/watermark removal with exact outside-mask pixel preservation (Telea fallback or opt-in MI-GAN ONNX), Heal (Telea) and Clone Stamp brushes, texture-aware non-local-means denoise, classic Lanczos + restrained sharpening upscale with canvas update, local face detail fallback (contrast/sharpening inside detected faces; no face synthesis), approximate depth mask + depth-aware lens blur, and reviewable MSER text candidates. Preview calls never mutate the project.
- **Honest provenance:** API results and project `ai.last_restoration` / `auto_enhance` / `studio_last_plan` record `method`, `model_id`, `model_sha256`, `provider`, `synthesized` and `fallback_reason`. Classic fallbacks report `synthesized: false`; explicit neural requests without a verified installed model return 409/503 instead of silently pretending.
- **Opt-in Model Manager and runtime (`model_manifest.json`, `model_registry.py`, `model_runtime.py`, `jobs.py`):** versioned manifest with pinned HTTPS URLs, revisions, byte sizes, SHA-256, licence metadata and honest non-installable statuses. Installs stream into staging, verify size + SHA-256 and activate atomically under `data/models/<id>/`; install job supports progress, cancel, retry, verify, disable/enable, remove and session unload. Bounded `JobManager` worker pool exposes progress/status/timings. ONNX Runtime is lazily imported and sessions are cached LRU with provider preference DirectML → CUDA → CPU and CPU retry. Nothing is downloaded or loaded at startup.
- **Verified installable artifacts:** MI-GAN `migan_pipeline_v2.onnx` (HF `andraniksargsyan/migan` rev `406830d0fa60666da0071c342ad2fbc8f30c5c64`, 28,079,181 bytes, SHA-256 `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b`, MIT) and BiRefNet Lite `birefnet_lite.onnx` (HF `onnx-community/BiRefNet_lite-ONNX` rev `de15b22ba131738a16dff04aab8bdf8dc32e3ac1`, 224,005,088 bytes, SHA-256 `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333`, MIT). FFDNet, Real-ESRGAN variants, MediaPipe selfie/depth, GFPGAN, SAM 2 and PaddleOCR stay non-installable with honest statuses; CodeFormer, DFDNet and BRIA RMBG-2.0 stay restricted (never downloaded by default).
- **DirectML finding and measured local validation (Windows, AMD RX 6700 XT, `onnxruntime-directml 1.24.4`):** BiRefNet Lite's fused DML decoder graph exhausted adapter/shared memory under ORT graph optimisation (`0x8007000E`); the runtime uses unfused DML kernels (`ORT_DISABLE_ALL`) for BiRefNet on DML only, while CPU keeps full optimisation. Measured on a 768×512 test image: MI-GAN DML cold 641 ms / warm 203 ms, CPU 1,866 ms; BiRefNet DML cold 7.25 s / warm 1.17 s. Four opt-in real-model integration tests pass locally when `RASTERGATOR_REAL_MODEL_DIR` is set and are skipped otherwise.
- **Export expansion (`export_service.py`):** 7 presets (Web/Social 1600 px JPEG 82, Small Share 1024 px JPEG 78, High Quality JPEG 97 4:4:4, Print 98 4:4:4 + 300 DPI hint, Transparent PNG, Product Asset, Original), custom width/height/percent with aspect preservation, five resampling kernels, restrained sharpening, premultiplied-alpha resizing, alpha preserve/flatten with background colour, exact live estimate endpoint, per-kind metadata preserve/remove toggles (EXIF, IPTC, XMP, ICC for JPEG; EXIF for PNG/WebP), and EXIF Orientation normalization to 1 because pixels are stored upright. `POST /api/export/batch` renders frozen project snapshots in a cancellable job; files under `data/exports/batch_<id>/` are downloadable via `/api/exports/{batch_id}/{file}` with path traversal protection and deterministic media types. Export modal adds presets, resizing, metadata/alpha controls, size estimate and batch queue with progress, cancel, result links and retry-failed.
- **Four new themes:** Crimson Studio (dark), Old Master (light), Graphite Blue (dark) and Lagoon Calm (light), preserving the existing six themes. Every theme block includes the full semantic token set and automated contrast tests verify ≥ 4.5:1 for text/text-soft/muted on surfaces, text on background and primary ink on primary.
- **Workspace & onboarding:** inline compact first-launch task chooser (7 tasks + 10 templates, skippable, persisted, re-enable from Home/Preferences/Ctrl+K, existing Open/Demo buttons remain clickable), collapsible tools/inspector panels with persisted state and keyboard/pointer resizers, Studio panel with collapsible sections and model/runtime status, Model Manager modal (list, install progress, cancel, retry, verify, disable, remove, unload), and Preview modal for non-destructive results.
- **History integration:** editable state now captures `canvas`, `alpha`, `background`, `depth`, `studio_last_plan` and `ai`; dependency scanning covers alpha/depth masks and background image assets; v1.4 operations (`background_remove`, `object_remove`, `heal_clone`, `denoise`, `upscale`, `face_restore`, `depth_mask`, `depth_blur`, `auto_enhance_v2`, `studio_restore`) are recorded and restorable. v1.2 Auto Enhance and v1.3 history formats remain readable; original source assets are never modified.
- **Developer credit & About dialog (from main):** added light/dark-transparent Deveg logo assets and placed the credit in a dedicated on-demand **About RasterGator & credits** modal reached from Help or the command palette.

### Changed

- Version bumped to **1.4.0**; added `onnxruntime-directml` (Windows) / `onnxruntime` (other platforms) to runtime dependencies, with graceful degradation when the runtime is missing. `model_manifest.json` ships as package data.
- Export endpoint now supports presets, size/aspect/percent, resample, sharpen, metadata flags, alpha behaviour, background colour and DPI; legacy `?format=&quality=` calls still work. Batch download endpoint returns explicit `image/jpeg`/`image/png`/`image/webp` media types.
- Frontend preview requests use PNG for transparent-alpha projects; history operation labels include v1.4 operations; new Studio tab/keyboard `G` and palette commands for Studio, Model Manager and task chooser.
- README, CHANGELOG, PROGRESS, ARCHITECTURE, AUTO_ENHANCE_SPEC, AI_RESTORATION_RESEARCH, RESEARCH, THIRD_PARTY_NOTICES and CI boot assertion updated for v1.4.0 (10 themes).

### Fixed

- Model registry public entries no longer fail for non-installable manifest entries without filenames; local absolute paths are not exposed in model JSON.
- State restoration drops stale `ai`, `studio_last_plan`, `alpha`, `background`, `depth` and `auto_enhance` metadata when restoring to a revision that predates them.
- Export JSON metadata handling normalizes EXIF orientation; source EXIF is also injected into PNG/WebP when preserved.
- Alpha-aware mobile layout no longer inherits desktop workspace grid columns (responsive 390 px tests pass with no horizontal overflow).

### Tests / verification

- Backend fallback: **141 passed, 33 skipped**; native C++ core: **169 passed, 5 skipped**; Playwright E2E: **11 passed** (8 existing + 3 new v1.4 desktop/mobile flows); opt-in real-model tests: **4 passed locally** with the two pinned ONNX files (DML + CPU override; skipped in normal runs).
- New suites: `tests/test_v14_models.py`, `tests/test_v14_models_api.py`, `tests/test_v14_studio_api.py`, `tests/test_v14_export.py`, `tests/test_v14_real_models.py`.
- Deferred explicitly: FFDNet/Real-ESRGAN/GFPGAN/SAM 2/PaddleOCR/MediaPipe adapters, generative face restoration, neural super-resolution, RAW/16-bit/HDR/wide-gamut export, persistent cross-restart batch queues, and any universal "retouch everything" auto-stack.

## [1.3.0] - 2026-12-19

**Theme: persistent revision history, named snapshots and project recovery (issue #3).**

### Added

- **Persistent history engine (`rastergator/history.py`)** - immutable compressed editable-state snapshots in `data/projects/<id>/history/revisions/*.json.gz`, versioned manifest `history/index.json` (+ `.bak`), per-project `snapshots/index.json`, transaction journal `pending/*.json`, and a storage-only `_history` marker in `project.json`. Canonical SHA-256 state hash + gzip SHA-256 checksum; gzip uses fixed `mtime=0` for deterministic bytes. Excludes rendered images, zoom/pan/cursor/modal state and temporary detections; never modifies original assets/masks.
- **Crash-safe transactions & recovery** - per-project lock; snapshot validation → journal → atomic project save with head marker → atomic index replace → journal cleanup. Startup (`create_app`) and read-time recovery handle every journal boundary idempotently: committed project/index roll-forward, uncommitted snapshot cleanup, temp cleanup, stale journal removal, corrupt index rebuild from snapshots, corrupt single-revision isolation, and degraded diagnostics that never prevent opening/exporting the project.
- **Revision capture for every mutation** - all project routes (PUT edits, Auto Enhance apply/remove/re-analyse, WB picker, auto/brush masks, retouch, sky builtin/upload, reference, overlay, project import) commit revisions through `HistoryManager`. PUT supports `operation`, `label`, `operation_id`, `finalize` and `expected_head_revision_id` (or headers); repeated autosaves within an operation coalesce into one active revision, finalization closes it, unknown operation strings are preserved, and repeated identical states are deduplicated.
- **History and snapshot API** (`rastergator/models.py`, `rastergator/app.py`) - `GET /api/projects/{pid}/history?limit&offset`, `GET .../history/{revision_id}`, `POST .../history/{revision_id}/restore`, `GET/POST .../snapshots`, `PATCH/DELETE .../snapshots/{snapshot_id}`, `POST .../snapshots/{snapshot_id}/restore`. Strict IDs, Pydantic request/response models, structured 404/409/422 errors (`stale_head`, `revision_unavailable`, `missing_dependencies`, `history_quota`, `unsupported_history_schema`). Restores are new revisions (`revision_restore`/`snapshot_restore`) retaining all newer history; restoring the current state is a harmless no-op.
- **Pre-restore validation** - snapshot checksum/state hash, schema version, asset existence/decoding, mask decode, unique/non-empty layer invariants and a render smoke test; missing retouched base assets or masks are reported without mutating the project.
- **Named snapshots** - pointers to immutable revisions (no image copies); unique internal IDs, trimmed 1-80 char names with control-character sanitisation, duplicate names allowed, rename metadata-only, delete pointer-only and repeated deletion harmless, max 100 snapshots (configurable), pinned revisions protected from retention.
- **Retention, compaction and quotas** - keep latest 100 unpinned revisions, preserve snapshot-pinned revisions, 50 MiB per-project revision-data budget, never delete head/pinned/pending dependencies, never silently delete snapshots, report over-budget state; compaction is journalled and removes only revision snapshot files (assets/masks untouched). Env overrides: `RASTERGATOR_HISTORY_MAX_REVISIONS`, `RASTERGATOR_HISTORY_MAX_SNAPSHOTS`, `RASTERGATOR_HISTORY_BUDGET_BYTES`.
- **History UI** - right-inspector History card (head, snapshot count, usage); modal with paginated newest-first revision timeline, read-only revision detail inspection before explicit restore, named snapshots section, accessible create/rename form dialog, explicit restore/delete confirmations, storage/retention meter, recovery warnings, legacy migration indicator, focus trap/restoration, Escape dismissal, ARIA labels, reduced-motion compatibility and 390 px mobile layout. `Ctrl+K` commands: **Open Revision History**, **Create Named Snapshot**, **Restore Previous Revision**.
- **Undo/redo + autosave integration** - persistent timeline complements the existing 45-step in-memory undo/redo. Restore pushes the pre-restore state onto the in-memory stack so Undo recovers it and Redo reapplies it; every persisted undo/redo/restore is a revision. Slider drags group autosaves under one operation; `flushSync()` finalizes and drains pending saves before history/restore/snapshot actions and failed saves block them. All project mutations send an expected-head precondition; stale tabs receive `409 stale_head` instead of overwriting newer work.
- **Migration** - API-created projects get an `import` baseline; existing v1.0-v1.2 projects without `history/` get exactly one `history_started` baseline labelled "History started" preserving Auto Enhance metadata, masks, transforms and original source bytes. Migration is idempotent and never fabricates prior edits.
- **Tests** - `tests/test_history.py` (22) and `tests/test_history_api.py` (11) covering deterministic hashing/compression, dedupe, grouping, A→B→C→restore→D semantics, stale-head 409, missing mask/retouch dependencies, corrupt index rebuild, single-revision corruption isolation, failure injection at journal/save/index/cleanup boundaries, orphan cleanup, retention/pins/quota overrun, migration, snapshot validation/CRUD, all server mutation categories, restart persistence and interrupted-index recovery on a new app instance. Playwright adds a desktop+mobile full scenario including backend restart recovery. `scripts/benchmark_history.py` measures latency, memory and disk growth.

### Fixed (review hardening)

- **Coalesced recovery:** a pending coalesced snapshot whose project marker committed now replaces the older metadata for the same revision ID during recovery, clearing the journal and exposing the latest editable state instead of repeating the guard failure.
- **Quota cleanup:** quota-overrun rejections remove staged/new snapshot files before raising, so repeated retries do not leave orphan disk usage.
- **Uncommitted snapshot isolation:** rebuilding a corrupt manifest follows the committed head chain, pinned snapshot pointers and backup manifest references, ignoring uncommitted `.json.gz` files written before a crash.
- **Project-name normalization:** revision state uses the same `ProjectStore` name sanitization before hashing/capture, so project renames containing `/`, `:`, etc. keep `project.json`, the history marker and snapshots consistent.
- **Malformed manifest rebuild:** structurally malformed history indexes (valid JSON with bad entries/head) are rebuilt from immutable snapshots instead of being misclassified as future schemas; future schema indexes still fail safely without being overwritten.
- **Finalization survives rebuilds:** a no-op `finalize:true` save closes the active group in the manifest, and rebuilding a lost manifest from snapshots treats reconstructed groups as finalized (logging a diagnostic) so completed edits never reappear as in-progress or coalescible.
- **Missing manifest with surviving history:** if `index.json` is missing but revision snapshots, backup manifests or named-snapshot pointers exist, `ensure_initialized()` rebuilds the existing timeline instead of creating a misleading `History started` baseline; surviving snapshots remain restorable.
- **Unreadable snapshot pins fail safe:** a future-schema `snapshots/index.json` propagates `HistorySchemaError` through pin discovery so commits/compaction are refused instead of treating pinned revisions as unpinned and pruning them.
- **Snapshot-index backup fallback:** structural corruption of `snapshots/index.json` falls back to its valid backup and repairs the primary, preserving pinned revisions across compaction; malformed individual snapshot records are still rejected/salvaged without poisoning good records.

### Changed

- Version bumped to **1.3.0**; `project.json` now carries the internal `_history` commit marker; `StateUpdate` accepts optional history metadata while remaining backward-compatible with older API clients.
- `ProjectStore.save()` uses a unique temporary filename, fsync where supported and atomic replace; application mutations are committed through `HistoryManager` rather than direct saves.
- History and named snapshots persist independently of browser memory/reload; in-memory undo stack still resets on reload while the revision timeline and snapshots remain. Multi-tab overwrite protection via expected-head 409.
- **Server-action ordering:** all server-backed UI actions (Auto Enhance, WB picker, auto/brush masks, retouch, sky builtin/upload, reference, overlay) flush/finalize pending autosaves and update the expected history head before mutating, preventing stale-head 409s after rapid undo/redo; failed pending saves block the action. Legacy/future history schema failures remain history-only diagnostics so the current project still opens/exports and the future index is never overwritten.
- Documentation: added `docs/HISTORY_FORMAT.md` implementation sections; updated README, ARCHITECTURE, PROGRESS and AUTO_ENHANCE_SPEC.

### Measured performance (Windows host, Python 3.11 fallback, `scripts/benchmark_history.py`, 800x600 project with 5 layers, 3 masks, Auto Enhance metadata, 15 commits)

| Operation | Measured |
|---|---:|
| Revision capture (incl. atomic save + thumbnail) | median 79.7 ms (min 72.8, max 89.9) |
| Snapshot compression/hash envelope | median 0.12 ms (max 0.25) |
| History list (17 revisions, limit 50) | median 3.3 ms (max 7.7) |
| Named snapshot create | median 9.0 ms |
| Snapshot restore | median 49.4 ms (max 126.3) |
| Startup recovery scan | 2.2 ms |
| History disk growth / commit | ~1.0 KB (15,014 bytes over 15 commits) |
| Memory to list 200 revisions | 42.7 KB current / 67.7 KB peak traced |

### Verification

- Pure-Python fallback: **113 passed, 29 skipped**; native MSVC: **141 passed, 1 skipped**; Playwright: **8 passed** (desktop + mobile persistent-history scenario including backend restart and existing v1.2 flows). CI on Ubuntu + Windows is recorded on the v1.3 pull request.

## [1.2.0] — 2026-12-19

**Theme: calibrated image quality — Auto Enhance, photo-fidelity corpus, photographic scopes.**

### Added

- **One-click Auto Enhance (issue #8)** — deterministic, non-generative calibrated starting edit:
  - `rastergator/engine/auto_enhance.py` (engine `1.0.0`): pure `analyze_source()`, `build_enhancement_plan()`, `apply_enhancement_plan()`; 28-feature-vector report (luminance, per-channel clipping/percentiles, colour/hue profile, soft scene cues, neutral-surface evidence, regions, detail/noise, source-space metadata, warnings); 18 explicit audit decisions (17 sliders + linear tone curve) with reason, confidence, status (`applied`/`abstained`/`neutral`) and protection;
  - confidence-gated white balance from bright unclipped consistent neutral candidates (excludes skin/wood, foliage, strong sky, saturated objects, neon and clipped pixels); inverse log-ratio temperature/tint solver; abstains on mixed lighting, weak evidence, monochrome, neon, snow/deliberate mood without reliable neutral evidence; grey-world is not used;
  - scene-aware lift-only exposure (night/low-key/backlit/high-key/snow/outdoor/flat targets) with existing-clip guard and per-channel 99.5th-percentile highlight-headroom cap; bounded highlight/shadow/contrast/point refinements;
  - automatic clarity, dehaze, sharpening, noise reduction, grain, fade and vignette are always **0**; restrained vibrance/saturation with skin, high-key, fog and backlit caps; Natural/Balanced/Vivid intent; Amount 0–100% scales every adjustment toward neutral (0 = exact identity);
  - skin/face protection via face + skin candidates and a conservative no-face fallback (profile and macro close-up gates, sky/centre/subject support); implemented as global caps/abstention with no hard regional masks, independent region histograms, face redraw or smoothing;
  - deterministic GrabCut seeding in `engine/masks.py` for repeatable masks.
- **Project integration + API** — `rastergator/enhance_service.py` (analysis LRU cache keyed only by source hash + engine version + options, immutable `source.png` SHA-256, layer/metadata lifecycle, neutral picker):
  - `POST /api/projects/{pid}/enhance/analyze` — versioned report + validated plan, never mutates the project; explicit `EnhanceAnalyzeResponse`/`AutoEnhancePlan`/`AutoEnhanceDecision` Pydantic schemas;
  - `POST /api/projects/{pid}/enhance/apply` — validates `source_hash`/`engine_version`/`analysis_id` (409 stale codes), atomically inserts/replaces one fixed-id `auto_enhance` adjustment layer at index 1 and versioned `project.auto_enhance` metadata; idempotent (`changed:false` when current); preserves Base Grade and all user layers;
  - `DELETE /api/projects/{pid}/enhance` — removes only the auto layer + metadata, idempotent;
  - `POST /api/projects/{pid}/enhance/wb-pick` — samples the current render at normalized x/y, validates neutral suitability, returns/apply an incremental temperature/tint correction to the Auto Enhance or base adjustment layer;
  - `PUT` metadata reconciliation (omitted keeps + tracks `manual_edited`; layer removed or explicit `auto_enhance: null` clears; missing layer drops metadata); explicit `AutoEnhancePreferences` validation (texture preservation mandatory; unknown keys rejected).
- **Frontend Auto Enhance workflow** — visible top-bar **Auto Enhance** button; status card in the right inspector and inline in Adjust with Amount slider, intent segmented control, Preserve scene mood, Protect faces & skin, locked Preserve texture & detail, Re-analyse, Pick neutral, Show analysis, Remove; analysis modal with scene cues, region/neutral confidence, protections, abstentions and all 18 decisions; Preferences popover + palette toggle for **Auto-enhance newly opened photos** (ON by default in localStorage); one-time import auto-run with one undo snapshot, stale guards, rollback on failure and an error toast with **Retry**; stage neutral picker with crosshair/hint; palette commands; undo/redo snapshots now include Auto Enhance metadata and persist it synchronously.
- **Photographic-fidelity corpus + quality gates (issue #9)** — `tests/fixtures/photo_quality/` with 28 CC0 fixtures (22 deterministic procedural scenes + 6 real Wikimedia Commons CC0 photographs at ≤960 px), `manifest.json` with purpose, provenance, source page, author, licence and SHA-256; `scripts/make_quality_fixtures.py` generator/checker; `scripts/evaluate_quality_corpus.py` baseline metrics/report/review sheets; `tests/test_auto_enhance_quality.py`; measured thresholds and results in [docs/IMAGE_QUALITY_BENCHMARKS.md](docs/IMAGE_QUALITY_BENCHMARKS.md); machine-readable `docs/auto_enhance_baseline_v1.2.json`; human review artifacts in `docs/review/v1.2/` (28-fixture before/after sheets and native-pixel 100% crops).
- **Photographic scopes (issue #10)** — pure `engine/scopes.py` (Rec.709 luma waveform, RGB parade with shared scale, Cb/Cr vectorscope; normalised 0–1 deterministic grids; no universal skin-tone line); `GET /api/projects/{pid}/scopes` with explicit `ScopesResponse`, labelled sampling regions (`image`, `mask:<id>`, `mask:visible`, `auto:subject|sky|skin|faces`), source-space label `8-bit sRGB (IEC 61966-2-1)`, empty/unknown-region validation, render-hash cache with `X-RasterGator-Cache: hit/miss`; right-inspector Scopes card with Waveform / RGB parade / Vectorscope tabs, region select, summary footer, expand button and palette-accessible large modal for narrow screens; pixels never mutate.
- **Tests/tooling** — `tests/test_auto_enhance.py`, `tests/test_auto_enhance_api.py`, `tests/test_auto_enhance_quality.py`, `tests/test_scopes.py`; Playwright flows expanded from 3 to 6 (full Auto Enhance desktop/undo/amount/intent/picker/analysis/remove/preference-OFF flow, import failure + Retry, Scopes card/modal/regions/mobile). `scripts/benchmark_native.py` now profiles Auto Enhance analysis/plan/apply and scopes. No new heuristic kernels were ported to C++ (profile in benchmark doc); existing native apply/blend kernels serve the auto layer with Python fallback parity.

### Fixed (final PR review)

- **Scope masks follow project transforms:** `project_scopes()` now loads each stored mask in original coordinates, converts it to single-channel, applies the exact same crop, rotation and flips as the rendered image via `pipeline.apply_transform()`, and only then resizes to the scope-render dimensions and unions visible masks. Regional waveform/parade/vectorscope statistics, coverage and sample counts now match the transformed photo for crop, 90°/180°/270° rotation, horizontal/vertical flip and combined transforms.
- **Scope boolean/integer/float masks:** `compute_scopes()` treats boolean masks as direct selectors (`True` sampled), thresholds uint8/integer masks with the documented 0–255 `> 127` convention, validates float masks as finite `0.0..1.0` with `> 0.5` selection, returns deterministic empty-sample output, and raises clear `ValueError`s for invalid dimensions, dtypes or ranges. Equivalent bool/uint8/float masks select identical pixels.
- **Autosave/server-action race:** pending edits are drained before Auto Enhance apply/re-analyse, remove and neutral-picker requests (and failed pending saves block those actions) so server responses cannot overwrite unsaved local edits. Retry toasts stay bound to the original project, and the Auto Enhance card refreshes to Edited when its own sliders are changed manually.
- **Input/race hardening:** apply re-validates the immutable source hash after analysis; WB picker `layer_id` and scope `region` query lengths are bounded; corrupted mask files fail predictably (404) without project mutation and recover once detached.
- **Regression coverage:** transformed-mask, bool/float/invalid-mask, picker-coordinate, engine-version cache invalidation and corrupted-mask tests; Playwright transformed-mask scopes workflow, autosave-before-Auto-Enhance race, and preference-off reload persistence.

### Changed

- Version bumped to **1.2.0**; `/api/meta` now exposes `auto_enhance` defaults, intents, layer id and engine version; `Layer`/`StateUpdate` accept optional `auto_enhance`; PUT route reconciles metadata.
- Undo/redo always syncs to the server after restoring a snapshot (fixes persistence of undo after direct-server actions such as Auto Enhance apply/remove); sync payload includes `auto_enhance` metadata.
- Mobile top bar hides Focus and Prefs text buttons to keep room for Auto Enhance; Auto Enhance remains accessible in the toolbar, Adjust inline card and palette.

### Performance (12-thread Windows host, MSVC 19.52, 1600×1067 demo)

| Path | Python + NumPy/OpenCV | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` (Daylight) | 271.8 ms | 78.9 ms | 3.4× |
| `blend_layer` overlay + mask | 131.4 ms | 5.3 ms | 24.9× |
| Render 2 adjustment layers @1400 px | 492.5 ms | 122.0 ms | 4.0× |
| Render 2 adjustment layers full-res | 605.8 ms | 195.3 ms | 3.1× |
| Auto Enhance apply plan (full-res) | 177.4 ms | 51.3 ms | 3.5× |
| Auto Enhance analyze (→1024 proxy, cached) | 261.3 ms | — | — |
| Scopes waveform+parade+vectorscope @720 | 49.1 ms | — | — |

### Notes

- Auto Enhance is calibrated for 8-bit sRGB working sources; JPEG white balance is baked into pixels and RAW/HDR/ICC/wide-gamut accuracy remains issue #6.
- Quality thresholds were written from the measured v1.2 baseline; the 6 real fixtures are CC0 Wikimedia Commons files with attribution recorded in the manifest and benchmark doc.
- Native parity remains within established tolerances; Auto Enhance's native-parity test skips when the optional C++ module is not built.

## [1.1.0] — 2026-12-18

**Theme: native C++17 core (Visual Studio) + Fluent UX.**

### Added

- **Native C++17 engine** (`rastergator._native`, built with MSVC/Visual Studio + CMake + pybind11):
  - full 17-slider `apply_adjustments` pipeline (display-RGB white balance/exposure/shoulder → CIELAB tone shaping, dehaze percentiles, contrast + LUT tone curve, vibrance/saturation/temperature/tint, clarity, fade/vignette, sharpen, deterministic grain → sRGB),
  - `blend_layer` for all nine blend modes with mask multiplication and opacity, including Lab luminosity/color.
  - Row-parallel `std::thread` kernels with GIL released, environment-tunable thread cap, and automatic per-call fallback to the NumPy/OpenCV reference implementations.
- **Visual Studio build integration:** `native/CMakeLists.txt`, `native/src/rastergator_native.cpp`, `native/build.ps1` (auto-selects VS 2019/2022/2026), `native/build.bat`, `native/build.sh`, generated solution in `native/build/` (`.slnx` on VS 2026, `.sln` on older generators), VS Code build/run tasks, CMake Tools recommendation, `native/README.md`.
- **Launcher auto-build:** `run.ps1`, `RasterGator.bat`, `run.sh` attempt a best-effort first-run native build when CMake and a compiler exist; `RASTERGATOR_NO_NATIVE=1` skips the build, `RASTERGATOR_NATIVE=0` forces the Python engine at runtime.
- **Compute status:** `/api/meta → native` (availability, compiler, threads, kernels, error); status-bar badge and Help popover show `C++17 · N threads` or `Python core`.
- **Fluent UX**
  - Command palette (`Ctrl+K` / `⌘K`): fuzzy search across ~28 commands (files, tabs, edits, view, themes, help), grouped results, full keyboard navigation, acrylic panel, top-bar trigger.
  - Layer stack drag-to-reorder via grip handle (base stays pinned at the bottom; undoable; Up/Down buttons retained).
  - Touch gestures: two-finger pinch zoom/pan and double-tap zoom in/out; mobile hint updated.
  - Fluent surface polish: acrylic popovers/palette with opaque fallback, vertical rail selection pill, inner-highlight primary buttons with pressed scale, animated layer drop indicators, drag-handle affordances.
- **Tests:** `tests/test_native.py` — 27 parity/dispatch tests covering 14 adjustment scenarios, grain statistics, all 9 blend modes × mask × opacity, resizing and tiny images. Browser suite expanded to 3 Playwright flows (desktop editing incl. palette, layer drag reorder + undo, mobile drawer/palette/double-tap).
- **Tooling:** `scripts/benchmark_native.py`, CI now runs fallback tests → native build (MSVC on Windows, GCC on Linux) → native tests → boot check; `pybind11` added to requirements; compiled artifacts/build dir git-ignored.
- **Docs:** added `CHANGELOG.md`, `docs/PROGRESS.md` (status, metrics, roadmap), `THIRD_PARTY_NOTICES.md`; updated README, ARCHITECTURE and RESEARCH; refreshed screenshots.

### Changed

- Version bumped to **1.1.0**.
- `docs/PROGRESS.md` added as the single source of truth for current state and next steps.
- `LICENSE` reduced to pure MIT text so GitHub detects the license correctly; third-party notices moved to `THIRD_PARTY_NOTICES.md`.
- Documentation now describes the native/fallback dispatch, solution format differences, and measured benchmarks.

### Performance (measured on development host, 12 threads, MSVC 19.52, 1600×1067 demo)

| Pipeline | Python + NumPy/OpenCV | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` (Daylight Pop, full-res) | 264.3 ms | 87.7 ms | 3.0× |
| `blend_layer` overlay + mask (full-res) | 141.7 ms | 4.8 ms | 29.6× |
| Render 2 adjustment layers @1400 px preview | 490.9 ms | 141.8 ms | 3.5× |
| Render 2 adjustment layers full-res export | 639.5 ms | 150.2 ms | 4.3× |

### Notes

- Grain noise uses a C++ `mt19937` field rather than NumPy's generator; texture is statistically equivalent but not bit-identical. Other adjustments and blend modes stay within 1–5 levels of the Python reference.
- Compiled extensions (`_native*.pyd`, `_native*.so`) and `native/build/` are not committed; build locally with the provided scripts or let the launchers build once.

## [1.0.0] — 2026-12-18

**Initial public release: a calm, local-first, non-destructive photo editor.**

### Added

- **Backend (FastAPI + NumPy/OpenCV/Pillow):**
  - non-destructive layer compositor: Base Grade plus adjustment, sky, image overlay and colour-reference layers; opacity, 9 blend modes, masks, duplicate/reorder/delete;
  - 17 adjustments, 6 tone curves, 8 Looks presets, Auto tone and Auto white balance;
  - masks: sky (colour connectivity + GrabCut), subject, background, skin, faces (Haar cascades), object box (GrabCut), hand brush with add/subtract/hardness/feather;
  - real YOLOv8n ONNX object detection via OpenCV DNN with NMS; detection boxes become masks;
  - sky replacement with three bundled synthetic sky plates or uploads, strength/feather/flip;
  - CIELAB colour-reference matching with strength; image overlays; Telea retouch on a new copy; rotate/flip/crop transforms;
  - local project store with atomic JSON, asset and mask PNG files, thumbnails, validated 80 MB / 80 MP uploads, content-hash render cache; full-resolution JPEG/PNG/WebP export; histogram and original previews.
- **Frontend (dependency-free ES-module SPA):**
  - canvas stage with zoom/pan, brush/retouch tools, mask overlay, detection boxes, before/after split, hold-for-original;
  - Adjust, Layers, Masks, Looks, Sky and Tone reference panels; autosave with save-state pill; 45-step in-memory undo/redo; recent projects; drag-and-drop import; export modal; toasts/status/calm brief;
  - six themes (default RasterGator Day + Blue Hour, Paper Calm, Forest Mist, Slate Studio, Midnight Contrast) with verified WCAG AA text contrast, Calm Focus mode, reduced motion, responsive phone drawer layout, ARIA labels and keyboard shortcuts.
- **Research & docs:** `docs/RESEARCH.md` with citations and measured contrast; `docs/ARCHITECTURE.md`; synthetic demo/sky generators; app icon `rastergator.png`.
- **Project tooling:** launchers for Windows (`.bat`, `.ps1`), macOS/Linux (`run.sh`); VS Code launch/tasks; GitHub Actions CI; MIT license; 38 backend/API tests and 2 optional Playwright flows.

[1.1.0]: https://github.com/shambrain/RasterGator/releases/tag/v1.1.0
[1.0.0]: https://github.com/shambrain/RasterGator/commit/67c1cc3
