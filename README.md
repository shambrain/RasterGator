# RasterGator

[![CI](https://github.com/shambrain/RasterGator/actions/workflows/ci.yml/badge.svg)](https://github.com/shambrain/RasterGator/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/shambrain/RasterGator?label=release&color=0b3dff)](https://github.com/shambrain/RasterGator/releases)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Native](https://img.shields.io/badge/native-C%2B17%20%C2%B7%20MSVC%20%2F%20CMake-6f42c1)](native/README.md)
[![Tests](https://img.shields.io/badge/tests-169%20native%20%C2%B7%20141%20fallback%20%C2%B7%2011%20E2E-2ea043)](#testing)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Calm, capable photo editing - local, private and non-destructive.**

<p>
  <a href="https://github.com/shambrain">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="rastergator/static/img/deveg-logo-light.png">
      <img src="rastergator/static/img/deveg-logo.png" alt="Deveg" width="150">
    </picture>
  </a>
  <br>
  <sub>Designed &amp; developed by <strong>Deveg</strong> · <a href="https://github.com/shambrain">@shambrain</a></sub>
</p>

> **Project dashboard:** [docs/PROGRESS.md](docs/PROGRESS.md) — feature status, verified metrics, limitations, roadmap and open issues.
>
> **New in 1.4 - AI Restoration Studio:** Auto Enhance v2 profiles with preview and provenance, opt-in verified ONNX models (MI-GAN inpainting, BiRefNet Lite mattes) plus honest OpenCV fallbacks, pixel tools (heal/clone, denoise, upscale, face detail, depth effects, text candidates), expanded exports (7 presets, resize, metadata, alpha, batch queue), four new themes (10 total), collapsible workspace panels and a first-launch task chooser. See [docs/AI_RESTORATION_RESEARCH.md](docs/AI_RESTORATION_RESEARCH.md#13-v14-implementation-record-as-built).
>
> **New in 1.3 - persistent revision history (issue #3):** immutable compressed revisions, crash-safe transactions, named snapshots, retention/compaction and an accessible desktop/mobile History panel. See [docs/HISTORY_FORMAT.md](docs/HISTORY_FORMAT.md).
>
> **New in 1.2 — calibrated image quality:** one-click [Auto Enhance](docs/AUTO_ENHANCE_SPEC.md) (#8) with confidence-gated white balance, scene mood and skin/detail protections; a 28-image CC0 [photo-fidelity corpus and measured quality gates](docs/IMAGE_QUALITY_BENCHMARKS.md) (#9); and [luma waveform, RGB parade & Cb/Cr vectorscope](docs/AUTO_ENHANCE_SPEC.md) (#10).
>
> **Changes:** [CHANGELOG.md](CHANGELOG.md) · **Releases:** [v1.1.0](https://github.com/shambrain/RasterGator/releases) · **Quality baseline:** [docs/IMAGE_QUALITY_BENCHMARKS.md](docs/IMAGE_QUALITY_BENCHMARKS.md) · **Issues:** [backlog](https://github.com/shambrain/RasterGator/issues)

| App info | |
|---|---|
| Version / status | **1.4.0** - implemented on `feat/v1.4-ai-restoration-studio`; PR pending review against `research/v1.4-ai-restoration-roadmap` |
| Stack | Python 3.11 · FastAPI · NumPy / OpenCV / Pillow · **C++17 native kernels** (pybind11 + CMake + Visual Studio) · optional **ONNX Runtime** (DirectML / CUDA / CPU) for opt-in models · dependency-free ES-module SPA |
| Storage & privacy | Local files only (`data/projects/<id>/project.json`, assets, masks, thumbnails, `history/`, opt-in `data/models/<id>/`, batch `data/exports/`). No accounts, cloud, telemetry or CDN; the only outbound request is an explicit model install from a pinned HTTPS URL |
| Platforms | Windows (one-step launchers + Visual Studio native build), macOS, Linux; responsive desktop / tablet / phone UI |
| Tests | **169** with native C++ core (5 skipped: 4 opt-in real-model tests + optional E2E module) · **141** pure-Python fallback (33 skipped) · **11** optional Playwright flows · 4 opt-in real MI-GAN/BiRefNet tests (validated locally on DML + CPU) · 28-fixture CC0 quality corpus · persistent-history failure/recovery suite |
| License | MIT for project code · YOLOv8n (bundled, AGPL-3.0), optional MI-GAN & BiRefNet Lite weights (MIT, downloaded only on explicit install) and dependencies noted in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |

RasterGator 1.4 is a complete local-first photo editor with a deliberately simple, Fluent-inspired frontend and a real Python + C++17 image-processing backend. Layers, precise masks, sky replacement, colour-reference matching, retouching, calibrated **Auto Enhance**, the **AI Restoration Studio**, photographic **scopes**, persistent **revision history** and expanded **exports** all run on your computer. No accounts, no subscriptions, no cloud, no telemetry. Neural models are optional, explicitly installed with pinned SHA-256 verification, and never downloaded or loaded automatically; every classic fallback says what it is.

The hot pixel kernels ship as an optional native **C++17 extension built with Visual Studio (MSVC + CMake)** — about **3.4× faster adjustments, 3.5× faster Auto Enhance apply and 25× faster blending** — with an automatic trickle-down to the original NumPy/OpenCV engine whenever the extension is not built. Auto Enhance analysis, confidence planning and scopes stay in audited Python/OpenCV and are cached per source/render hash.

![RasterGator workspace with the demo valley, Adjust panel, histogram, native badge and Calm brief](docs/screenshots/workspace.jpg)

| Fluent command palette (Ctrl+K) | Masks, detection & hand tools |
|---|---|
| ![Command palette searching for mask commands](docs/screenshots/command-palette.jpg) | ![Mask panel with detected objects](docs/screenshots/masks.jpg) |

| Layers & sky replacement | Phone layout with tool drawer |
|---|---|
| ![Layers panel with sky replacement and drag grips](docs/screenshots/layers-sky.jpg) | ![Mobile masks drawer with native badge](docs/screenshots/mobile-masks.jpg) |

## What's new in 1.4 - AI Restoration Studio, pixel tools, exports and workspace

- **Auto Enhance v2 profiles (`rastergator/studio_service.py`).** Seven explicit profiles — Natural Correction (v1.2 calibrated correction only, unchanged behaviour), Photo Restore, Portrait Restore, Low-Light Recovery, Old Photo Repair, Product Cutout and Illustration Upscale — each produce a read-only diagnosis + stage plan, a non-mutating proxy preview and a single reversible apply revision. Stages are separately selectable; texture preservation stays locked on; legacy `/enhance/*` endpoints and the single `auto_enhance` layer remain compatible. Restoration stages are never silently stacked: face detail is opt-in and disabled when no face is detected, and each stage records its actual method.
- **AI Studio tools (`rastergator/studio_service.py`, Studio rail tab).** Background removal with real alpha (transparent, solid, gradient or uploaded image background; PNG/WebP preserve alpha), editable alpha-aware rendering, explicit-selection object/text/watermark cleanup, Heal (Telea) and Clone Stamp brushes, texture-aware denoise, classic 2× upscale with canvas update, local face detail, approximate depth mask + depth-aware lens blur, and classic MSER text candidate suggestions. Every apply creates new immutable assets or masks and commits through persistent history; previews never mutate the project.
- **Honest fallbacks and provenance.** MI-GAN and BiRefNet Lite are the only installable neural models in this release. When they are missing, disabled or the runtime is unavailable, the UI and API use deterministic OpenCV/NumPy fallbacks: GrabCut subject matte, Telea inpainting, Telea heal, clone-stamp remap, non-local-means denoise, Lanczos + restrained unsharp upscale, local luminance/contrast face detail (no face synthesis), a relative depth proxy and MSER text candidates. Responses persist `method`, `model_id`, `model_sha256`, `provider`, `synthesized` and `fallback_reason` in the API result and `project.ai.last_restoration` / `auto_enhance` / `studio_last_plan`.
- **Model Manager + opt-in runtime (`model_manifest.json`, `model_registry.py`, `model_runtime.py`, `jobs.py`).** Versioned manifest with pinned revisions, byte sizes, SHA-256 and code/weight licence metadata. Installs stream over HTTPS (loopback HTTP allowed only for tests via `RASTERGATOR_ALLOW_LOCAL_MODEL_URLS=1`) into staging, verify size + SHA-256, then atomically activate under `data/models/<id>/`; cancel, retry, verify, disable, remove and unload are available from the UI and API. Bounded `JobManager` workers expose progress, cancel tokens and timings. ONNX Runtime is used lazily with provider preference DirectML → CUDA → CPU (pass `RASTERGATOR_AI_PROVIDER=cpu` to force CPU); nothing is downloaded or loaded at startup.
- **Verified installable models.**
  - **MI-GAN object removal** — `andraniksargsyan/migan`, revision `406830d0fa60666da0071c342ad2fbc8f30c5c64`, file `migan_pipeline_v2.onnx`, 28,079,181 bytes, SHA-256 `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b` (MIT code and weights per model card). Inputs RGB uint8 + keep-mask; only selected pixels are replaced.
  - **BiRefNet Lite matte** — `onnx-community/BiRefNet_lite-ONNX`, revision `de15b22ba131738a16dff04aab8bdf8dc32e3ac1`, file `birefnet_lite.onnx`, 224,005,088 bytes, SHA-256 `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333` (MIT; base `ZhengPeng7/BiRefNet_lite`). Input 1024×1024 float32 ImageNet-normalised RGB; logits converted to an alpha matte.
  - Non-installable candidates stay visible in Model Manager with honest statuses and reasons: FFDNet (artifact not converted/verified), Real-ESRGAN weights (licence review), MediaPipe selfie/depth (runtime adapter not shipped), GFPGAN (licence/artifact review), SAM 2 (runtime/licence), PaddleOCR (size/licence), CodeFormer, DFDNet and BRIA RMBG-2.0 (restricted/non-commercial weights — never downloaded by default).
- **Hardware validation (this Windows host, AMD Radeon RX 6700 XT, `onnxruntime-directml 1.24.4`, 768×512 test image).** DML inference works for MI-GAN (cold 641 ms incl. session load, warm 203 ms; CPU 1,866 ms) and BiRefNet Lite (cold 7.25 s, warm 1.17 s). BiRefNet's fused DirectML decoder graph exhausted adapter/shared memory with ORT graph optimisation enabled (`0x8007000E`); the runtime therefore requests `ORT_DISABLE_ALL` for BiRefNet on DML only, which is stable and fast. CPU sessions keep full graph optimisation. Missing ONNX Runtime or a disabled model falls back honestly; explicit neural requests return 409/503 instead of pretending.
- **Export expansion (`export_service.py`, `GET /api/projects/{pid}/export`).** Presets: Web / Social (1600 px long edge, JPEG 82), Small Share (1024 px, JPEG 78), High Quality JPEG (97, 4:4:4), Print Preparation (98, 4:4:4, 300 DPI hint), Transparent PNG, Product Asset and Original Dimensions. Custom width/height/percent with aspect preservation, five resampling kernels, restrained sharpening, quality, alpha preserve/flatten with background colour (premultiplied-alpha resizing to avoid fringes), live exact-size estimate endpoint, and per-kind metadata controls (EXIF, IPTC, XMP, ICC) for JPEG plus EXIF for PNG/WebP. Source orientation is normalised to 1 on export because pixels are stored upright. `POST /api/export/batch` runs a cancellable job over frozen project snapshots; files are served from `/api/exports/{batch_id}/{file}`; the modal lists results with retry for failures.
- **Workspace, themes and onboarding.** Four new themes — **Crimson Studio**, **Old Master**, **Graphite Blue**, **Lagoon Calm** — join the existing six (10 total); all theme text/action token pairs are covered by automated WCAG AA 4.5:1 checks. The first-launch empty state offers a compact inline task chooser (7 tasks + 10 templates, skippable, persisted, re-enable from Home/Preferences/Ctrl+K) without replacing the existing Open/Demo buttons. Tools and inspector panels collapse from top-bar buttons and resize by drag or arrow keys (persisted locally); mobile keeps the slide-in drawer with no horizontal overflow.
- **Verification for this release.** Pure-Python fallback **141 passed / 33 skipped**; native C++ core **169 passed / 5 skipped**; Playwright E2E **11 passed** (8 existing flows updated for 10 themes + 3 new v1.4 desktop/mobile flows); 4 opt-in real-model tests pass locally when `RASTERGATOR_REAL_MODEL_DIR` contains the two pinned files (skipped in normal CI). New suites: `tests/test_v14_models.py`, `tests/test_v14_models_api.py`, `tests/test_v14_studio_api.py`, `tests/test_v14_export.py`, `tests/test_v14_real_models.py`.
- **Deliberately deferred in 1.4:** FFDNet/Real-ESRGAN/GFPGAN/SAM 2/PaddleOCR/MediaPipe adapters, generative face restoration, neural super-resolution, tiled high-memory inference beyond the implemented MI-GAN size ladder, RAW/16-bit/HDR/wide-gamut export, persistent cross-restart batch queues, and a universal one-click "retouch everything" stack. These remain non-installable/research items rather than silent stubs.

## What's new in 1.3 - persistent revision history

- **Persistent timeline (`rastergator/history.py`).** Compressed immutable snapshots in `data/projects/<id>/history/revisions/` plus a small `index.json`, a transaction journal in `pending/` and named-snapshot pointers in `snapshots/index.json`. `ProjectStore` still owns `project.json`, assets and masks; `project._history` carries the committed head marker as storage metadata.
- **Every mutation is captured.** Normal slider/preset/layer/mask/transform edits coalesce autosaves under one operation ID; Auto Enhance apply/remove, WB picker, automatic/brush masks, retouch, sky/reference/overlay and undo/redo all commit history transactions. Repeated identical states are deduplicated by canonical state hash.
- **Crash-safe transactions.** Snapshot validation (state hash + gzip checksum), journal write, atomic project save, atomic index update, then cleanup; startup/read-time recovery rolls forward committed project changes, discards uncommitted snapshots, isolates corrupt revisions and rebuilds a corrupt index from immutable snapshots. Restores validate assets, masks and renderability before committing.
- **Named snapshots & retention.** Duplicate snapshot names are allowed; IDs are internal. Snapshots pin revisions, so compaction keeps them while trimming ordinary revisions (default latest 100), enforcing a 100-snapshot limit and a 50 MiB per-project revision-data budget. Compaction never deletes assets or masks and reports over-budget pinned histories instead of deleting snapshots.
- **History interface.** Right-inspector History card; modal timeline (newest first, paginated) and named-snapshot section; inspect a revision before explicitly restoring it; create/rename/restore/delete snapshots via accessible dialogs with focus trapping/restoration, Escape dismissal and ARIA labels; mobile layout fits 390 px. `Ctrl+K` commands: Open Revision History, Create Named Snapshot, Restore Previous Revision.
- **Measured (`scripts/benchmark_history.py`, 800×600 layered project with 5 layers, 3 masks, Auto Enhance metadata and 15 commits):** revision capture median **79.7 ms** (incl. project save/thumbnail), snapshot compression median **0.12 ms**, history list median **3.3 ms** (17 revisions), named-snapshot create **9.0 ms**, restore **49.4 ms** median, startup recovery **2.2 ms**, **~1.0 KB** history growth per small synthetic commit, and **~68 KB** peak traced memory to list 200 revisions. See [docs/HISTORY_FORMAT.md](docs/HISTORY_FORMAT.md).
- **Verification:** fallback **113 passed, 29 skipped**; native **141 passed, 1 skipped**; Playwright **8 passed** including the desktop/mobile edit → snapshot → sky → reload → restore → undo/redo → snapshot rename/delete → backend-restart scenario. Crash/failure injection covers journal/save/index failures, orphan cleanup, corrupt index/backup rebuild, corrupt single-revision isolation, missing mask/retouch asset refusal, quota overruns and stale-head 409 conflicts.

## What's new in 1.2 — calibrated image quality

- **One-click Auto Enhance (issue #8).** A visible **Auto Enhance** toolbar button and palette command add or replace a single editable `auto_enhance` adjustment layer at index 1, above Base Grade and beneath your layers. The status card (right inspector + inline in Adjust) offers **Amount 0–100%**, **Natural / Balanced / Vivid** intent, **Preserve scene mood** (ON), **Protect faces & skin** (ON), locked **Preserve texture & detail**, **Re-analyse**, **Remove**, **Show analysis** and **Pick neutral**.
- **Conservative, confidence-gated algorithm.** Deterministic proxy analysis reads the immutable original; neutral-surface candidates exclude skin, foliage, strong sky, saturated objects and clipped pixels. Exposure is lift-only with scene-aware targets and per-channel highlight-headroom caps; WB abstains on mixed lighting, weak neutrals, deliberate warm/cool moods, monochrome and neon. Clarity, dehaze, sharpening, noise reduction, grain, fade and vignette stay at **0** in the automatic pass. Skin/face protection uses global caps/abstention — never hard regional mask edges, independent region histograms, face redraw or texture smoothing.
- **Import preference ON by default.** New user imports run Auto Enhance once as one undoable operation (Ctrl+Z removes it). Demo, reopened projects, references, skies, overlays and project switches never auto-run. A failure leaves the project unchanged and shows an error toast with **Retry**.
- **Versioned, idempotent API.** `POST /api/projects/{pid}/enhance/analyze` (no project mutation, cached by source hash + engine version + options), `POST .../enhance/apply` (validates `source_hash`, `engine_version`, `analysis_id`; 409 on stale analysis/source; re-apply replaces one layer and returns `changed:false` when already current), `DELETE .../enhance` (removes only the auto layer), and `POST .../enhance/wb-pick` (neutral picker on the current render). Explicit Pydantic request/response schemas; metadata lives under `project.auto_enhance`.
- **Photo-fidelity corpus + measured gates (issue #9).** 28 CC0 fixtures (22 deterministic procedural scenes + 6 real Wikimedia Commons photographs, attribution + SHA-256 in `tests/fixtures/photo_quality/manifest.json`). See [docs/IMAGE_QUALITY_BENCHMARKS.md](docs/IMAGE_QUALITY_BENCHMARKS.md) for the measured baseline, thresholds, per-fixture results, 100% crop review and known limits; artifacts in `docs/review/v1.2/` and `docs/auto_enhance_baseline_v1.2.json`.
- **Waveform, RGB parade & vectorscope (issue #10).** `GET /api/projects/{pid}/scopes` returns deterministic normalised grids over the current render or a labelled region (`image`, `mask:<id>`, `mask:visible`, `auto:subject|sky|skin|faces`). The right-inspector card has tabs and region select; the palette/expand button opens a larger modal for narrow screens. Every surface is labelled **8-bit sRGB**; vectorscope draws a neutral crosshair + chroma rings and **no universal skin-tone target line**. Responses are cached per render hash; pixels are never mutated.
- **Measured in this release** (`scripts/benchmark_native.py`, 12-thread Windows host, MSVC 19.52, 1600×1067 demo):

| Path | Python + NumPy/OpenCV | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` (Daylight) | 271.8 ms | 78.9 ms | **3.4×** |
| `blend_layer` overlay + mask | 131.4 ms | 5.3 ms | **24.9×** |
| Full 2-layer render @1400 px | 492.5 ms | 122.0 ms | **4.0×** |
| Full 2-layer render full-res | 605.8 ms | 195.3 ms | **3.1×** |
| Auto Enhance apply plan (full-res) | 177.4 ms | 51.3 ms | **3.5×** |
| Auto Enhance analyze (→1024 proxy, cached) | 261.3 ms | — | audited Python/OpenCV |
| Scopes waveform+parade+vectorscope @720 | 49.1 ms | — | cached per render hash |

## Release 1.1 highlights — native C++17 core + Fluent UX

- **C++17 native engine (`rastergator/_native*.pyd` / `.so`)** built with Visual Studio Build Tools 2026 (MSVC 19.52) + CMake + pybind11. It accelerates the two hottest kernels:
  - the full 17-slider `apply_adjustments` tone/colour pipeline (CIELAB, curves, dehaze, clarity, sharpen, grain),
  - `blend_layer` for all nine blend modes with masks and opacity.
  - A pure-Python fallback remains complete and automatic; `RASTERGATOR_NATIVE=0` forces it. Parity is enforced by 28 dedicated tests.
- **Visual Studio integration:** `native/CMakeLists.txt`, `native/src/rastergator_native.cpp`, `native/build.ps1` / `build.bat` / `build.sh`, a generated `native/build/RasterGatorNative.slnx` (or `.sln` on VS 2019/2022), VS Code build/run tasks, and CI that compiles the extension on Windows (MSVC) and Linux (GCC) before running the full suite.
- **Fluent UX**
  - **Command palette (`Ctrl+K`)** — fuzzy-search 28 commands: open/export, jump to any tool, auto tone, add layers, detection, themes, Calm Focus, fit, help. Arrow keys + Enter, full height/overflow handling, acrylic panel.
  - **Drag-to-reorder layer stack** by the grip handle (base stays grounded; Up/Down buttons remain for keyboard and touch).
  - **Touch gestures** — two-finger pinch zoom and pan, double-tap zoom in/out, plus the existing tap tool rail and slide-in drawer.
  - **Fluent surface polish** — acrylic popovers and command palette, selection pill on the rail, subtle primary-button depth, hover/elevation transitions, drag indicators and a live compute badge (`C++17 · 12 threads` or `Python core`) in the status bar and Help.
- **Measured speed-ups** (`scripts/benchmark_native.py`, 12-thread Windows host, 1600×1067 demo):

| Kernel / pipeline | Python + NumPy/OpenCV | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` (Daylight Pop, full-res) | 264.3 ms | 87.7 ms | **3.0×** |
| `blend_layer` overlay + mask (full-res) | 141.7 ms | 4.8 ms | **29.6×** |
| Render 2 adjustment layers @1400 px preview | 490.9 ms | 141.8 ms | **3.5×** |
| Render 2 adjustment layers full-res export | 639.5 ms | 150.2 ms | **4.3×** |

## What it does

- **Non-destructive layers** — Base Grade plus any number of adjustment layers, sky replacement layers, image overlays and colour-reference layers. Each has visibility, opacity, 9 blend modes, masks, drag/reorder, duplicate and delete.
- **17 real adjustments** — exposure, contrast, highlights, shadows, whites, blacks, temperature, tint, vibrance, saturation, clarity, dehaze, sharpen, noise reduction, fade, vignette and grain, plus 6 tone curves. Every slider is applied on the server (C++17 native or NumPy/OpenCV fallback); nothing is a CSS filter.
- **8 Looks** — Clean Original, Daylight Pop, Soft Portrait, Golden Hour, Film Fade, Forest Calm, Mono Contrast, Night Neon. Presets only set sliders, so you can keep refining.
- **Calibrated Auto Enhance** — one click from the toolbar or command palette; optional auto-enhance on new photo imports (ON by default in Preferences). Confidence-gated white balance, scene-aware lift-only exposure, skin/face caps, zero automatic clarity/dehaze/sharpen/denoise, amount/intent controls, neutral picker, show-analysis audit modal, one-layer replace/remove semantics, idempotent versioned endpoints and 409 stale-analysis guards. See [the specification](docs/AUTO_ENHANCE_SPEC.md) and [quality benchmarks](docs/IMAGE_QUALITY_BENCHMARKS.md).
- **AI Restoration Studio (v1.4)** - Studio rail tab with seven Auto Enhance v2 profiles (analyse → stage plan → preview → apply as one reversible revision), alpha-aware background removal/replacement, explicit-selection object/text cleanup, Heal and Clone Stamp brushes, denoise, classic upscale, opt-in local face detail, approximate depth mask + lens blur, and reviewable text candidates. Model Manager handles opt-in SHA-256-verified MI-GAN and BiRefNet Lite downloads with cancel/retry/disable/remove; deterministic OpenCV fallbacks are always available and labelled honestly with `synthesized: false`. See [the research/implementation record](docs/AI_RESTORATION_RESEARCH.md#13-v14-implementation-record-as-built).
- **Photographic scopes** — luma waveform, RGB parade and Cb/Cr vectorscope with region sampling (whole image, layer masks, auto regions), explicit 8-bit sRGB labels and a larger modal for narrow screens. No universal skin-tone vectorscope line.
- **Auto tone & auto white balance** — preserved as separate expert quick tools: analyse the current photo locally and suggest slider values; never baked in.
- **Masks**
  - **Auto selection:** Subject, Sky, Background, Skin, Faces (Haar cascades) and Objects.
  - **Real object detection:** YOLOv8n ONNX via OpenCV DNN, on device. Click a detected box or chip to turn it into a GrabCut object mask.
  - **Hand refinement:** mask brush with add/subtract, size, hardness and feather; tinted mask overlay; per-layer mask thumbnails; each stroke is a new undoable mask file.
- **Sky replacement** — colour + connectivity + GrabCut sky matte; three bundled synthetic sky plates or upload your own; strength, edge feather and mirror controls; the sky is an editable layer with its own mask.
- **Tone reference** — upload a photo you love; RasterGator matches its light, contrast and colour palette with CIELAB statistics and a strength slider.
- **Image overlays** — transparent PNG/WebP overlays (frames, light leaks, textures) as their own blendable, maskable layers.
- **Retouch (Heal)** — paint over small distractions; OpenCV inpainting runs on a new copy (`retouch_*.png`) so the source is never modified; undo restores the previous copy.
- **Frames** — non-destructive 90° rotation, flips and centre crop presets, applied consistently to the original preview, edited render, histogram and export.
- **Expanded exports** - JPEG, PNG or WebP with 7 presets, custom width/height/percent/aspect, five resamplers, restrained sharpening, real alpha preservation or flattened background colour, live file-size estimate, EXIF/IPTC/XMP/ICC metadata toggles (EXIF orientation normalised), and a cancellable batch queue over frozen project snapshots.
- **Calm Focus mode (`F`)** — hides the inspector and secondary chrome so the photo gets the room.
- **Before / after** — hold `\` or the Original button; `/` toggles a draggable split comparison.
- **Autosave & undo/redo** — edits save quietly to local files; undo covers 45 steps including masks, retouch copies, presets, layers, reorders, transforms, auto tone and Auto Enhance (apply, amount/intent/toggle re-plan, picker, remove and re-analyse restore the matching metadata too). Reload the page or reopen the project and everything is still there.
- **Persistent revision history & named snapshots (issue #3)** - every meaningful edit (sliders, presets, layers, masks, brush, retouch, sky, reference, overlay, transforms, Auto Enhance, white-balance picker, undo/redo and server-side operations) is captured as an immutable compressed snapshot in history/. Restore any retained revision or named snapshot as a new reversible change without losing newer history; undo/redo remains available as the fast 45-step in-memory path. Browse, inspect and restore from the right-inspector History card or Ctrl+K **Open Revision History**; create/rename/restore/delete named snapshots through accessible dialogs on desktop and phone. Retention keeps the latest 100 ordinary revisions, preserves snapshot-pinned revisions and honours a configurable per-project storage budget. See [docs/HISTORY_FORMAT.md](docs/HISTORY_FORMAT.md).
- **Ten themes** - the original six calm options (RasterGator Day, Blue Hour, Paper Calm, Forest Mist, Slate Studio, Midnight Contrast) plus v1.4 Crimson Studio, Old Master, Graphite Blue and Lagoon Calm; all verify WCAG AA 4.5:1 text/action contrast in automated checks.
- **Responsive & accessible** — four-column desktop → tablet → phone with slide-in tool drawer; no horizontal overflow from 360 px up; keyboard shortcuts, visible focus rings, ARIA labels, reduced-motion respect and an in-app toggle; pinch and double-tap zoom on touch.

## Quick start

Requirements: **Python 3.10+** (tested on Python 3.11) on Windows, macOS or Linux. No Node.js or frontend build is needed. A C++17 compiler is optional: **Visual Studio 2019/2022/2026 Build Tools** (Desktop development with C++) on Windows, or GCC/Clang + CMake on macOS/Linux, enables the native core.

### Windows

Double-click **`RasterGator.bat`**, or from PowerShell:

```powershell
.\run.ps1
```

The first launch creates `.venv`, installs `requirements.txt`, and — if Visual Studio C++ build tools and CMake are present — compiles the optional C++17 kernels once with `native/build.ps1`. Then it opens <http://127.0.0.1:8765>. Later launches start immediately. If no compiler is available, RasterGator simply runs on the Python/NumPy fallback and the status bar shows **Python core**.

To build or rebuild the native module explicitly:

```powershell
.\native\build.ps1              # Release (MSVC + CMake via Visual Studio)
.\native\build.ps1 -Clean       # clean rebuild
.\native\build.ps1 -Config Debug
```

The generated Visual Studio solution is in `native/build/` (`RasterGatorNative.slnx` with Visual Studio 2026, or `RasterGatorNative.sln` with Visual Studio 2019/2022). More detail in [native/README.md](native/README.md).

Set `RASTERGATOR_NO_NATIVE=1` to skip the first-run build, or `RASTERGATOR_NATIVE=0` to force the Python engine at runtime.

### macOS / Linux

```bash
./run.sh
./native/build.sh      # explicit native rebuild (CMake + GCC/Clang + Python headers)
```

### Manual

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m rastergator
```

Pass `--no-browser`, `--port 8800` or `--data D:\Photos\RasterGator` if you like.

- **Projects** live in `./data` by default (`RASTERGATOR_DATA` or `--data` changes it); `data/` is git-ignored and never leaves your machine.
- **The AI model** (`yolov8n.onnx`, ~12.7 MB) is bundled; detection works offline. If it is missing, everything else still works and detection simply returns no objects.
- **Native extension** files (`rastergator/_native*.pyd` / `.so`) and `native/build/` are build products and are git-ignored; build them locally with the scripts above.

## Try this in two minutes

1. Click **Try the demo valley** (or open your own photo; new photo imports run Auto Enhance once by default — press `Ctrl+Z` to compare with the untouched original).
2. In **Looks**, choose **Daylight Pop** or **Golden Hour** — then fine-tune in **Adjust**.
3. Press `Ctrl+K`, type `auto enhance`, press Enter (or click the **Auto Enhance** toolbar button). Review the one-line summary, drag **Amount** to 50%, try **Vivid**, open **Show analysis** to see confidence, abstentions and all 18 decisions, or **Pick neutral** and click a grey/white surface to refine white balance.
4. Inspect the **Scopes** card — switch Waveform / RGB parade / Vectorscope and sample `Auto region · Subject` or a layer mask; palette command **Show scopes** opens the larger modal.
5. Press `Ctrl+K`, type `mask`, press Enter to jump to **Masks**; click **Objects** to see real YOLOv8n detections (kites in the demo; people, animals, vehicles and more in your own photos). Click a box to turn it into a mask.
6. Pick **Mask** in Hand tools and paint a stroke; try **Subtract**; press `Ctrl+Z` to step back.
7. Open **Sky** and choose **Golden Calm**, then under **Tone ref** upload a reference photo; lower the strength if it is too strong. Drag layer cards by their grip to reorder.
8. Press `F` for **Calm Focus**, `/` for before/after split, and `Ctrl+E` to export a full-resolution PNG. Reload the page — the project reopens from its local files.

## Themes and calm design

RasterGator's interface and themes come from research on calm technology, cognitive load, time pressure, display polarity and colour (see [docs/RESEARCH.md](docs/RESEARCH.md) for citations and reasoning).

| Theme | Mode | Feel | Good for |
|---|---|---|---|
| **RasterGator Day** (default) | Light | Crisp paper-white surfaces, electric blue and mint accents from the app icon | Daylight, first sessions, long reading |
| **Blue Hour** | Dark | Deep navy surfaces, soft cyan and teal accents | Late / low-light sessions |
| **Paper Calm** | Light | Warm low-blue paper tones, grounded brown and sage accents | Long evening sessions when warm surfaces feel better |
| **Forest Mist** | Light | Sage and eucalyptus greens | Quiet, grounded work |
| **Slate Studio** | Dark | Neutral graphite with desaturated accents | Colour-critical judgement |
| **Midnight Contrast** | Dark | Pure black, white and cyan with maximum contrast | Glare/fatigue, high-load deadline crunch |
| **Crimson Studio** (v1.4) | Dark | Graphite studio surfaces with confident crimson actions and warm off-white text | Focused evening retouching with a dark UI |
| **Old Master** (v1.4) | Light | Warm ivory and aged paper with umber, charcoal and muted ochre accents | Archival, print and old-photo restoration work |
| **Graphite Blue** (v1.4) | Dark | Neutral charcoal panels with restrained blue actions and cool separators | Long colour-judgement sessions without a pitch-black room |
| **Lagoon Calm** (v1.4) | Light | Pale aqua surfaces, soft teal actions and muted sage accents | Calm daylight editing with a cooler paper tone |

All ten verify at ≥ 4.5:1 for normal text on their surfaces (measured ratios are in [docs/RESEARCH.md](docs/RESEARCH.md#52-six-themes-one-default--five-grounded-in-the-icon-palette)). Calm, time-aware details include:

- an autosave pill that says exactly what is happening ("Saving…", "Saved locally");
- a non-pressuring, count-up session timer and a "Calm brief" that reassures without interrupting;
- one clear next step per panel and progressive disclosure instead of a wall of controls;
- no countdowns, no modals except export, no notifications, no telemetry;
- reversibility everywhere (original preserved, undo, layer masks and retouch copies);
- reduced-motion support from both the OS and an in-app toggle;
- phone layout that keeps the photo primary and puts tools in a single slide-in drawer.

## Keyboard shortcuts and touch

| Keys / gesture | Action |
|---|---|
| `Ctrl+K` / `⌘K` | Open the command palette (fuzzy search every action) |
| `Ctrl+Z` / `Ctrl+Shift+Z` / `Ctrl+Y` | Undo / redo |
| `Ctrl+S` | Save project locally now |
| `Ctrl+E` | Open export dialog |
| `\` (hold) | Show the original photo |
| `/` | Toggle before / after split |
| `F` | Calm Focus mode |
| `B` / `R` / `V` | Mask brush / Retouch brush / Select & pan |
| `A L M P K T` | Adjust, Layers, Masks, Looks, Sky, Tone reference |
| `G` / Studio rail | Open the AI Studio tab (Auto Enhance v2 and restoration tools) |
| `0` / `+` / `-` / scroll | Fit / zoom in / zoom out / zoom at pointer |
| `[` / `]` | Brush size |
| `Space` + drag, middle-drag, Alt-drag | Pan |
| Touch: pinch / double-tap | Zoom in and out around the gesture |
| Touch: drag when zoomed / tap rail / tap photo strip | Pan / open drawer / close drawer |
| `Esc` | Close command palette, popovers, export/analysis/scopes dialog, cancel neutral picker, or close mobile drawer |

Everything is also reachable by mouse or touch. In Layers, drag the grip on a layer card to reorder; base grade and original always stay grounded. On phones, tapping a rail icon opens the tool drawer; tapping the visible photo strip closes it.

## How it works

```
rastergator/static   dependency-free SPA: canvas stage, panels, Auto Enhance card/modal, scopes card/modal, palette, autosave, undo/redo, themes
        │  JSON + multipart on 127.0.0.1
rastergator/app.py   FastAPI endpoints, validation, render/scope cache, analysis cache hook
        ├─ store.py     atomic project JSON, assets, grayscale mask PNGs, thumbnails
        ├─ enhance_service.py  source hash, analysis LRU, auto layer/metadata lifecycle, neutral picker
        ├─ engine/
        │    adjust.py       17 slider specs, presets, tone curves, CIELAB reference match, auto tone/WB
        │    auto_enhance.py calibrated analysis report, confidence-gated plan, audit decisions, plan apply
        │    scopes.py       luma waveform, RGB parade, Cb/Cr vectorscope (normalised, deterministic)
        │    vision.py       YOLOv8n ONNX inference + NMS, saliency
        │    masks.py        sky, subject, background, skin, faces, object box, brush strokes
        │    pipeline.py     blend modes, layer compositing, sky replacement, transforms, histogram
        └─ native_engine.py ──► rastergator/_native*.pyd/.so  (C++17: apply_adjustments, blend_layer)
```

The backend renders the **whole layer stack** for every preview, histogram, scope, thumbnail, helper input and export. `apply_adjustments` and `blend_layer` dispatch to the C++17 extension when present and otherwise run the identical NumPy/OpenCV reference implementation. Previews and scopes are cached in memory by a hash of document state; Auto Enhance source analysis is cached by original source hash + engine version + options, never by project id. The original upload is stored once as `assets/source.png`; Auto Enhance adds one ordinary adjustment layer plus compact versioned JSON metadata, and every other change is JSON plus mask/asset files. A project folder is plain files you can copy or back up.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the data model, API reference, algorithms, concurrency notes, limits and extension points, and [native/README.md](native/README.md) for the C++ build and parity details.

## Project layout

```
RasterGator.bat, run.ps1, run.sh     one-step launchers (auto-build native core on first run if possible)
rastergator/                        Python package (FastAPI backend + static frontend)
  native_engine.py                  native extension loader, status, fallback reporting
native/                             C++17 kernels, CMakeLists.txt, build.ps1/.bat/.sh, README.md
scripts/make_assets.py              regenerates the synthetic demo valley
scripts/make_skies.py               regenerates the synthetic sky plates
scripts/make_quality_fixtures.py    regenerates 22 procedural quality scenes; verifies all 28 CC0 fixture hashes
scripts/evaluate_quality_corpus.py  baseline metrics, before/after images, review sheets, 100% crops
scripts/benchmark_native.py         Python reference vs C++17 micro-benchmark (incl. Auto Enhance/scopes)
scripts/benchmark_history.py        revision capture, snapshot/restore, recovery, memory and disk-growth benchmark
tests/                              pytest backend suite: 141 fallback / 169 with native core (v1.4 studio, export, model and history tests included)
tests/fixtures/photo_quality/       28 CC0 fixtures + manifest (purpose, provenance, licence, SHA-256)
tests/e2e/                          optional Playwright browser tests (8 flows incl. persistent-history restart scenario)
docs/HISTORY_FORMAT.md              persistent revision/snapshot storage, transaction, recovery and API contract
docs/AUTO_ENHANCE_SPEC.md           authoritative Auto Enhance product/engineering contract
docs/IMAGE_QUALITY_BENCHMARKS.md    measured corpus baseline, thresholds, human 100% review, limits
docs/auto_enhance_baseline_v1.2.json  machine-readable analysis/plan/metrics baseline
docs/review/v1.2/                   before/after review sheets + native-pixel 100% crop sheet
docs/RESEARCH.md                    design research, theme rationale, references
docs/ARCHITECTURE.md                engineering deep-dive
docs/PROGRESS.md                    progress dashboard: features, metrics, limitations, roadmap
docs/screenshots/                   screenshots used in this README
CHANGELOG.md                        release history (Keep a Changelog)
THIRD_PARTY_NOTICES.md              model + dependency licenses
.vscode/                            launch configs, tasks (incl. native build), test settings
requirements.txt                    runtime dependencies (+ pybind11 for the optional native build)
requirements-dev.txt                + pytest, httpx, playwright
```

### For reviewers: where to look

| Goal | Start here |
|---|---|
| Product / UX assessment | This README, [docs/RESEARCH.md](docs/RESEARCH.md), screenshots above |
| Current progress, metrics, risks, roadmap | [docs/PROGRESS.md](docs/PROGRESS.md) and [GitHub issues](https://github.com/shambrain/RasterGator/issues) |
| Engineering & API review | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| C++ / Visual Studio review | [native/README.md](native/README.md), `native/src/rastergator_native.cpp`, `tests/test_native.py` |
| Release history | [CHANGELOG.md](CHANGELOG.md) and [Releases](https://github.com/shambrain/RasterGator/releases) |

## Testing

```bash
# Backend + API + quality + scopes + history + v1.4 suite (141 passed, 33 skipped in fallback: native + opt-in models + E2E)
pip install -r requirements-dev.txt
python -m pytest -q

# Force pure-Python fallback explicitly
# PowerShell: $env:RASTERGATOR_NATIVE="0"; python -m pytest -q

# Build native kernels, then run everything including native parity (169 passed, 5 skipped)
.\native\build.ps1             # Windows
./native/build.sh              # macOS / Linux
python -m pytest -q

# Quality corpus baseline + review artifacts
python scripts/make_quality_fixtures.py --check
python scripts/evaluate_quality_corpus.py --write-images C:\temp\rg-quality --json docs\auto_enhance_baseline_v1.2.json

# Optional browser flows (11 tests; needs Google Chrome or `playwright install chromium`)
# PowerShell: $env:RG_E2E="1"; python -m pytest tests/e2e -q
pytest tests/e2e -q

# Optional real-model integration tests (skipped unless the folder contains the two pinned ONNX files)
# PowerShell: $env:RASTERGATOR_REAL_MODEL_DIR="C:\path\to\models"; python -m pytest tests/test_v14_real_models.py -q
python -m pytest tests/test_v14_real_models.py -q
```

The backend suite covers adjustment mathematics, presets, auto tone/white balance, reference matching, every mask algorithm on synthetic images, brush stroke add/subtract/feather, project store atomicity and validation, upload handling (RGBA and EXIF), the full HTTP contract, export formats, transforms, detection, auto/brush masks, retouch copy semantics, sky/reference/overlay uploads, render caching and path-safety checks. v1.2 adds pure Auto Enhance analysis/planning tests, API lifecycle tests (idempotent apply, replace/remove, metadata sync on PUT, stale hash/version/analysis 409s, WB picker), 28-fixture photographic-fidelity regression tests against measured thresholds, and scopes engine/API/cache/region tests. With the native module built, parity/dispatch tests cover every adjustment case, all nine blend modes and the Auto Enhance plan against the Python reference and verify the public API dispatches to C++. v1.3 adds core history storage/transaction/retention/migration/failure-injection tests and API snapshot/restore/409 tests; the optional Playwright suite drives a real uvicorn server with Chrome: persistent-history desktop/mobile edit → Auto Enhance → mask → snapshot → sky opacity → reload → restore/undo/redo → snapshot rename/delete → backend restart, plus desktop editing/export/reload, layer grip drag-reorder, mobile drawer, the complete Auto Enhance flow (import preference ON, undo/redo, amount/intent/toggles, picker, analysis modal, remove/retry, preference OFF), import failure + Retry with a clean project, and Scopes card/modal/region sampling on desktop and phone.

v1.4 adds `tests/test_v14_models.py` (model registry checksum/size/cancel/disable/remove lifecycle, local HTTP install, job manager, runtime adapters with fake ONNX sessions), `tests/test_v14_models_api.py` (opt-in install/cancel/verify/remove routes), `tests/test_v14_studio_api.py` (10-theme token contrast, alpha-aware renders, background removal/replacement/restore, exact outside-mask preservation for object cleanup and heal/clone, previews, denoise, upscale canvas + history, depth/blur, text candidates, face-detail honesty, Auto Enhance v2 plans/apply and legacy compatibility), `tests/test_v14_export.py` (presets/sizing/resampling/sharpen/estimate, alpha flatten/preserve WebP, EXIF/XMP/IPTC/ICC preserve/remove + orientation normalisation, batch frozen state, download safety and cancel), and `tests/test_v14_real_models.py` (opt-in MI-GAN/BiRefNet inference, provider checks and disabled-model refusal). Playwright adds a desktop welcome-task → Studio → Auto Enhance v2 preview/apply → cleanup → Model Manager → collapsible/resizable workspace → export estimate + batch flow, a template + new-theme persistence flow, and a mobile Studio drawer/export/Model Manager sheet flow.

GitHub Actions runs on Ubuntu and Windows: first the pure-Python fallback suite, then the native build (MSVC on Windows, GCC + CMake on Linux), then the full native suite and a meta/boot check. Real-model tests stay skipped unless `RASTERGATOR_REAL_MODEL_DIR` is provided.

## Privacy, limits and notes

- **Local by default.** The server listens on `127.0.0.1` only. No analytics, no remote fonts, no CDN assets, no telemetry. Nothing is downloaded at startup; the only outbound requests are explicit model installs you start from Model Manager, from pinned HTTPS URLs in `model_manifest.json` and verified against the pinned byte size and SHA-256 before activation. Do not expose the server to untrusted networks without your own authenticated proxy.
- **Input limits:** up to 80 MB and 80 megapixels; JPEG, PNG, WebP, TIFF, BMP and other Pillow-readable images. EXIF orientation is applied; transparency is flattened onto white for source photos.
- **Non-destructive:** the original is preserved as `source.png`; retouch writes `retouch_*.png` copies; masks are separate grayscale PNGs. Old mask/retouch files are kept (no garbage collection yet).
- **Undo history** remains a fast 45-step in-memory stack per tab, while **persistent history** (issue #3) stores immutable revisions and named snapshots in `history/` across reloads and backend restarts. Restoring a revision or snapshot is itself a new revision; undo after a restore returns to the pre-restore state. Auto Enhance, WB picks, masks, retouch, sky/reference/overlay and transforms all record revisions. History storage is bounded (latest 100 ordinary revisions, 100 named snapshots, 50 MiB revision-data budget per project; override with `RASTERGATOR_HISTORY_MAX_REVISIONS`, `RASTERGATOR_HISTORY_MAX_SNAPSHOTS`, `RASTERGATOR_HISTORY_BUDGET_BYTES`). Asset/mask garbage collection is intentionally out of scope.
- **Auto Enhance is conservative, not omniscient:** it works on the 8-bit sRGB working source (JPEG white balance baked in; RAW/HDR/ICC pending issue #6), abstains when neutral evidence is weak/mixed or a warm/cool/night look is deliberate, never applies automatic clarity/dehaze/sharpen/denoise, and uses global skin/face caps rather than regional rewrites. Photo-detail and 100% crops of this release are recorded in `docs/review/v1.2/` and `docs/IMAGE_QUALITY_BENCHMARKS.md`.
- **Scopes** sample the current render (or a labelled mask/auto region) and are cached per render hash; they are 8-bit sRGB diagnostics and deliberately omit a universal skin-tone target line.
- **Native parity nuance:** the grain slider uses a C++ `mt19937` noise field rather than NumPy's generator, so grain texture is statistically identical but not bit-identical; all other adjustments and blend modes stay within 1–5 levels of the Python reference. Native kernels are optional; the Python path always works.
- **AI assistance is classical + optional small models:** YOLOv8n at 320 px for detection, GrabCut and colour heuristics for sky/subject/object masks, Haar cascades for faces, OpenCV Telea inpainting for retouch, and deterministic fallbacks for every AI Studio tool (GrabCut matte, Telea inpaint/heal, clone stamp, non-local-means denoise, Lanczos upscale, local face detail, relative depth proxy, MSER text candidates). Opt-in installable ONNX models are MI-GAN (inpainting) and BiRefNet Lite (subject matte) only; everything else stays non-installable with an honest status. Tricky photos may need a brush stroke; that is exactly why masks stay editable and visible.
- **Model and export limits:** no neural denoise/upscale/face restoration, OCR, depth model or generative fill ships installable in 1.4; those routes either use documented classic fallbacks or return a clear 409/503. Working pipeline is 8-bit sRGB; RAW/16-bit/HDR/wide-gamut output is deferred. Batch export jobs are in-memory for the running session and write files under `data/exports/batch_<id>/`; restarting the app does not resume interrupted batches. ONNX Runtime is optional at runtime: if it is missing, explicit neural requests report that honestly and classic fallbacks remain available. Model downloads are the only feature that needs the internet.
- **Persistent history is single-process/local-first by design** (no multi-user collaboration). Concurrent browser tabs send a server-side expected-head precondition and receive `409 stale_head` instead of silently overwriting newer work; reload before continuing. RAW/HDR/ICC remain pending issue #6. Named snapshots and pinned revisions are never silently deleted to satisfy a quota; over-budget history is reported in the UI and API.
- **Third-party models:** the bundled `yolov8n.onnx` is from Ultralytics (AGPL-3.0). Optional installable MI-GAN and BiRefNet Lite weights are MIT-licensed and not bundled; restricted/non-commercial candidates are never downloaded by default. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). All other code and the native C++ sources in this repository are MIT-licensed. The demo and sky images are procedurally generated and contain no personal photos.

## Design research & credits

The interface, palette system, Focus mode and calm interactions are grounded in published human-factors research; all sources are linked in [docs/RESEARCH.md](docs/RESEARCH.md). Highlights:

- Weiser & Brown on calm technology; Case's *Calm Technology* principles;
- Sweller (cognitive load), Kahneman (attention & effort), Hick (choice reaction time), Fitts (target size/distance), Mark et al. (cost of interruptions);
- Maule, Hockey & Bdzola (decision-making under time pressure);
- Elliot & Maier (context-dependent colour psychology), Ulrich et al. (nature and stress recovery), Piepenbrock et al. (positive display polarity), WCAG 2.2 contrast and target-size guidance.

Built with Python, FastAPI, OpenCV, NumPy, Pillow, Pydantic and optional ONNX Runtime. Native kernels use C++17 + pybind11, built with Visual Studio / CMake. No frontend framework, bundler or external runtime assets.

## Created by Deveg

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="rastergator/static/img/deveg-logo-light.png">
  <img src="rastergator/static/img/deveg-logo.png" alt="Deveg" width="190">
</picture>

RasterGator is designed and developed by **Deveg** ([@shambrain](https://github.com/shambrain)).

## License

MIT — see [LICENSE](LICENSE). Third-party components, including the bundled YOLOv8n ONNX model (Ultralytics, AGPL-3.0), are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
