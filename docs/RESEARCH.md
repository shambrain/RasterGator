# RasterGator design research

This document records the human-factors research and product reasoning behind RasterGator's calm interface, its six themes, and the choices that make it pleasant to use when a session is short, sudden, or deadline-driven. It is design guidance, not a clinical claim: where evidence is mixed, the document says so.

## 1. What was researched

Four questions drove the work:

1. **Why do people get frustrated with photo editors?** — pricing and ownership, interface friction, slow AI/masking, unclear selection state.
2. **What makes an interface feel calm?** — calm technology, peripheral attention, low extraneous cognitive load, progressive disclosure, predictable feedback.
3. **What happens under time pressure and interruption?** — anxiety, heuristic shortcuts, stress from interruptions.
4. **How do colour and polarity affect legibility and mood?** — display polarity, contrast standards, context-dependent colour meaning, nature-associated palettes.

## 2. Photo-editor friction: what people complain about

| Observed friction | Evidence | RasterGator response |
|---|---|---|
| Subscription lock-in and cancellation barriers | The FTC sued Adobe in June 2024 over hidden early-termination fees and difficult cancellation; Adobe's 2013 move to subscriptions drew sustained backlash and competitor offers.¹ ² ³ | No accounts, no subscription, no cloud. One Python process, local files, MIT-licensed code, and plain JSON/PNG/JPG project files you can read with other tools. |
| Slow or laggy masking in mainstream editors | Adobe community threads describe clicking Masking taking 3–15 seconds to load, and the adjustment brush lagging; a long-running Lightroom community thread reports lag with brush + overlay.⁴ ⁵ | Automatic masks are generated once by local OpenCV algorithms and stored as bitmap files, so painting, blending and re-rendering do not re-run AI inference. Previews are cached server-side by state hash. Brush strokes are incremental: each uses the previous mask as a base. |
| Steep learning curves and confusing interfaces | GIMP reviews repeatedly cite a "needlessly steep learning curve" despite its power; community reviews criticise an outdated interface.⁶ | One simple workspace: six big left-rail tabs (Adjust, Layers, Masks, Looks, Sky, Tone ref), one selected layer with plain-language notes, and progressive disclosure (sliders grouped into collapsible Light / Colour / Detail / Finish sections). No hidden modes. |
| Unclear masking and destructive edits | Persistent user confusion about mask edge artifacts and missing results after updates appears across community threads.⁴ ⁵ | The selected layer's mask is always visible as a tinted overlay (toggleable), has a thumbnail, and belongs to the layer card. Every action is a layer change on top of an untouched original; undo is available for every step including masks, retouch, crop and preset changes. |
| "Nothing is final until you export" | General usability principle of user control and freedom / error recovery (Nielsen; Norman).⁷ ⁸ | Original source.png is never overwritten. Retouch writes a new copy (`retouch_*.png`). Export is a separate, explicit step with format/quality choices. |

## 3. Calm technology and cognitive load

**Calm technology.** Weiser and Brown (1997) argued that technology should engage the centre of attention only when needed and otherwise stay in the periphery; the famous statement is that "the most profound technologies are those that disappear."⁹ Case's *Calm Technology* (2015) turned this into design principles: require the minimum attention, inform without interrupting, make use of the periphery, and amplify the best while reducing the rest.¹⁰

**Cognitive load.** Sweller's cognitive load theory distinguishes intrinsic load (the task itself) from extraneous load imposed by the interface.¹¹ Kahneman's attention-and-effort framework treats attention as a limited-capacity resource.¹² Every control added to the screen competes for that resource. Fitts's law says time to target depends on distance and target size, and Hick's law says choice reaction time grows with the number of alternatives.¹³ ¹⁴ Fewer, larger, well-placed controls are easier to operate under pressure.

**Interruptions.** Mark, Gudith and Klocke (2008) found that people interrupted during work compensated by working faster, but at the cost of higher stress, frustration and time pressure.¹⁵ RasterGator never interrupts with pop-ups or surveys. Non-critical feedback appears as transient toasts at the bottom-right and as a single status line; the user's photo stays on screen.

**Principles that made it into the UI**

