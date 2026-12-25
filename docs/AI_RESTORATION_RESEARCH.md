# RasterGator — AI restoration, pixel tools and v1.4 product research

**Research date:** 2026-12-19  
**Status:** Research and implementation roadmap only. No v1.4 runtime features are claimed as implemented by this document.  
**Baseline:** v1.3 branch head 0e91f2230451c33e2bbbe8fd50772ad7ccae0cd5; PR #12 remains open pending merge.  
**Product rule:** simple to operate at the surface; precise, inspectable and technically capable underneath.

## 1. Product direction

RasterGator should become a pixel-precise local photo restoration and editing studio, not a thin front end around one opaque generative model.

Keep three classes of work separate and composable:

1. **Photographic correction:** exposure, white balance, tonal range, colour, local corrections and scene-mood preservation.
2. **Restoration:** denoising, deblurring, super-resolution, face restoration and inpainting. Neural restoration can synthesize plausible detail and must be explicitly previewed and controlled.
3. **Pixel editing:** selections, masks, layers, retouch, text/object cleanup, background transparency, transforms and deterministic exports.

Do not combine all three behind a universal Auto button. A new user should see a few understandable actions; an advanced user should be able to inspect every decision, model, mask, layer, parameter and output.

**Preserve the v1.2 Auto Enhance implementation as the conservative foundation.** It already has confidence-gated analysis, abstention, preserve-mood behaviour, skin/face protections, a source-hash cache, an editable adjustment layer and a 28-image photographic-fidelity corpus. Neural restoration should be a separate, optional stage, not silently inserted into every existing edit.

## 2. What the requested sources establish

### 2.1 Remini Web

The Remini Help Center describes Enhance in user-facing terms: AI sharpens detail, removes imperfections and improves apparent resolution/definition. The public help pages do not reveal the Remini Web model architecture, weights, training recipe or complete inference pipeline. The web application itself exposes an upload-led enhancement workflow rather than a reproducible implementation specification.

The published Remini privacy policy updated 2026-07-20 says images are not used to train AI unless the user opts in and describes encryption/cloud storage. That policy is specifically for the Remini mobile app; do not silently treat it as a technical disclosure of every Remini Web processing detail.

**Conclusion:** RasterGator cannot truthfully claim to use Remini's proprietary models or reproduce its private pipeline. Recreate the user value—strong restoration behind a simple workflow—using public models with independently verified code and weight licences. Do not scrape, reverse engineer or claim access to Remini's internals.

References:
- Remini Web: https://app.remini.ai/
- Remini Help Center: https://remini.zendesk.com/hc/en-us/articles/4418743010833-What-s-an-enhancement-and-how-does-it-work
- Remini privacy policy: https://support.bendingspoons.com/privacy?app=1470373330

### 2.2 RealESRGAN-GColab

The supplied RealESRGAN-GColab repository is a Google Colab notebook wrapper around Real-ESRGAN. It is not a new restoration architecture and does not contain a special Remini model. A hosted Colab notebook is not a suitable runtime dependency for a local Windows desktop application.

Use the official upstream Real-ESRGAN repository, model zoo and inference implementation as the technical reference. The model zoo distinguishes general photographs from illustration/anime inputs and includes:
- RealESRGAN_x4plus for general photographic images at 4×;
- RealESRGAN_x2plus for general images at 2×;
- realesr-general-x4v3 as a smaller/faster general model, with inference support for selected output scales;
- RealESRGAN_x4plus_anime_6B for anime/illustration, not as a default photographic model.

The official inference path supports tiled processing, arbitrary output scale and an optional GFPGAN face-enhancement stage. Tiling is important for high-resolution images because it bounds intermediate memory usage and can make larger jobs practical on consumer GPUs.

**Weight licensing needs a separate check.** The Real-ESRGAN source repository declares BSD-3-Clause, but an upstream issue asks whether the individual released model weights inherit that licence. Rembrandt's third-party notice labels its converted compact Real-ESRGAN asset BSD-3-Clause; nevertheless, RasterGator must verify the precise upstream artifact, conversion and redistribution terms before shipping each checkpoint. Do not infer a weight licence from the code repository alone.

References:
- Supplied Colab wrapper: https://github.com/rizzlogy/RealESRGAN-GColab
- Official Real-ESRGAN: https://github.com/xinntao/Real-ESRGAN
- Model zoo: https://github.com/xinntao/Real-ESRGAN/blob/master/docs/model_zoo.md
- Upstream weight licence clarification: https://github.com/xinntao/Real-ESRGAN/issues/1018

### 2.3 The supplied r/MediaSynthesis Remini thread

The linked thread is approximately seven years old. The author points to DFDNet, a blind face-restoration paper from ECCV 2020, and mentions Topaz Video Converter and DVDFab AI Enlarger. The author says Remini seemed to restore poor-quality faces more effectively, but also says they had not tested DFDNet themselves and did not know enough to troubleshoot it.

That is useful historical community context, not a controlled benchmark or current consensus. DFDNet is a face-restoration method, not a complete photo editor or a general image-enhancement pipeline. Its public repository does not provide a clear licence suitable for bundling; keep it as a research comparison until rights and reproducibility are confirmed.

References:
- https://www.reddit.com/r/MediaSynthesis/comments/ebwtle/image-enhancement-software-remini/
- https://github.com/csxmli2016/DFDNet

### 2.4 Rembrandt — adopt ideas and independently licensed model assets, not its application code

Rembrandt is a capable photo editor with a different product scope and codebase. Its application source, including its engine and branding, is GPL-3.0-or-later. RasterGator's own application code is MIT. Do not copy, port or adapt Rembrandt's GPL application code into RasterGator without an explicit licensing decision.

