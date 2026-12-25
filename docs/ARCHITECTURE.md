# RasterGator architecture

RasterGator is a local-first, non-destructive photo editor. The frontend is a small, dependency-free single-page app; the backend is a FastAPI service that owns project files, image processing and rendering. There is no database, no build step, no CDN and no telemetry. All runtime traffic is local except explicit, opt-in model downloads from pinned HTTPS URLs (v1.4).

```
┌────────────────────────────────────────────┐
│  Browser SPA (rastergator/static)           │
│  index.html · css/app.css · js/app.js       │
│  canvas previews · pointer/brush input      │
└───────────────┬────────────────────────────┘
                │ JSON + multipart over HTTP (127.0.0.1)
┌───────────────▼────────────────────────────┐
│  FastAPI app (rastergator/app.py)           │
│  endpoints · validation · render cache      │
├───────────────┬────────────────────────────┤
│  ProjectStore │  Engine                    │
│  store.py     │  engine/pipeline.py        │
│  atomic JSON  │  engine/adjust.py          │
│  assets/masks │  engine/masks.py           │
│  thumbnails   │  engine/vision.py          │
│               │  native_engine.py          │
│               │        │                   │
│               │        ▼                   │
│               │  rastergator._native       │
│               │  C++17: apply_adjustments, │
│               │  blend_layer (optional)    │
└───────────────┴─────────────┬──────────────┘
                              │
                    data/projects/<id>/
                      project.json
                      assets/source.png, refs, skies, overlays, retouch copies
                      masks/*.png
                      thumb.jpg
```

## 1. Design rules

1. **Local-first and private.** Everything runs on the user's machine. The server binds `127.0.0.1` by default and the data directory never leaves the computer unless the user exports or copies it.
2. **Non-destructive by construction.** The original upload is written once as `assets/source.png`. Adjustments, sky replacements, overlays, masks and retouch copies are additive layers or new base assets. "Original" in the UI always means `original_asset` (default `asset:source.png`).
3. **The document is the source of truth.** All editable state is plain JSON. Masks and image assets are ordinary PNG/JPG/WEBP files. A project can be inspected, copied, backed up or versioned with normal file tools.
4. **Simple frontend, capable backend.** The browser handles drawing, pointer interaction and optimistic UI; all pixel math (blending, adjustments, AI inference, inpainting, export) happens in Python with NumPy, OpenCV and Pillow.
5. **Calm by default.** One clear next step per tab, progressive disclosure, predictable feedback, reversible actions, no interruptions. See [RESEARCH.md](RESEARCH.md).
6. **Cache by content.** Expensive renders are cached by a SHA-1 hash of document state; edits always produce a new state key.
7. **Fast where it matters, portable everywhere.** The two hottest pixel kernels (full adjustment pipeline, layer blending) have a dependency-free C++17 implementation built with Visual Studio/CMake; NumPy/OpenCV reference implementations remain the fallback and the parity oracle. See [native/README.md](../native/README.md).

## 2. Repository layout

```
rastergator/
  app.py                 FastAPI app factory, all HTTP routes, render cache, asset validation
  models.py              Pydantic request/response models (Layer, StateUpdate, AutoEnhance*, ScopesResponse, tool requests)
  enhance_service.py     source hashing, analysis LRU cache, auto layer/metadata lifecycle, neutral WB picker
  history.py             persistent revisions, atomic transactions, crash recovery, named snapshots, retention/compaction
  store.py               ProjectStore: project directories, atomic JSON, assets, masks, thumbnails
  native_engine.py       optional C++ extension loader, status, failure fallback reporting
  __main__.py            `python -m rastergator` launcher (port/host/data/browser flags)
  engine/
    adjust.py            slider specs, presets, tone curves, colour pipeline, auto tone, WB, reference match
    vision.py            YOLOv8n ONNX inference + NMS, saliency map (OpenCV contrib)
    masks.py             sky / subject / background / skin / faces / object masks, brush stroke engine
    pipeline.py          blend modes, layer compositing, sky replacement, transforms, histogram
    auto_enhance.py      calibrated Auto Enhance: analysis report, confidence-gated plan, audit decisions, plan apply
    scopes.py            pure luma waveform, RGB parade, Cb/Cr vectorscope (normalised grids, no pixel mutation)
  static/
    index.html           SPA shell and semantic markup
    css/app.css          6 themes + layout + responsive rules
    js/app.js            state, undo/redo, autosave, panels, stage drawing, pointer handling
    js/icons.js          inline SVG icon set
    img/rastergator.png  app icon / logo
    assets/
      demo/demo_valley.jpg
      skies/{azure_drift,golden_calm,pastel_dawn}.jpg
      models/yolov8n.onnx
native/
  CMakeLists.txt         pybind11 module target, VS 2019–2026 / GCC / Clang friendly, output to rastergator/
  src/rastergator_native.cpp  C++17 kernels: apply_adjustments + blend_layer, threaded rows, Lab maths
  build.ps1 / build.bat  Visual Studio (MSVC + CMake) build; writes the generated solution to native/build/
  build.sh               macOS / Linux CMake build
  README.md              native design, build, parity tolerances, benchmark, environment variables
scripts/
  make_assets.py         procedurally generates the synthetic demo landscape
  make_skies.py          procedurally generates the synthetic sky plates
  make_quality_fixtures.py      deterministic CC0 photo-quality fixture generator (22 synthetic + 6 real CC0)
  evaluate_quality_corpus.py    baseline metrics, before/after images, human 100% crop review sheets
  benchmark_native.py    Python reference vs C++17 micro-benchmark (incl. Auto Enhance + scopes)
  benchmark_history.py   revision capture, compression, listing, snapshot, restore, recovery, memory and disk growth
tests/
  conftest.py            fixtures (app, client, demo project, synthetic images)
  test_adjust.py         adjustments, presets, auto tone/WB, reference matching
  test_masks.py          every mask algorithm + brush stroke math + demo helpers
  test_store.py          persistence, atomic writes, assets, masks, validation, EXIF/RGBA
  test_api.py            HTTP contract, rendering, export, transforms, tools, security checks
  test_history.py              persistent history core: transactions, recovery, migration, retention, snapshots
  test_history_api.py          history/snapshot API, conflict preconditions, server mutation capture
  test_auto_enhance.py         pure engine: analysis determinism, planning, confidence/abstention, bounds
  test_auto_enhance_api.py     analyze/apply/idempotence/replace/remove/PUT metadata/stale source/WB picker
  test_auto_enhance_quality.py 28-fixture photographic-fidelity gates + provenance/provenance checks
  test_scopes.py               waveform/parade/vectorscope engine + scopes API/cache/region sampling
  test_history.py              revision storage, hashing, grouping, crash recovery, migration, snapshots, retention
  test_history_api.py          history/snapshot HTTP contracts, all mutation categories, 409 conflicts, restart recovery
  test_native.py         C++ vs Python parity + dispatch (skipped automatically when not built)
  fixtures/photo_quality/      28 CC0 fixtures + manifest.json (purpose, provenance, licence, SHA-256)
  e2e/test_ui_playwright.py  optional browser flows (RG_E2E=1): desktop, layer drag, mobile, Auto Enhance, failure/retry, scopes
docs/
  RESEARCH.md            design research and citations
  ARCHITECTURE.md        this file
  AUTO_ENHANCE_SPEC.md   product/engineering contract for v1.2 Auto Enhance
  HISTORY_FORMAT.md      v1.3 revision/snapshot storage, transaction/recovery protocol, API and measured limits
  IMAGE_QUALITY_BENCHMARKS.md  measured corpus baseline, thresholds, 100% crop review, native profile
  auto_enhance_baseline_v1.2.json  machine-readable analysis/plan/metrics baseline (28 fixtures)
  review/v1.2/           before/after review sheets and native-pixel 100% crop sheet
```

## 3. Data model

### Project directory

```
data/projects/<16-hex-id>/
  project.json
  thumb.jpg
  assets/
    source.png            immutable original upload (RGBA flattened onto white, EXIF orientation applied)
    ref_*.jpg             uploaded colour reference
    sky_*.jpg             uploaded custom sky
    overlay_*.png         uploaded overlay layer (alpha preserved)
    retouch_*.png         healed copy created by retouch (base_asset switches to this)
  masks/
    sky_*.png  subject_*.png  background_*.png  skin_*.png  faces_*.png  object_*.png  brush_*.png
  history/
    index.json                 ordered revision metadata + current history head + retention
    index.json.bak             previous valid manifest for index-corruption recovery
    revisions/
      <rev_id>.json.gz         immutable compressed editable-state snapshot + checksum
    snapshots/index.json       named snapshot pointers (no image copies)
    pending/<txn>.json         write-ahead transaction journal for crash recovery
```

