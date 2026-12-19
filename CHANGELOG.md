# Changelog

All notable changes to RasterGator are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`).

## [Unreleased]

Planned work is tracked as GitHub issues and summarised in [docs/PROGRESS.md](docs/PROGRESS.md#roadmap). Nothing is merged to `main` without passing the fallback + native test jobs on Windows and Linux.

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
