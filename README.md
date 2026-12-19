# RasterGator

[![CI](https://github.com/shambrain/RasterGator/actions/workflows/ci.yml/badge.svg)](https://github.com/shambrain/RasterGator/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/shambrain/RasterGator?label=release&color=0b3dff)](https://github.com/shambrain/RasterGator/releases)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Native](https://img.shields.io/badge/native-C%2B17%20%C2%B7%20MSVC%20%2F%20CMake-6f42c1)](native/README.md)
[![Tests](https://img.shields.io/badge/tests-66%20native%20%C2%B7%2039%20fallback%20%C2%B7%203%20E2E-2ea043)](#testing)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Calm, capable photo editing — local, private and non-destructive.**

> **Project dashboard:** [docs/PROGRESS.md](docs/PROGRESS.md) — feature status, verified metrics, limitations, roadmap and open issues.
>
> **Next image-quality milestone:** [calibrated one-click Auto Enhance](docs/AUTO_ENHANCE_SPEC.md) is planned, not shipped in 1.1 — [implementation #8](https://github.com/shambrain/RasterGator/issues/8) · [photo-fidelity suite #9](https://github.com/shambrain/RasterGator/issues/9) · [professional scopes #10](https://github.com/shambrain/RasterGator/issues/10).
>
> **Changes:** [CHANGELOG.md](CHANGELOG.md) · **Releases:** [v1.1.0](https://github.com/shambrain/RasterGator/releases) · **Issues:** [backlog](https://github.com/shambrain/RasterGator/issues)

| App info | |
|---|---|
| Version / status | **1.1.0** — active · CI green on Windows and Linux |
| Stack | Python 3.11 · FastAPI · NumPy / OpenCV / Pillow · **C++17 native kernels** (pybind11 + CMake + Visual Studio) · dependency-free ES-module SPA |
| Storage & privacy | Local files only (`data/projects/<id>/project.json`, assets, masks, thumbnails). No accounts, cloud, telemetry or CDN |
| Platforms | Windows (one-step launchers + Visual Studio native build), macOS, Linux; responsive desktop / tablet / phone UI |
| Tests | 66 with native C++ core · 39 pure-Python fallback (+ 28 native parity tests skipped) · 3 optional Playwright flows |
| License | MIT for project code · YOLOv8n model + dependencies noted in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) |

RasterGator 1.1 is a complete local-first photo editor with a deliberately simple, Fluent-inspired frontend and a real Python + C++17 image-processing backend. Layers, precise masks, sky replacement, colour-reference matching, retouching and on-device object detection all run on your computer. No accounts, no subscriptions, no cloud, no telemetry.

The hot pixel kernels now also ship as a native **C++17 extension built with Visual Studio (MSVC + CMake)** — about **3× faster adjustments and 30× faster blending**, with an automatic trickle-down to the original NumPy/OpenCV engine whenever the extension is not built.

![RasterGator workspace with the demo valley, Adjust panel, histogram, native badge and Calm brief](docs/screenshots/workspace.jpg)

| Fluent command palette (Ctrl+K) | Masks, detection & hand tools |
|---|---|
| ![Command palette searching for mask commands](docs/screenshots/command-palette.jpg) | ![Mask panel with detected objects](docs/screenshots/masks.jpg) |

| Layers & sky replacement | Phone layout with tool drawer |
|---|---|
| ![Layers panel with sky replacement and drag grips](docs/screenshots/layers-sky.jpg) | ![Mobile masks drawer with native badge](docs/screenshots/mobile-masks.jpg) |

## What's new in 1.1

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
- **Auto tone & auto white balance** — analyse the current photo locally and suggest slider values; never baked in. A unified confidence-calibrated, one-click Auto Enhance workflow (including optional auto-on-import) is planned for 1.2; see [the specification](docs/AUTO_ENHANCE_SPEC.md) and [issue #8](https://github.com/shambrain/RasterGator/issues/8).
- **Masks**
  - **Auto selection:** Subject, Sky, Background, Skin, Faces (Haar cascades) and Objects.
  - **Real object detection:** YOLOv8n ONNX via OpenCV DNN, on device. Click a detected box or chip to turn it into a GrabCut object mask.
  - **Hand refinement:** mask brush with add/subtract, size, hardness and feather; tinted mask overlay; per-layer mask thumbnails; each stroke is a new undoable mask file.
- **Sky replacement** — colour + connectivity + GrabCut sky matte; three bundled synthetic sky plates or upload your own; strength, edge feather and mirror controls; the sky is an editable layer with its own mask.
- **Tone reference** — upload a photo you love; RasterGator matches its light, contrast and colour palette with CIELAB statistics and a strength slider.
- **Image overlays** — transparent PNG/WebP overlays (frames, light leaks, textures) as their own blendable, maskable layers.
- **Retouch (Heal)** — paint over small distractions; OpenCV inpainting runs on a new copy (`retouch_*.png`) so the source is never modified; undo restores the previous copy.
- **Frames** — non-destructive 90° rotation, flips and centre crop presets, applied consistently to the original preview, edited render, histogram and export.
- **Full-resolution export** — JPEG, PNG or WebP at native resolution, named `<project>_rastergator.<ext>`.
- **Calm Focus mode (`F`)** — hides the inspector and secondary chrome so the photo gets the room.
- **Before / after** — hold `\` or the Original button; `/` toggles a draggable split comparison.
- **Autosave & undo/redo** — edits save quietly to local files; undo covers 45 steps including masks, retouch copies, presets, layers, reorders, transforms and auto tone. Reload the page or reopen the project and everything is still there.
- **Six themes** — one default plus five calm options drawn from the icon's blue → cyan → mint/green palette, each verified to WCAG AA text contrast.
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

1. Click **Try the demo valley**.
2. In **Looks**, choose **Daylight Pop** or **Golden Hour** — then fine-tune in **Adjust**.
3. Press `Ctrl+K`, type `mask`, press Enter to jump to **Masks**; click **Objects** to see real YOLOv8n detections (kites in the demo; people, animals, vehicles and more in your own photos). Click a box to turn it into a mask.
4. Pick **Mask** in Hand tools and paint a stroke; try **Subtract**; press `Ctrl+Z` to step back.
5. Open **Sky** and choose **Golden Calm** — the sky becomes its own layer with a mask. Adjust strength in **Layers**, and drag layer cards by their grip to reorder the stack.
6. Under **Tone ref**, upload a warm photo and watch the palette follow it; lower the strength if it is too strong.
7. Press `F` for **Calm Focus**, `/` for before/after split, and `Ctrl+E` to export a full-resolution PNG.
8. Reload the page — the project reopens from its local files.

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

All six verify at ≥ 4.5:1 for normal text on their surfaces (measured ratios are in [docs/RESEARCH.md](docs/RESEARCH.md#52-six-themes-one-default--five-grounded-in-the-icon-palette)). Calm, time-aware details include:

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
| `0` / `+` / `-` / scroll | Fit / zoom in / zoom out / zoom at pointer |
| `[` / `]` | Brush size |
| `Space` + drag, middle-drag, Alt-drag | Pan |
| Touch: pinch / double-tap | Zoom in and out around the gesture |
| Touch: drag when zoomed / tap rail / tap photo strip | Pan / open drawer / close drawer |
| `Esc` | Close command palette, popovers, export dialog or mobile drawer |

Everything is also reachable by mouse or touch. In Layers, drag the grip on a layer card to reorder; base grade and original always stay grounded. On phones, tapping a rail icon opens the tool drawer; tapping the visible photo strip closes it.

## How it works

```
rastergator/static   dependency-free SPA: canvas stage, panels, command palette, autosave, undo/redo, themes
        │  JSON + multipart on 127.0.0.1
rastergator/app.py   FastAPI endpoints, validation, content-hash render cache
        ├─ store.py     atomic project JSON, assets, grayscale mask PNGs, thumbnails
        ├─ engine/
        │    adjust.py   17 slider specs, presets, tone curves, CIELAB reference match, auto tone/WB
        │    vision.py   YOLOv8n ONNX inference + NMS, saliency
        │    masks.py    sky, subject, background, skin, faces, object box, brush strokes
        │    pipeline.py blend modes, layer compositing, sky replacement, transforms, histogram
        └─ native_engine.py ──► rastergator/_native*.pyd/.so  (C++17: apply_adjustments, blend_layer)
```

The backend renders the **whole layer stack** for every preview, histogram, thumbnail, helper input and export. `apply_adjustments` and `blend_layer` dispatch to the C++17 extension when present and otherwise run the identical NumPy/OpenCV reference implementation. Previews are cached in memory by a SHA-1 of document state. The original upload is stored once as `assets/source.png`; every other change is JSON plus mask/asset files. A project folder is plain files you can copy or back up.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the data model, API reference, algorithms, concurrency notes, limits and extension points, and [native/README.md](native/README.md) for the C++ build and parity details.

## Project layout

```
RasterGator.bat, run.ps1, run.sh     one-step launchers (auto-build native core on first run if possible)
rastergator/                        Python package (FastAPI backend + static frontend)
  native_engine.py                  native extension loader, status, fallback reporting
native/                             C++17 kernels, CMakeLists.txt, build.ps1/.bat/.sh, README.md
scripts/make_assets.py              regenerates the synthetic demo valley
scripts/make_skies.py               regenerates the synthetic sky plates
scripts/benchmark_native.py         Python reference vs C++17 micro-benchmark
tests/                              pytest backend suite (39 tests; +27 native parity tests when built)
tests/e2e/                          optional Playwright browser tests (3 flows)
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
# Backend + API suite (39 tests; native parity tests are skipped unless the module is built)
pip install -r requirements-dev.txt
python -m pytest -q

# Force pure-Python fallback explicitly
# PowerShell: $env:RASTERGATOR_NATIVE="0"; python -m pytest -q

# Build native kernels, then run everything including 27 parity tests (66 tests)
.\native\build.ps1             # Windows
./native/build.sh              # macOS / Linux
python -m pytest -q

# Optional browser flows (3 tests; needs Google Chrome or `playwright install chromium`)
# PowerShell: $env:RG_E2E="1"; python -m pytest tests/e2e -q
pytest tests/e2e -q
```

The backend suite covers adjustment mathematics, presets, auto tone/white balance, reference matching, every mask algorithm on synthetic images, brush stroke add/subtract/feather, project store atomicity and validation, upload handling (RGBA and EXIF), the full HTTP contract, export formats, transforms, detection, auto/brush masks, retouch copy semantics, sky/reference/overlay uploads, render caching and path-safety checks. With the native module built, 27 parity/dispatch tests compare every adjustment case and all nine blend modes against the Python reference and verify the public API dispatches to C++. The optional Playwright suite drives a real uvicorn server with Chrome on desktop (command palette → adjust → preset → masks/brush/undo → sky → themes → Focus → compare → PNG export → reload persistence), layer grip drag-reorder, and mobile (no horizontal overflow, drawer, palette, double-tap zoom, theme/export sheets, landscape).

GitHub Actions runs on Ubuntu and Windows: first the pure-Python fallback suite, then the native build (MSVC on Windows, GCC + CMake on Linux), then the full native suite and a meta/boot check.

## Privacy, limits and notes

- **Local by default.** The server listens on `127.0.0.1` only. No analytics, no remote fonts, no CDN assets, no network calls outside your machine. Do not expose the server to untrusted networks without your own authenticated proxy.
- **Input limits:** up to 80 MB and 80 megapixels; JPEG, PNG, WebP, TIFF, BMP and other Pillow-readable images. EXIF orientation is applied; transparency is flattened onto white for source photos.
- **Non-destructive:** the original is preserved as `source.png`; retouch writes `retouch_*.png` copies; masks are separate grayscale PNGs. Old mask/retouch files are kept (no garbage collection yet).
- **Undo history** lives in memory per tab (45 steps) and resets on reload; your saved project does not.
- **Native parity nuance:** the grain slider uses a C++ `mt19937` noise field rather than NumPy's generator, so grain texture is statistically identical but not bit-identical; all other adjustments and blend modes stay within 1–5 levels of the Python reference. Native kernels are optional; the Python path always works.
- **AI assistance is classical + small-model:** YOLOv8n at 320 px for detection, GrabCut and colour heuristics for sky/subject/object masks, Haar cascades for faces, OpenCV Telea inpainting for retouch. Tricky photos may need a brush stroke; that is exactly why masks stay editable and visible.
- **Undo history, multi-tab editing and RAW/HDR** are out of scope for 1.x. Concurrent tabs editing the same project use last-write-wins.
- **Third-party model:** the bundled `yolov8n.onnx` is from Ultralytics (AGPL-3.0); see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). All other code and the native C++ sources in this repository are MIT-licensed. The demo and sky images are procedurally generated and contain no personal photos.

## Design research & credits

The interface, palette system, Focus mode and calm interactions are grounded in published human-factors research; all sources are linked in [docs/RESEARCH.md](docs/RESEARCH.md). Highlights:

- Weiser & Brown on calm technology; Case's *Calm Technology* principles;
- Sweller (cognitive load), Kahneman (attention & effort), Hick (choice reaction time), Fitts (target size/distance), Mark et al. (cost of interruptions);
- Maule, Hockey & Bdzola (decision-making under time pressure);
- Elliot & Maier (context-dependent colour psychology), Ulrich et al. (nature and stress recovery), Piepenbrock et al. (positive display polarity), WCAG 2.2 contrast and target-size guidance.

Built with Python, FastAPI, OpenCV, NumPy, Pillow and Pydantic. Native kernels use C++17 + pybind11, built with Visual Studio / CMake. No frontend framework, bundler or external runtime assets.

## License

MIT — see [LICENSE](LICENSE). Third-party components, including the bundled YOLOv8n ONNX model (Ultralytics, AGPL-3.0), are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