Rembrandt's NOTICE and model inventory separately identify several third-party model assets and their stated licences. This is a valuable shortlist for independent evaluation:

| Rembrandt-listed component | Licence stated in Rembrandt notices | RasterGator candidate use |
|---|---|---|
| MediaPipe Tasks Vision and listed TFLite models: depth, person segmentation, DeepLab v3 segmentation, MagicTouch interactive object selection, multiclass people segmentation, face landmarks | Apache-2.0 | Subject, hair/skin, clothing, depth and click-to-select masks. Verify each upstream model/version/asset and checksum before bundling. |
| Compact Real-ESRGAN general x4 / denoise-aware networks | BSD-3-Clause in Rembrandt's notice | Optional upscaling. Verify the exact upstream weight artifact and redistribution permission independently. |
| FFDNet colour denoising model from KAIR | MIT in Rembrandt's notice | Dedicated denoising stage with a user-visible strength/noise-level control. |
| MI-GAN ONNX inpainting pipeline | MIT in Rembrandt's notice | Candidate object/text cleanup after a user confirms the selection mask. |
| Needle 3 local language model and WASM engine | Apache-2.0 in Rembrandt's notice | Optional natural-language-to-edit-command layer. It must map language to validated RasterGator actions, never execute arbitrary model-generated code. |
| ONNX Runtime Web | MIT | Example of local model execution architecture; RasterGator can use native ONNX Runtime in its Python/C++ backend. |

Product behaviours worth independently implementing:
- click or tap a subject/object to create an editable selection;
- depth masks for lens blur and depth-aware effects;
- natural-language commands such as “warm this up” mapped to normal, inspectable slider/mask edits;
- direct manipulation on canvas where useful;
- super-resolution and AI denoise as separate operations from colour correction;
- before/after split and side-by-side comparisons;
- XMP/interchange thinking so users are not trapped in a proprietary project format.

References:
- Rembrandt: https://github.com/thesnarkitecht/rembrandt
- Licence and third-party notices: https://github.com/thesnarkitecht/rembrandt/blob/main/NOTICE.md
- Exact model inventory and processing notes: https://github.com/thesnarkitecht/rembrandt/blob/main/models/README.md

### 2.5 Community friction signals

The supplied r/MediaSynthesis feed and individual photography/editing communities provide qualitative signals, not statistically representative UX research. Recent threads include:
- a beginner describing Lightroom as an “escape room” and saying they cannot tell what adjustments an image needs;
- complaints about slow AI denoise, laggy masks, UI stutter and device heat;
- a December 18, 2026 complaint about slow side panels and slider stutter;
- workflow complaints about familiar controls/actions being moved or removed and adding repeated clicks;
- reports of muscle-memory and shortcut friction when switching from Photoshop to GIMP.

Product implications:
1. Teach the first useful workflow, not every control.
2. Keep common actions stable and reachable.
3. Make AI jobs asynchronous, cancellable, progress-visible and resource-bounded.
4. Show what changed and which layer, mask and model produced the result.
5. Keep advanced controls available without leaving everything expanded.
6. Make keyboard shortcuts discoverable and consistent; do not imitate another editor's shortcuts inconsistently.

Dribbble is visual inspiration, not proof of usability. Use it to explore modal hierarchy, export settings and desktop-panel organization, then validate RasterGator's actual flows with task-based tests and responsive E2E coverage.

References:
- Beginner Lightroom workflow: https://www.reddit.com/r/AskPhotography/comments/1rqi2zs/lightroom_editing_overwhelms_me_need_beginner/
- Lightroom AI/masking performance: https://www.reddit.com/r/Lightroom/comments/1xl0o7t/anyone_else_experiencing_bugs_and_performance/
- Recent workflow complaint: https://www.reddit.com/r/FuckAdobe/comments/1ynuzlv/paying_for_lightroom_and_fed_up_with_it_youre_not/
- Extra-click workflow complaint: https://www.reddit.com/r/Lightroom/comments/zmmyok
- Shortcut/muscle-memory discussion: https://www.reddit.com/r/GIMP/comments/1lb5ne3/i_want_to_switch_to_gimp_from_photoshop_what_is/
- Dribbble editor/export modal inspiration: https://dribbble.com/search/editor-modal
- Dribbble desktop settings inspiration: https://dribbble.com/search/desktop%20settings

## 3. Model strategy and licence-aware shortlist

### 3.1 Recommended candidates

| Capability | Candidate | Priority and caveat |
|---|---|---|
| General photo super-resolution | Real-ESRGAN realesr-general-x4v3 and RealESRGAN_x2plus | P0 evaluation. Verify each exact weight licence and benchmark on RasterGator's own photo corpus. |
| Higher-quality 4× photo restoration | RealESRGAN_x4plus | P1 optional model pack; more compute and memory. Do not run automatically on import. |
| Illustration upscaling | RealESRGAN_x4plus_anime_6B | P2 specialist pack; never default this model for photographs. |
| Colour denoising | FFDNet colour from KAIR | P0 evaluation; inspect texture, hair, foliage, skin and shadow chroma noise. Rembrandt documents its model under MIT. |
| Face restoration | GFPGAN | P1 opt-in portrait tool. The code repository is Apache-2.0, but checkpoint and dependency licences must be audited individually. Blend through a face mask and strength/fidelity control. |
| Historical face-restoration comparison | DFDNet | Research/benchmark only until current reproducibility, dependency and weight licensing are clear. |
| Alternative face restoration | CodeFormer | Do not bundle in a commercial distribution under its S-Lab 1.0 non-commercial terms without permission. |
| Subject/depth/people segmentation | MediaPipe Tasks Vision models listed in Rembrandt's notice | P0 evaluation. Pin exact source, model version and hashes. Store output as editable RasterGator masks. |
| General high-detail background matte | BiRefNet v1 | P1 benchmark. Repo code and the referenced model card are MIT, but verify the exact model, backbone and weight licence before redistribution. |
| BiRefNet v2 | BiRefNet-V2 | Research only for general-use cutout until suitable general weights and complete backbone terms are verified. The project describes the general-use v1 weights as the current practical recommendation. |
| Promptable object segmentation | SAM 2 | P1 optional high-quality selector. Official code/checkpoints are Apache-2.0; PyTorch/VRAM footprint makes it unsuitable as an always-loaded dependency. |
| Object/text inpainting | MI-GAN ONNX | P0 evaluation. Rembrandt lists its complete ONNX pipeline under MIT; verify exact source file/hash and test boundaries, textures and large masks. |
| Text-region detection | PaddleOCR | P1. Code is Apache-2.0; audit chosen detection/recognition model weights and language packs separately. Generate candidate polygons, never auto-delete text without user confirmation. |

