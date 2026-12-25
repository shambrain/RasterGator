# One-click Auto Enhance — product and engineering specification

**Status:** Implemented for v1.2 · Auto Enhance engine `1.0.0` · **Scope:** local, deterministic, non-generative photo correction  
**Related:** GitHub issues #8 and #9; existing issues #1, #4, #6 and #10

> **Implementation status (2026-12-19, v1.2):** shipped on `feat/v1.2-auto-enhance`. Core engine `rastergator/engine/auto_enhance.py`, service/cache/lifecycle `rastergator/enhance_service.py`, API routes `/api/projects/{pid}/enhance/{analyze,apply,wb-pick}` + `DELETE /enhance`, explicit Pydantic schemas, top-bar Auto Enhance, right/inline status cards, analysis modal, neutral picker, ON-by-default import preference with retry, and undo/redo-synced metadata. Evidence: `tests/test_auto_enhance.py`, `tests/test_auto_enhance_api.py`, `tests/test_auto_enhance_quality.py`, 6 Playwright flows, [IMAGE_QUALITY_BENCHMARKS.md](IMAGE_QUALITY_BENCHMARKS.md), baseline JSON and 100% crop review. The audit below records the pre-v1.2 (1.1) baseline the design started from.

## Product promise

RasterGator should make a newly opened photograph look naturally well-exposed and colour-balanced with one action, without making it look filtered, plastic, waxy, painterly or reconstructed.

The default should be useful immediately, but never pretend that every photograph has one objectively correct look. Auto Enhance is a calibrated starting edit that remains inspectable, adjustable, reversible and local.

**One source of truth:** the imported original remains immutable. Every correction is represented as a versioned, non-destructive adjustment layer and can be revised or removed without re-importing the photograph.

## Current implementation audit

The current 1.1 code already has the required foundations:

- engine/adjust.py:auto_tone calculates Lab lightness percentiles and returns exposure, shadows, highlights, whites, blacks, contrast, vibrance, saturation, clarity, dehaze and a soft tone curve.
- engine/adjust.py:auto_wb estimates temperature/tint using a gray-world average over low-saturation pixels, with a fallback to a broad set of pixels.
- POST /api/projects/{pid}/auto analyses the currently rendered project at up to 1000 px and returns slider hints; it does not create an edit layer itself.
- engine/pipeline.py applies non-destructive adjustment, sky, image and reference layers; reference_match currently performs global CIELAB mean/std matching.
- Existing masks support sky, subject, background, skin, Haar face detections and YOLO object boxes. Mask quality is heuristic and editable.
- The top bar already has Open Photo, Undo/Redo, Original/Compare and Export. The command palette exposes Auto tone and Auto white balance.

This is not yet an intelligent end-to-end enhancement workflow. The current auto suggestions are independent global heuristics: they do not produce a scene diagnosis, expose confidence, choose a correction strategy based on scene type, protect skin from colour shifts, preserve intentional lighting, or evaluate the result against a photographic-fidelity suite. The reference matcher is a useful starting point, not a complete spatially-aware look-transfer system.

## User experience

### Entry points

1. Add a visible **Auto Enhance** action to the workspace toolbar and command palette. It must be one click from any open photo.
2. Add **Auto-enhance newly opened photos** in preferences, **ON by default**. It runs once after a new photo is imported, not on every reopen, render, undo or project switch.
3. Keep a clear per-project Auto Enhance status, with **Re-analyse**, **Adjust strength**, **Remove enhancement**, and **Show analysis** actions.
4. Never silently re-run an enhancement after the user has manually edited its layer. Re-analysis must preview/replace the existing Auto Enhance layer, not stack a second copy.
5. The Auto Enhance result is one undoable operation. Before/after controls must continue to compare against the untouched original/current pre-enhance render.

### Controls

- **Amount:** 0–100%, default calibrated value 100%. This blends the proposed correction back toward neutral; it is not a global opacity shortcut that breaks local masks.
- **Protect skin and faces:** ON by default when a reliable region is detected.
- **Preserve scene mood:** ON by default. Do not neutralise warm sunsets, blue-hour scenes, neon, stage lighting, deliberate monochrome or other strong intentional casts simply because they are not neutral.
- **Preserve texture and fine detail:** ON and non-disableable in the automatic pass. No face reconstruction, skin smoothing, hallucinated detail, generative fill or painterly filters.
- **Natural / Balanced / Vivid intent:** Natural is the default. Balanced and Vivid may alter colour intensity, but must keep the same fidelity protections and remain reversible.
- Show a compact explanation such as “Exposure lifted slightly · highlights protected · white balance left unchanged (low confidence)”. Do not imply certainty when the analysis is uncertain.

### Import behaviour

