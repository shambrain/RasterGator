# RasterGator

**Calm, capable photo editing — local, private and non-destructive.**

RasterGator is a complete local-first photo editor with a deliberately simple frontend and a real Python image-processing backend. Layers, precise masks, sky replacement, colour-reference matching, retouching and on-device object detection all run on your computer. No accounts, no subscriptions, no cloud, no telemetry.

![RasterGator workspace with the demo valley, Adjust panel, histogram and Calm brief](docs/screenshots/workspace.jpg)

| Masks, detection & hand tools | Layers & sky replacement | Phone layout |
|---|---|---|
| ![Mask panel with detected objects](docs/screenshots/masks.jpg) | ![Layers panel with sky replacement](docs/screenshots/layers-sky.jpg) | ![Mobile masks drawer](docs/screenshots/mobile-masks.jpg) |

## What it does

- **Non-destructive layers** — Base Grade plus any number of adjustment layers, sky replacement layers, image overlays and colour-reference layers. Each has visibility, opacity, blend mode (9 modes), masks, duplicate/reorder/delete.
- **17 real adjustments** — exposure, contrast, highlights, shadows, whites, blacks, temperature, tint, vibrance, saturation, clarity, dehaze, sharpen, noise reduction, fade, vignette and grain, plus 6 tone curves. Every slider is applied in NumPy/OpenCV on the server; nothing is a CSS filter.
- **8 Looks** — one-click starting points (Clean Original, Daylight Pop, Soft Portrait, Golden Hour, Film Fade, Forest Calm, Mono Contrast, Night Neon) that only set sliders, so you can keep refining.
- **Auto tone & auto white balance** — analyse the current photo locally and suggest slider values; they never bake anything in.
- **Masks**
  - **Auto selection:** Subject, Sky, Background, Skin, Faces (Haar cascades) and Objects.
  - **Real object detection:** YOLOv8n ONNX via OpenCV DNN, on device. Click a detected box or chip to turn it into a GrabCut object mask.
  - **Hand refinement:** mask brush with add/subtract, size, hardness and feather; tinted mask overlay; per-layer mask thumbnails; each stroke is a new undoable mask file.
- **Sky replacement** — colour + connectivity + GrabCut sky matte; three bundled synthetic sky plates or upload your own; strength, edge feather and mirror controls; the sky is an editable layer with its own mask.
- **Tone reference** — upload a photo you love and RasterGator matches its light, contrast and colour palette using CIELAB statistics, with a strength slider.
- **Image overlays** — add transparent PNG/WebP overlays (frames, light leaks, textures) as their own blendable, maskable layers.
- **Retouch (Heal)** — paint over small distractions; OpenCV inpainting runs on a new copy (`retouch_*.png`) so the original source is never modified. Undo restores the previous copy.
- **Frames** — non-destructive 90° rotation, horizontal/vertical flip and centre crop presets, applied consistently to the original preview, edited render, histogram and export.
- **Full-resolution export** — JPEG, PNG or WebP at native resolution with optional quality, named `<project>_rastergator.<ext>`.
- **Calm Focus mode (`F`)** — hides the inspector and secondary chrome so the photo gets the room.
- **Before / after** — hold `\` or the Original button for the original; `/` toggles a draggable split comparison.
- **Autosave & undo/redo** — edits save quietly to local project files; undo covers 45 steps including masks, retouch copies, presets, layers, transforms and auto tone. Reload the page or reopen the project and it is all still there.
- **Six themes** — one default plus five calm options drawn from the icon's blue → cyan → mint/green palette, each with verified WCAG AA text contrast.
- **Responsive & accessible** — four-column desktop → tablet → phone with a slide-in tool drawer; no horizontal overflow from 360 px up; keyboard shortcuts, focus rings, ARIA labels, reduced-motion respect and an in-app toggle.

## Quick start

Requirements: **Python 3.10+** (tested on Python 3.11) on Windows, macOS or Linux. No Node.js or frontend build is needed; the frontend is plain HTML/CSS/JS served by the backend.

### Windows

Double-click **`RasterGator.bat`**, or from PowerShell:

```powershell
.\run.ps1
```

The first launch creates `.venv`, installs `requirements.txt`, then opens <http://127.0.0.1:8765> in your browser. Later launches start immediately. Pass `--no-browser`, `--port 8800` or `--data D:\Photos\RasterGator` if you like.

### macOS / Linux

```bash
./run.sh
```

### Manual

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m rastergator
```

Open <http://127.0.0.1:8765>. The demo valley button creates a ready-to-edit synthetic project, so there is nothing to upload to start exploring.

- **Projects** are stored in `./data` by default (`RASTERGATOR_DATA` or `--data` changes it). `data/` is git-ignored and never leaves your machine.
- **The AI model** (`yolov8n.onnx`, ~12.7 MB) is bundled in `rastergator/static/assets/models/` — detection works offline. If it is missing, everything else still works and detection simply returns no objects.
- **Your photos** are only read when you open them. Nothing is uploaded anywhere.

## Try this in two minutes

1. Click **Try the demo valley**.
2. In **Looks**, choose **Daylight Pop** or **Golden Hour** — then fine-tune the sliders in **Adjust**.
3. Open **Masks** → **Objects** to see real YOLOv8n detections (kites in the demo; people, animals, vehicles and more in your own photos). Click a box to turn it into a mask.
4. Pick **Mask** in Hand tools and paint a stroke; try **Subtract**; press `Ctrl+Z` to step back.
5. Open **Sky** and choose **Golden Calm** — the sky becomes its own layer with a mask. Adjust strength in **Layers**.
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