### 3.2 Do not silently ship these weights

- **BRIA RMBG-2.0:** its model card states CC BY-NC 4.0 / non-commercial terms for self-hosted weights; a commercial licence is separate. Do not put it in the default commercial model pack.
- **BRIA RMBG-3.0:** an 8-billion-parameter generative model with a stated memory requirement around 32 GB+ VRAM and a non-commercial default licence; not a sensible baseline for ordinary desktop GPUs.
- **CodeFormer:** repository uses S-Lab License 1.0 with non-commercial restrictions.
- **DFDNet:** repository does not provide a clear redistribution licence.
- **Real-ESRGAN:** verify exact released weight file terms independently of the source-code licence.
- **YOLOv8n already bundled by RasterGator:** the current project notices list AGPL-3.0; retain the existing notice and resolve distribution/licensing before a commercial installer.

A model is not cleared merely because its Python package, source repository or architecture is open source. Audit separately: source code, checkpoint, backbone, tokenizer, conversion scripts, runtime binaries, model card and redistribution terms.

### 3.3 Model manifest and manager

Add a versioned model registry instead of scattered hard-coded download URLs. Each model entry must record:
- stable ID, display name, task, version and supported input types;
- upstream repository, exact release/model-card URL and pinned revision;
- filename, byte count and SHA-256;
- SPDX identifier and attribution for code and weights separately;
- input/output shapes, channel order, dtype, normalization, colour-space assumptions and scale;
- estimated RAM/VRAM, tile support and supported execution providers;
- source revision, conversion procedure and reproducible conversion script;
- installed/verified/disabled state and last compatibility check.

Model installation is opt-in and visible. Never download or load a model just because a project opens. Use HTTPS, allowlisted sources, pinned revisions, checksum verification, temporary staging and atomic activation. A corrupt, absent or incompatible model must not prevent normal project open, edit or export.

## 4. Auto Enhance v2

### 4.1 Preserve the current implementation

The current Auto Enhance engine and service remain the baseline. Preserve:
- source-hash/version/options analysis caching;
- confidence-gated white balance and scene-aware exposure;
- conservative handling of skin/faces and deliberate scene mood;
- abstention where confidence is low;
- the single editable Auto Enhance adjustment layer and provenance metadata;
- idempotent re-analysis/re-apply and undo/redo;
- the 28-image CC0 photographic-fidelity regression corpus.

Do not replace current behaviour without measured comparison. Keep existing projects and metadata compatible. Introduce a new engine/schema version only when needed, with migration tests.

### 4.2 Modular pipeline

Use inspect → diagnose → choose → plan → preview → apply.

1. **Inspect:** validate dimensions, format, EXIF orientation, alpha, bit depth and ICC profile. The current processing path is 8-bit sRGB; do not advertise RAW/HDR/wide-gamut/ICC correctness until the separate format pipeline exists.
2. **Diagnose:** compute clipping, luminance/colour distributions, noise, blur/compression/detail measures, face/skin/subject/background/sky masks and probable scene category. Scene labels are probabilities, not facts.
3. **Choose:** deterministic policy chooses supported operations. When evidence is weak, abstain. Preserve sunsets, night, neon, stage lighting, deliberate colour casts, monochrome and film looks.
4. **Plan:** create a versioned plan with operations, parameters, reasons, confidence, model IDs, mask dependencies, resource estimate and provenance.
5. **Preview:** render at preview resolution with before/after and per-stage toggles. State what changed in plain language.
6. **Apply:** commit one logical operation to existing layers/history. Neural outputs create a new asset or layer; never overwrite the original or silently rewrite a previous history revision.

### 4.3 Separate correction from restoration

Provide distinct task profiles:
- **Natural correction** (default): calibrated exposure/colour only; no face reconstruction or upscaling.
- **Photo restore:** diagnose noise, blur and compression, then offer relevant denoise/restoration.
- **Portrait restore:** opt-in face restoration with explicit strength/fidelity preview.
- **Low-light recovery:** noise estimate, restrained denoise, shadow recovery and selective detail restoration.
- **Old-photo repair:** correction plus user-guided dust/scratch/object repair; colourisation stays separate and opt-in.
- **Product cutout:** subject matte, transparency or background replacement.
- **Illustration upscale:** domain-specific model selected explicitly or by a user-confirmed suggestion.

For neural tools, expose one simple strength control and tuck separate model/tiling/noise parameters under Advanced. Do not automatically stack denoise, deblur and sharpening aggressively. Face restoration may alter eyes, teeth, hair or identity cues; preview at 100% and always allow bypass.

