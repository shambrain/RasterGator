# RasterGator — progress & analysis dashboard

_Last updated: 2026-12-25 - version 1.4.0 - branch `feat/v1.4-ai-restoration-studio` - PR pending to `research/v1.4-ai-restoration-roadmap`_

This page is the single source of truth for **what exists today, how it is verified, what is still rough, and what comes next**. It is written so a reviewer, collaborator or future session can assess the project quickly and pick up work without re-reading the whole codebase.

## 1. At a glance

| Item | Current state |
|---|---|
| App | RasterGator — calm, local-first, non-destructive photo editor |
| Version | **1.4.0** (`rastergator/__init__.py`, `pyproject.toml`) |
| Stack | Python 3.11 · FastAPI · NumPy / OpenCV / Pillow · **C++17 native extension (pybind11 + CMake + Visual Studio)** · dependency-free ES-module SPA |
| Compute core | Optional C++17 kernels for `apply_adjustments` + `blend_layer`, automatic Python fallback. Status shown in-app (`C++17 · N threads` / `Python core`) and via `/api/meta → native` |
| Desktop / mobile | 4-column desktop with independently collapsible/resizable tools and inspector panels, responsive tablet, phone drawer with pinch & double-tap zoom; 10 themes (six original + Crimson Studio, Old Master, Graphite Blue, Lagoon Calm); automated WCAG AA text/action contrast checks |
| Data | Local only: `data/projects/<id>/project.json`, `assets/`, `masks/`, `thumb.jpg`, and `history/` (immutable `.json.gz` revisions, `index.json` + backup, named `snapshots/index.json`, `pending/` transaction journals); no account, cloud, telemetry or CDN |
| Model | Bundled YOLOv8n ONNX (12.4 MB, Ultralytics AGPL-3.0) for on-device object detection; optional, explicit-install MI-GAN inpainting (28.1 MB) and BiRefNet Lite matte (224 MB) with pinned SHA-256 (MIT), executed via ONNX Runtime (DirectML/CUDA/CPU) and never loaded or downloaded at startup |
| Automated tests | **169 passed, 5 skipped** with native built (local) + **141 passed, 33 skipped** pure-Python fallback + **11 Playwright browser flows** passed (optional `RG_E2E=1`, desktop + mobile, including v1.4 Studio/export/model-manager flows) + 4 opt-in real ONNX model tests passed locally with `RASTERGATOR_REAL_MODEL_DIR` |
| CI | GitHub Actions on Ubuntu + Windows, Python 3.11 — fallback tests → native build (GCC / MSVC) → native tests → boot check. **Green** on PR #11 runs [50488839459](https://github.com/shambrain/RasterGator/actions/runs/50488839459), [50489329037](https://github.com/shambrain/RasterGator/actions/runs/50489329037) and [50491320884](https://github.com/shambrain/RasterGator/actions/runs/50491320884) (latest verified code commit `d0dc5fa`: Ubuntu 1m49s, Windows 3m27s). Later review/test-only commits re-run the same workflow; live status is on PR #11 checks. |
| Native benchmark (12 threads, MSVC 19.52, 1600×1067) | Adjustments **3.4×**, overlay blend **24.9×**, 2-layer preview **4.0×**, full-res export **3.1×**, Auto Enhance apply plan **3.5×** vs Python reference; analysis 261 ms, plan 0.04 ms, scopes@720 49 ms |
| Code size (approx.) | Backend Python ~2.8k lines · native C++/CMake 0.8k · frontend JS/CSS/HTML ~3.6k · tests ~3.8k Python · docs ~2.2k Markdown + 28 CC0 fixtures |
| License | MIT for project code; third-party notices in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) |
| Releases | `v1.1.0` released; v1.2.0 merged via PR #11 (`ed9ff12`); v1.3.0 on `feat/v1.3-persistent-history` pending review/merge |
| Open backlog | 10 tracked issues across **v1.2 - Speed & workflow**, **v1.3 - History & recovery** and **v2.0 - Formats & distribution** (section 6) |

## 2. Requirement traceability (original brief → status)

