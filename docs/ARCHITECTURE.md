# RasterGator architecture

RasterGator is a local-first, non-destructive photo editor. The frontend is a small, dependency-free single-page app; the backend is a FastAPI service that owns project files, image processing and rendering. There is no database, no build step, no CDN, no telemetry and no network call outside `127.0.0.1`.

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

## 2. Repository layout

```
rastergator/
  app.py                 FastAPI app factory, all HTTP routes, render cache, asset validation
  models.py              Pydantic request models (Layer, Transform, StateUpdate, tool requests)
  store.py               ProjectStore: project directories, atomic JSON, assets, masks, thumbnails
  __main__.py            `python -m rastergator` launcher (port/host/data/browser flags)
  engine/
    adjust.py            slider specs, presets, tone curves, colour pipeline, auto tone, WB, reference match
    vision.py            YOLOv8n ONNX inference + NMS, saliency map (OpenCV contrib)
    masks.py             sky / subject / background / skin / faces / object masks, brush stroke engine
    pipeline.py          blend modes, layer compositing, sky replacement, transforms, histogram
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
scripts/
  make_assets.py         procedurally generates the synthetic demo landscape
  make_skies.py          procedurally generates the synthetic sky plates
tests/
  conftest.py            fixtures (app, client, demo project, synthetic images)
  test_adjust.py         adjustments, presets, auto tone/WB, reference matching
  test_masks.py          every mask algorithm + brush stroke math + demo helpers
  test_store.py          persistence, atomic writes, assets, masks, validation, EXIF/RGBA
  test_api.py            HTTP contract, rendering, export, transforms, tools, security checks
  e2e/test_ui_playwright.py  optional browser flows (RG_E2E=1)
docs/
  RESEARCH.md            design research and citations
  ARCHITECTURE.md        this file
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
```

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

### Layers

Layers are evaluated bottom → top in array order (the SPA shows the list reversed, top first).

| `type` | Extra fields | Rendering |
|---|---|---|
| `adjustment` | `adjustments` (all 17 sliders + `tone_curve` + optional `reference_strength`) | Base look. With `reference_asset`: `reference_match(C, ref, strength)` instead of sliders. `blend_layer(C, adjusted, mask, opacity, blend_mode)`. |
| `sky` | `sky_asset` (`builtin:<file>` or `asset:sky_*.jpg`), `sky_strength` 0–100, `sky_feather` 0–12, `sky_flip` | `sky_replace` with the layer mask (if no mask, full frame), then optional blend mode. |
| `image` | `image_asset` (`asset:overlay_*.png`), mask, opacity, blend_mode | Resized overlay RGBA; alpha = overlay alpha × mask × opacity. |
| any + `reference_asset` | `reference_asset`, `reference_strength` in `adjustments` | CIELAB statistics match toward the reference; treated as an adjustment layer. |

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

The model file (`static/assets/models/yolov8n.onnx`) is bundled; inference is offline. If the model is missing or fails, detection returns `[]` and the rest of the app still works. See the licence note in `LICENSE`.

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

### 4.5 Project persistence — `store.py`

- `ProjectStore(data_dir)` stores projects under `data_dir/projects/`.
- IDs are 16 lowercase hex characters; all id lookups validate with a regex. Mask ids are validated against `[A-Za-z0-9_-]{1,64}.png`, so URL segments cannot escape `masks/`.
- `save` writes `project.json.tmp` then `os.replace`s it (atomic on the same filesystem) and refreshes the 220 px-tall JPEG thumbnail; a broken render never blocks saving.
- `add_asset_bytes` validates uploads (JPEG/WEBP re-encoded with Pillow so metadata is dropped; PNG kept byte-for-byte after verifying Pillow can decode it).
- Limits: 80 MB upload, 80 MP decoded image, 16 px minimum side.

## 5. HTTP API

All endpoints are served by `rastergator.app:create_app`. Errors are JSON `{"detail": ...}`; `FileNotFoundError → 404`, `ValueError → 400`.