### 4.4 Pixel-fidelity rules

- Preserve all pixels outside an explicit edit mask exactly where the operation is local.
- Use feathered masks and boundary blending only around the affected region, not a global blur.
- Preserve alpha or process it separately; prevent transparent RGB colours from creating dark/white fringes.
- Make BGR/RGB, linear/sRGB, gamma, range, normalization and tensor layout explicit.
- Use overlap-tiled inference with deterministic tile order and weighted seam blending.
- Estimate memory before allocating full-resolution tensors; limit concurrent jobs and support cancellation.
- On low confidence, unsupported image type, OOM or missing provider, fall back to existing deterministic tools.
- Never claim that clipped highlights, destroyed detail or obscured content have been recovered. A generative model can synthesize plausible pixels; it cannot know the true missing pixels.

## 5. Essential pixel tools

| Tool | Simple workflow | Engine contract |
|---|---|---|
| Remove object/distraction | Click, box or brush an object; refine selection; preview; Apply | Promptable segmentation or GrabCut fallback; editable mask; MI-GAN or another licensed inpainting candidate; exact preservation outside mask; Heal/Clone fallback. |
| Remove text | Detect text regions; show polygons; user confirms/refines; preview cleanup | OCR text polygons → mask; dilation/feather controls; context-aware fill; no automatic deletion. |
| Remove logo | Click/box/brush and refine the region; preview | Same selection/inpainting engine. Logo detection is a suggestion, not an authority; selection is user-controlled. |
| Watermark cleanup | Select or confirm repeated watermark regions; preview fill | Inpainting under a visible selection. Make no “perfect removal” promise for large or semi-transparent marks or where content is obscured. |
| Remove background | One action; refine Keep/Remove with brushes | BiRefNet/MediaPipe candidate matte; hair/soft edge refinement; spill suppression/decontamination; trimap refinement. |
| Replace background | Cutout → transparent, solid, gradient or image background | Subject matte plus independent background layer, scale/position and edge-colour controls. |
| Auto transparency | “Make subject transparent” in the background tool | Real alpha channel in output; preserve soft edges/hair; never bake a checkerboard. |
| Heal and Clone | Brush a defect; choose source or automatic source suggestion | Keep Telea for tiny defects; add clone/heal source controls and non-destructive retouch layer. |
| Upscale | Choose 2× / 4× / custom size | Real-ESRGAN adapter, tiled inference and visible output dimensions/model selection. |
| AI denoise | Balanced / Colour / Luminance or one strength control | FFDNet candidate; compare with deterministic denoise; protect texture. |
| Face restore | Explicit portrait task, preview and choose strength | GFPGAN candidate or other cleared model; face-only matte, blend/fidelity control and visible provenance. |
| Depth effects | Select subject or generate depth; adjust blur | MediaPipe depth candidate; editable depth mask and focus plane/falloff controls. |

Prioritise background cutout/transparency, object selection/removal, upscale and denoise. Then add face restoration and text/logo/watermark cleanup once OCR/selection masks and inpainting pass the same quality gates. Every tool must create ordinary RasterGator assets, masks and layers so v1.3 history automatically covers it.

## 6. Backend and inference architecture

### 6.1 Preserve the existing stack

Continue using:
- Python/FastAPI for orchestration, validation, project management, model registry, jobs and APIs;
- NumPy/OpenCV/Pillow as the deterministic reference image pipeline;
- C++17/pybind11 for measured deterministic hot pixel loops only;
- ONNX Runtime, TFLite or NCNN behind a narrow model-runner adapter;
- the dependency-free JavaScript SPA for canvas and UI.

Do not add a Java runtime solely for marketing. A stable versioned local REST/CLI contract and portable model artefacts are enough to support Python, C++ and Java clients without duplicating the engine. A Java SDK can be added when an actual consumer requires it.

### 6.2 Execution providers

- Windows: evaluate Windows ML for current supported Windows 11 systems; retain a DirectML compatibility path where supported, including relevant Windows 10 devices. Isolate providers behind the adapter because DirectML is in sustained engineering and Microsoft directs newer Windows deployments toward Windows ML.
- AMD/Intel/NVIDIA GPUs: evaluate NCNN/Vulkan for Real-ESRGAN and ONNX Runtime providers where supported. Verify actual selected provider and measured acceleration; never infer it from GPU presence.
- NVIDIA: optional CUDA execution provider.
- CPU: mandatory fallback for each feature, with bounded thread count and clear expected performance.
- Linux/macOS: CPU path first; add device providers only when build, packaging and test coverage justify them.

References:
- ONNX Runtime execution providers: https://onnxruntime.ai/docs/execution-providers/
- DirectML provider: https://onnxruntime.ai/docs/execution-providers/DirectML-ExecutionProvider.html
- DirectML status: https://github.com/microsoft/DirectML
- Windows ML/ONNX Runtime: https://onnxruntime.ai/docs/get-started/with-windows.html
- Real-ESRGAN NCNN/Vulkan: https://github.com/xinntao/Real-ESRGAN

### 6.3 Model runtime and job system

Implement:
- lazy model loading, bounded LRU session cache and explicit unload;
- one GPU job semaphore and bounded CPU worker pool;
- memory/VRAM preflight estimates and safe tile-size selection;
- cancellation tokens and staged progress (decode, analyse, infer, merge, encode);
- one bounded smaller-tile retry after OOM, then CPU fallback where reasonable;
- warm-up outside the UI thread and never block project open;
- cache keyed by source hash + model hash + parameters + mask hash + engine version;
- structured timings without image telemetry or network upload;
- explicit ownership of large arrays to avoid unnecessary image copies.