- **One clear next step per state.** The empty state offers exactly two choices (open a photo, try the demo). Each tab starts with a one-sentence explanation and a recommended action.
- **Progressive disclosure.** Adjust shows Auto tone / Auto white balance / Reset, tone curve and grouped collapsible sliders; secondary advice is tucked into small notes and the Help popover. Advanced controls (layer opacity/blend, sky feather/flip, mask feather, brush hardness) live only in the relevant context.
- **Recognition over recall.** Every shortcut is listed in Help and the right-hand "Quick keys" card. Rail buttons carry text labels and icons.
- **A command palette for fluency without clutter.** `Ctrl+K` opens a searchable list of every action (fuzzy matching, grouped results, keyboard-first). This is Hick's-law-friendly progressive disclosure in reverse: the full feature set stays available, but users can act by naming what they want instead of hunting through panels, and the visible chrome stays small.
- **Direct manipulation where it is natural.** Layer cards can be dragged by their grip to reorder the stack, while Up/Down buttons keep the same action available to keyboard and assistive-technology users. On touch screens, pinch zoom, double-tap zoom and a thumb-reachable tool drawer follow platform conventions instead of forcing desktop metaphors onto a phone.
- **Periphery by default.** A compact status bar reports preview render time and session duration; the right "Calm brief" card quietly confirms protection status (original preserved, every change undoable, saved locally). Nothing flashes for attention.
- **Predictable feedback.** Every action reports what happened in plain language ("Sky layer added", "Mask stroke saved — undo restores the previous shape") and the save pill changes immediately from "Saving…" to "Saved locally". Even over-limit errors say what to do next.
- **Forgiving interactions.** Undo/redo covers 45 steps including base-asset changes from retouch and mask IDs from brush strokes. Removing a mask, a layer or a project's current state is reversible locally.
- **Calm Focus mode (`F`).** Hides the right inspector and secondary actions, enlarges the canvas and removes non-essential hints so a single task gets the whole screen. This is a direct in-app "reduce" (Maeda's *Laws of Simplicity*).¹⁶
- **Reduced motion.** A visible toggle (and `prefers-reduced-motion`) collapses animations and transitions to near-zero for motion-sensitive users; toasts never move more than a few pixels.

## 4. Sudden and time-pressured work

Time pressure changes how people decide. Maule, Hockey and Bdzola (2000) found that participants under time pressure became more anxious and energetic and shifted toward different, more heuristic information-processing strategies.¹⁷ Under a deadline, fewer decisions and faster recovery from slips matter more than a rich set of options.

Design responses in RasterGator:

| Time-pressure risk | Design response |
|---|---|
| Losing work when a session ends abruptly | Every edit is autosaved locally within ~90 ms (debounced/throttled to preview speed). The save pill, `Ctrl+S`, `beforeunload` and visibility-change handlers flush pending state. Projects are listed in Recent with thumbnails, so a session can be reopened in one click or tap. |
| Fear of making a mistake with no time to recover | The original is preserved; all edits are layers; retouch writes a copy; undo is always one key or button away and covers 45 steps. The calm brief repeats "Nothing here is final until you export." |
| Decision paralysis under a long list of controls | Primary actions are few and visually dominant (blue primary button). Presets are eight starting points, not locked filters. Sliders are grouped into four collapsible sections and auto tools *only set sliders* so users can nudge them afterwards. |
| Adding time pressure with a countdown | The session timer in Calm Focus counts **up** from 00:00. It reports session length, never a countdown. The "Calm brief" rotates reassuring, task-relevant messages instead of warnings. |
| Eye fatigue and glare in late or intense sessions | Three dark themes, including high-contrast **Midnight Contrast** and hue-neutral **Slate Studio**, are one click away. Screen luminance is not pure white and saturated accents are confined to controls that matter. |
| Getting lost in side panels | Calm Focus (`F`) keeps only the canvas, rail, active tool panel and export. On phones the tool panel is a single slide-in drawer; the photo takes the full width. |
| Keyboard-driven speed | `A/L/M/P/K/T` switch tabs, `B/R/V` choose brush/heal/select, `\` holds the original, `/` toggles the split, `0/+/-` zoom, `[`/`]` resize, `Ctrl+Z/Y/S/E` undo/redo/save/export. |

## 5. Colour, light and legibility

### 5.1 What the research supports — and what it does not

- **Colour meaning is context-dependent.** Elliot and Maier's Annual Review (2014) concludes that colour influences affect, cognition and behaviour, but the effects depend on context, culture and task; red in achievement contexts can trigger avoidance motivation, while other hues do not have simple universal "calming" effects.¹⁸ We therefore do **not** claim that blue or green universally lowers stress. Instead, we use low-arousal surfaces (muted background saturation, one accent for meaning) and offer warm/cool and light/dark alternatives so users can pick what feels right for them.
- **Nature imagery and palettes.** Ulrich et al. (1991) found faster and more complete stress recovery after viewing natural scenes compared with urban scenes.¹⁹ This motivates the sky/water/forest imagery and the palettes of **Forest Mist**, **Blue Hour** and **Paper Calm**; it is an aesthetic and preference cue, not a physiological guarantee.
- **Display polarity matters for legibility.** Piepenbrock, Mayr, Mund and Buchner (2013) found a positive-polarity advantage (dark text on light background) for younger and older adults, and related work reports the advantage is larger for small text; bright backgrounds constrict the pupil and improve retinal image quality.²⁰ ²¹ This is why the default theme is light and why text is never smaller than 10 CSS px for meaningful labels. Dark themes remain available for low-light sessions and personal preference, and they do not rely on reduced contrast: key text pairs are checked below.
- **Contrast is measurable.** WCAG 2.2 requires 4.5:1 for normal text and 3:1 for large text/UI components.²² RasterGator's tokens are verified against those thresholds (Table 2). We also moved past pure "colour as decoration": blue/cyan is reserved for primary actions, active state, masks and focus; amber for warnings; rose for destructive actions; green for success and protection.
- **Saturation and visual search.** Strongly saturated interfaces add visual noise. RasterGator keeps backgrounds low-chroma and uses the icon's saturated blue → cyan → teal → mint → lime hues as accents and swatches rather than large fills. (This is a design inference from cognitive-load and attention research rather than a single experiment.)
- **Positive reminder design.** Calm technology prefers peripheral, non-interruptive status. The calm brief's three checks ("Original preserved…", "Every change can be undone", "Saved quietly on this device") are always visible but never modal.

### 5.2 Six themes: one default + five grounded in the icon palette

All six derive from the RasterGator icon (`rastergator.png`): deep cobalt field, electric blue grid, white/cyan waveform, mint-to-lime tiles. The default is light; two are dark; one is neutral for colour judgement; one is warm; one is green; one is high-contrast. Theme choice is stored in `localStorage` and does not touch project data.

| Theme | Mode | Palette anchors | Best for | Rationale |
|---|---|---|---|---|
| **RasterGator Day** (default) | Light | `#F2F6FD` background, `#FFFFFF` surface, `#0B1736` ink, `#0B3DFF` primary, cyan → mint accents | Daylight, first-time users, long reading | Positive polarity (Piepenbrock et al.); palette taken directly from the icon; electric blue only for meaningful actions. |
| **Blue Hour** | Dark | `#09111E` background, `#0F1A2C` surface, `#EAF2FF` text, `#69BFFF` primary, `#3AD6C8`/`#59E0BC` accents | Late / low-light sessions | Continues the icon's blue→cyan family into a dark luminance range without pure-black halation. |
| **Paper Calm** | Light | `#F6F1E7` paper background, `#FFFDF8` surface, `#33271E` ink, `#8A5A34` primary, sage/teal accents | Long evening sessions, users who prefer warm surfaces | A warm, lower-blue alternative for preference and comfort. Offered as comfort choice, not a medical blue-light claim. |
| **Forest Mist** | Light | `#EEF5EF` mist background, `#FBFEFB` surface, `#163126` ink, `#2E735B` primary, mint/lime accents | Calm, grounded work; nature-themed edits | Green-dominant slice of the icon; gentle nod to nature-recovery research (Ulrich et al.) while keeping high text contrast. |
| **Slate Studio** | Dark | `#121519` background, `#1B1F25` surface, `#ECEFF3` ink, neutral light primary, muted pastel accents | Colour-critical grading | Neutral graphite surfaces avoid tinting perception of the photo; accents are desaturated so judgments are less biased; primary is near-white, not coloured. |
| **Midnight Contrast** | Dark | `#000000` background, `#060B10` surface, `#FFFFFF` text, `#7DF9FF` cyan primary, amber/rose/mint status colours | Glare-sensitive users, high cognitive load, deadline crunch | Maximum legibility (21:1 text contrast, 15.6:1 button contrast); removes decorative glows/shadows; cyan matches the icon's waveform. |

**Table 2 — measured text contrast ratios (WCAG 2.2 AA needs 4.5:1 for normal text).** These are computed from the actual CSS tokens in `rastergator/static/css/app.css`.

| Theme | text / bg | text-soft / surface | muted / surface | faint / surface | primary / surface | primary-ink / primary |
|---|---|---|---|---|---|---|
| RasterGator Day | 16.28 | 10.10 | 5.24 | 4.69 | 6.72 | 6.72 |
| Blue Hour | 16.79 | 11.05 | 6.02 | 6.71 | 8.72 | 9.36 |
| Paper Calm | 12.87 | 8.83 | 5.08 | 5.02 | 5.75 | 5.75 |
| Forest Mist | 12.62 | 8.48 | 5.12 | 4.67 | 5.56 | 5.65 |
| Slate Studio | 15.87 | 10.25 | 6.12 | 5.47 | 12.21 | 13.26 |
| Midnight Contrast | 21.00 | 18.09 | 11.13 | 6.10 | 15.87 | 15.56 |

Success, warning and danger text colours also pass 4.5:1 on every theme's surface (lowest: Paper Calm warning 5.58, RasterGator Day danger 4.97, Forest Mist danger 5.00). Ratios were computed from the live CSS tokens in `rastergator/static/css/app.css` with the WCAG relative-luminance formula.

### 5.3 Interaction and accessibility evidence

- **Target size / motor effort.** Rail icons are ~52×52 px on desktop, top-bar buttons at least 32–34 px and mobile touch targets ≥32 px, comfortably above the 24×24 CSS px WCAG 2.2 minimum (2.5.8) and consistent with Fitts's law.¹³ ²²
- **Keyboard and screen-reader labels.** All controls are real `<button>`/`<input>` elements with visible focus rings, `aria-label`s for icon-only buttons, `aria-pressed` on toggles, a skip link to the canvas, labelled groups and live-region toasts.
- **Reduced motion.** `prefers-reduced-motion` is respected automatically, and an in-app toggle makes the same guarantee for users whose OS setting is unavailable or who want explicit control.
- **Responsive layout.** 4-column desktop → 3-column laptop → 2-column tablet → phone with a slide-in tool drawer. Automated browser checks assert no horizontal overflow at 1440, 1280, 768, 740, 390 and 360 px wide.
- **No dark patterns.** No newsletter prompts, no account wall, no trial countdowns, no share-by-default. The only modal is export, and it can be dismissed with "Not yet", Escape or clicking the backdrop.

## 6. Honest limitations

- The research base for colour and mood is genuinely mixed and culturally variable; the six themes are a palette of *options* rather than a claim that one hue is universally calming.
- Display-polarity studies typically test reading tasks in office lighting; image-editing tasks differ. We make the light theme default because the evidence favours positive polarity for legibility and because a white canvas border gives a reliable neutral surround, while offering dark themes for low light.
- The "session timer" is informational. We have not run a controlled trial showing it reduces stress; it is designed to avoid countdown pressure by counting up and never turning red.
- Masking quality depends on the photo. RasterGator uses real, classical algorithms (colour connectivity + GrabCut, Haar faces, YOLOv8n ONNX detection, bilateral/noise-aware inpainting); difficult images may need a brush stroke or two. That is why the brush, subtract mode, mask overlay and per-layer masks exist.

## 7. References

1. Federal Trade Commission (June 17, 2024). *FTC Takes Action Against Adobe and Executives for Hiding Fees, Preventing Consumers from Easily Cancelling Software Subscriptions.* <https://www.ftc.gov/news-events/news/press-releases/2024/06/ftc-takes-action-against-adobe-executives-hiding-fees-preventing-consumers-easily-cancelling>
2. CNET (May 2013). *Adobe competitors pounce after subscription backlash.* <https://www.cnet.com/tech/tech-industry/adobe-competitors-pounce-after-subscription-backlash/>
3. Fstoppers. *The End of Adobe's Monopoly? Why Creatives Are Switching.* <https://fstoppers.com/post-production/end-adobes-monopoly-why-creatives-are-switching-708358>
4. Adobe Community. *Clicking masking takes 3–15 seconds to load.* <https://community.adobe.com/t5/lightroom-classic-discussions/clicking-masking-takes-3-15-seconds-to-load/m-p/13425435>
5. Reddit r/Lightroom. *LR lags when I use adjustment brush.* <https://www.reddit.com/r/Lightroom/comments/2fl4hj/lr_lags_when_i_use_adjustment_brush/>
6. GIMP 3.0 review discussing the "needlessly steep learning curve" and interface critique (2025), e.g. <https://ca.headtopics.com/news/gimp-3-0-review-20-years-on-from-2-0-has-gimp-kept-up-63503568>
7. Nielsen, J. (1994, revised 2024). *10 Usability Heuristics for User Interface Design.* Nielsen Norman Group. <https://www.nngroup.com/articles/ten-usability-heuristics/>
8. Norman, D. A. (2013). *The Design of Everyday Things* (revised ed.). Basic Books.
9. Weiser, M., & Brown, J. S. (1997). The Coming Age of Calm Technology. In P. J. Denning & R. M. Metcalfe (Eds.), *Beyond Calculation: The Next Fifty Years of Computing* (pp. 75–85). Springer. <https://doi.org/10.1007/978-1-4612-0685-9_6> (author copy: <https://calmtech.com/papers/coming-age-calm-technology.html>)
10. Case, A. (2015). *Calm Technology: Principles and Patterns for Non-Intrusive Design.* O'Reilly Media.
11. Sweller, J. (1988). Cognitive load during problem solving: Effects on learning. *Cognitive Science, 12*(2), 257–285. <https://doi.org/10.1207/s15516709cog1202_4>
12. Kahneman, D. (1973). *Attention and Effort.* Prentice-Hall.
13. Fitts, P. M. (1954). The information capacity of the human motor system in controlling the amplitude of movement. *Journal of Experimental Psychology, 47*(6), 381–391. <https://doi.org/10.1037/h0055392>
14. Hick, W. E. (1952). On the rate of gain of information. *Quarterly Journal of Experimental Psychology, 4*(1), 11–26. <https://doi.org/10.1080/17470215208416600>
15. Mark, G., Gudith, D., & Klocke, U. (2008). The cost of interrupted work: More speed and stress. *Proceedings of CHI 2008*, 107–110. <https://doi.org/10.1145/1357054.1357072>
16. Maeda, J. (2006). *The Laws of Simplicity.* MIT Press.
17. Maule, A. J., Hockey, G. R. J., & Bdzola, L. (2000). Effects of time-pressure on decision-making under uncertainty: Changes in affective state and information processing strategy. *Acta Psychologica, 104*(3), 283–301. <https://doi.org/10.1016/S0001-6918(00)00033-0>
18. Elliot, A. J., & Maier, M. A. (2014). Color psychology: Effects of perceiving color on psychological functioning in humans. *Annual Review of Psychology, 65*, 95–120. <https://doi.org/10.1146/annurev-psych-010213-115035>
19. Ulrich, R. S., Simons, R. F., Losito, B. D., Fiorito, E., Miles, M. A., & Zelson, M. (1991). Stress recovery during exposure to natural and urban environments. *Journal of Environmental Psychology, 11*(3), 201–230. <https://doi.org/10.1016/S0272-4944(05)80184-7>
20. Piepenbrock, C., Mayr, S., Mund, I., & Buchner, A. (2013). Positive display polarity is advantageous for both younger and older adults. *Ergonomics, 56*(7), 1116–1124. <https://doi.org/10.1080/00140139.2013.790485>
21. Piepenbrock, C., Mayr, S., & Buchner, A. (2014). Positive display polarity is particularly advantageous for small character sizes: Implications for display design. *Human Factors* (PMID 25141597). <https://pubmed.ncbi.nlm.nih.gov/25141597/>
22. W3C (2023). *Web Content Accessibility Guidelines (WCAG) 2.2.* <https://www.w3.org/TR/WCAG22/>


## 8. Auto enhancement and photographic-fidelity product research (2026-12)

This section distinguishes community anecdotes and feature requests from technical documentation. Reddit and forum discussions are directional signals, not representative surveys or proof of algorithmic performance.

### 8.1 What photographers report

| Source / date | Observed feedback | Product implication |
|---|---|---|
| [r/AskPhotography — “Am I missing something? Hitting auto in Lightroom”](https://www.reddit.com/r/AskPhotography/comments/1t4xjhu/am_i_missing_something_hitting_auto_in_lightroom/) · May 6, 2026 | Many participants use Auto for routine images and fast exports; others report overdone saturation/vibrance, excessive shadow/highlight recovery, texture/clarity or sharpening, and prefer manual control. Some explicitly want a strength control. | Auto should be a fast baseline, not a rigid style. Provide amount control, conservative defaults, clear undo and per-control refinement. |
| [r/Lightroom — “Using Auto”](https://www.reddit.com/r/Lightroom/comments/1mqw3np/) · Aug 15, 2025 | Users describe Auto as a starting point, with some reducing saturation or rejecting the result because it is overdone or conflicts with a consistent personal look. | Separate Natural correction from creative looks. Keep Auto editable and preserve a user's existing aesthetic choices. |
| [r/photography — natural skin tone in wedding editing](https://www.reddit.com/r/photography/comments/1sw0wnw/how_do_you_maintain_natural_skin_tone_in_wedding/) · Apr 26, 2026 | The discussion stresses subtle correction, balanced exposure and preserving real skin texture rather than heavy filters or smoothing. | Add face/skin protection to colour operations, but never beautify, blur or reconstruct skin. |
| [r/Lightroom — batch editing skin tones](https://www.reddit.com/r/Lightroom/comments/1ximn0a/how_is_everyone_batch_editing_skin_tones/) · Oct 29, 2026 | A batch workflow discussion highlights that lighting/location differences complicate synchronising masks and skin adjustments; replies recommend separating lighting situations and making small corrections. | Scene grouping and per-image refinement matter. Do not blindly copy masks or identical correction values across different lighting conditions. |

### 8.2 Feature-request and specialist-forum signals

- [Adobe Lightroom feature request: Auto Edit inside individual masks](https://community.adobe.com/feature-requests-676/p-masking-add-auto-edit-option-within-individual-masks-in-lightroom-666153) · May 14, 2025. The request asks for subject/background/sky auto adjustments within a mask. The reply cautions that independently auto-normalising a dark background can make it brighter without considering the unmasked subject. **Implication:** region-aware controls are valuable, but region adjustments must be coordinated against the whole scene rather than histogram-normalised independently.
- [darktable manual: Color calibration](https://darktable-org.github.io/dtdocs/en/module-reference/processing-modules/color-calibration/) · current development manual viewed Dec 2026. It distinguishes white balance (neutralising whites/greys) from chromatic adaptation, supports masked calibration, and separates technical white balance from creative colour grading. **Implication:** do not collapse neutral correction and look transfer into one heuristic.
- [darktable manual: scopes](https://docs.darktable.org/usermanual/development/en/module-reference/utility-modules/shared/scopes/) · current development manual viewed Dec 2026. It documents histogram, waveform and RGB parade as exposure tools; it cautions that a universal vectorscope “skin tone line” is a flawed generalisation. **Implication:** waveform/RGB parade are useful candidates for issue #10, while skin colour should be judged from image/region context rather than a universal line.
- [pixls.us: “Struggling with white balance — what’s your approach?”](https://discuss.pixls.us/t/struggling-with-white-balance-what-s-your-approach/59962) · Aug 17, 2026. Participants discuss using known daylight, camera Auto WB/as-shot values and selective colour calibration when needed. **Implication:** where there is no reliable neutral object or metadata, automatic white-balance confidence should remain low and the app should abstain rather than neutralise the scene.
- [DPReview: Why do my indoor photos look orange or blue?](https://www.dpreview.com/learn/7452851724/why-do-my-indoor-photos-always-look-orange-or-blue/) · updated/crawled in 2026. It explains that white-balance correction is more reliable when a neutral object is present and that JPEG corrections have less latitude than RAW. **Implication:** make format/bit-depth limits explicit and avoid pretending a baked JPEG contains RAW white-balance latitude.

### 8.3 Product opportunities ranked

1. **One-click calibrated Auto Enhance (#8):** robust exposure, confidence-gated white balance, scene-mood preservation, skin/detail protection, explanation of decisions, amount control and import-only automatic application ON by default.
2. **Photographic-fidelity test corpus (#9):** licensed real-photo fixtures, deterministic diagnostics, 100% crops and a documented human review gate.
3. **Scopes (#10):** retain the histogram and add optional luma waveform and RGB parade; add vectorscope with clear colour-space labelling and no universal skin-line rule.
4. **Coordinated regional correction:** let users request Auto for selected subject/sky/background masks, but optimise against scene-wide luminance and colour relationships to avoid cut-out or over-bright backgrounds.
5. **Better region mattes:** investigate a higher-quality, appropriately licensed segmentation/matting model only if fixture benchmarks show a measurable improvement over the existing OpenCV/YOLO/Haar path.
6. **Reference match safeguards:** separate technical balance from creative reference transfer; preserve skin and use spatially smooth, confidence-weighted corrections rather than blindly matching global Lab statistics.
7. **Batch consistency:** reuse issue #2's batch workflow, but group photos by capture conditions and re-evaluate per-image exposure/WB/masks instead of copying one image's masks and corrections indiscriminately.
8. **Colour-managed/high-bit-depth pipeline (#6):** RAW, 16-bit/float processing and embedded ICC profiles remain a major serious-photography gap, not something Auto Enhance should claim to solve before that work lands.

These opportunities are product priorities inferred from the sources and the existing RasterGator architecture; community posts do not establish the prevalence of each request.

### 8.4 What shipped in v1.2 and how it was validated (2026-12-19)

- **#8 Auto Enhance** shipped as a confidence-gated one-layer plan: bright unclipped neutral candidates replace grey-world WB, mixed lighting and deliberate warm/cool/night/neon looks abstain, exposure is lift-only with scene-aware targets and per-channel headroom caps, skin/face protection uses global caps/abstention rather than cut-out masks, and clarity/dehaze/sharpen/denoise stay at 0. The UI exposes Amount, Natural/Balanced/Vivid, Preserve scene mood, Protect faces & skin, locked Preserve texture & detail, Re-analyse, Remove, Show analysis, Pick neutral and ON-by-default auto-enhance on new imports with failure retry. Measured baseline, thresholds and limits: [IMAGE_QUALITY_BENCHMARKS.md](IMAGE_QUALITY_BENCHMARKS.md).
- **#9 corpus** contains 28 CC0 fixtures (22 procedural + 6 real Wikimedia Commons photographs) with attribution/checksums and native-pixel 100% crops of eyes/lashes, pores/beard, profile, hand/rings/fur, fabric text, sign text, leaf veins and mountain branches.
- **#10 scopes** add luma waveform, RGB parade and Cb/Cr vectorscope from the current render or labelled masks/auto regions, explicit 8-bit sRGB labels, render-hash caching and no universal skin-tone target line.
- **Not claimed:** RAW/ICC/16-bit accuracy (#6), universal correctness across all cameras, or regional portrait relighting; those remain follow-ups noted in the benchmark doc and backlog.

## v1.4 theme extension (addendum)

The human-factors research above guided the original six themes. v1.4 adds four themes without changing the existing six: **Crimson Studio** (dark graphite with crimson actions and warm off-white text), **Old Master** (warm ivory/aged paper with umber, charcoal and muted ochre accents), **Graphite Blue** (neutral charcoal with restrained blue actions) and **Lagoon Calm** (pale aqua surfaces with soft teal and muted sage accents). Each theme block in `rastergator/static/css/app.css` defines the full semantic token set, and `tests/test_v14_studio_api.py::test_meta_v14_contract_and_theme_accessibility` enforces WCAG AA ≥ 4.5:1 contrast for text/text-soft/muted on surfaces, text on background and primary ink on primary across all ten themes. Display polarity, calm surfaces and restrained accents remain the design constraints; no theme adds motion, noise or pressure cues.