| Method & path | Purpose |
|---|---|
| `GET /`, `GET /{spa-path}`, `GET /favicon.ico` | SPA and icon (non-`/api` paths fall back to `index.html`). |
| `GET /static/...` | Static assets (CSS, JS, icon, demo, skies, ONNX model). |
| `GET /api/health` | Liveness: `{ok, app, version}`. |
| `GET /api/meta` | Version, 17 adjustment specs, 6 tone curves, 8 presets, 9 blend modes, 6 themes, bundled skies, limits, shortcut list. |
| `GET /api/projects` | Recent projects with id, name, timestamps, size, thumbnail URL. |
| `POST /api/projects` | Multipart `file` (+ optional `name`) → decode, validate, save, return project (201). |
| `POST /api/projects/demo` | Create a project from the bundled synthetic demo valley (201). |
| `GET /api/projects/{pid}` | Full project document. |
| `PUT /api/projects/{pid}` | Save `StateUpdate` (`layers`, `selected_layer`, `transform`, `name`, optional `base_asset`). Validates unique layer ids, non-empty layers, and that every `base_asset`, non-builtin `sky_asset`, `reference_asset` and `image_asset` exists inside the project's own assets folder. |
| `DELETE /api/projects/{pid}` | Remove the project directory. |
| `GET /api/projects/{pid}/thumb` | Cached/generated JPEG thumbnail. |
| `GET /api/projects/{pid}/render?max_dim&format&quality` | Render preview/result; cached in memory by state hash. Returns `X-RasterGator-State`. |
| `GET /api/projects/{pid}/original?max_dim` | Original source image with the current transform applied (for hold-to-compare). |
| `GET /api/projects/{pid}/histogram` | Render at `max_dim=720` and return 64-bin RGB + Lab histograms, rendered and source dimensions. |
| `GET /api/projects/{pid}/export?format&quality` | Full-resolution export as `jpeg`/`png`/`webp` with `Content-Disposition` attachment named `<project>_rastergator.<ext>`. |
| `GET /api/projects/{pid}/assets/{name}` | Serve one project asset (basename-checked). |
| `GET /api/projects/{pid}/masks/{mask_id}` | Serve one grayscale mask PNG. |
| `POST /api/projects/{pid}/auto` | `{mode: "tone"\|"wb", layer_id}` → suggested adjustments; does not modify the project. |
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

`RenderCache` is an in-process `OrderedDict` holding up to 40 preview byte buffers keyed by `pid:sha1(base_asset, layers, transform, canvas, extra)`; any `PUT` or tool mutation clears it. The HTTP layer still sets `Cache-Control: no-store` so the browser always asks the server, which then answers from memory in microseconds when nothing changed.

## 6. Frontend

`static/js/app.js` is a dependency-free ES module; `icons.js` holds inline SVG paths.

### State and history

- `state` mirrors the backend project document. `ui` holds ephemeral view state (selected tab/tool, zoom/pan, compare mode, brush size, detections, theme-independent caches).
- `history` / `redoStack` hold JSON snapshots of `{layers, selected_layer, transform, base_asset}` (max 45). A snapshot is pushed before every mutating action and once per slider drag (`ui.activeSlider`/`ui.activeProp` track the active control). Undo restores the snapshot and immediately saves through the normal autosave path. Tool-created layers/masks arrive as a complete server document, so undo also restores the previous `mask_id` and `base_asset`.
- Undo history is in-memory per browser tab; after a reload the project is intact but the undo stack starts fresh (the original is still preserved as `original_asset`).

### Autosave, previews and races

- `scheduleSync(delay)` marks the save pill "Saving…", sets `pendingSync`, and starts one timer if none is running. `runSync()` serialises saves: if a save is in flight, the loop runs another pass as soon as it finishes. A flush (`flushSync`) runs before opening or importing another project, and `beforeunload`/`visibilitychange` send a keepalive `PUT` for pending edits.
- `loadPreview()` increments a sequence number so stale image responses are discarded; previews are fetched as blobs, decoded with `createImageBitmap` and drawn on the stage canvas. Renders for an in-flight sequence can be cancelled by newer edits.
- Server tools that return a document (`mask/auto`, `mask/brush`, sky, reference, overlay, retouch) go through `adoptDoc(res.project, {preserveView: true})`. This keeps the user's current layer selection unless the server added a brand-new layer (sky/reference/overlay).
- `loadHistogram()` updates the right-panel canvas and exposure strip.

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

- **Adjust** — Auto tone, Auto white balance, Reset; tone curve select; collapsible Light/Colour/Detail/Finish slider groups (double-click a label to reset one slider; `modified` rows highlight); Frame controls (rotate 90°, flips, centre crop presets computed for the current rotation, reset). For reference layers the panel switches to a Match strength slider and reference thumbnail. For sky/image layers it points to Layers.
- **Layers** — quick add buttons; top→bottom layer cards with visibility toggle, type icon, tags (Sky, Overlay, Reference, Mask), opacity % badge, duplicate; selected-layer properties (name, opacity, blend mode, sky strength/feather/flip, reference strength, mask card with thumbnail and Remove, move up/down, duplicate, delete; base cannot be deleted).
- **Masks** — six auto selection buttons with plain-language subtitles; mask overlay toggle and feather slider; detected-object chips + Clear (when detections exist); tool segmented control (Select/Mask/Heal); brush mode add/subtract, size and hardness; current mask preview.
- **Looks** — eight preset cards with swatches; applies to the selected adjustment layer (or Base Grade).
- **Sky** — next-sky strength/feather/mirror settings; bundled synthetic sky cards; custom sky upload; list of existing sky layers to select.
- **Tone ref** — upload reference button; saved reference layers with thumbnails, strength/mask summary, select/delete.