`project.json` also carries a small storage-only marker: `"_history": {"schema_version": 1, "head_revision_id": "rev_…", "last_transaction_id": "txn_…", "state_hash": "sha256"}`. It is never accepted from the client and is the commit point that lets recovery decide whether a pending transaction rolled forward.

Masks are 8-bit grayscale PNGs at the project's native canvas resolution (white = affected). Every mask-producing action creates a **new** mask file so undo/redo can point back to previous masks without mutating history. Old mask files are left on disk (small, and useful for recovery).

### `project.json`

```json
{
  "id": "1425e37da5f64106",
  "name": "Demo Valley",
  "original_name": "demo_valley.jpg",
  "created_at": "2026-12-18T10:00:00Z",
  "updated_at": "2026-12-18T10:05:00Z",
  "canvas": { "width": 1600, "height": 1067 },
  "base_asset": "asset:source.png",
  "original_asset": "asset:source.png",
  "retouched": false,
  "selected_layer": "base",
  "layers": [
    {
      "id": "base", "type": "adjustment", "name": "Base Grade", "visible": true,
      "opacity": 1.0, "blend_mode": "normal", "mask": null, "reference_asset": null,
      "adjustments": { "exposure": 0.0, "contrast": 0, "tone_curve": "linear", "...": "17 sliders" }
    }
  ],
  "transform": { "rotate": 0, "flip_h": false, "flip_v": false, "crop": null },
  "ai": { "detections": [], "last_auto_mask": null }
}
```

`source` (size metadata) is still written for compatibility with early documents, but `canvas` is authoritative.

When Auto Enhance has been applied, the document also carries `auto_enhance` metadata: `schema`, `layer_id`, `engine_version`, `source_hash` (SHA-256 of immutable `source.png` bytes), `analysis_id`, `analyzed_at`, `applied_at`, `intent`, `amount`, `preferences`, `summary`, per-decision `confidence`, `abstentions`, `protections`, compact `analysis` report, `plan`, `current_values`, `manual_edited`, optional `wb_picks`, and `source_space`. No image arrays are stored there. The single fixed-id adjustment layer `auto_enhance` carries the editable slider values plus a small provenance marker (`engine_version`, `source_hash`, `analysis_id`, `intent`, `amount`). Analysis is cached in an LRU keyed by `source_hash + engine_version + options`, never by project id.

### Layers

Layers are evaluated bottom → top in array order (the SPA shows the list reversed, top first).

| `type` | Extra fields | Rendering |
|---|---|---|
| `adjustment` | `adjustments` (all 17 sliders + `tone_curve` + optional `reference_strength`) | Base look. With `reference_asset`: `reference_match(C, ref, strength)` instead of sliders. `blend_layer(C, adjusted, mask, opacity, blend_mode)`. |
| `sky` | `sky_asset` (`builtin:<file>` or `asset:sky_*.jpg`), `sky_strength` 0–100, `sky_feather` 0–12, `sky_flip` | `sky_replace` with the layer mask (if no mask, full frame), then optional blend mode. |
| `image` | `image_asset` (`asset:overlay_*.png`), mask, opacity, blend_mode | Resized overlay RGBA; alpha = overlay alpha × mask × opacity. |
| any + `reference_asset` | `reference_asset`, `reference_strength` in `adjustments` | CIELAB statistics match toward the reference; treated as an adjustment layer. |
| adjustment with id `auto_enhance` | standard slider values + optional `auto_enhance` provenance marker | The v1.2 Auto Enhance layer. There is at most one, inserted at index 1 above Base Grade and below user layers. Re-apply replaces it in place; DELETE removes only it. PUT edits to its sliders update `auto_enhance.current_values` and set `manual_edited`; omitting the layer or sending `auto_enhance: null` clears the record. |

### Raster conventions

- Images are BGR `uint8` in the engine (OpenCV convention); the API encodes JPEG/PNG/WEBP and the browser decodes them.
- `base_asset` is the working copy used for rendering (normally `source.png`, or a `retouch_*.png` copy). `original_asset` is never modified.
- Uploaded photos are decoded with Pillow, EXIF-transposed, RGBA flattened over white, and rejected if smaller than 16 px on a side, larger than 80 MP, or larger than 80 MB.
- Transforms (crop → rotate → flip) are applied once, after layer compositing, in both preview and export. Note the crop rectangle is in pre-rotation canvas coordinates.

## 4. Image engine

### 4.1 Adjustments — `engine/adjust.py`

- `ADJUSTMENT_SPECS` defines 17 sliders (range, step, default, group): exposure, contrast, highlights, shadows, whites, blacks, temperature, tint, vibrance, saturation, clarity, dehaze, sharpen, noise reduction, fade, vignette, grain. Defaults + `tone_curve` are in `DEFAULT_ADJUSTMENTS`.
- `apply_adjustments(img_bgr, adj)` is a single vectorised NumPy/OpenCV pass over the image: early-return copy for identity, optional bilateral noise reduction, exposure/contrast/curve/highlight/shadow/white/black shaping, white balance, vibrance/saturation, clarity/dehaze, sharpen, fade/vignette/grain. Output is always clipped `uint8` BGR.
- `PRESETS` (8 looks) are plain dicts of slider values — Looks only ever set sliders, so the user can keep fine-tuning after a preset.
- `auto_tone(img)` samples Lab L percentiles (2/10/50/90/98) and returns conservative slider hints; `auto_wb(img)` runs a gray-world estimate on low-saturation pixels and returns `temperature`/`tint` hints. Neither function edits the document.
- `reference_match(img, ref, strength)` converts both images to CIELAB, compares robust per-channel mean/std statistics, clamps contrast ratios (0.55–1.85), and interpolates lightness and chroma means by `strength/100`. It changes tone/colour statistics only, not composition or texture. Strength 0 returns a copy.

### 4.2 Vision — `engine/vision.py`

- **Object detection:** YOLOv8n exported to ONNX, loaded with `cv2.dnn.readNetFromONNX`. Input is a 320×320 RGB blob (`swapRB=True`), output `(1, 84, 2100)` is transposed to `(2100, 84)` = 4 box coordinates + 80 COCO class scores. Boxes are scaled back to the image, filtered by confidence and class, and non-max-suppressed with `cv2.dnn.NMSBoxes` (IoU 0.45). Results are `{label, confidence, box:[x,y,w,h]}` with normalised box coordinates; sorted by confidence, capped at 12.
- **Saliency:** `saliency_map` uses OpenCV contrib's fine-grained static saliency, normalised to `uint8`, with a Sobel-energy fallback. Used as a fallback for subject selection when no detector box exists.

The model file (`static/assets/models/yolov8n.onnx`) is bundled; inference is offline. If the model is missing or fails, detection returns `[]` and the rest of the app still works. See the licence note in `THIRD_PARTY_NOTICES.md`.

### 4.3 Masks — `engine/masks.py`

Automatic masks are computed on a work copy whose longest side is at most 800 px, then upscaled to native resolution and optionally feathered (Gaussian sigma proportional to `feather × max(W,H)/1000`).

| Mask | Algorithm |
|---|---|
| `sky` | Candidate pixels: bright blue hue (`B > R+6`, `B > G+2`, max channel > 168, plus a lower floor for the dark top band `y < 0.36`), and bright neutral clouds. Keep connected components touching the top band (or > 6% of the frame); fill tiny enclosed holes; refine with GrabCut seeded from eroded candidates. Refined pixels are restricted to a dilated candidate region and unioned with candidates so blue mountains/water are not swallowed and bright sky corners are not dropped. |
| `subject` | Prefer a detection whose COCO label is a likely subject (person, bird, cat, dog, horse, sheep, cow, teddy bear); otherwise use the largest detection box; if no detections, use a saliency-based bounding box. Run GrabCut inside that box. |
| `background` | `255 − subject(feather=0)`. |
| `skin` | YCrCb + HSV thresholds (Y > 45, Cr 132–178, Cb 75–132, S 22–205, hue near red/orange), morphological open/close, drop components under 0.08% of the frame. |
| `faces` | OpenCV Haar cascades (`frontalface_default`, `alt2`, `profileface`) on grayscale, up to 12 faces; mask is an ellipse per face; boxes are returned as `label: "face"` detections. |
| `object` | GrabCut initialised with the supplied normalised box; keeps the largest connected component. |
| `brush` | See below. |

**Brush strokes — `apply_strokes(base_mask, width, height, strokes)`**: strokes carry normalised points, `radius` as a fraction of width, `hardness` 0–100, and `mode` (`add`/`subtract`). The engine draws the polyline into a float layer (anti-aliased lines + circles), applies Gaussian feathering when hardness < 100, combines with the previous mask via `max(m, sm)` for add or `m * (1 − 1.15·sm)` for subtract, and returns `uint8`. Additive strokes build on the previous mask (`mask_id` from the layer), which makes incremental painting fast and cumulative.

