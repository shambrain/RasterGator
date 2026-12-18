# Changelog

All notable changes to RasterGator are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/) (`MAJOR.MINOR.PATCH`).

## [Unreleased]

Planned work is tracked as GitHub issues and summarised in [docs/PROGRESS.md](docs/PROGRESS.md#roadmap). Nothing is merged to `main` without passing the fallback + native test jobs on Windows and Linux.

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