### Themes and responsive CSS

Themes are CSS custom-property sets selected by `html[data-theme]` (`rastergator`, `blue-hour`, `paper-calm`, `forest-mist`, `slate-studio`, `midnight-contrast`). Theme and reduced-motion choices persist in `localStorage`. Layout breakpoints:

| Width | Layout |
|---|---|
| > 1260 px | rail + left panel + stage + right inspector (4 columns) |
| ≤ 1260 px | inspector hidden (histogram/info replaced by stage status and Layers info) |
| ≤ 1100 px | top-bar labels collapse to icons (Export keeps its label) |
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
- **Data retention:** projects live in `data/` (or `RASTERGATOR_DATA`) until the user deletes them from Recent or removes the directory. Old mask and retouch files remain after undo/overwrite (no garbage collection yet).

Known limitations:

- Single-user, single-process server with in-memory render cache; no multi-user locking. Concurrent browser tabs editing the same project will overwrite each other's last write.
- Sky masking is a colour/connectivity + GrabCut heuristic; it works best on bright blue/overcast skies and can need hand refinement on complex sunsets or very blue foregrounds. The brush and subtract mode exist for that.
- YOLOv8n at 320 px is chosen for size and CPU speed; small or unusual objects may be missed. Detection runs on the current render, including sky replacement and overlays.
- Retouch is OpenCV Telea inpainting: good for small distractions, not a generative fill.
- Undo history is per-tab and capped at 45 steps; it does not persist across reloads.
- Exports are sRGB, 8-bit. There is no RAW decoder, colour-profile conversion or HDR pipeline.
- Maximum 80 MB / 80 MP input; very large photos are slower to render (the preview is capped at 1400 px, but export and some masks run at full resolution).

## 8. Testing

- `python -m pytest -q` runs 38 backend tests (~12 s): adjustments and colour maths, every mask algorithm on synthetic images plus the bundled demo, the store (atomic saves, masks, assets, EXIF/RGBA, limits, path safety), and the HTTP API end to end (project lifecycle, validation, caching, blend modes, transforms, export formats, auto helpers, detection, masks, brush, retouch, sky/reference/overlay uploads).
- `RG_E2E=1 python -m pytest tests/e2e -q` runs two Playwright tests against a real uvicorn subprocess: desktop editing (demo → adjust → preset → auto sky mask → brush stroke + undo → sky layer → theme → Calm Focus → compare → PNG export → reload persistence) and mobile layout (no horizontal overflow, drawer open/close, theme and export sheets fit, landscape phone). Tests are skipped automatically unless `RG_E2E=1`; they use Google Chrome (`channel="chrome"`) or a Playwright-installed Chromium.
- Synthetic demo and sky assets are generated by `scripts/make_assets.py` and `scripts/make_skies.py`; no personal photos are required or committed.

## 9. Extending

- **New slider:** add a spec in `ADJUSTMENT_SPECS`, implement its maths in `apply_adjustments`, add it to `DEFAULT_ADJUSTMENTS` (automatic) and optionally to presets. The frontend builds sliders from `/api/meta`.
- **New preset:** append to `PRESETS` in `adjust.py` (swatch, name, note, values) — it appears automatically in Looks.
- **New theme:** add a `THEMES` entry in `app.py` and a matching `html[data-theme="..."]` token block in `app.css`; verify text contrast ≥ 4.5:1.
- **New mask kind:** add a `Literal` option to `AutoMaskRequest`, implement a function in `masks.py`, branch in `app.py:auto_mask`; the SPA needs a button in the Masks panel and a `case` mapping in `runAutoMask`.
- **New layer type:** extend the `Layer.type` literal, handle it in `pipeline.render_document`, and add UI creation/property controls.

## 10. Third-party assets

- `static/assets/models/yolov8n.onnx` — Ultralytics YOLOv8n model weights (AGPL-3.0; see `LICENSE`). Used only for on-device inference.
- Demo valley, sky plates and the app icon are part of this repository; sky and demo images are procedurally generated (`scripts/`). The icon (`rastergator.png`) is the project's own asset.