| Original requirement | Status | Where / evidence |
|---|---|---|
| Calm, local-first, non-destructive photo editor with a simple frontend and capable backend | ✅ Done | `rastergator/static/` + `rastergator/app.py` + `engine/`; original kept as `assets/source.png`; retouch writes `retouch_*.png`; undoable layers |
| Real image processing / backend, no mockups | ✅ Done | 17 sliders, 6 curves, 8 presets, 9 blend modes, CIELAB reference match, GrabCut/colour/saliency masks, YOLOv8n DNN, Telea inpaint, full-res export |
| Real auto-masking, object detection, reference cloning | ✅ Done | Masks tab: Subject, Sky, Background, Skin, Faces, Objects; YOLO boxes → GrabCut mask; Tone ref tab → CIELAB stats layer with strength; reference **palette matching** not content cloning (documented) |
| Sky replacement | ✅ Done | Sky tab with 3 synthetic plates + uploads; strength / feather / flip; own mask; refined 2026-12-18 mask logic preserves blue mountains |
| Layers, presets, undo/redo, autosave, persistence | ✅ Done | Layers panel with drag grip reorder; 45-step in-memory undo/redo; autosave + `Ctrl+S`; project JSON + assets; recents with thumbnails |
| App icon at repo root | ✅ Done | `rastergator.png` (also `rastergator/static/img/rastergator.png`, favicon, logo) |
| 1 default + 5 additional themes from icon palette | ✅ Done | RasterGator Day (default), Blue Hour, Paper Calm, Forest Mist, Slate Studio, Midnight Contrast; measured contrast table in [RESEARCH.md](RESEARCH.md#52-six-themes-one-default--five-grounded-in-the-icon-palette) |
| Soothing, compatible with sudden / time-based work, grounded in real research | ✅ Done | Calm Focus, count-up session timer, Calm brief, autosave, undo, no modals except export, reduced motion, time-pressure & calm-tech citations in [RESEARCH.md](RESEARCH.md) |
| Public GitHub repo with original photos excluded | ✅ Done | Synthetic demo/sky assets generated by scripts; `.gitignore` covers `data/`, `.venv`, compiled native artifacts; no personal photos committed |
| *Follow-up:* modern, efficient, fluent; Python + C++; Visual Studio | ✅ Done in 1.1.0 | `native/` C++17 kernels + CMake + `build.ps1` (MSVC/VS), benchmark 3–30×; command palette, drag reorder, pinch/double-tap, acrylic/Fluent styling; README + native README |
| *Follow-up:* complete app info & progress on GitHub | ✅ This update | Repo description/topics, README badges & status table, `CHANGELOG.md`, this dashboard, release, milestones + issues |
| *v1.2:* calibrated Auto Enhance + import preference + analysis audit (#8) | ✅ Done | `engine/auto_enhance.py`, `enhance_service.py`, `/enhance/*` API, top-bar/card/modal/neutral picker UI, 6-file tests + E2E; documented in `AUTO_ENHANCE_SPEC.md` / `ARCHITECTURE.md` |
| *v1.2:* photographic-fidelity regression corpus (#9) | ✅ Done | 28 CC0 fixtures + manifest/generator, `evaluate_quality_corpus.py`, measured thresholds, baseline JSON, 100% crop review (`docs/IMAGE_QUALITY_BENCHMARKS.md`) |
| *v1.2:* waveform, RGB parade, vectorscope (#10) | ✅ Done | `engine/scopes.py`, `/scopes` endpoint with regions/cache/8-bit sRGB labels, right-panel card + modal + palette + mobile E2E |
| *v1.3:* persistent revision history, named snapshots, recovery & retention (#3) | Done | `rastergator/history.py`, `history/` storage with crash-safe journal/recovery, history + snapshot API, all mutation capture/grouping, History card/modal/dialogs, expected-head 409 conflicts, migration/retention/quota, 25 history tests + desktop/mobile restart E2E; see [HISTORY_FORMAT.md](HISTORY_FORMAT.md) |

## 3. Feature status detail

### 3.1 Projects & workflow
| Feature | Status | Notes / gaps |
|---|---|---|
| Upload import (JPEG, PNG, WebP, TIFF, BMP…), EXIF orientation, RGBA flatten on white | ✅ | Pillow decode; limits 80 MB / 80 MP / min side 16 px |
| Drag-and-drop file import | ✅ | Replaces current project after flushing pending saves |
| Demo project (synthetic valley with kites for detection) | ✅ | `POST /api/projects/demo`; generated by `scripts/make_assets.py` |
| Recent projects popover + empty-state recents + thumbnails | ✅ | Server thumbs refreshed on save; delete from Recent |
| Rename project / layer | ✅ | Project name input; layer name input in Layers |
| Autosave + save-state pill + `Ctrl+S` + unload/visibility flush | ✅ | Serialized sync loop; race-safe preview sequence numbers; flush before project switch |
| Undo / redo + persistent history | Done | 45-step in-memory undo/redo for speed + persistent immutable revisions and named snapshots in `history/` across reloads/restarts; undo/redo/restore operations are revisions; expected-head 409 prevents stale-tab overwrite; History panel desktop/mobile |
| Export JPEG / PNG / WebP full-res + quality | ✅ | Export modal; verified PNG 1600×1067 magic in E2E |
| Export presets / batch export | ⬜ | Issue #2 |
| Drag-to-reorder layers | ✅ | Grip handle on non-base cards; base pinned; undoable; Up/Down kept for keyboard/touch |
| Per-layer mask assignment | ✅ | New mask file on every mask/brush action so undo can point back |

### 3.2 Image engine
| Area | Status | Implementation |
|---|---|---|
| 17 slider adjustments + tone curves | ✅ | `engine/adjust.py`; native C++ port with parity tests (non-grain mean diff ~0.2–0.3 levels) |
| 8 Looks presets | ✅ | Set slider values only; swatches in UI |
| Auto tone / auto WB | ✅ | Preserved expert quick tools: Lab percentile / gray-world slider hints only; Auto Enhance is the calibrated one-click path |
| Calibrated one-click Auto Enhance | ✅ | `engine/auto_enhance.py` + `enhance_service.py`; confidence-gated WB, lift-only scene-aware exposure, skin/face caps, zero auto detail faders; one editable auto layer, idempotent apply, analysis modal, neutral picker, undoable import preference ON by default. Evidence in `IMAGE_QUALITY_BENCHMARKS.md` |
| Reference match | ✅ | CIELAB mean/std match with clamped contrast ratio, strength 0–100; Python only today (native kernel proposed in #1) |
| Photographic scopes (#10) | ✅ | `engine/scopes.py` + cached `/scopes` endpoint: luma waveform, RGB parade, Cb/Cr vectorscope; whole image / layer masks / auto regions; 8-bit sRGB labels; right card + modal + palette + mobile E2E; no universal skin-tone target line |
| Layer compositing / 9 blend modes | ✅ | Native `blend_layer` (incl. Lab luminosity/color); Python fallback |
| Sky replacement | ✅ | Colour + top-connectivity + GrabCut; guard keeps blue foreground; feather/strength/flip; mask editable |
| Auto masks | ✅ | Sky / Subject / Background / Skin / Faces / Object. Quality is heuristic on unusual images; brush is the escape hatch |
| Detection | ✅ | YOLOv8n ONNX @320 via `cv2.dnn`; COCO 80 classes; NMS 0.45; boxes → chips + canvas boxes; down-weight ordering limitation documented |
| Brush masks | ✅ | Add/subtract, size, hardness, feather; each stroke stored as `brush_*.png` |
| Retouch | ✅ | Telea inpainting on a copy; undo restores prior `base_asset` |
| Transforms | ✅ | Rotate 90°, flip H/V, centre crop presets computed for rotated frames; applied to preview/original/histogram/export |
| Mask-quality upgrades | ⬜ | Possible ONNX segmentation + better sky edge handling in v2.0 exploration (see #1/#6); v1.2 adds deterministic GrabCut seeding and confidence/abstention reporting in Auto Enhance analysis |

### 3.3 Frontend / UX
| Feature | Status | Notes |
|---|---|---|
| Canvas stage: zoom/pan, split compare `/`, hold original `\` | ✅ | Wheel/buttons zoom, Space/middle/Alt drag, split handle; original endpoint follows transform |
| Fluent command palette (`Ctrl+K`) | ✅ | Fuzzy token search, groups, swatches, keyboard nav, acrylic panel; Auto Enhance (apply/re-analyse/pick/analysis/remove), Preferences, Scopes and theme commands; tested in E2E |
| Six themes + persistence | ✅ | `localStorage`; contrast measured (≥ 4.5:1 key text pairs) |
| Calm Focus (`F`), reduced motion | ✅ | Hides inspector/secondary actions; OS + in-app toggle |
| Responsive phone drawer | ✅ | ≤ 760 px overlay drawer; tap rail opens, tap photo strip closes, Tools toggles |
| Touch pinch zoom + double-tap zoom | ✅ | Pointer-event based, no external library; tested in E2E (double tap) + manual synthetic pinch probe |
| Accessibility | Partial | Skip link, ARIA labels/pressed states, focus rings, live toasts, reduced motion, analysis/scopes/history modal labels + close/Esc, history dialog focus trap/return, labelled restore/delete actions, 32 px+ targets. Full axe automation/200% zoom audit remains issue #4 |
| Walkthrough video + end-user guide | ⬜ | Issue #7 |

### 3.4 Native / Visual Studio
| Item | Status |
|---|---|
| C++17 kernels `apply_adjustments`, `blend_layer` | ✅ `native/src/rastergator_native.cpp` (~600 lines) |
| Threading (row-parallel, 12-thread cap, env override) | ✅ |
| Python dispatch + per-call safe fallback + status | ✅ `rastergator/native_engine.py`; `/api/meta.native`; UI badge + Help row |
| Visual Studio build (MSVC + CMake, VS 2019/2022/2026 detection) | ✅ `native/build.ps1` / `build.bat`; generated solution `.slnx` (VS 2026) / `.sln` (older) |
| Launcher auto-build | ✅ `run.ps1`, `RasterGator.bat`, `run.sh` (best effort; skip with `RASTERGATOR_NO_NATIVE=1`) |
| Parity tests | ✅ 27 tests (`tests/test_native.py`) — 14 adjustment scenarios, grain statistics, 9 blend modes × mask × opacity, resize, tiny images |
| CI native builds | ✅ Ubuntu GCC + Windows MSVC jobs build and run native suite; fallback suite runs first |
| Benchmark script | ✅ `scripts/benchmark_native.py` |
| Mask/reference kernels in C++ | ⬜ Issue #1 |

## 4. Verification (re-run on any change)

```powershell
# From the repo root, with .venv Python 3.11
.venv\Scripts\python.exe -m pytest -q                       # native built: 141 passed, 1 skipped (E2E)
$env:RASTERGATOR_NATIVE="0"; .venv\Scripts\python.exe -m pytest -q   # fallback: 113 passed, 29 skipped
Remove-Item Env:RASTERGATOR_NATIVE
$env:RG_E2E="1"; .venv\Scripts\python.exe -m pytest tests/e2e -q     # 8 passed
.venv\Scripts\python.exe scripts\benchmark_history.py        # history latency/memory/disk table
.venv\Scripts\python.exe scripts\benchmark_native.py         # timings table
```

Current evidence (2026-12-19, v1.2 local verification):

- **Native suite:** `141 passed, 1 skipped` in ~46 s (includes 22 history core tests, 11 history API tests, Auto Enhance pure/API/quality, 21 scopes tests, native parity + Auto Enhance native-plan parity).
- **Fallback suite (`RASTERGATOR_NATIVE=0`):** `113 passed, 29 skipped` in ~48 s.
- **Playwright (`RG_E2E=1`):** `8 passed` (~60 s) - original desktop/layer-drag/mobile flows, Auto Enhance full flow, import-failure retry, scopes desktop/mobile, and persistent-history desktop/mobile scenario (import, Auto Enhance, grouped slider autosave, sky mask, named snapshot, sky opacity, reload, snapshot restore, layer/mask verification, undo/redo, snapshot create/rename/delete, backend restart, remaining timeline/snapshot restore).
- **Fixture integrity:** `scripts/make_quality_fixtures.py --check` → `28 files`, all CC0, SHA-256 verified.
- **Quality baseline:** `docs/auto_enhance_baseline_v1.2.json` (28 fixtures, analysis + plan + metrics + output hashes, fallback path of record) and review sheets in `docs/review/v1.2/`; human 100% crop pass recorded in [IMAGE_QUALITY_BENCHMARKS.md](IMAGE_QUALITY_BENCHMARKS.md).
- **Benchmark (12 threads, MSVC 19.52):** `apply_adjustments` 271.8→78.9 ms (3.4×), overlay blend 131.4→5.3 ms (24.9×), 2-layer render @1400 492.5→122.0 ms (4.0×), full-res 605.8→195.3 ms (3.1×), Auto Enhance apply plan 177.4→51.3 ms (3.5×), analyze 261.3 ms, plan 0.04 ms, scopes@720 49.1 ms.
- **CI:** v1.2 PR #11 was green on Ubuntu and Windows and merged as `ed9ff12`. v1.3 runs on the `feat/v1.3-persistent-history` PR are recorded in section 4 after push; fallback -> native build (GCC/MSVC) -> native tests -> boot check.
- **Manual/automation probes:** import Auto Enhance ON by default, one undo removes it, redo/undo persists metadata to server, Amount/Intent/toggles re-plan without stacking, picker marks manual edit, analysis modal shows 18 decisions, Remove/undo/toolbar re-apply, preference OFF leaves new imports untouched, failure toast Retry succeeds with clean project; scopes tabs/regions/modal/mobile fit with no console errors.
- **History benchmark (`scripts/benchmark_history.py`, 800x600 layered project, 15 commits):** capture median 79.7 ms, snapshot compression median 0.12 ms, history list median 3.3 ms, snapshot create median 9.0 ms, restore median 49.4 ms, startup recovery 2.2 ms, ~1.0 KB history growth per commit, 42.7 KB current / 67.7 KB peak traced memory to list 200 revisions. Full details in [HISTORY_FORMAT.md](HISTORY_FORMAT.md).
- **History recovery/failure tests:** journal write failure, project save failure, index interruption with recovery on a fresh app instance, stale journal cleanup, uncommitted orphan snapshot cleanup, corrupt index rebuild from immutable snapshots, corrupt single revision isolation with checksum mismatch, corrupt snapshot record rejection, missing mask and retouched base asset refusal without project mutation, quota overrun with pinned snapshot retained, legacy migration baseline, same-process app-object restart and real backend process restart in Playwright.
- **Contrast check:** unchanged six themes still pass 4.5:1 for key text pairs (RESEARCH.md).
- **Responsive no-overflow checks:** 1440, 1280, 768, 740×360, 390×844, 360×780 (E2E covers 390×844 and 740×360 after v1.2 additions).

## 5. Architecture & code map (for reviewers)

```
rastergator/static (SPA ~4.1k lines) <-> rastergator/app.py (FastAPI)
                                                 + store.py (atomic local projects)
                                                 + history.py (revisions, transactions, recovery, snapshots, retention)
                                                 + enhance_service.py (source hash/cache, auto layer/meta, WB picker)
                                                 + engine/auto_enhance.py + scopes.py
                                                 + engine/adjust.py + pipeline.py (dispatch -> native)
                                                 + engine/masks.py + vision.py (OpenCV/YOLO)
                                                 + native_engine.py -> rastergator._native (C++17)
                                                 ├─ store.py (atomic local projects)
                                                 ├─ enhance_service.py (source hash/cache, auto layer/meta, WB picker)
                                                 ├─ engine/auto_enhance.py + scopes.py (calibrated plan, scopes)
                                                 ├─ engine/adjust.py + pipeline.py (dispatch → native)
                                                 ├─ engine/masks.py + vision.py (OpenCV/YOLO)
                                                 └─ native_engine.py → rastergator._native (C++17)
native/src/rastergator_native.cpp (~600 lines) + CMakeLists.txt + build scripts
scripts/ (asset + quality fixture generators, corpus evaluator, benchmark)
tests/ (~5.5k lines + 28 CC0 fixtures + history tests) | docs/ (HISTORY_FORMAT, AUTO_ENHANCE_SPEC, IMAGE_QUALITY_BENCHMARKS, RESEARCH, ARCHITECTURE, PROGRESS, CHANGELOG)
```

Read next, depending on your goal:

- **Product / UX review:** [README.md](../README.md), [RESEARCH.md](RESEARCH.md), screenshots in `docs/screenshots/`.
- **Engineering review:** [ARCHITECTURE.md](ARCHITECTURE.md) (data model, API table, algorithms, native section).
- **Native/C++ review:** [native/README.md](../native/README.md), `native/src/rastergator_native.cpp`, `tests/test_native.py`.
- **History:** [CHANGELOG.md](../CHANGELOG.md).

## 6. Roadmap & open work (tracked on GitHub)

Milestones: **v1.2 — Speed & workflow** (due 2027-03-30) · **v2.0 — Formats & distribution** (due 2027-09-29).

| # | Issue | Milestone | Area | Priority | Effort | Why it matters |
|---:|---|---|---|---|---|---|
| 8 | [Calibrated one-click Auto Enhance](https://github.com/shambrain/RasterGator/issues/8) · [spec](AUTO_ENHANCE_SPEC.md) | v1.2 | Image quality / workflow | P0 | L | ✅ Implemented on `feat/v1.2-auto-enhance` (engine, API, toolbar/cards/modal/picker, import preference, tests). Keep issue open until PR acceptance/CI.
| 9 | [Photographic-fidelity regression corpus](https://github.com/shambrain/RasterGator/issues/9) | v1.2 | Quality / verification | P0 | M | ✅ 28 CC0 fixtures + measured thresholds + baseline JSON + 100% crop review; evidence in `IMAGE_QUALITY_BENCHMARKS.md`. Keep issue open until PR acceptance/CI.
| 10 | [Waveform, RGB parade & vectorscope](https://github.com/shambrain/RasterGator/issues/10) | v1.2 | Colour judgement | P2 | M | ✅ Engine + cached `/scopes` endpoint with regions/labels + right card/modal/palette + mobile E2E. Keep issue open until PR acceptance/CI.
| 1 | [Move mask pipelines & reference matching into C++17](https://github.com/shambrain/RasterGator/issues/1) | v1.2 | Performance | P0 | M | Still open follow-up: v1.2 profiled Auto Enhance/scopes and found no validated hot pixel loop worth porting; remaining mask/reference speedups still candidate. |
| 3 | [Persistent revision log & named snapshots](https://github.com/shambrain/RasterGator/issues/3) | v1.3 | Workflow / trust | P0 | M-L | Implemented on `feat/v1.3-persistent-history`: immutable revisions, crash recovery, named snapshots, retention/quota, History panel + desktop/mobile restart E2E. Keep issue open until PR acceptance/CI. |
| 2 | [Export presets & batch export queue](https://github.com/shambrain/RasterGator/issues/2) | v1.2 | Workflow | P1 | M | Repeating export settings and processing several projects is a common real-world task |
| 4 | [Accessibility: focus management, keyboard coverage, axe checks](https://github.com/shambrain/RasterGator/issues/4) | v1.2 | Accessibility | P1 | S–M | Close gaps in overlays (focus trap/return), automated checks and documentation |
| 7 | [60-second walkthrough video/GIF + end-user guide](https://github.com/shambrain/RasterGator/issues/7) | v1.2 | Docs / onboarding | P1 | S | Makes evaluation and first use frictionless; good first issue |
| 5 | [One-click Windows installer / portable build](https://github.com/shambrain/RasterGator/issues/5) | v2.0 | Distribution | P1 | L | Most Windows photographers should not need Python or Visual Studio to run the app |
| 6 | [RAW input, 16-bit pipeline, ICC colour management](https://github.com/shambrain/RasterGator/issues/6) | v2.0 | Image quality / formats | P2 | L | Unlocks serious RAW workflows; requires 16-bit/float considerations |

### Known limitations / risks to analyse

- **Model license:** YOLOv8n weights are AGPL-3.0. Fine for this open-source repo with notices, but a commercial/distributed installer (#5) should either comply or swap to a permissively licensed detector. Listed in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
- **Grain parity:** native grain uses `mt19937` and is statistically equivalent, not bit-identical to Python's NumPy noise. Documented and tested via low-pass parity.
- **Mask quality heuristics:** sky mask can still miss very unusual skies; subject mask falls back to saliency when no preferred COCO class is present. Hand brushes and editable masks are the mitigation; ONNX segmentation is a candidate for v2.0.
- **Auto Enhance is conservative, not a universal corrector:** it abstains on mixed/low-confidence WB and deliberate moods, caps skin/face changes globally rather than regionally, keeps clarity/dehaze/sharpen/denoise at 0, and works on 8-bit sRGB only (RAW/HDR/ICC pending #6). Real-photo corpus is 6 CC0 files plus 22 procedural scenes; a second physical display review remains a manual follow-up.
- **Photographic regression coverage:** v1.2 adds a 28-fixture CC0 corpus with measured thresholds, baseline JSON and native-pixel 100% crop review. It is a regression gate, not a guarantee across every camera/lens; extend with user-contributed license-cleared samples in issue #9 follow-up.
- **Scopes:** waveform/parade/vectorscope are 8-bit sRGB diagnostics of the current render or a labelled mask/auto region, cached per render hash. They intentionally draw no universal skin-tone vectorscope target line; scope computation remains Python/OpenCV.
- **YOLOv8n @ 320 px:** small objects and synthetic art can be misclassified (e.g. sun/moon labeled “kite”); model input size trade-off is intentional for CPU speed.
- **Single-user, single-process server:** localhost trust boundary; no auth, no multi-process collaboration. History mutations are serialized per project in-process; concurrent browser tabs use expected-head preconditions and receive 409 `stale_head` instead of silently overwriting newer work. Fine for local desktop use; do not expose on a LAN without a proxy.
- **Native build optional:** if no compiler/CMake is present, launchers skip the build and the app runs the Python fallback. Compiled `.pyd/.so` and `native/build/` are not in git.
- **In-memory undo** remains per-tab (45 steps) while persistent revisions/named snapshots survive reloads; **no RAW/HDR/ICC** yet, and **asset/mask garbage collection** is intentionally outside v1.3 history retention.

## 7. Decisions log (why things are the way they are)

| Decision | Reason |
|---|---|
| Python/FastAPI backend + dependency-free SPA (no Node build) | Fast iteration, local-only, trivial deployment; frontend stays small and inspectable |
| JSON project + raster files instead of a database | Human-readable, copyable, no migrations; matches "local-first plain files" promise |
| Optional native C++17 extension with identical Python fallback | Gets 3–30× speed-up without sacrificing portability or a reference oracle for parity tests |
| New mask file for every action | Makes undo/redo pointers safe without mutating history; small files acceptable |
| Visual Studio + CMake (pybind11), not a separate C++ app | Kernels live where the hot loops are; Python remains the orchestrator and API |
| Calm, time-aware UX with one accent colour | Grounded in calm-tech, cognitive load, time-pressure and polarity research; see RESEARCH.md |
| Light default theme + 5 alternatives with verified contrast | Positive-polarity legibility evidence, with user choice for low light, colour judgement and warmth |
| Auto Enhance = confidence-gated calibrated starting edit, auto-on-import ON, one undoable layer | Addresses common auto-enhance complaints (over-saturation, HDR-look, waxy skin, grey-world); failure abstains and leaves the original & user layers intact |
| Auto Enhance analysis/planning/scopes stay Python/OpenCV | Profile shows no validated hot kernel worth porting; tuning/auditing heuristics is faster and avoids Python/native drift; pixel-changing render uses existing C++17 apply/blend kernels with parity tests |
| Scopes have explicit 8-bit sRGB labels and no universal skin-tone line | Current pipeline is baked sRGB; skin tone is contextual; region sampling is labelled and deterministic |
| History uses immutable compressed full-state snapshots + named pointers (no JSON patches, no image copies) | Formats are versioned, checksums deterministic, restore validates dependencies/render, rollback is simple; JSON-patch replay would be fragile across evolving layers/adjustments and image copies would bloat disk |
| Expected-head precondition on every browser mutation; per-project in-process lock | Backward-compatible for older API clients, prevents stale-tab overwrite with a clear 409, and keeps local-first single-process scope without a collaboration subsystem |

## 8. Open questions for the next cycle

1. **Primary audience for 1.2:** casual/enthusiast photographers (favour packaging + docs) vs power users (favour history/batch/RAW)? The backlog currently balances both.
2. **Packaging approach (#5):** portable embedded-Python ZIP first (fast, no installer) vs MSIX/Inno installer first (nicer UX, signing overhead).
3. **Native model licensing:** keep YOLOv8n with AGPL notices, buy enterprise, or replace with a permissive detector (e.g. YOLOX/YOLO11 depending on license at the time) — affects #5 and detection quality.
4. **Segmentation upgrade:** is an additional ONNX subject/sky segmentation model worth ~10–30 MB and extra latency for noticeably better auto masks?
5. **Revision history format (#3):** decided for v1.3 - immutable compressed full-state snapshots with named snapshot pointers; JSON patches and multi-process collaboration remain out of scope.
6. **Auto Enhance intent (#8):** Natural is the default; preserve-mood and preserve-detail protections stay on. The feature must abstain when evidence is weak rather than force a universal look.
7. **Image-quality release gate (#9):** choose thresholds only after measuring the curated fixture corpus; do not invent SSIM/Delta-E thresholds without baseline evidence.

## 9. How this document stays current

- Update the “At a glance” version/commit/test counts, section 4 evidence and section 6 status whenever a release, CI result or backlog change lands.
- Record user-visible changes in [CHANGELOG.md](../CHANGELOG.md); record design reasons in [ARCHITECTURE.md](ARCHITECTURE.md) / [RESEARCH.md](RESEARCH.md).
- GitHub Issues + milestones are the live task board; this page is the snapshot and narrative.


---

## 10. Proposed v1.4 — AI restoration, pixel tools and workspace evolution

**Status: implemented on `feat/v1.4-ai-restoration-studio`; PR pending review against the `research/v1.4-ai-restoration-roadmap` branch.** The roadmap is documented in [AI_RESTORATION_RESEARCH.md](AI_RESTORATION_RESEARCH.md) (see section 13 for the as-built record). v1.3 was merged to `main` via PR #12.

| Workstream | Proposed scope | Priority | Current state |
|---|---|---:|---|
| Auto Enhance v2 | Preserve calibrated Natural correction; add modular diagnosis/plan/preview and optional, separate neural-restoration stages | P0 | **Implemented** — 7 profiles, plan/preview/apply, provenance; legacy `/enhance/*` compatible |
| Model manager/runtime | Versioned model registry, per-weight SHA-256 and licence metadata, opt-in downloads, ONNX/TFLite/NCNN adapters, bounded jobs, cancellation, progress and CPU fallback | P0 | **Implemented** — manifest/manager/jobs/ONNX adapters; TFLite/NCNN adapters not added |
| Background cutout/transparency | Better person/subject matte, editable hair/edge refinement, alpha-preserving PNG/WebP export and optional background replacement | P0 | **Implemented** — GrabCut + opt-in BiRefNet Lite, real alpha, transparent/solid/gradient/image backgrounds; mask is editable through existing layer-mask tools |
| Object removal | Click/box/brush selection, editable mask, previewed inpainting, exact outside-mask preservation and non-destructive history | P0 | **Implemented** — Telea fallback + opt-in MI-GAN, box/stroke/mask selection, exact outside-mask preservation, history |
| Photo upscale/denoise | Real-ESRGAN family and FFDNet candidates, tiled inference and measurable CPU/GPU resource handling | P0 | **Partly implemented** — NLM denoise + Lanczos upscale with preview/apply/history; FFDNet/Real-ESRGAN artifacts remain non-installable pending verified artifacts/licences |
| Text/logo/watermark cleanup | OCR candidate polygons + explicit user confirmation + mask-based inpainting | P1 | **Partly implemented** — MSER text-like candidate regions for review + explicit box/mask cleanup; OCR model deferred |
| Face restoration/depth effects | Opt-in face restore and depth/people masks with visible strength and provenance | P1 | **Implemented as labelled classic fallbacks** — local face detail (no synthesis), approximate relative depth mask + lens blur; GFPGAN/CodeFormer/MediaPipe remain non-installable |
| Onboarding and templates | First-launch task chooser and task-specific starting workflows; skippable and configurable | P1 | **Implemented** — inline 7-task chooser + 10 templates, skippable, persisted, re-openable from Home/Preferences/Ctrl+K |
| Workspace simplification | Contextual inspector, independently collapsible panels, fewer duplicate cards, stable primary actions | P1 | **Implemented** — collapsible/resizable persisted tools & inspector panels, collapsible Studio sections, compact modal/sheet layouts |
| Four themes | Crimson Studio, Old Master, Graphite Blue and Lagoon Calm; preserve the existing six themes | P1 | **Implemented** — 10 themes with automated WCAG AA ≥ 4.5:1 token contrast checks |
| Export expansion | Export presets, resize/resampling/metadata/alpha options and batch queue; later formats only after pipeline support | P1 | **Implemented (8-bit sRGB)** — 7 presets, resize/aspect/percent/resample/sharpen, estimate, metadata toggles, alpha/WebP, frozen batch queue/cancel/retry; RAW/16-bit/HDR deferred |

### Current v1.3 release gate

- PR #12: open, mergeable, not merged; head **0e91f2230451c33e2bbbe8fd50772ad7ccae0cd5**.
- CI run 50503024956: reported green on Ubuntu and Windows.
- Reported final-head verification: 113 passed / 29 skipped (Python fallback), 141 passed / 1 skipped (native MSVC), 8 Playwright E2E flows, 28 CC0 fixture hashes verified.
- Codex code review: final-head review reported no findings. Codex security review did not start; no security report exists.
- v1.4 features are implemented on the feature branch with API/UI wiring, regression coverage, full-resolution export/alpha checks and persistence/history tests; keep them marked as release-candidate until PR review and CI on the feature branch are green and the PR is merged.

### Model and licensing decisions to preserve

- Rembrandt application code is GPL-3.0-or-later. Do not copy or adapt its application code into RasterGator's MIT codebase.
- Rembrandt's own third-party notice separately lists MediaPipe model assets (Apache-2.0), FFDNet (MIT), MI-GAN ONNX (MIT), and a compact Real-ESRGAN asset (BSD-3-Clause). Verify the exact upstream asset, version, hash and redistribution terms before bundling.
- Real-ESRGAN source code declares BSD-3-Clause, but its released model-weight licensing requires a separate artifact-level review.
- Do not bundle BRIA RMBG-2.0/3.0 or CodeFormer non-commercial weights in a commercial model pack without permission. DFDNet's repository does not currently provide a clear licence for redistribution.
- Current bundled YOLOv8n ONNX remains listed as AGPL-3.0 in THIRD_PARTY_NOTICES.md; any future commercial distribution must resolve that dependency explicitly.
- Remini's public materials describe user-visible enhancement, not its private Web model architecture or weights. Do not claim Remini model parity without a measurable independent benchmark.

### Implementation constraints

- Keep Python/FastAPI as orchestration, OpenCV/NumPy/Pillow as deterministic image-processing foundation, C++17 for profiled hot kernels, and model runtimes behind adapters.
- No Java runtime solely for marketing; preserve a versioned local API/CLI contract.
- No silent model downloads, no mandatory large neural dependency, and no background model inference on project open.
- Every AI result must be previewable, cancellable, reversible, layer/mask-backed and written into v1.3 persistent history.
- Test CPU fallback and actual provider selection. Include AMD GPU validation and report memory/latency rather than assuming acceleration.
- Keep RAW, 16-bit/float, ICC/wide-gamut and HDR as a separately gated format-pipeline project.

**Reference:** [AI restoration and pixel-tools research](AI_RESTORATION_RESEARCH.md).


### Research documentation change record

- Research branch: research/v1.4-ai-restoration-roadmap.
- Documentation PR: [#13](https://github.com/shambrain/RasterGator/pull/13), open and stacked on the v1.3 history branch while PR #12 remains open.
- Research document commit: acdc117c85677f0bcba9c6bc094db07012a4751d.
- Progress addendum commit: cce916a136371de3de2b3879917b81ab66c71af4.
- PR #13 CI run 50508359478 was in progress at the last status check; do not claim it is green until the run concludes.

### 10.1 v1.4 implementation verification (2026-12-25)

- **Code:** `rastergator/model_manifest.json`, `model_registry.py`, `model_runtime.py`, `jobs.py`, `studio_service.py`, `export_service.py`; routes in `app.py`; RGBA/alpha rendering in `engine/pipeline.py`; expanded history state/dependency tracking in `history.py`; source metadata extraction/normalisation in `store.py`; Studio UI, models modal, expanded export modal, welcome chooser, collapsible/resizable workspace in `static/`; 4 new theme token blocks in `static/css/app.css`.
- **API surface (additive to v1.2/v1.3):**
  - `GET /api/models`, `GET /api/models/{id}`, `POST /api/models/{id}/install|verify|disable|enable`, `DELETE /api/models/{id}`, `POST /api/models/unload`, `GET /api/jobs`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/cancel`.
  - `POST /api/projects/{pid}/studio/auto-enhance/analyze|preview|apply`; `POST .../studio/background`, `.../studio/background-asset`, `.../studio/object-remove`, `.../studio/detect-text`, `.../studio/heal-clone`, `.../studio/denoise`, `.../studio/upscale`, `.../studio/face-restore`, `.../studio/depth`, `.../studio/depth-blur`.
  - `GET /api/projects/{pid}/export` (extended options), `GET .../export/estimate`, `POST /api/export/batch`, `GET /api/exports/{batch_id}/{filename}`; alpha-aware `GET .../render` (`png`/`webp` keep real alpha for transparent projects).
- **Opt-in models verified for install:** MI-GAN `migan_pipeline_v2.onnx` (28,079,181 bytes, SHA-256 `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b`, HF `andraniksargsyan/migan` rev `406830d0fa60666da0071c342ad2fbc8f30c5c64`) and BiRefNet Lite `birefnet_lite.onnx` (224,005,088 bytes, SHA-256 `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333`, HF `onnx-community/BiRefNet_lite-ONNX` rev `de15b22ba131738a16dff04aab8bdf8dc32e3ac1`); both MIT per model cards. All other manifest candidates are non-installable with honest statuses; CodeFormer/DFDNet/BRIA RMBG-2.0 stay restricted.
- **Measured locally (Windows, AMD RX 6700 XT, `onnxruntime-directml 1.24.4`, 768×512 test image):** MI-GAN DML cold 641 ms / warm 203 ms (CPU 1,866 ms); BiRefNet Lite DML cold 7.25 s / warm 1.17 s. BiRefNet's fused DML decoder graph failed with `0x8007000E`; using unfused DML kernels (`ORT_DISABLE_ALL`) for BiRefNet on DML is stable and fast. CPU keeps full graph optimisation.
- **Tests:** fallback backend **141 passed, 33 skipped**; native backend **169 passed, 5 skipped**; Playwright **11 passed** (8 existing flows updated for 10 themes + 3 new v1.4 flows); 4 opt-in real-model tests pass locally with `RASTERGATOR_REAL_MODEL_DIR` set (skipped otherwise). New suites: `tests/test_v14_models.py` (14), `tests/test_v14_models_api.py` (1), `tests/test_v14_studio_api.py` (7), `tests/test_v14_export.py` (6), `tests/test_v14_real_models.py` (4, opt-in).
- **Explicitly deferred / not claimed:** FFDNet, Real-ESRGAN, GFPGAN, SAM 2, PaddleOCR and MediaPipe adapters; neural super-resolution, neural denoise, generative face restoration, OCR/depth models; RAW/16-bit/HDR/wide-gamut export; persistent cross-restart batch queues; TFLite/NCNN runtimes. Classic fallbacks are real deterministic implementations and are labelled with `synthesized: false` and a reason; no universal auto-stack was added.
- **Release state:** branch `feat/v1.4-ai-restoration-studio` is stacked on `research/v1.4-ai-restoration-roadmap` (PR #13 remains open research). No merge to `main` is implied; live CI and review status belong on the new v1.4 PR.