The ON-by-default preference applies only to user-imported photographs. It does not apply repeatedly to the demo, to reference images, sky plates, overlays or existing projects. If analysis fails, keep the original project usable and show a non-blocking message with a retry action. No partially applied state may be saved.

## Analysis and calibration pipeline

Run analysis against the immutable original source (or a clearly specified pre-enhance composite only when the user explicitly chooses “enhance current edit”). Do not analyse the already enhanced render and compound corrections.

### 1. Source inspection

- Read and validate dimensions, EXIF orientation, bit depth, format and embedded ICC profile.
- Respect the current 8-bit sRGB pipeline; do not claim RAW, HDR, wide-gamut or ICC-managed accuracy until issue #6 is implemented.
- Use embedded camera white-balance metadata only when the source format/profile exposes it reliably. JPEG white balance is already baked into pixels; do not pretend it can be recovered like RAW.
- Decode to a deterministic analysis working copy. Keep the original asset byte-for-byte untouched.

### 2. Scene and region analysis

Calculate a compact, cached analysis record from a downscaled proxy, while retaining native-resolution masks for edits:

- Luminance distribution: robust percentiles, median, shadows/highlights, black/white clipping, channel clipping and dynamic-range estimates.
- Colour distribution: neutral-pixel candidates, chroma distribution, dominant hues, channel imbalance and probable cast confidence.
- Lighting cues: low-key/high-key, backlight, mixed illumination, daylight/cloud/indoor/night/neon-like cues. Treat scene labels as probabilities, not facts.
- Regions: face boxes, skin candidates, subject, background and sky where the current detectors can provide adequate confidence.
- Detail/noise: edge energy, high-frequency texture, noise estimate and likely motion/softness. Analysis must not sharpen or denoise automatically merely because an image appears soft.
- Confidence for every result. If confidence is low, abstain from that adjustment rather than guessing.

Reuse cached masks and detections for the same source hash and model/algorithm version. Do not run object detection separately for each slider or per render.

### 3. Global tonal calibration

- Correct exposure from robust luminance statistics, not a fixed assumption that every scene should have a middle-grey median.
- Set black/white points conservatively and preserve highlight headroom; detect and report clipped source channels before editing.
- Use a restrained shoulder/roll-off; avoid flattening all shadows and highlights into the same HDR look.
- Avoid pushing contrast to a universal target. Keep low-key, high-key, fog, snow, night and intentional silhouettes recognisable.
- Calculate the adjustment plan first, then render once. Avoid serial full-image re-encodes.

### 4. White balance and colour calibration

- Replace unconditional gray-world correction as the default decision with confidence-gated neutral-region estimation.
- Give greater weight to plausible neutral surfaces and reliable metadata; exclude saturated objects, skin, sky, foliage, emissive/neon light and clipped regions from neutral candidates.
- Detect likely mixed lighting. A single global temperature/tint correction must not erase one light source to neutralise another.
- If there is no defensible neutral reference, keep the existing balance and report uncertainty. Provide a white-balance picker for a user-selected neutral region.
- Separate **neutral correction** from **creative colour grading**. Natural mode should not invent a teal/orange look or force every photograph toward the same palette.

### 5. Skin, face and subject protection

- Use existing face/skin masks only as candidate regions; calculate quality/confidence and offer editable masks.
- Protect face/skin hue, local contrast and natural texture during global vibrance, saturation, clarity, dehaze and noise operations.
- Do not independently normalise face, subject and background histograms. Region adjustments must preserve believable relative exposure and shared lighting; the Adobe feature-request discussion notes that independently auto-normalising a region can make a dark background unnaturally bright relative to an unmasked subject.
- Where detection is absent or ambiguous (profile faces, occlusion, masks, dark skin, unusual lighting), abstain or use a conservative global edit. Never synthesize facial or hand detail.
- Apply any regional correction through editable masks/layers, never by repainting the image.

### 6. Fine-detail and texture protection

- Default automatic clarity, dehaze, sharpening and noise reduction to zero or a very conservative value unless a measurable defect and confidence threshold justify a small correction.
- Do not blur skin or remove grain/texture in the automatic workflow.
- No generative super-resolution, face restoration, object reconstruction, diffusion, skin beautification or texture replacement.
- Keep sharpening halo-aware and edge-limited. Inspect 100% crops around eyes, hair, hands, text, fabric, thin branches and high-contrast edges.
- Preserve image dimensions, aspect ratio, crop, perspective and original spatial alignment.

### 7. Reference matching, separate from Auto Enhance

Keep Tone Reference as a distinct user-directed creative tool. Upgrade it in a separate phase:

