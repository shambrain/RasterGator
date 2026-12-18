# RasterGator Native (C++17)

The optional `rastergator._native` extension moves the two hottest pixel kernels of the Python engine into dependency-free C++17, built with Visual Studio (MSVC + CMake) on Windows or GCC/Clang + CMake on macOS/Linux.

| Kernel | Python reference | What the C++ kernel does |
|---|---|---|
| `apply_adjustments(img_bgr, adjustments, tone_lut)` | `engine/adjust.py → _apply_adjustments_python` | Full 17-slider tone/colour pipeline: display-RGB white balance + exposure + soft highlight shoulder → CIELAB conversion → highlight/shadow/white/black shaping → dehaze percentiles → contrast + tone curve LUT → vibrance/saturation/temperature/tint → unsharp clarity → fade + vignette → sharpen → deterministic grain → Lab→sRGB uint8. Bilateral noise reduction stays in OpenCV and is passed in prefiltered. |
| `blend_layer(base, top, mask, opacity, mode)` | `engine/pipeline.py → _blend_layer_python` | All nine blend modes (`normal`, `multiply`, `screen`, `overlay`, `soft_light`, `darken`, `lighten`, `luminosity`, `color`), mask multiplication and opacity, including CIELAB luminosity/colour blending. |

The extension only depends on **pybind11** and the Python headers; it does not link OpenCV, NumPy C headers or any runtime DLL beyond the standard MSVC/glibc runtime.

## Design

- **Parallel by rows.** Each per-pixel pass and Gaussian blur pass is split into row chunks across `min(hardware_concurrency, 12)` threads (`std::thread`); the Python GIL is released by pybind11 while the kernels run.
- **No hidden global state.** Every call allocates its own output array; thread count is the only shared setting (`RASTERGATOR_NATIVE_THREADS` overrides it).
- **Gaussian blur** is a separable float filter with `BORDER_REFLECT_101` and a 3.25σ radius, used for clarity, sharpening and the grain field.
- **Parity is tested.** `tests/test_native.py` compares every kernel against the Python reference across sliders, presets and all blend modes. Non-grain adjustments stay within ~0.3 levels mean and 1–3 levels max; blend modes within ~0.8 mean and 3–5 max. Grain uses a C++ `mt19937` noise field instead of NumPy's generator, so the texture pattern differs while tone and statistics match; the test checks low-pass parity and mean brightness.
- **Safe fallback.** Python imports the extension lazily in `rastergator/native_engine.py`. If it is missing (not built, wrong Python ABI, `RASTERGATOR_NATIVE=0`), or if a native call throws, the engine quietly uses the original NumPy/OpenCV code and records the last error in `/api/meta → native.error`.
- **Auto-build on launch.** `run.ps1`, `RasterGator.bat` and `run.sh` try a best-effort first-run build when the extension is missing and CMake + a compiler are present. Set `RASTERGATOR_NO_NATIVE=1` to skip.

## Build on Windows with Visual Studio

Requirements: **Visual Studio 2019/2022/2026 Build Tools or IDE** with the *Desktop development with C++* workload (MSVC + Windows SDK + CMake), and the project `.venv` with `requirements.txt` installed (`pybind11` is included).

```powershell
# From the repository root
.\native\build.ps1            # or: powershell -ExecutionPolicy Bypass -File native\build.ps1
# Debug build / clean rebuild
.\native\build.ps1 -Config Debug
.\native\build.ps1 -Clean
```

The script:
1. finds the newest Visual Studio with C++ tools and its bundled CMake via `vswhere`;
2. configures `native/` with the `Visual Studio 18 2026` (or `17 2022` / `16 2019`) x64 generator, pointing CMake at the repo's `.venv` Python and the pybind11 CMake package;
3. builds `Release` with MSBuild;
4. outputs `rastergator/_native.cp311-win_amd64.pyd` and leaves the generated solution in `native/build/` (`RasterGatorNative.slnx` with Visual Studio 2026 / CMake 4, or `RasterGatorNative.sln` with Visual Studio 2019/2022).

Open the generated solution in Visual Studio to edit/debug the C++ directly; `rastergator_native.cpp` is a normal `MODULE` library target with `pybind11` headers. VS Code tasks/launch entries are in `.vscode/`.

Verify the module is active:

```powershell
.venv\Scripts\python.exe -c "from rastergator import native_engine; print(native_engine.native_status())"
# → {'available': True, 'name': 'RasterGator Native', 'compiler': 'MSVC 1952', 'threads': 12, 'kernels': ['apply_adjustments', 'blend_layer'], ...}
```

The UI shows **C++17 · N threads** in the status bar and Help popover when active; otherwise it shows **Python core**.

## Build on macOS / Linux

```bash
./native/build.sh
```

Needs CMake ≥ 3.20, a C++17 compiler and Python development headers (installed with standard Python builds / `python3-dev`). The extension is written to `rastergator/_native*.so`.

## Benchmark

```powershell
.venv\Scripts\python.exe scripts\benchmark_native.py
```

Reference run on a 12-thread Windows machine (MSVC 19.52, 1600×1067 demo valley):

| Kernel / pipeline | Python + NumPy/OpenCV | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` (Daylight Pop, full-res) | 264.3 ms | 87.7 ms | **3.0×** |
| `blend_layer` overlay + mask (full-res) | 141.7 ms | 4.8 ms | **29.6×** |
| Render 2 adjustment layers @1400 px preview | 490.9 ms | 141.8 ms | **3.5×** |
| Render 2 adjustment layers full-res export | 639.5 ms | 150.2 ms | **4.3×** |

`luminosity` / `color` blending is CPU-bound on sRGB↔CIELAB gamma conversions and is about 2× faster than Python; the channel-wise modes benefit most.

## Environment variables

| Variable | Effect |
|---|---|
| `RASTERGATOR_NATIVE=0` (or `false`/`off`) | Never import the C++ module; force the pure Python/Numpy/OpenCV path. |
| `RASTERGATOR_NATIVE_THREADS=N` | Override the worker-thread cap (default `min(CPU cores, 12)`). |
| `RASTERGATOR_NO_NATIVE=1` | Used by launchers to skip the automatic first-run build. |

## CI

`.github/workflows/ci.yml` runs the backend suite twice on Ubuntu and Windows:

1. with `RASTERGATOR_NATIVE=0` (pure Python fallback; native parity tests are skipped),
2. then builds the native module (MSVC via `native/build.ps1` on Windows, GCC + CMake via `native/build.sh` on Linux) and runs the full suite including `tests/test_native.py` with `RASTERGATOR_NATIVE=1`.

Compiled extensions and `native/build/` are git-ignored; only source, CMake and build scripts are committed.