Move an algorithm to C++ only after profiling demonstrates a hot loop and native/fallback parity is testable. Do not reimplement neural inference in C++ merely to increase native code volume.

### 6.4 Hardware validation

Test CPU-only Windows 10, Windows GPU paths, Ubuntu CPU, and available CI platforms. Add a real AMD Radeon RX 6700 XT 12 GB validation run alongside CPU and Windows MSVC tests. Verify selected execution provider, peak VRAM/RAM, throughput and numerical output. A loaded GPU runtime is not enough to call a feature GPU-accelerated.

## 7. First-run experience, workspace and themes

### 7.1 First-launch task chooser

Provide a welcome screen on first launch, reachable later from Home:

**What are you here to do?**
- Enhance a photo
- Restore an old or low-quality photo
- Edit a portrait
- Remove background / create transparency
- Remove an object, text or distraction
- Prepare a product/catalog image
- Open the full precision editor

Then offer optional starting templates: Natural Photo, Portrait, Low Light, Old Photo, Landscape, Product Cutout, Social/Web Image, Transparent Asset, Print Preparation and Blank Precision Project.

The selection creates a normal RasterGator project and applies only reversible starting choices. Allow Skip, remember choice, disable the welcome screen and change workflow later. Do not interrupt every launch. Recent projects, Open Photo, Demo and New Project remain immediately available.

### 7.2 Less cramped workspace

- Left rail: a compact set of task categories (Adjust, Select, Retouch, Layers, Looks, Export).
- Centre: large canvas with direct comparison.
- Right inspector: only the active task/layer controls.
- Keep Advanced sections collapsed until requested.
- Make side panels independently collapsible and persist width/visibility.
- Remove duplicate status cards and repeated explanatory content.
- Keep primary action in a stable location.
- Preserve Focus mode and provide an obvious return to standard workspace.
- Ctrl+K remains the global command entry point.
- Plain language first; model names and numerical detail one level deeper.
- AI progress identifies stage, shows real progress when known, and provides Cancel.

### 7.3 Four new themes

Keep all six existing themes. Add four token-only themes; do not duplicate layout CSS or allow themes to modify image pixels.

| Theme | Direction | Palette |
|---|---|---|
| **Crimson Studio** | Bold red/graphite cinematic energy inspired by the colour contrast of superhero branding, without Marvel logos, marks or copied artwork | Deep graphite surfaces, confident crimson primary action, warm off-white text, restrained red focus/selection and neutral image surround. |
| **Old Master** | Rembrandt-inspired chiaroscuro and aged painting materials | Warm ivory/paper surfaces, umber and charcoal panels, muted ochre accents and restrained olive secondary accent. |
| **Graphite Blue** | Familiar professional dark-editor visual language inspired by Photoshop's neutral charcoal/blue-accent convention, without copying Adobe assets or branding | Neutral charcoal layers, cool grey separators, one blue action accent, high-contrast selected-state outline. |
| **Lagoon Calm** | A light, soothing blue-green reinterpretation of RasterGator Day's existing layout | Pale aqua surfaces, soft teal/cyan actions, muted sage accents and deep blue-green text; preserve the existing layout/hierarchy. |

Verify normal text ≥4.5:1, large text/UI ≥3:1, focus visibility, hover/disabled states, modal/drawer contrast and 200% zoom. Red must never be the only indicator for error/success.

## 8. Export and interoperability

Current JPEG, PNG and WebP export remains the baseline.

First expansion:
- presets: Web/Social, Original Dimensions, Small Share, High Quality JPEG, Transparent PNG, Product Asset and Print;
- pixel dimensions and percentage resize, aspect lock, resampling selection and optional output sharpening;
- quality and file-size estimate;
- independent EXIF, IPTC and XMP preserve/remove choices;
- correct ICC embedding when the profile-aware pipeline exists;
- explicit alpha preserve/flatten choice; JPEG requires a background choice because it does not support alpha;
- output preview with actual dimensions, format and alpha status;
- batch export queue with per-file progress, retry, cancel and open-output-folder action.

Later:
- TIFF 8/16-bit, PNG 16-bit and AVIF only when decoder/encoder, alpha and colour paths are tested;
- do not expose 16-bit output while the active render path is 8-bit and imply it contains genuine 16-bit processing precision;
- RAW, full 16-bit/float internal processing, ICC/wide-gamut and HDR remain associated with issue #6;
- consider portable editable project-package export and a documented XMP import/export bridge. Do not claim full Lightroom/darktable round-trip until field mapping is tested.

Exports must use a frozen render state/history head. Batch jobs must not mutate the open project's selection, active layer or history.

## 9. Quality and release gates

Extend the existing 28-fixture CC0 corpus with licensed photographs and controlled degradation pairs:
- faces at different sizes, skin tones, glasses, facial hair, profiles, motion blur and compression;
- hair, fur, foliage, fine lines, textiles and repetitive textures;
- low-light luminance/chroma noise and shadow detail;
- scanned/printed photographs, scratches, dust, fading and halftone;
- landscape, sky, water, buildings, night, mixed illumination and intentional colour casts;
- transparent objects, hair edges, glass, smoke and difficult matting;
- small/large/curved text, logos and complex cleanup regions.

Evaluate using paired PSNR/SSIM where a ground truth exists, perceptual metrics such as LPIPS/DISTS when available, colour error where colour management supports it, alpha/matte boundary quality, halos, face/text preservation, and human 100% crops. Metrics never replace human inspection. Record model/weight hash, provider, device, runtime, tile size and every parameter.