## Keyboard shortcuts

| Keys | Action |
|---|---|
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
| `Esc` | Close popovers, export dialog or mobile drawer |

Everything is also reachable by mouse or touch. On phones, tapping a rail icon opens the tool drawer; tapping the visible photo strip closes it.

## How it works

```
rastergator/static   dependency-free SPA: canvas stage, panels, autosave, undo/redo, themes
        │  JSON + multipart on 127.0.0.1
rastergator/app.py   FastAPI endpoints, validation, content-hash render cache
        ├─ store.py     atomic project JSON, assets, grayscale mask PNGs, thumbnails
        └─ engine/
             adjust.py   17 slider specs, presets, tone curves, CIELAB reference match, auto tone/WB
             vision.py   YOLOv8n ONNX inference + NMS, saliency
             masks.py    sky, subject, background, skin, faces, object box, brush strokes
             pipeline.py blend modes, layer compositing, sky replacement, transforms, histogram
```

The backend renders the **whole layer stack** with NumPy/OpenCV for every preview, histogram, thumbnail, helper input and export. Previews are cached in memory by a SHA-1 of document state. The original upload is stored once as `assets/source.png`; every other change is JSON plus mask/asset files. A project folder is plain files you can copy or back up.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the data model, API reference, algorithms, concurrency notes, limits and extension points.

## Project layout

```
RasterGator.bat, run.ps1, run.sh     one-step launchers
rastergator/                        Python package (backend + static frontend)
scripts/make_assets.py              regenerates the synthetic demo valley
scripts/make_skies.py               regenerates the synthetic sky plates
tests/                              pytest backend suite (38 tests)
tests/e2e/                          optional Playwright browser tests
docs/RESEARCH.md                    design research, theme rationale, references
docs/ARCHITECTURE.md                engineering deep-dive
docs/screenshots/                   screenshots used in this README
.vscode/                            launch configs, tasks, test settings
requirements.txt                    runtime dependencies
requirements-dev.txt                + pytest, httpx, playwright
```

## Testing

```bash
# Backend + API suite (38 tests, ~12 s)
pip install -r requirements-dev.txt
python -m pytest -q

# Optional browser flows (needs Google Chrome or `playwright install chromium`)
# PowerShell: $env:RG_E2E="1"    bash: RG_E2E=1
pytest tests/e2e -q
```

The backend suite covers adjustment mathematics, presets, auto tone/white balance, reference matching, every mask algorithm on synthetic images, brush stroke add/subtract/feather, project store atomicity and validation, upload handling (RGBA and EXIF), the full HTTP contract, export formats, transforms, detection, auto/brush masks, retouch copy semantics, sky/reference/overlay uploads, render caching and path-safety checks. The optional Playwright suite drives a real uvicorn server with Chrome on desktop (adjust → preset → masks/brush/undo → sky → theme → Focus → compare → PNG export → reload persistence) and mobile (no horizontal overflow, drawer, theme and export sheets, landscape).

`python -m pytest -q` runs backend tests only; the browser tests are skipped unless `RG_E2E=1`.

## Privacy, limits and notes

- **Local by default.** The server listens on `127.0.0.1` only. No analytics, no remote fonts, no CDN assets, no network calls outside your machine. Do not expose the server to untrusted networks without your own authenticated proxy.
- **Input limits:** up to 80 MB and 80 megapixels; JPEG, PNG, WebP, TIFF, BMP and other Pillow-readable images. EXIF orientation is applied; transparency is flattened onto white for source photos.
- **Non-destructive:** the original is preserved as `source.png`; retouch writes `retouch_*.png` copies; masks are separate grayscale PNGs. Old mask/retouch files are kept (no garbage collection yet).
- **Undo history** lives in memory per tab (45 steps) and resets on reload; your saved project does not.
- **AI assistance is classical + small-model:** YOLOv8n at 320 px for detection, GrabCut and colour heuristics for sky/subject/object masks, Haar cascades for faces, OpenCV Telea inpainting for retouch. Tricky photos may need a brush stroke; that is exactly why masks stay editable and visible.
- **Undo history, multi-tab editing and RAW/HDR** are out of scope for 1.0. Concurrent tabs editing the same project use last-write-wins.
- **Third-party model:** the bundled `yolov8n.onnx` is from Ultralytics (AGPL-3.0); see [LICENSE](LICENSE). All other code in this repository is MIT-licensed. The demo and sky images are procedurally generated and contain no personal photos.

## Design research & credits

The interface, palette system, Focus mode and calm interactions are grounded in published human-factors research; all sources are linked in [docs/RESEARCH.md](docs/RESEARCH.md). Highlights:

- Weiser & Brown on calm technology; Case's *Calm Technology* principles;
- Sweller (cognitive load), Kahneman (attention & effort), Hick (choice reaction time), Fitts (target size/distance), Mark et al. (cost of interruptions);
- Maule, Hockey & Bdzola (decision-making under time pressure);
- Elliot & Maier (context-dependent colour psychology), Ulrich et al. (nature and stress recovery), Piepenbrock et al. (positive display polarity), WCAG 2.2 contrast and target-size guidance.

Built with Python, FastAPI, OpenCV, NumPy, Pillow and Pydantic. No frontend framework, bundler or external runtime assets.

## License

MIT — see [LICENSE](LICENSE). The bundled YOLOv8n ONNX model retains its own license (Ultralytics, AGPL-3.0).