### 4.4 Compositing — `engine/pipeline.py`

`render_document(doc, assets_dir, masks_dir, max_dim=None)` is the single renderer used by previews, histogram, thumbnails, AI helper inputs and export.

- Works at native canvas size, or proportional reduced size when `max_dim` is given (preview 1400, histogram 720, thumbnail 360, helper inputs 1000–1400, export `max_dim=None`).
- Iterates layers bottom → top and applies the operations in the table above.
- Blend modes: `normal`, `multiply`, `screen`, `overlay`, `soft_light`, `darken`, `lighten`, `luminosity`, `color` (implemented in `_blend`; Lab channels for luminosity/color). `blend_layer` handles mask multiplication and opacity: `out = base·(1−a) + blended·a`, where `a = opacity × mask/255`.
- `sky_replace` mirrors the sky when `flip`, covers the frame (`resize_cover`), optionally blurs the mask by `sky_feather` (scaled by canvas size), and lerps by `mask × strength`.
- Applies `apply_transform` at the end: optional normalised crop, then 90° rotation steps, then flips.
- `histogram_data(bgr, bins=64)` returns 64-bin `r`, `g`, `b` and Lab `l` arrays from a downscaled copy.

### 4.5 Auto Enhance - `engine/auto_enhance.py` + `enhance_service.py`

`ENGINE_VERSION = "1.0.0"`, `AUTO_LAYER_ID = "auto_enhance"`. Pure functions are deterministic and never mutate input arrays:

- `analyze_source(image_bgr, metadata=None, cached_regions=None, options=None, *, return_masks=False, source_hash=None)` decodes an 8-bit BGR working copy and runs analysis on a proxy (default long edge 1024; region detectors on a ≤512 proxy). It returns `luminance` (robust p1…p99, p50/median, dynamic range, dark/bright fractions, top/centre bands), `clipping` (per-channel fractions at ≥98%/≤2%, per-channel p99/p99.5/p99.9, highlight/shadow fractions), `color` (Lab means/std, chroma percentiles, saturation, 12-bin chroma-weighted hue profile, warm/cool fractions), `scenes` (soft 0–1 cues: backlit, low/high key, snow-like, low-contrast/fog/overcast, monochrome, saturated, night/neon, warm/cool/golden mood, mixed lighting), `neutral` (candidate count/coverage, RGB mean, consistency, spatial occupancy, mixed likelihood, confidence, suggested temperature/tint, reason), `regions` (faces, skin protected/confidence/coverage, sky, subject, background, protection; masks kept proxy-sized), `detail` (Laplacian variance, edge/high-pass energy, robust noise estimate, fine-detail p98, protected skin fraction), `metadata` (8-bit sRGB source note; JPEG white balance baked; RAW/HDR/ICC pending #6), and `warnings`. Floating-point `source_hash` defaults to SHA-256 of raw proxy pixels; the API passes the original asset's SHA-256.
- **Neutral candidates** are mid/bright, unclipped, reasonably smooth pixels (max channel > 0.55 and < 0.985, min > 0.16, saturation < 0.50, Lab chroma < 42, low Sobel-gradient percentile) excluding green/cyan foliage hues, strong blue sky, strong red/magenta, skin/warm-earth Lab shape (`a* > 7.2` with `b* < 2.2·a* + 2` rejected), clear-blue pixels inside the sky matte, clipped channels and protected skin (dilated 11×11). Criteria are deterministic and conservative; grey-world averaging is not used.
- **White-balance estimate** uses the 10–90% core RGB means and solves the inverse of `adjust.py`'s pre-Lab multipliers: `r' = r(1+0.20T+0.04t)`, `g' = g(1−0.12t)`, `b' = b(1−0.20T+0.04t)`: `T = −(ln(r/g) − ln(b/g))/0.40`, `t = −(ln(r/g) + ln(b/g))/0.32`, bounded to temp ±82 / tint ±48 in the report. Confidence combines coverage, trimmed RGB consistency, 4×4-grid occupancy, mixed-light likelihood (chroma IQR and left/right/top/bottom half disagreement), and a coverage penalty below 0.6% so a few dirty night pixels cannot masquerade as a neutral card. Typical saturated/skin/sky/neon/mixed scenes fall below the confidence gate or flag mixed light.
- `build_enhancement_plan(report, preferences)` validates `preferences` (`intent` natural/balanced/vivid, `amount` 0–100, booleans, `preserve_texture` must stay true, unknown keys rejected at the API), and produces 18 audit decisions (17 slider keys + `tone_curve`) with `base_value`, scaled `value`, `reason`, `confidence`, `status` (`applied`/`abstained`/`neutral`), `protection`, plus a ≤200-char summary, abstentions, protections and regional notes. Calibration highlights:
  - **Exposure:** lift-only (0–0.95 EV, never darkens), target is scene-aware (night/neon ~20 L*, low-key ~28, backlit ~44, high-key/snow unchanged, colourful outdoor ~43, normal ~46); only lifts when p50 is below target; caps for backlit/high-key/night moods; existing highlight clipping blocks/deeply caps lift; per-channel 99.5th-percentile headroom caps EV via `log2(1.055 / p99.5) / 0.85`; no fixed middle-grey median.
  - **Highlights/shadows/contrast/whites/blacks:** highlights protect p95/highlight clipping (up to −20, halved for high-key/snow); shadows open p10 deficits up to 18 (dark low-key/night ×0.35, high-key ×0.20, backlit adds up to ~7 and is capped ≤7 when p50 ≥72); contrast only for measurably flat frames (+0–7); whites/blacks tiny point refinements (≤2) only outside high/low-key moods.
  - **White balance:** confidence ≥0.50 required; mixed likelihood ≥0.48 (or >0.30 with confidence <0.70) abstains; strong confident neutrals in a moody scene are corrected cautiously (×0.72) while weaker evidence leaves mood intact; snow/high-key ×0.55; low-key/backlit/night ×0.55; auto tint is gentler than temperature (×0.60, capped ±14, temp capped ±65); values below ±2 snap to neutral.
  - **Colour:** saturation/vibrance only when chroma is underdeveloped (`(26 − mean_chroma)/18`), bounded natural 6 / balanced 9 / vivid 13, capped for skin protection (natural ≤4.5, balanced 7, vivid 10) and reduced for snow/high-key/fog/overcast/backlit; saturation natural 0, balanced/vivid ≤4 with skin cap; monochrome, saturated, night/neon abstain.
  - **Protections:** texture/fine detail faders (`clarity`, `dehaze`, `sharpen`, `noise_reduction`, `grain`, `fade`, `vignette`) are always 0/abstained. Skin protection uses faces + skin-toned pixels within a face dilation, or a conservative no-face fallback (chromatic Lab `a*`/`b*` filtering, sky/centre/subject support, close-up macro gate) and only produces global caps/abstention — never a hard-edged regional rewrite or independent region histogram normalisation. `regional.skin_regions_protected` records whether caps were active.
  - **Amount/intent:** amount scales every slider toward neutral (exposure rounded to 0.05 EV; 0 is exact identity); intent changes colour intensity/contrast modestly while preserving all protections.
- `apply_enhancement_plan(image_bgr, plan, masks=None)` is the pure fixture/benchmark helper: it renders plan values through the standard adjustment engine. In the live app the plan becomes the editable `auto_enhance` adjustment layer so previews, masks, export, undo/redo and native dispatch use the normal `render_document` path.
- `enhance_service.py` holds `AnalysisCache` (LRU 24, key = SHA-256 of `{source_hash, engine_version, options}`), `source_hash()` of immutable `source_asset` bytes, `analyze_original()` (returns report, analysis id, cached flag), `apply_plan_to_document()` (single fixed-id layer at index 1, preserves user layers/order, idempotent when values+prefs+metadata already match; never writes on failure), `remove_auto_from_document()` and `reconcile_metadata_after_put()`.
- **WB picker** (`apply_white_balance_pick`): samples the current render (≤1400 px) around normalized x/y with a radius relative to the short side, validates brightness/saturation/chroma/clipping/spread, estimates an incremental `(temperature, tint)` delta using the same inverse multipliers, and updates the selected adjustment layer (Auto Enhance layer if present, otherwise Base Grade) only when `apply=true`; updates `auto_enhance.current_values`, `manual_edited` and `wb_picks` when targeting the auto layer. `apply=false` returns a suggestion without mutation. Strongly coloured/clipped/textured patches are rejected with 400.

### 4.6 Scopes - `engine/scopes.py`

`compute_scopes(image_bgr, mask=None, *, waveform_cols=128, waveform_rows=40, vectorscope_bins=72)` returns deterministic, normalised 0–1 grids over the current render or a labelled mask region:

- **Mask selector semantics:** `mask` is 2-D and never mutated. Boolean masks select `True` pixels directly; integer masks (uint8 recommended) use the 0–255 convention with `> 127` selecting; float masks must be finite and within the documented `0.0..1.0` range with `> 0.5` selecting. Masks of another 2-D size are resampled deterministically through the canonical 0/255 form, so equivalent bool/integer/float masks select the same pixels. Non-2-D masks, zero-sized arrays, out-of-range/non-finite floats, out-of-range integers and unsupported dtypes raise `ValueError`. All-False/zero masks return the deterministic empty-sample result (`sample_count=0`, zero grids/stats, mean RGB `[0,0,0]`).
- **Luma waveform:** Rec.709 luma (`0.2126R + 0.7152G + 0.0722B`) binned by image column and luma level; row 0 = highlights. Normalised by its own maximum.
- **RGB parade:** the same spatial/luma binning per R, G and B channel, normalised by one shared maximum so relative channel levels remain comparable.
- **Vectorscope:** Cb (x, 0–255) vs Cr (y, bottom→top, row 0 = red/high Cr) density from `cv2.COLOR_BGR2YCrCb`; no universal skin-tone line or target boxes (graticule is neutral crosshair + chroma rings only).
- **Stats:** sample count, luma mean/p5/p50/p95/min/max, mean RGB, channel-high clip fraction, low-clip fraction. Colour space is always labelled `8-bit sRGB (IEC 61966-2-1)` with the baked-JPEG-WB note; the input array is never mutated.
- **Project transform alignment (API):** stored layer masks are in original pre-transform canvas coordinates while `render_document` applies the project crop → rotation → flips after compositing. `project_scopes()` loads each original mask (single-channel), applies the identical `pipeline.apply_transform(mask, doc["transform"])`, then resizes it to the current scope-render dimensions (and only then unions visible masks for `mask:visible`). Coverage, sample count and statistics therefore describe the same region shown in the transformed preview/export for crop-only, 90°/180°/270° rotation, flips and combined transforms.

### 4.7 Project persistence — `store.py`

- `ProjectStore(data_dir)` stores projects under `data_dir/projects/`.
- IDs are 16 lowercase hex characters; all id lookups validate with a regex. Mask ids are validated against `[A-Za-z0-9_-]{1,64}.png`, so URL segments cannot escape `masks/`.
- `save` writes a unique `project.json.<uuid>.tmp`, flushes/fsyncs where supported, then `os.replace`s it (atomic on the same filesystem) and refreshes the 220 px-tall JPEG thumbnail; a broken render never blocks saving. Application mutations go through `HistoryManager.commit_state()` so project state and its revision commit together; direct `ProjectStore.save()` remains the low-level atomic writer used by bootstrap/migration and tests.
- `add_asset_bytes` validates uploads (JPEG/WEBP re-encoded with Pillow so metadata is dropped; PNG kept byte-for-byte after verifying Pillow can decode it).
- Limits: 80 MB upload, 80 MP decoded image, 16 px minimum side.

### 4.7b Persistent history - `history.py` (v1.3, issue #3)

- `HistoryManager(store)` owns `history/` per project, a per-project in-process lock, retention policy and recovery. It uses compressed full editable-state snapshots (name, layer order/properties, selection, transforms, asset/mask references, Auto Enhance metadata) rather than image copies, rendered buffers or JSON-patch replay. Immutable originals and old assets/masks are never modified or garbage-collected.
- **Write protocol:** canonicalize state + SHA-256 hash → dedupe/no-op if unchanged → validate asset/mask references → write gzip snapshot (fixed `mtime=0`, stable compression) and validate state hash/checksum → atomically write `pending/<txn>.json` → atomically save `project.json` with the new `_history` marker → atomically replace `index.json` (preserving `.bak`) → remove journal/temp files. Coalesced slider autosaves keep the active revision ID but stage the replacement snapshot until the project commits. See [HISTORY_FORMAT.md](HISTORY_FORMAT.md).
- **Recovery:** on startup (`create_app`) and before history reads/mutations, pending journals are replayed idempotently: if the project marker points to the new transaction, the snapshot is validated and the index is rolled forward; if the project marker still points to the old head, the orphan snapshot/journal is removed. Unrecognised disagreements preserve all files, report a degraded diagnostic, and never block opening/exporting the current project. Corrupt `index.json` is rebuilt from valid immutable snapshots; a corrupt single snapshot is isolated as unavailable; missing asset/mask dependencies refuse restoration without mutating the project.
- **Restoration:** revision/snapshot restore validates expected head, snapshot checksum/state hash, asset/mask dependencies, layer invariants and a render smoke test, then commits a new revision (`revision_restore`/`snapshot_restore`, `restored_from_revision_id` set) so newer history is never deleted. Undo/redo remain 45-step in-memory stack; every persisted undo/redo/restore result is also a revision and restore pushes the pre-restore state onto the in-memory stack.
- **Retention:** default latest 100 unpinned revisions, max 100 named snapshots, 50 MiB revision-data budget per project (env overrides `RASTERGATOR_HISTORY_MAX_REVISIONS`, `RASTERGATOR_HISTORY_MAX_SNAPSHOTS`, `RASTERGATOR_HISTORY_BUDGET_BYTES`). Pinned revisions, the active head and pending transaction dependencies are never pruned; over-budget pinned sets are reported rather than silently deleting snapshots. Compaction is journalled and removes only eligible `revisions/*.json.gz` entries.

### 4.8 Native C++17 acceleration (optional, built with Visual Studio)

`rastergator/native_engine.py` tries `from . import _native` at import time unless `RASTERGATOR_NATIVE` is `0/false/off`. When available:

- **`adjust.apply_adjustments`** normalises parameters, applies OpenCV bilateral noise reduction first if requested (passing a prefiltered copy with `noise_reduction = 0`), builds a 256-entry tone LUT from `TONE_CURVES` (single source of truth, cached with `lru_cache`) and calls `_native.apply_adjustments(img, params, lut)`. On any exception it records the error via `note_native_failure`, and falls through to `_apply_adjustments_python` — the original body kept intact as the reference oracle.
- **`pipeline.blend_layer`** resizes mismatched top/mask arrays then calls `_native.blend_layer(base, top, mask, opacity, mode)`; the former implementation is `_blend_layer_python`.
- Identity adjustments still take the exact Python copy shortcut; `normal` blending with opacity 1 and no mask copies the top layer directly.

Kernel details (`native/src/rastergator_native.cpp`, C++17, only pybind11 + Python headers at build time):

- **Threading:** thread count = `min(hardware_concurrency, 12)` (override `RASTERGATOR_NATIVE_THREADS`); parallel static row chunks via `std::thread`, GIL released by pybind11 during the call. Each kernel allocates its own output buffer and has no shared mutable state.
- **`apply_adjustments`:** display-RGB white balance/exposure/soft shoulder → sRGB-linear XYZ D65 Lab → highlight/shadow/white/black smoothsteps → dehaze (percentiles with `nth_element` + linear interpolation matching NumPy) → contrast + tanh roll-off + LUT tone curve → vibrance/saturation/temperature/tint → unsharp clarity → fade/vignette → unsharp sharpen → deterministic grain (mt19937 + Gaussian blur) → Lab→sRGB uint8. The clarity/sharpen/grain Gaussian blurs are separable float filters with `BORDER_REFLECT_101` and a 3.25σ radius; the pre-tone `t0` per pixel is preserved for later temperature/fade math just like the Python code.
- **`blend_layer`:** per-pixel formulas for normal, multiply, screen, overlay, soft-light, darken and lighten with intermediate uint8 rounding identical to Python, then mask × opacity; luminosity/color use the same manual D65 Lab conversion (base a/b + top L, or base L + top a/b) before alpha blending.
- **Parity:** non-grain adjustments stay around 0.2–0.3 mean / ≤3 max levels vs Python; every blend mode tested within 0.8 mean / ≤5 max. Grain differs by noise sequence (C++ mt19937 vs NumPy PCG) and is tested for low-pass parity and mean brightness. `tests/test_native.py` exercises 27 parity/dispatch cases.
- **Status:** `/api/meta.native` reports `{available, enabled, name, version, compiler, threads, kernels, error}`; the SPA renders it as a status-bar badge ("C++17 · 12 threads" or "Python core") and in the Help popover.

Benchmark on the development host (12 threads, MSVC 19.52, 1600×1067 demo; reproduce with `scripts/benchmark_native.py`):

| Kernel / pipeline | Python | C++17 native | Speed-up |
|---|---:|---:|---:|
| `apply_adjustments` Daylight preset, full-res | 264 ms | 88 ms | 3.0× |
| `blend_layer` overlay + mask, full-res | 142 ms | 4.8 ms | 29.6× |
| Render 2 adjustment layers @1400 px preview | 491 ms | 142 ms | 3.5× |
| Render 2 adjustment layers full-res export | 640 ms | 150 ms | 4.3× |

Build with `native/build.ps1` (Visual Studio 2019/2022/2026 generator, MSVC + bundled CMake, outputs `rastergator/_native.cp311-win_amd64.pyd` and a solution in `native/build/` — `.slnx` on VS 2026, `.sln` on VS 2019/2022) or `native/build.sh`. Launchers attempt a best-effort first-run build; compiled artifacts and `native/build/` are git-ignored.

## 5. HTTP API

All endpoints are served by `rastergator.app:create_app`. Errors are JSON `{"detail": ...}`; missing resources are 404, validation errors 400/422, and history conflicts/unavailable/missing dependencies/quota return 409 with structured `code` and `message`.

| Method & path | Purpose |
|---|---|
| `GET /`, `GET /{spa-path}`, `GET /favicon.ico` | SPA and icon (non-`/api` paths fall back to `index.html`). |
| `GET /static/...` | Static assets (CSS, JS, icon, demo, skies, ONNX model). |
| `GET /api/health` | Liveness: `{ok, app, version}`. |
| `GET /api/meta` | Version, 17 adjustment specs, 6 tone curves, 8 presets, 9 blend modes, 6 themes, bundled skies, limits, shortcut list, and `native` compute status (`available`, `name`, `compiler`, `threads`, `kernels`, `error`). |
| `GET /api/projects` | Recent projects with id, name, timestamps, size, thumbnail URL. |
| `POST /api/projects` | Multipart `file` (+ optional `name`) → decode, validate, save, return project (201). |
| `POST /api/projects/demo` | Create a project from the bundled synthetic demo valley (201). |
| `GET /api/projects/{pid}` | Full project document. |
| `PUT /api/projects/{pid}` | Save `StateUpdate` (`layers`, `selected_layer`, `transform`, `name`, optional `base_asset`, optional `auto_enhance`, plus optional history metadata `operation`, `label`, `operation_id`, `finalize`, `expected_head_revision_id`; header `X-RasterGator-Expected-Head` / `X-RasterGator-Operation-Id` accepted). Commits a grouped revision; repeated identical state is deduped and a stale expected head returns `409 stale_head`. Validates unique layer ids, non-empty layers, and that every `base_asset`, non-builtin `sky_asset`, `reference_asset` and `image_asset` exists inside the project's own assets folder. Auto Enhance metadata reconciliation: layer absent → record removed; field omitted → record kept and `current_values`/`manual_edited` refreshed from the layer; `auto_enhance: null` → record cleared and the layer becomes ordinary; explicit record → stored. |
| `DELETE /api/projects/{pid}` | Remove the project directory. |
| `GET /api/projects/{pid}/thumb` | Cached/generated JPEG thumbnail. |
| `GET /api/projects/{pid}/render?max_dim&format&quality` | Render preview/result; cached in memory by state hash. Returns `X-RasterGator-State`. |
| `GET /api/projects/{pid}/original?max_dim` | Original source image with the current transform applied (for hold-to-compare). |
| `GET /api/projects/{pid}/histogram` | Render at `max_dim=720` and return 64-bin RGB + Lab histograms, rendered and source dimensions. |
| `GET /api/projects/{pid}/export?format&quality` | Full-resolution export as `jpeg`/`png`/`webp` with `Content-Disposition` attachment named `<project>_rastergator.<ext>`. |
| `GET /api/projects/{pid}/assets/{name}` | Serve one project asset (basename-checked). |
| `GET /api/projects/{pid}/masks/{mask_id}` | Serve one grayscale mask PNG. |
| `POST /api/projects/{pid}/auto` | `{mode: "tone"\|"wb", layer_id}` → suggested adjustments (expert quick tools preserved); does not modify the project. |
| `POST /api/projects/{pid}/enhance/analyze` | `{preferences?}` → `EnhanceAnalyzeResponse`: `engine_version`, `source_hash` (immutable original), `analysis_id`, `cached`, validated preferences, full analysis report and explicit `plan` (`AutoEnhancePlan` with 17 values + tone curve and 18 `AutoEnhanceDecision`s). Never mutates the project; cached in the analysis LRU by source hash + engine + options. |
| `POST /api/projects/{pid}/enhance/apply` | `EnhanceApplyRequest` (`source_hash`, `engine_version`, optional `analysis_id`, preferences) → 409 `stale_source` / `stale_engine_version` / `stale_analysis` on mismatch; otherwise atomically adds/replaces the single `auto_enhance` layer at index 1 and versioned metadata. Idempotent: unchanged re-apply returns `changed:false` without writing. `EnhanceApplyResponse`. |
| `DELETE /api/projects/{pid}/enhance` | Remove only the `auto_enhance` layer and its metadata, preserving Base Grade, user layers and transforms; idempotent (`removed:false, changed:false`). `EnhanceRemoveResponse`. |
| `POST /api/projects/{pid}/enhance/wb-pick` | `EnhanceWbPickRequest` (`x`,`y` normalised, `radius`, optional `layer_id`, `apply`, `strength`) → samples the current render patch, rejects too-dark/colourful/clipped/textured samples (400), computes an incremental temperature/tint delta and optionally updates the target adjustment layer; `EnhanceWbPickResponse` with sample stats, delta, values and project. |
| `GET /api/projects/{pid}/history?limit&offset` | Ordered persistent revision timeline (newest first), head, pagination, usage/retention, snapshot count, recovery diagnostics. Does not decompress snapshots for listing. |
| `GET /api/projects/{pid}/history/{revision_id}` | Revision metadata + availability/restorability, snapshot checksum/state-hash validation and dependency/render status. |
| `POST /api/projects/{pid}/history/{revision_id}/restore` | `HistoryRestoreRequest` (`expected_head_revision_id?`, `label?`) → validates and commits a new `revision_restore` revision; returns updated project, new/previous/restored-from IDs, changed flag, validation + recovery info. |
| `GET /api/projects/{pid}/snapshots` | Named snapshot pointers with pinned revision info and retention usage. |
| `POST /api/projects/{pid}/snapshots` | `{name, expected_head_revision_id?}` creates a named pointer to the current committed head (duplicate names allowed, max 100; 201). |
| `PATCH /api/projects/{pid}/snapshots/{snapshot_id}` | Rename snapshot metadata only (`{name}`); never modifies the revision. |
| `POST /api/projects/{pid}/snapshots/{snapshot_id}/restore` | Restores the pinned revision as a new `snapshot_restore` revision (reversible, newer history kept). |
| `DELETE /api/projects/{pid}/snapshots/{snapshot_id}` | Deletes only the snapshot pointer; repeated deletion returns `deleted:false` harmlessly; assets/revisions untouched. |
| `GET /api/projects/{pid}/scopes?region&max_dim` | `ScopesResponse`: luma waveform, RGB parade, Cb/Cr vectorscope density grids, stats, `region` (`key`,`kind`,`label`,`coverage`), explicit 8-bit sRGB labels. `region` = `image` (default), `mask:<mask_id>`, `mask:visible`, or `auto:subject|sky|skin|faces`; stored masks are transformed with `pipeline.apply_transform` to match the crop/rotation/flips of the rendered image before resizing/union. Empty masks return 400, unknown masks 404; a corrupted mask that prevents rendering returns 404 without project mutation. Cached in the render cache by render state hash + scope engine + region + max_dim (`X-RasterGator-Cache: hit/miss`); pixels/project never change. |
| `POST /api/projects/{pid}/detect` | YOLOv8n detection on the current render → `{detections, width, height}`. |
| `POST /api/projects/{pid}/mask/auto` | `{kind, layer_id, feather, box?}` for `sky`, `subject`, `background`, `skin`, `faces`, `object` → `{project, mask_id, mask_url, covers, boxes}`; sets `layer.mask`, `selected_layer`, and records `ai.last_auto_mask`. |
| `POST /api/projects/{pid}/mask/brush` | `{layer_id, mask_id?, strokes, feather}` → new `brush_*` mask combined with the previous one; returns `{project, mask_id, mask_url}`. |
| `POST /api/projects/{pid}/sky` | `{sky_asset, strength, feather, flip?, name?}` → computes a sky mask on the base asset, appends a `sky` layer, selects it. |
| `POST /api/projects/{pid}/sky/upload` | Multipart sky image (+ strength/feather/flip/name) → stored as `sky_*.jpg`, then like `/sky`. |
| `POST /api/projects/{pid}/reference` | Multipart reference photo → stored as `ref_*.jpg`, appends a reference adjustment layer (strength 75), returns the project. |
| `POST /api/projects/{pid}/overlay` | Multipart image (PNG alpha preserved) → stored as `overlay_*`, appends an `image` layer (opacity 0.85), returns the project. |
| `POST /api/projects/{pid}/retouch` | `{strokes, radius}` → builds a stroke mask, dilates it, runs `cv2.inpaint` (Telea) on the current base, writes a new `retouch_*.png`, switches `base_asset`, sets `retouched: true`. |

Request models live in `models.py`; the state update schema only allows `normal`, `multiply`, `screen`, `overlay`, `soft_light`, `darken`, `lighten`, `luminosity`, `color` as blend modes (anything else becomes `normal`).

### Render cache

`RenderCache` is an in-process `OrderedDict` holding up to 40 preview byte buffers keyed by `pid:sha1(base_asset, layers, transform, canvas, extra)`; any `PUT` or tool mutation clears it. Scope JSON responses share this cache (`extra = scopes:<version>:<region>:<max_dim>`), so they are cached per render hash and report `X-RasterGator-Cache`. Analysis reports use the separate `AnalysisCache` keyed only by original source hash + engine version + analysis options (shared across projects with identical source bytes). The HTTP layer still sets `Cache-Control: no-store` so the browser always asks the server, which then answers from memory in microseconds when nothing changed.

## 6. Frontend

`static/js/app.js` is a dependency-free ES module; `icons.js` holds inline SVG paths.

### Command palette (Ctrl+K / ⌘K)

`commandCatalog()` builds commands from current state: File (open, demo, save, export), Go to (six tool tabs), Edit (undo/redo, Auto Enhance + re-analyse/pick-neutral/analysis/remove when applied, auto tone/WB, add adjustment/overlay, detect objects), History (Open Revision History, Create Named Snapshot, Restore Previous Revision), View (scopes, split compare, Calm Focus, fit, reduce motion), Preferences (open; toggle auto-enhance on import), Theme (all six themes with swatch) and Help. Each command carries a title, plain-language hint, icon and lowercase keyword string. `filterCommands(query)` tokenises whitespace-separated terms (AND match) and boosts exact/prefix title matches; results are grouped in the DOM and capped at 40. `openPalette()` focuses and selects the input synchronously so fast typing right after `Ctrl+K` never loses characters. Arrow keys/Home/End move the active `aria-activedescendant` option, Enter runs it (after closing the palette), Escape closes, and the backdrop click closes. Commands that change the workspace call the same functions as the visible UI (`openTab`, `handleAction`, `applyTheme`, `setFocus`, `toggleCompare`, `resetView`, `undo/redo`) so behaviour stays consistent.

### Layer drag-and-drop reorder

Each non-base layer card exposes a grip handle (`draggable="true"`). `dragstart` stores `ui.layerDrag`, `dragover` computes whether the pointer is in the upper or lower half of the target card and marks `.drop-before` / `.drop-after` (a base-row drop always inserts *before* base), and `drop` calls `reorderLayers(dragId, targetId, after)`. Reordering works in display order (top → bottom), then converts back to the render array and always pins `base` first. It pushes one undo snapshot and saves through the normal autosave path. The selected-layer Up/Down buttons remain for keyboard/touch.

### Touch gestures

The stage sets `touch-action: none` and tracks active touch pointers in `ui.touch`:

- **Two-finger pinch:** when a second touch appears, any pan/draft is cancelled and `ui.pinch` records distance and midpoint. `pointermove` computes the new distance ratio, calls `zoomAt(midpoint, ratio)` (zoom clamped 0.3×–16×), adds the midpoint delta to pan and clamps pan bounds; lifting either finger ends the pinch.
- **Double-tap:** single-finger touch in Select mode records `ui.tap`; a release with <10 px movement under 360 ms counts as a tap. Two taps within 330 ms and 36 px toggle between fit and 2.4× around the tap point. When zoomed, the first touch already starts panning; the tap branch cancels that pan if the finger did not move.
- **One-finger pan while zoomed** works through the existing `selectPan` path; tapping a detection box still masks the object on touch.

### State and history

- `state` mirrors the backend project document. `ui` holds ephemeral view state (selected tab/tool, zoom/pan, compare mode, brush size, detections, theme-independent caches).
- `history` / `redoStack` hold 45 fast in-memory JSON snapshots (`name`, layers, selection, transform, base_asset, auto_enhance); `redoStack` resets on reload, while the persistent timeline in `history/` remains.
- Every discrete edit queues a new operation ID; continuous slider/opacity drags reuse one operation ID (`beginEdit`/`finishEdit`) so repeated autosaves coalesce into one revision. `runSync` sends `operation`, `label`, `operation_id`, `finalize`, and the server head as `expected_head_revision_id`/`X-RasterGator-Expected-Head`, then adopts the server-returned `_history` head. Stale tabs get a 409 conflict toast instead of overwriting.
- Undo/redo/restores queue `undo`/`redo` revisions and persist through the same autosave path; restoring a revision pushes the pre-restore state onto the in-memory stack so Undo recovers it and Redo reapplies it. Server-side mutations (Auto Enhance, WB picker, masks, retouch, sky/reference/overlay) commit their own typed revision server-side and responses are adopted whole. History/snapshot actions flush pending edits first and refuse to proceed after a failed save.

### Auto Enhance, preferences and scopes UI

- **Top bar & inline/right cards:** a visible **Auto Enhance** button (one-click apply/re-analyse) sits beside Open/Recent; disabled with no project. Both `#ae-card` in the right inspector and an inline card at the top of Adjust render the current status (`Applied`/`Edited`), one-line summary, Amount 0–100 %, Natural/Balanced/Vivid intent buttons, Preserve scene mood and Protect faces & skin checkboxes, a locked Preserve texture & detail checkbox, Re-analyse, Pick neutral, Show analysis and Remove. Controls are disabled while `ui.aeBusy`; Amount uses `change` (release) so only Intent/pref/amount changes re-plan. A stale/guarded request cannot adopt into another project (`ui.aeSeq` + project id).
- **Import preference:** `localStorage['rg-auto-enhance-new']` is ON unless explicitly `'0'` (Preferences popover accessed from Prefs button or palette). `createFromFile()` (user imports only) runs `runImportAutoEnhance()` once after `finishNewProject`; demo, reopen, reference, sky, overlay and project switch never auto-run. Failures pop the provisional history snapshot, leave the project as a base-only document, and show an error toast with a **Retry** action. The applied layer is undoable with one Ctrl+Z.
- **Analysis modal:** Show analysis reads `state.auto_enhance` and displays engine/source-space badges, scene cues, luminance/clipping/colour cards, neutral evidence/mixed lighting, faces/skin/sky/subject coverage, protections, abstentions and all 18 decisions with proposed value/status/confidence/reason.
- **Neutral picker:** Pick neutral toggles `ui.aePick`; the stage uses a crosshair hint and the next in-image click calls `/enhance/wb-pick` (default 0.03 radius). Esc cancels. Success marks the auto layer manually edited (or updates Base Grade when no auto layer), pushes one undo snapshot and refreshes preview/histogram/scopes.
- **History card and modal:** right-inspector History card (`Open`) or palette **Open Revision History** opens a modal with a storage/retention meter, recovery warnings, revisions newest-first (paginated 50 at a time), read-only revision inspection before explicit Restore, and a separate Named snapshots section. Create/rename use an accessible form dialog; restore/delete require explicit confirmation; all controls have ARIA labels, focus is trapped in the modal and restored on close, Escape dismisses, and mobile stacks timeline/snapshots within 390 px. Snapshot names are escaped; restore never alters/deletes other revisions.
- **Scopes card/modal:** the right inspector's collapsible-style Scopes card shows Waveform / RGB parade / Vectorscope tabs, a labelled sampling-region select (whole image, visible mask(s), per-layer mask, auto subject/sky/skin/faces), a canvas, region coverage + luma/clip footer and an explicit `8-bit sRGB` source label; the expand button or palette **Show scopes** opens the same controls in a larger modal for narrow screens/phones. Canvas drawing is dependency-free `ImageData` density plotting with neutral graticule and **no universal skin-tone target line**.

### Autosave, previews and races

- `scheduleSync(delay)` marks the save pill "Saving.", sets `pendingSync`, and starts one timer if none is running. `runSync()` serialises saves: if a save is in flight, the loop runs another pass as soon as it finishes, sending operation metadata + expected head. `flushSync()` finalizes any active edit group and drains both in-flight and queued saves before opening/importing another project, Auto Enhance, snapshot/restore or history actions; failed pending saves block those actions. `beforeunload`/`visibilitychange` send a keepalive `PUT` with operation metadata and expected head.
- `loadPreview()` increments a sequence number so stale image responses are discarded; previews are fetched as blobs, decoded with `createImageBitmap` and drawn on the stage canvas. Renders for an in-flight sequence can be cancelled by newer edits.
- Server tools that return a document (`mask/auto`, `mask/brush`, sky, reference, overlay, retouch) go through `adoptDoc(res.project, {preserveView: true})`. This keeps the user's current layer selection unless the server added a brand-new layer (sky/reference/overlay).
- `loadHistogram()` updates the right-panel canvas and exposure strip. `loadPreview()` also schedules `loadScopes()` (one request per region, ignored if project/sequence/region are stale); scope responses are cached server-side per render hash.

### Stage rendering

Two stacked canvases (`#photo-canvas`, `#overlay-canvas`) are sized to the stage × devicePixelRatio (max 2). `stageMetrics()` fits the preview bitmap with padding and applies zoom/pan. The overlay draws:
- the selected layer's mask, tinted per theme (mask PNGs are loaded once, converted into tinted canvases and cached by `pid|mask|theme`);
- detection boxes and labels (`roundRect` pills) in cyan;
- live brush/retouch draft strokes and the brush cursor ring.

Compare mode draws the original preview on the left and the edited preview clipped to the right of a draggable divider; holding `\` or the Original button shows the original bitmap while pressed.

### Input model

- **Select tool:** drag pans when zoomed; clicking a detection box masks that object; space-drag and middle-drag always pan; Alt-drag pans. Wheel zooms about the cursor (`zoomAt`), clamped 0.3×–16×. `0` fits.
- **Mask / Heal tools:** pointerdown starts a draft stroke in normalised image coordinates; pointermove samples points after ≥2.5 px movement; pointerup simplifies the stroke and posts it. `pointercapture` keeps the drag alive outside the canvas. Brush size and hardness live in the Masks tab (`[`/`]` resize).
- On screens ≤760 px the left panel is a slide-in drawer (`#app.drawer-open`); tapping a rail tab opens it, tapping the visible photo strip closes it, and top-bar Tools toggles it. Desktop shows the panel permanently.

### Panels

- **Adjust** — Auto Enhance inline card, Auto tone, Auto white balance, Reset; tone curve select; collapsible Light/Colour/Detail/Finish slider groups (double-click a label to reset one slider; `modified` rows highlight); Frame controls (rotate 90°, flips, centre crop presets computed for the current rotation, reset). For reference layers the panel switches to a Match strength slider and reference thumbnail. For sky/image layers it points to Layers.
- **Layers** — quick add buttons; top→bottom layer cards with visibility toggle, type icon, tags (Sky, Overlay, Reference, Mask), opacity % badge, duplicate; selected-layer properties (name, opacity, blend mode, sky strength/feather/flip, reference strength, mask card with thumbnail and Remove, move up/down, duplicate, delete; base cannot be deleted).
- **Masks** — six auto selection buttons with plain-language subtitles; mask overlay toggle and feather slider; detected-object chips + Clear (when detections exist); tool segmented control (Select/Mask/Heal); brush mode add/subtract, size and hardness; current mask preview.
- **Looks** — eight preset cards with swatches; applies to the selected adjustment layer (or Base Grade).
- **Sky** — next-sky strength/feather/mirror settings; bundled synthetic sky cards; custom sky upload; list of existing sky layers to select.
- **Tone ref** — upload reference button; saved reference layers with thumbnails, strength/mask summary, select/delete.
- **Right inspector** — Auto Enhance card, Scopes card, Histogram, Photo facts, Calm brief and Quick keys. On phones the right inspector is hidden; Auto Enhance stays available via toolbar, Adjust inline card, palette and analysis modal; Scopes stays available via palette/modal.

### Themes, Fluent surfaces and responsive CSS

Themes are CSS custom-property sets selected by `html[data-theme]` (`rastergator`, `blue-hour`, `paper-calm`, `forest-mist`, `slate-studio`, `midnight-contrast`). Theme and reduced-motion choices persist in `localStorage`. Fluent details live in the "fluent details & command palette" CSS section: acrylic popovers and palette (`backdrop-filter: blur(26px) saturate(1.35)` with opaque fallback), a vertical selection pill on the active rail button, inner-highlight depth and pressed scale on primary buttons, animated drop indicators for layer drag, a `.native-badge` compute pill, and the command palette panel. The top bar includes a command trigger with a `Ctrl K` keycap; it collapses to an icon at ≤1120 px. Layout breakpoints:

| Width | Layout |
|---|---|
| > 1260 px | rail + left panel + stage + right inspector (4 columns) |
| ≤ 1260 px | inspector hidden (histogram/info replaced by stage status and Layers info) |
| ≤ 1120 px | top-bar labels collapse to icons (Export keeps its label) |
| ≤ 980 px | narrower rail/panel; `only-wide` items hidden |
| ≤ 860 px | brand text and save pill hidden |
| ≤ 760 px | top bar wraps to two rows; rail + stage only; tools in slide-in drawer; popovers and export sheet become fixed overlays; stage hint shortens |
| height ≤ 700 px (desktop) | compact paddings, calm note hidden |
| height ≤ 460 px phone landscape | smaller top bar, hint hidden |

## 7. Security, privacy and limits

- **Network:** `python -m rastergator` binds `127.0.0.1:8765` by default. There is no authentication because the intended trust boundary is the local machine. Exposing it on a LAN (`--host 0.0.0.0`) is unsupported without an external authenticated proxy.
- **Uploads:** limited to 80 MB and 80 MP; decoded with Pillow (EXIF transpose) and re-encoded when stored as JPEG/PNG assets; SVG/HTML and other non-raster inputs are rejected by the decoders. Uploaded file names never become paths.
- **Paths:** project ids are 16 hex chars; asset and mask lookups are validated to a single basename / safe id; SPA fallback never serves files; FastAPI's OpenAPI schema is exposed only under `/api/docs` and `/api/openapi.json` locally.
- **No telemetry, analytics, remote fonts, CDNs or cloud calls.** The frontend references only same-origin URLs.
- **Data retention:** projects live in `data/` (or `RASTERGATOR_DATA`) until the user deletes them from Recent or removes the directory. Old mask and retouch files remain after undo/overwrite (no garbage collection yet). History keeps the latest 100 unpinned revisions, pinned snapshot revisions (max 100 snapshots) and honours a 50 MiB revision-data budget per project; over-budget pinned histories report a warning instead of silently deleting snapshots.

Known limitations:

- Single-user, single-process server with in-memory render cache and per-project history locks; no multi-process/multi-user editing support. Concurrent browser tabs send an expected-head precondition and receive `409 stale_head` instead of silently overwriting newer work.
- Sky masking is a colour/connectivity + GrabCut heuristic; it works best on bright blue/overcast skies and can need hand refinement on complex sunsets or very blue foregrounds. The brush and subtract mode exist for that.
- YOLOv8n at 320 px is chosen for size and CPU speed; small or unusual objects may be missed. Detection runs on the current render, including sky replacement and overlays.
- Retouch is OpenCV Telea inpainting: good for small distractions, not a generative fill.
- In-memory undo/redo remains per-tab and capped at 45 steps; persistent revisions/named snapshots survive reloads and backend restarts via `history/`.
- Exports are sRGB, 8-bit. There is no RAW decoder, colour-profile conversion or HDR pipeline.
- Maximum 80 MB / 80 MP input; very large photos are slower to render (the preview is capped at 1400 px, but export and some masks run at full resolution).

## 8. Testing and CI

- `python -m pytest -q` runs the backend suite in forced/automatic mode. Without the native extension it is **113 passed, 29 skipped** (~48 s): existing core tests plus Auto Enhance pure/API/quality/scopes tests; the 27 native parity/dispatch tests and the native Auto Enhance parity test skip automatically. With the C++ extension built the same command is **141 passed, 1 skipped** (~46 s). Auto Enhance quality tests run all 28 CC0 fixtures in both modes and enforce the measured thresholds in [IMAGE_QUALITY_BENCHMARKS.md](IMAGE_QUALITY_BENCHMARKS.md).
- **With the C++ extension built** the same command runs **66 tests**: all core tests now exercise the native dispatch path through `apply_adjustments`/`blend_layer`, and `tests/test_native.py` adds parity comparisons for 14 adjustment scenarios (exposure, white balance, tone, vibrance, dehaze ±, clarity, sharpen, fade/vignette, noise reduction, four presets), all 9 blend modes × mask × opacity, grain statistics, shape resizing and tiny-image handling, plus the identity shortcut.
- `RG_E2E=1 python -m pytest tests/e2e -q` runs eight Playwright tests against a real uvicorn subprocess: desktop editing/export/reload, layer-stack drag-reorder, mobile layout, the full Auto Enhance flow, import failure with clean project + Retry toast, Scopes desktop/mobile, and the persistent-history desktop/mobile scenario (import → Auto Enhance → grouped exposure/contrast autosaves → sky mask → named snapshot → sky layer/opacity → reload → restore snapshot → verify state/layers/masks → undo/redo → create/rename/delete snapshot → restart backend → verify remaining timeline/snapshot restore). Tests are skipped automatically unless `RG_E2E=1`; they use Google Chrome (`channel="chrome"`) or a Playwright-installed Chromium.
- `scripts/make_assets.py`, `scripts/make_skies.py`, `scripts/make_quality_fixtures.py` and `scripts/evaluate_quality_corpus.py` generate the demo/sky plates and the 28-image photo-quality corpus (22 procedural + 6 CC0 Wikimedia real photos, attribution in manifest/benchmark doc); no personal photos are committed. `tests/test_auto_enhance_quality.py` + `tests/test_scopes.py` cover the new engine/corpus/scopes contracts; `tests/test_history.py` + `tests/test_history_api.py` cover storage/transactions/recovery/retention/migration/snapshots and the history API/socket/restart contracts. `scripts/benchmark_history.py` reports measured revision capture, compression, listing, snapshot, restore, recovery, memory and disk growth. `scripts/benchmark_native.py` reports the C++ vs Python timings shown above.
- **GitHub Actions** (`.github/workflows/ci.yml`) runs on `ubuntu-latest` and `windows-latest` with Python 3.11: install requirements, run tests with `RASTERGATOR_NATIVE=0`, build the native module (`native/build.ps1` on Windows, `native/build.sh` on Linux), run tests with `RASTERGATOR_NATIVE=1`, then boot-check `/api/meta` with native available.

## 9. Extending

- **New slider:** add a spec in `ADJUSTMENT_SPECS`, implement its maths in `apply_adjustments`, add it to `DEFAULT_ADJUSTMENTS` (automatic) and optionally to presets. The frontend builds sliders from `/api/meta`.
- **New preset:** append to `PRESETS` in `adjust.py` (swatch, name, note, values) — it appears automatically in Looks.
- **New theme:** add a `THEMES` entry in `app.py` and a matching `html[data-theme="..."]` token block in `app.css`; verify text contrast ≥ 4.5:1.
- **New mask kind:** add a `Literal` option to `AutoMaskRequest`, implement a function in `masks.py`, branch in `app.py:auto_mask`; the SPA needs a button in the Masks panel and a `case` mapping in `runAutoMask`.
- **New layer type:** extend the `Layer.type` literal, handle it in `pipeline.render_document`, and add UI creation/property controls.
- **New native kernel:** add the Python function to `engine/`, implement the C++ kernel in `native/src/rastergator_native.cpp`, bind it in `PYBIND11_MODULE`, call it from `native_engine.native_module` with a guarded fallback, and extend `tests/test_native.py` with parity cases. Rebuild with `native/build.ps1` (Windows) or `native/build.sh`. Keep the Python reference implementation as the oracle.
- **New Fluent command:** add one `add(...)` entry in `commandCatalog()` (id, group, title, hint, icon, run, keywords[, swatch]) — the palette search, keyboard navigation and grouping pick it up automatically.

## 10. Third-party assets

- `static/assets/models/yolov8n.onnx` — Ultralytics YOLOv8n model weights (AGPL-3.0; see `THIRD_PARTY_NOTICES.md`). Used only for on-device inference.
- Demo valley, sky plates and the app icon are part of this repository; sky and demo images are procedurally generated (`scripts/`). The icon (`rastergator.png`) is the project's own asset.

## v1.4 architecture additions (AI Restoration Studio, model runtime, exports)

The v1.2/v1.3 architecture remains the foundation: FastAPI owns local files and pixel math, the SPA renders previews and interactions, and every project mutation is committed through `HistoryManager` with expected-head protection. v1.4 adds the following modules and flows.

| Module | Responsibility |
|---|---|
| `rastergator/model_manifest.json` | Versioned list of model metadata (id, task, pinned HTTPS URL, revision, filename, byte size, SHA-256, code/weights licences, notices, installable flag). Ships with the package; nothing is bundled except metadata. |
| `rastergator/model_registry.py` | `ModelManager`: status verification with cached SHA-256 checks, HTTPS-only URL policy (loopback HTTP requires explicit test env flag), streaming staging install with cancellation, size/SHA-256 validation, atomic activation, verify, disable/enable, remove, storage usage. |
| `rastergator/jobs.py` | `JobManager`: bounded worker pool, optional GPU semaphore, progress messages, cancel events, timings and status retention. Used by model installs and batch exports. |
| `rastergator/model_runtime.py` | Optional ONNX Runtime adapter (imported lazily/tolerantly): provider preference DirectML → CUDA → CPU, session LRU cache, unload, MI-GAN (`inpaint_migan`) and BiRefNet Lite (`segment_birefnet`) pre/post-processing, CPU retry. BiRefNet on DirectML uses `ORT_DISABLE_ALL` (unfused DML kernels) to avoid fused-graph OOM. |
| `rastergator/studio_service.py` | Auto Enhance v2 profiles + restoration/pixel algorithms on immutable assets/masks: background matte/background specs, object/text cleanup, heal/clone, denoise, upscale, local face detail, depth proxy + lens blur, MSER text candidates. Returns copied documents; routes commit via `history.commit_state`. |
| `rastergator/export_service.py` | Export option resolution, presets, target-size calculation, premultiplied-alpha resizing, restrained sharpening, JPEG/PNG/WebP encoding with per-kind metadata re-embedding (EXIF orientation normalised), batch worker over frozen documents. |
| `rastergator/engine/pipeline.py` | Added `render_document_alpha`, `render_document_rgba` and `flatten_rgba` helpers for solid/gradient/image backgrounds; existing RGB rendering unchanged. |
| `rastergator/store.py` | Extracts source JPEG APP metadata segments (EXIF/XMP/IPTC/ICC) or Pillow EXIF for PNG/etc, normalises EXIF Orientation to 1, stores them per project for export. |
| `rastergator/history.py` | Editable state extended with `canvas`, `alpha`, `background`, `depth`, `studio_last_plan`, `ai`; dependency scan includes alpha/depth masks, background image assets and layer/base assets; restores drop fields absent in the target revision. |

### Flows

- **Model install:** explicit UI action → `POST /api/models/{id}/install` → `JobManager` worker → `ModelManager.install` streams HTTPS into `.staging`, validates byte size + SHA-256, activates `data/models/<id>/<filename>` and `installed.json`. Nothing is downloaded or loaded at app boot. Cancel sets the job event; the partial file is deleted.
- **Studio operation:** UI previews via non-mutating endpoints; Apply copies the document, writes new immutable asset/mask files, updates `alpha`/`background`/`depth`/`ai`/`auto_enhance` as appropriate, then commits one history revision (`expected_head_revision_id` header) and clears the render cache.
- **Alpha render/export:** `/render` returns RGBA PNG/WebP when an alpha project uses a transparent background; otherwise it flattens over the project/image background (or white for previews). Export resolves presets/options, renders the frozen document to RGBA/RGB, resizes with premultiplied alpha, sharpens if requested, encodes, and re-embeds allowed metadata segments for JPEG (EXIF fallback for PNG/WebP).
- **Batch export:** `POST /api/export/batch` captures each project's frozen document synchronously (validating project ids), submits a `JobManager` batch job writing files under `data/exports/batch_<id>/`, returns `202` with `job_id` and `batch_id`; downloads use `/api/exports/{batch_id}/{file}` with strict filename/ID validation and no path traversal. UI polls job progress, supports cancel, result links and retry of failed items; jobs are session-scoped.

### Compatibility and safety rules

- No startup model downloads or inference; ONNX Runtime may be absent and classic fallbacks remain complete.
- Every neural request checks installed + enabled status; explicit neural requests fail 409/503 rather than silently substituting; `auto` mode records `fallback_reason` and `synthesized: false` when a model is unavailable or inference fails.
- Original source assets are never modified; exports use the current saved project state; batch items use frozen copies; restoring old revisions does not leave stale `ai`/`studio_last_plan`/alpha/background/depth metadata.
- Only metadata manifest entries are bundled; large optional model weights are never redistributed in the repository or package.