Every new feature must pass:
1. Immutable original; a failed or cancelled job leaves project/history unchanged.
2. Pixel-exact preservation outside local masks; document justified exceptions.
3. Valid output shape/range/finite values; deterministic behaviour where applicable.
4. Preview and full-resolution export use the same settings.
5. Alpha, BGR/RGB, colour profile, EXIF orientation, transforms and full-resolution paths.
6. Undo/redo, persistent history, named snapshots, restart and stale-head tests.
7. Missing/corrupt model, invalid hash, missing provider, OOM, cancel and CPU fallback.
8. Pure-Python fallback, native MSVC, Ubuntu/Windows CI and Playwright desktop/mobile.
9. Responsive and accessibility coverage at desktop, tablet and 390×844 / 360×780 mobile sizes.
10. Cold/warm inference timings, per-stage runtime, peak RAM/VRAM, throughput, tile seams and output size.
11. No feature is complete based only on a demo or successful model import; validate the end-to-end editor, project persistence and export.

## 10. Proposed v1.4 delivery order

This is staged work, not permission to put every model into the default installation.

### Phase A — P0 model and Auto Enhance foundation
- model registry and licence/weight manifest;
- model adapter, manager, scheduler, cancellation, progress and fallback;
- benchmark harness before model integration;
- refine Auto Enhance diagnosis/plan/explanations without regressing v1.2;
- evaluate FFDNet colour denoise and compact/general Real-ESRGAN on corpus;
- model settings and per-stage preview.

### Phase B — P0 essential pixel tools
- subject/background segmentation and editable matte;
- transparent PNG/WebP export;
- click/box/lasso/brush object selection and MI-GAN inpainting evaluation;
- stronger Heal/Clone and mask refinement;
- all actions saved to normal v1.3 layers and history.

### Phase C — P1 specialist restoration and production workflow
- opt-in face restoration;
- OCR text detection and user-confirmed text cleanup;
- logo/watermark cleanup via explicit selection plus inpainting;
- illustration-specific model pack;
- export presets and batch queue.

### Phase D — P1 usability
- first-launch task chooser and task templates;
- contextual workspace with stable primary actions;
- four new themes and contrast verification;
- command-palette/shortcut consistency, accessibility and responsive E2E;
- beginner tutorial built around completing a real photo task.

Keep RAW, 16-bit/float, ICC/wide-gamut, HDR, advanced XMP interoperability, lens/camera profiles and library management for v2.0 or separate independently gated work.

## 11. Non-goals and anti-patterns

- Do not pretend to have Remini's source code, private models or exact inference pipeline.
- Do not copy Rembrandt's GPL-3.0 application code into the MIT repository.
- Do not treat model code licence as proof of checkpoint, backbone, dataset or converted-artifact redistribution rights.
- Do not ship non-commercial-only BRIA/CodeFormer weights in a commercial model pack without permission.
- Do not silently download large models or load them on project open.
- Do not run multiple full-resolution neural models concurrently without memory estimates and a scheduler.
- Do not silently alter faces, smooth skin, erase text/watermarks or generate pixels on import.
- Do not make a generative model the only edit path; retain precise selection, masks, clone/heal and Undo.
- Do not add a Java runtime only for marketing.
- Do not ship decorative buttons, placeholder APIs or disconnected demos.
- Do not call synthesized output “pixel-perfect recovery”. Promise measurable outside-mask preservation, editable masks/layers and traceable provenance instead.

## 12. Research reference index

### Products and community
- Remini Web: https://app.remini.ai/
- Remini help: https://remini.zendesk.com/hc/en-us/articles/4418743010833-What-s-an-enhancement-and-how-does-it-work
- Remini privacy policy: https://support.bendingspoons.com/privacy?app=1470373330
- Supplied Remini Reddit thread: https://www.reddit.com/r/MediaSynthesis/comments/ebwtle/image-enhancement-software-remini/
- r/MediaSynthesis: https://www.reddit.com/r/MediaSynthesis/
- Rembrandt: https://github.com/thesnarkitecht/rembrandt
- Rembrandt NOTICE: https://github.com/thesnarkitecht/rembrandt/blob/main/NOTICE.md
- Rembrandt models: https://github.com/thesnarkitecht/rembrandt/blob/main/models/README.md
- RealESRGAN-GColab: https://github.com/rizzlogy/RealESRGAN-GColab

### Models and runtime
- Real-ESRGAN/model zoo: https://github.com/xinntao/Real-ESRGAN
- Real-ESRGAN model-weight licence question: https://github.com/xinntao/Real-ESRGAN/issues/1018
- GFPGAN: https://github.com/TencentARC/GFPGAN
- CodeFormer: https://github.com/sczhou/CodeFormer
- DFDNet: https://github.com/csxmli2016/DFDNet
- BiRefNet: https://github.com/ZhengPeng7/BiRefNet
- BiRefNet v2: https://github.com/ZhengPeng7/BiRefNet-V2
- BRIA RMBG-2.0 model card: https://huggingface.co/briaai/RMBG-2.0
- BRIA RMBG-3.0: https://github.com/Bria-AI/RMBG-3.0
- SAM 2: https://github.com/facebookresearch/sam2
- PaddleOCR: https://github.com/PaddlePaddle/PaddleOCR
- ONNX Runtime providers: https://onnxruntime.ai/docs/execution-providers/
- DirectML: https://github.com/microsoft/DirectML
- Windows ML / ONNX Runtime: https://onnxruntime.ai/docs/get-started/with-windows.html