- Offer global palette match and optional region-aware match, with strength and an explicit preserve-skin switch.
- Align reference and target only to estimate statistics when the user asks for that; do not warp or resample the target.
- Compare luminance range, contrast, colour temperature, saturation and hue relationships. Do not blindly match global means/std when scenes contain different subjects or lighting.
- Preserve target geometry and texture. Use smoothed spatial correction fields or masked adjustment layers, never a generated target image.
- Report when the reference is a poor match (e.g. night vs daylight, different lighting, saturated stage light) and allow the user to continue at reduced strength.

## Persistent history integration (v1.3)

- All Auto Enhance server mutations — `POST .../enhance/apply` (apply/re-analyse), `DELETE .../enhance` and `POST .../enhance/wb-pick` — commit through `HistoryManager` as typed revisions (`auto_enhance`, `white_balance_pick`) with labels and expected-head conflict checks. A no-op apply/remove does not create a revision.
- Revision snapshots capture `project.auto_enhance` metadata and the fixed-id `auto_enhance` layer exactly, so restoring a revision or named snapshot before/after Auto Enhance restores the layer values, analysis summary, preferences and manual-edit state. Old `auto_enhance` versions are preserved as data (no replay/recomputation on restore); the render smoke test and dependency validation run before commit.
- The frontend drains pending autosaves before Auto Enhance, snapshot creation, restoration and history-panel actions (failed pending saves block them) and sends the current history head precondition. Restoring a revision pushes the pre-restore state onto the in-memory 45-step undo stack, so Ctrl+Z after restoring Auto Enhance returns to the previous state and Ctrl+Shift+Z reapplies it. `auto_enhance` analysis remains cached by source hash + engine version + options and independent of history.

## Engineering design

### Separation of responsibilities

Create a focused module (suggested: rastergator/engine/auto_enhance.py) with pure, testable functions:

- analyze_source(image, metadata, cached_regions) -> AnalysisReport
- build_enhancement_plan(report, preferences) -> EnhancementPlan
- apply_enhancement_plan(image, plan, masks) -> render/layer data

Keep FastAPI routes thin. Keep the frontend dependency-free. Continue to use native C++ for proven hot pixel kernels and Python/OpenCV as the reference implementation; do not port unvalidated heuristics into C++ prematurely.

### Suggested API contract

- POST /api/projects/{pid}/enhance/analyze: analyze original source, return versioned analysis, region confidence, diagnostics and proposed slider values; no project mutation.
- POST /api/projects/{pid}/enhance/apply: validate source hash + analysis version, then atomically add/replace one Auto Enhance layer and save the project. Must be idempotent.
- DELETE /api/projects/{pid}/enhance: remove only the Auto Enhance layer, preserving all user layers and edits.
- Existing /auto endpoints remain compatible during migration; command-palette Auto tone and WB can remain as expert quick tools.

The response schema must be explicit and validated with Pydantic. Reject stale analysis when the source asset changes. Cache by source hash + algorithm/model version + analysis options. Never cache by project id alone.

### Project metadata

Store a versioned auto_enhance record with source hash, engine version, analysis summary, confidence, applied plan, selected intent and creation time. The layer itself carries editable adjustment values and masks. Avoid storing large duplicate image arrays in project JSON.

### Performance and reliability

- Analyse a downscaled proxy (initial target: long edge 1024–1600 px); use full resolution only for final mask application and export.
- Share detections/masks with the Masks panel and cache them by source hash.
- Avoid repeated full-resolution mask recomputation. Prefer lazy generation for low-confidence optional regions.
- Keep the UI responsive with clear progress state and cancellation/stale-response protection.
- On any error, do not partially alter the project. Preserve Python fallback and native dispatch safety.

## Quality and verification gates