### UX discussions and visual references
- Lightroom beginner workflow: https://www.reddit.com/r/AskPhotography/comments/1rqi2zs/lightroom_editing_overwhelms_me_need_beginner/
- Lightroom AI/masking performance: https://www.reddit.com/r/Lightroom/comments/1xl0o7t/anyone_else_experiencing_bugs_and_performance/
- Recent Lightroom workflow complaint: https://www.reddit.com/r/FuckAdobe/comments/1ynuzlv/paying_for_lightroom_and_fed_up_with_it_youre_not/
- Workflow extra-click complaint: https://www.reddit.com/r/Lightroom/comments/zmmyok
- GIMP shortcut/muscle-memory discussion: https://www.reddit.com/r/GIMP/comments/1lb5ne3/i_want_to_switch_to_gimp_from_photoshop_what_is/
- Dribbble editor modal/export: https://dribbble.com/search/editor-modal
- Dribbble desktop settings: https://dribbble.com/search/desktop%20settings

---

This research supports product decisions; it does not replace inspecting the current code, validating each exact model artefact/licence, benchmarking real hardware or testing real user workflows.

## 13. v1.4 implementation record (as built)

_Implemented on `feat/v1.4-ai-restoration-studio` (stacked on the `research/v1.4-ai-restoration-roadmap` branch); verification counts and local hardware measurements are recorded below and in [PROGRESS.md](PROGRESS.md)._

### 13.1 What shipped

| Workstream | Status | Implementation evidence |
|---|---|---|
| Auto Enhance v2 | **Implemented** | `rastergator/studio_service.py` (`PROFILES`, `plan_profile`, `preview_profile`, `apply_profile`), `/studio/auto-enhance/{analyze,preview,apply}`, Studio panel section. Seven profiles; Natural Correction preserves the v1.2 calibrated correction only. Legacy `/enhance/*` API, `auto_enhance` layer and `docs/AUTO_ENHANCE_SPEC.md` contract remain compatible. |
| Model registry, manager, runtime, jobs | **Implemented** | `rastergator/model_manifest.json`, `model_registry.py`, `model_runtime.py`, `jobs.py`; `/api/models*`, `/api/jobs*`; Model Manager modal. HTTPS pinned downloads, staging, size + SHA-256 verification, atomic activation, cancel/retry/verify/disable/remove/unload, LRU sessions, DirectML → CUDA → CPU preference with CPU retry. Nothing loads at startup. |
| Background cutout/transparency | **Implemented (classic + BiRefNet Lite)** | `studio_service.segment_alpha_bgr` / `remove_background`; GrabCut fallback; BiRefNet Lite ONNX when explicitly installed; transparent/solid/gradient/uploaded-image backgrounds with scale/offset; `alpha` mask + `background` in project; RGBA PNG/WebP render/export and flattening for JPEG. |
| Object removal | **Implemented (classic + MI-GAN)** | `remove_object`; explicit boxes/strokes/`mask_id`; Telea fallback or MI-GAN when installed; output composited only inside the selection (outside pixels byte-exact); new immutable asset + history revision. `detect_text_candidates` provides MSER text regions for review before cleanup. |
| Denoise / upscale | **Implemented as labelled classic fallbacks; neural adapters deferred** | Non-local means denoise and Lanczos + restrained unsharp upscale (updates canvas/export dimensions and is history-restorable). FFDNet and Real-ESRGAN entries remain non-installable with honest reasons. |
| Face restoration / depth effects | **Implemented as honest local fallbacks; neural adapters deferred** | Local face detail only inside detected faces (no identity/feature synthesis); disabled with an explicit note when no face is detected. Approximate relative depth proxy mask + depth-aware blur. GFPGAN/CodeFormer/MediaPipe depth entries remain non-installable. |
| Heal/Clone pixel tools | **Implemented** | Telea heal and clone-stamp brushes on immutable assets with outside-mask preservation; Standard retouch remains for compatibility. |
| Onboarding / templates | **Implemented** | Inline first-launch task chooser (7 tasks + 10 templates) in the empty state; Skip persists; re-open from Preferences reset, Home or `Ctrl+K`; task flow imports a photo and opens the relevant Studio action/profile; existing Open/Demo actions stay clickable. |
| Workspace simplification | **Implemented** | Independently collapsible tools/inspector panels (persisted), pointer-drag and arrow-key resizers (persisted widths), collapsible Studio sections with persisted open state, less cramped modal/sheet layouts; mobile slide-in drawer retained with no horizontal overflow. |
| Four themes | **Implemented** | Crimson Studio, Old Master, Graphite Blue, Lagoon Calm in `THEMES` and CSS token blocks; existing six preserved. Automated WCAG AA ≥ 4.5:1 checks cover text/text-soft/muted on surfaces, text on background and primary ink on primary for all 10 themes. |
| Export expansion | **Implemented (8-bit sRGB scope)** | `export_service.py`: 7 presets, custom width/height/percent/aspect, five resamplers, restrained sharpening, premultiplied-alpha resizing, exact estimate endpoint, metadata preserve/remove (EXIF, IPTC, XMP, ICC for JPEG; EXIF for PNG/WebP), orientation normalisation, alpha preserve/flatten, batch job over frozen snapshots with cancel and per-item failure/retry reporting, secure batch file serving. RAW/16-bit/HDR/wide-gamut output is explicitly out of scope. |
| History & persistence | **Implemented** | History captures `canvas`, `alpha`, `background`, `depth`, `studio_last_plan`, `ai`; dependency scanning covers alpha/depth masks and background image assets; v1.4 operations are recorded; restoring older revisions removes metadata and assets that did not exist then. Original source assets remain immutable. |

### 13.2 Verified installable models and licence notes

| Model | Pinned artifact | SHA-256 | Licence record |
|---|---|---|---|
| MI-GAN inpainting | `andraniksargsyan/migan` @ `406830d0fa60666da0071c342ad2fbc8f30c5c64`, `migan_pipeline_v2.onnx`, 28,079,181 bytes, inputs RGB uint8 `[1,3,H,W]` + keep-mask `[1,1,H,W]` (0 fill / 255 keep) | `6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b` | MIT per model card (code and weights) |
| BiRefNet Lite matte | `onnx-community/BiRefNet_lite-ONNX` @ `de15b22ba131738a16dff04aab8bdf8dc32e3ac1`, `birefnet_lite.onnx`, 224,005,088 bytes, input float32 `[1,3,1024,1024]` ImageNet RGB normalisation, output `[1,1,1024,1024]` logits | `5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333` | MIT per base model and ONNX model card |

All other candidates in `model_manifest.json` remain non-installable with honest statuses and notices: FFDNet (`needs_conversion`), Real-ESRGAN variants (`license_review`), MediaPipe selfie/depth (`needs_runtime`), GFPGAN (`license_review`), SAM 2 (`needs_runtime`), PaddleOCR (`license_review`), CodeFormer/DFDNet/BRIA RMBG-2.0 (`restricted`, never downloaded). No licence is inferred from a code repository alone; these remain documentation entries only. See [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

### 13.3 Hardware/runtime findings (local validation)

Validated on Windows with `onnxruntime-directml 1.24.4`, AMD Radeon RX 6700 XT, 32 GB RAM, Python 3.11:

| Model / provider | Cold inference (incl. session load) | Warm inference | Notes |
|---|---:|---:|---|
| MI-GAN / DirectML | 641 ms | 203 ms | 768×512 test image; selected pixels replaced, outside byte-exact. |
| MI-GAN / CPU (`RASTERGATOR_AI_PROVIDER=cpu`) | — | 1,866 ms | Same test image; used as fallback/test override. |
| BiRefNet Lite / DirectML | 7.25 s | 1.17 s | Requires unfused DML kernels (`GraphOptimizationLevel.ORT_DISABLE_ALL`) for this model; fused decoder graph failed with `0x8007000E` (E_OUTOFMEMORY) under `ORT_ENABLE_ALL`/`ORT_ENABLE_BASIC`. |
| BiRefNet Lite / CPU | — | ~4.6 s (1024×1024 standalone check) | Full ORT graph optimisation enabled for CPU. |

Provider selection prefers DirectML on Windows, then CUDA, else CPU, with CPU retry on session/inference failure. GPU sessions are cached (LRU, default 2) and unloaded on demand; explicit neural requests fail with 409/503 when the model/runtime is unavailable instead of silently substituting. Deterministic fallbacks remain available everywhere and are labelled with `synthesized: false` and a reason.

### 13.4 Verification recorded for this implementation

- Pure-Python fallback suite: **141 passed, 33 skipped** (skips: 29 native-only, 4 opt-in real-model tests, optional E2E module).
- Native C++17 suite: **169 passed, 5 skipped**.
- Playwright E2E: **11 passed** (8 existing desktop/mobile flows updated for 10 themes and layout, plus 3 v1.4 flows: welcome task → Studio → Auto Enhance v2 preview/apply → cleanup → Model Manager → collapsible/resizable workspace → export estimate + batch; template flow + new-theme persistence; mobile Studio drawer/export/Model Manager sheets).
- Real-model opt-in tests: **4 passed locally** with `RASTERGATOR_REAL_MODEL_DIR` containing the two pinned ONNX files (installed+verified status, BiRefNet matte, MI-GAN inpainting with exact outside-mask preservation, disabled-model refusal + CPU override). They are skipped without that environment variable so CI does not need 252 MB of model weights.
- New test modules: `tests/test_v14_models.py`, `tests/test_v14_models_api.py`, `tests/test_v14_studio_api.py`, `tests/test_v14_export.py`, `tests/test_v14_real_models.py`.

### 13.5 Deliberate deviations / deferred work

- **Two neural models, not a full zoo.** Only MI-GAN and BiRefNet Lite have a verified artifact, hash, licence record and working adapter in this release. FFDNet, Real-ESRGAN, GFPGAN, SAM 2, PaddleOCR and MediaPipe remain future work; the UI lists them transparently. This keeps the release from claiming features it cannot run.
- **Classic fallbacks are first-class, not hidden stubs.** Denoise (NLM), upscale (Lanczos + restrained unsharp), face detail (local contrast/sharpening, no synthesis), depth (relative proxy) and text candidates (MSER) execute real deterministic algorithms and carry explicit fallback provenance.
- **No universal "Retouch everything" stack.** Auto Enhance v2 is a profile of explicit stages with per-stage availability; Natural Correction still never invokes face, denoise, background or upscale stages. Preview is proxy-resolution and never commits; Apply uses full-resolution assets and one history revision.
- **DirectML is not universally faster or memory-safe per graph.** BiRefNet needs unfused DML kernels on this adapter; MI-GAN benefits from DML. The runtime records actual provider and falls back to CPU on failure. No acceleration claim is made for untested hardware.
- **Batch job queue is session-scoped.** Results/files persist under `data/exports/batch_<id>/` but job progress records are in memory; restarting the app does not resume an interrupted batch. Batch items render frozen snapshots captured at submission.
- **Export stays 8-bit sRGB.** RAW, 16-bit/float, HDR and wide-gamut/ICC-managed output remain deferred; metadata toggles re-embed source segments rather than performing a colour-space conversion. EXIF Orientation is normalised to 1 because pixels are stored upright.
- **Model installs require network access.** No models are bundled into the repository/package; the only outbound requests are explicit pinned HTTPS downloads from Model Manager. Loopback HTTP is permitted only when `RASTERGATOR_ALLOW_LOCAL_MODEL_URLS=1` for tests.