Create a curated, license-cleared photographic regression corpus (see issue #9): portrait / group / dark and light skin tones, foliage, blue sky and clouds, snow, backlight, tungsten, fluorescent, mixed lighting, neon/night, low-key, high-key, monochrome, saturated art, low contrast/fog and already-well-edited images.

For every fixture, retain original input and checksum, analysis report and confidence, proposed adjustment plan, before/after output, masks and mask coverage where applicable, plus engine/version and native/fallback path.

Automated checks:
- deterministic output for the same input/version/settings;
- no source asset mutation and no dimension/crop/perspective change;
- all adjustment values inside validated bounds;
- no unexpected channel clipping or large colour shifts when white-balance confidence is low;
- skin/face protection does not create hard mask edges or flatten texture;
- fine-detail/edge energy stays within documented, image-specific bounds;
- mask coverage and region confidence are sane; low-confidence cases abstain;
- Python and native paths remain within established perceptual tolerances;
- stale analysis cannot be applied to a changed source;
- reapplying replaces the Auto Enhance layer rather than compounding it;
- undo/redo and project reopen preserve the enhancement correctly;
- auto-on-import can be disabled, does not run on references/overlays/demo/reopened projects, and failures leave a valid original project.

Human review gates:
- inspect 100% crops of faces, hands, hair, fabric, text and fine edges;
- compare naturalness and scene mood, not merely more vivid;
- review at least two calibrated/known displays when practical; UI theme colours must not influence image pixels.

Do not set numerical perceptual thresholds without first measuring the baseline corpus. Record chosen thresholds, rationale and fixture-specific exceptions in docs/IMAGE_QUALITY_BENCHMARKS.md.

## Research-derived product decisions

Community discussion is directional user feedback, not a statistically representative survey:

- Photographers use Auto to speed up routine work, then refine; others reject it when it oversaturates or imposes a house style.
- Repeated complaints include too much saturation/vibrance, aggressive highlights/shadows, overdone clarity/sharpening, and a desire for a simple amount/strength control.
- Skin-tone discussions repeatedly stress subtle correction, balanced exposure and retention of real texture.
- A Lightroom feature request asks for Auto inside masks; its reply cautions that independently auto-normalising a region can break subject/background balance.
- darktable documentation distinguishes neutral white balance from chromatic adaptation and supports masked colour calibration; its scopes include histogram, waveform and RGB parade for exposure judgement.
- Forum users emphasise that white-balance estimation is easier with a genuine neutral object, camera metadata or knowledge of the illumination; in scenes without a reliable neutral, automatic neutralisation is underdetermined.

Sources and discussion links are recorded in docs/RESEARCH.md.

## Delivery order

1. Baseline fixtures and diagnostics contract.
2. Analysis report + confidence/abstention logic, without applying edits.
3. Conservative global exposure/white-balance plan with tests.
4. One-click action, import preference ON by default, single undoable layer.
5. Skin/face/sky/subject protections and relational local balance.
6. Reference-match spatial safeguards as a separate workflow.
7. Golden-image review, native parity, performance profiling and documentation.

The release gate is not “the Auto button exists”. It is that the button reliably produces a natural, editable, technically defensible starting image across difficult scenes without sacrificing the original photograph.

## Auto Enhance v2 profiles (v1.4)

v1.4 keeps the v1.2 Auto Enhance contract above intact (`/enhance/analyze|apply|wb-pick`, `DELETE /enhance`, `auto_enhance` layer index 1, `auto_enhance.engine_version = 1.0.0`, texture preservation locked on) and adds an explicit profile workflow under the Studio tab. Profiles never replace the legacy endpoints and never auto-stack hidden restoration stages.

| Profile id | Default stages | Notes |
|---|---|---|
| `natural_correction` | correction | Conservative v1.2 calibrated tonal/colour correction only. Never runs face detail, denoise, background removal or upscaling. |
| `photo_restore` | correction + denoise | Denoise strength is suggested from the measured noise estimate; deterministic NLM fallback is used until a verified FFDNet artifact exists. |
| `portrait_restore` | correction + opt-in face detail | Face detail is enabled only when a face is detected; uses local contrast/sharpening inside the face mask (no generative face model installed). |
| `low_light_recovery` | correction + denoise | Planner allows `preserve_mood` to be turned off for low-light rescue; texture preservation still cannot be disabled. |
| `old_photo_repair` | correction + denoise + opt-in face detail | For scans/prints; face stage disabled honestly when no face is detected. |
| `product_cutout` | correction + background removal | Transparent background by default; BiRefNet Lite when explicitly installed, otherwise GrabCut fallback with recorded provenance. |
| `illustration_upscale` | correction + 2× upscale | Deterministic Lanczos + restrained detail pass; updates canvas dimensions and export size. |

API:

- `POST /api/projects/{pid}/studio/auto-enhance/analyze` — returns profile, preferences, diagnosis and stage list (`available`, `enabled`, `reason`, `method`, `strength`). Read-only; accepts optional `operations` to preselect a subset.
- `POST /api/projects/{pid}/studio/auto-enhance/preview` — returns a proxy-resolution PNG using the selected stages; never writes assets, masks, project state or history. `operations` can disable optional stages.
- `POST /api/projects/{pid}/studio/auto-enhance/apply` — applies the selected stages to a copy of the document and commits one history revision with the expected-head precondition. Response includes `profile`, `profile_name`, `applied` (actual stage/method/model id per stage), `plan` and persistence metadata. `changed:false` when there is nothing to apply.

Stage honesty and provenance: each applied stage records its actual implementation (`auto_enhance_v2`, `opencv_nlmeans_fallback`, `local_face_detail_fallback`, `opencv_grabcut_fallback` or `birefnet_lite_onnx`, `classic_lanczos_sharpen_fallback`), `synthesized` false/true, model SHA-256 where applicable and any fallback reason. `project.auto_enhance.profile` / `restoration_operations` and `project.studio_last_plan` retain this provenance and are captured by persistent history. Restoring a pre-v1.4 revision removes these fields together with any alpha/background/depth state that did not exist yet.
