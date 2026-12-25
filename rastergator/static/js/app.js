import { icon } from './icons.js';

/* ============================================================================
   RasterGator frontend — slim, dependency-free controller for the local API.
   ========================================================================== */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const clone = (o) => JSON.parse(JSON.stringify(o));
const uid = (p = 'l_') => p + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const els = {};
let META = null;
let state = null;
let recents = [];
let history = [];
let redoStack = [];
let syncPromise = null;
let pendingSync = false;
let syncTimer = null;
let activeEdit = null;
let pendingMeta = null;
const newOperationId = () => `op_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
let lastRecentsRefresh = 0;
let sessionStart = Date.now();
let lastHist = null;

const ui = {
  tab: 'adjust',
  zoom: 1, panX: 0, panY: 0,
  tool: 'select', maskMode: 'add',
  brushSize: 64, brushHardness: 65, maskFeather: 2,
  retouchRadius: 6,
  showMask: true, showDetections: true,
  detections: [],
  compare: false, split: 0.5, beforeHold: false,
  focus: false, reducedMotion: false,
  activeSlider: null, activeProp: null,
  previewBitmap: null, beforeBitmap: null, beforeKey: '',
  previewSeq: 0, loadingCount: 0, loadingTimer: null,
  maskCache: new Map(),
  draft: null, cursor: null, panning: null, splitDrag: null,
  spaceDown: false, boxRects: [],
  skyStrength: 100, skyFeather: 1.5, skyFlip: false,
  dragDepth: 0, lastRenderMs: 0,
  drawerOpen: true,
  layerDrag: null,
  touch: new Map(), pinch: null, tap: null, lastTap: null,
  aePick: false, aeBusy: false, aeSeq: 0,
  prefsOpen: false,
  scopeType: 'waveform', scopeRegion: 'image', scopesData: null, scopesLoading: false, scopesError: '',
  scopesSeq: 0,
  historyLoading: false, historyBusy: false, historyData: null, historySnapshots: null, historyError: '',
  historySelected: null, historyDetail: null, historyOffset: 0, historyHasMore: false,
  historyModalOpen: false, modalKind: null, modalReturnFocus: null,
  studioProfile: 'natural_correction', studioBusy: false, studioPlan: null, studioPreviewUrl: null,
  studioBackgroundMode: 'transparent', studioBackgroundColor: '#ffffff', studioBackgroundTop: '#f5f8ff',
  studioBackgroundBottom: '#cddaf0', studioBackgroundAsset: null, studioBgMethod: 'auto', studioInpaintMethod: 'auto', studioDepthResult: null,
  studioTextCandidates: null, healCloneMode: 'legacy', healCloneSource: { x: 0.75, y: 0.75 },
  modelsData: null, modelsBusy: false, modelInstallJob: null, modelPollTimer: null,
  exportPreset: 'original', exportEstimate: null, exportEstimateSeq: 0, exportQueue: [], exportBatchJob: null, exportBatchToken: null,
  leftCollapsed: false, rightCollapsed: false, welcomeVisible: false, pendingFlow: null,
};
const AE_IMPORT_PREF_KEY = 'rg-auto-enhance-new';
const autoEnhanceOnImport = () => localStorage.getItem(AE_IMPORT_PREF_KEY) !== '0';
let paletteItems = [];
let paletteIndex = 0;

/* ------------------------------------------------------------------ tiny API */
async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  const method = (opts.method || 'GET').toUpperCase();
  if (state && method !== 'GET' && path.startsWith(`/api/projects/${state.id}`) &&
      !Object.keys(opts.headers).some(k => k.toLowerCase() === 'x-rastergator-expected-head')) {
    const head = state._history?.head_revision_id;
    if (head) opts.headers['X-RasterGator-Expected-Head'] = head;
  }
  if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== 'string') {
    opts.body = JSON.stringify(opts.body);
    opts.headers = { 'Content-Type': 'application/json', ...opts.headers };
  }
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    let parsed = null;
    try {
      const j = await res.json();
      if (j.detail) {
        parsed = typeof j.detail === 'string' ? j.detail : j.detail;
        detail = typeof j.detail === 'string' ? j.detail : (j.detail.message || JSON.stringify(j.detail));
      }
    } catch (_) {}
    const err = new Error(detail);
    err.status = res.status; err.detail = parsed;
    throw err;
  }
  const ct = res.headers.get('content-type') || '';
  return ct.includes('application/json') ? res.json() : res;
}
const pid = () => state?.id;

/* ------------------------------------------------------------------ toast */
function toast(message, kind = 'info', timeout = 3600, action = null) {
  const wrap = els.toasts;
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  const ic = kind === 'error' ? 'info' : kind === 'success' ? 'check' : 'leaf';
  el.innerHTML = `${icon(ic, 17)}<div>${esc(message)}</div>${action ? `<button class="toast-act" type="button">${esc(action.label || 'Retry')}</button>` : ''}`;
  if (action && typeof action.run === 'function') {
    el.querySelector('.toast-act').onclick = () => { el.remove(); try { action.run(); } catch (e) { toast(e.message, 'error'); } };
  }
  wrap.appendChild(el);
  setTimeout(() => { el.classList.add('out'); setTimeout(() => el.remove(), 240); }, timeout);
}
function setStatus(msg) { if (els.statusMessage) els.statusMessage.textContent = msg; }
function setCalmMessage(msg) { if (els.calmMessage) els.calmMessage.textContent = msg; }

/* ------------------------------------------------------------------ snapshot / history */
function snapshot() {
  return clone({ name: state.name, layers: state.layers, selected_layer: state.selected_layer, transform: state.transform,
    base_asset: state.base_asset, auto_enhance: state.auto_enhance ?? null, canvas: state.canvas || null,
    alpha: state.alpha ?? null, background: state.background ?? null, depth: state.depth ?? null });
}
function pushHistory() {
  if (!state) return;
  history.push(snapshot());
  if (history.length > 45) history.shift();
  redoStack = [];
  updateHistoryButtons();
}
function popHistory() { history.pop(); updateHistoryButtons(); }
function applySnapshot(snap) {
  if (snap.name !== undefined) { state.name = snap.name; if (els.docName) els.docName.value = state.name; }
  state.layers = clone(snap.layers);
  state.selected_layer = snap.selected_layer;
  state.transform = clone(snap.transform);
  state.base_asset = snap.base_asset;
  if (snap.canvas) state.canvas = clone(snap.canvas);
  if (snap.alpha) state.alpha = clone(snap.alpha); else delete state.alpha;
  if (snap.background) state.background = clone(snap.background); else delete state.background;
  if (snap.depth) state.depth = clone(snap.depth); else delete state.depth;
  if (snap.auto_enhance) state.auto_enhance = clone(snap.auto_enhance); else delete state.auto_enhance;
  ui.activeSlider = null; ui.activeProp = null;
  invalidateViewCaches(true);
}
function updateHistoryButtons() {
  els.btnUndo.disabled = !state || history.length === 0;
  els.btnRedo.disabled = !state || redoStack.length === 0;
}
function canonicalOperationLabel(op) {
  const labels = {
    import: 'Imported photo', history_started: 'History started', adjustment: 'Adjustment changed',
    preset: 'Look applied', auto_enhance: 'Auto Enhance updated', layer_add: 'Layer added',
    layer_delete: 'Layer deleted', layer_reorder: 'Layer order changed', mask_create: 'Mask created',
    mask_edit: 'Mask edited', sky_replace: 'Sky replaced', reference_match: 'Colour reference added',
    overlay_add: 'Overlay added', retouch: 'Retouch applied', crop: 'Crop changed', rotate: 'Rotated',
    flip: 'Flipped', white_balance_pick: 'White balance picked', undo: 'Undid change', redo: 'Redid change',
    revision_restore: 'Revision restored', snapshot_restore: 'Snapshot restored', recovery: 'Recovered state',
    other: 'Project edited', background_remove: 'Background removed', object_remove: 'Object removed',
    denoise: 'AI Denoise', upscale: 'Upscaled', face_restore: 'Face detail', depth_mask: 'Depth mask',
    depth_blur: 'Depth blur', studio_restore: 'Studio restore', heal_clone: 'Heal / Clone',
  };
  return labels[op] || 'Project updated';
}
function beginEdit(operation, label) {
  const op = operation || 'adjustment';
  if (!activeEdit || activeEdit.operation !== op) {
    activeEdit = { id: newOperationId(), operation: op, label: label || canonicalOperationLabel(op) };
  } else if (label) {
    activeEdit.label = label;
  }
  pendingMeta = { operation: activeEdit.operation, label: activeEdit.label, operation_id: activeEdit.id, finalize: false };
  return pendingMeta;
}
function finishEdit() {
  if (!activeEdit) return false;
  pendingMeta = { operation: activeEdit.operation, label: activeEdit.label, operation_id: activeEdit.id, finalize: true };
  activeEdit = null;
  return true;
}
function queueDiscreteEdit(operation, label) {
  const op = operation || 'adjustment';
  activeEdit = null;
  pendingMeta = { operation: op, label: label || canonicalOperationLabel(op), operation_id: newOperationId(), finalize: true };
  return pendingMeta;
}
function finalizeActiveEdit() {
  if (!finishEdit()) return false;
  pendingSync = true;
  setSaveState('saving');
  scheduleSync(0);
  return true;
}
async function prepareServerAction() {
  if (!state) return false;
  const startId = state.id;
  await flushSync();
  if (!state || state.id !== startId) return false;
  if (pendingSync || els.saveState?.dataset.state === 'error') {
    toast('Pending edits could not be saved. Resolve the save error before continuing.', 'error');
    return false;
  }
  return true;
}
async function undo() {
  if (!state || !history.length) return;
  await flushSync();
  if (!state || !history.length) return;
  redoStack.push(snapshot());
  applySnapshot(history.pop());
  queueDiscreteEdit('undo', 'Undid last change');
  renderAll(); setStatus('Undid last change');
  pendingSync = true; setSaveState('saving'); await runSync();
  setCalmMessage('Undone. Take your time - every step is reversible.');
}
async function redo() {
  if (!state || !redoStack.length) return;
  await flushSync();
  if (!state || !redoStack.length) return;
  history.push(snapshot());
  applySnapshot(redoStack.pop());
  queueDiscreteEdit('redo', 'Redid change');
  renderAll(); setStatus('Redid change');
  pendingSync = true; setSaveState('saving'); await runSync();
}
function invalidateViewCaches(clearBefore = true) {
  ui.maskCache.clear();
  if (clearBefore) ui.beforeBitmap = null;
  if (state && !isIdentityTransform()) { ui.detections = []; ui.tool = 'select'; ui.draft = null; }
}

/* ------------------------------------------------------------------ project load */
function adoptDoc(doc, { preserveView = false } = {}) {
  const prev = state;
  const switching = !prev || prev.id !== doc.id;
  // Backend tools return the stored document. Keep the layer the user has selected locally unless the
  // server just added a new layer (sky / reference / overlay) that should become the selection.
  if (preserveView && !switching && prev.selected_layer) {
    const prevIds = new Set(prev.layers.map(l => l.id));
    const serverSel = doc.selected_layer;
    const serverIsNew = serverSel && !prevIds.has(serverSel) && (doc.layers || []).some(l => l.id === serverSel);
    const keepLocal = (doc.layers || []).some(l => l.id === prev.selected_layer);
    if (!serverIsNew && keepLocal) doc.selected_layer = prev.selected_layer;
  }
  state = doc;
  if (!state.ai) state.ai = {};
  if (!preserveView || switching) {
    ui.zoom = 1; ui.panX = 0; ui.panY = 0; ui.tool = 'select'; ui.draft = null; ui.cursor = null;
    ui.compare = false; ui.beforeBitmap = null; ui.beforeKey = ''; ui.aePick = false;
    els.stage?.classList.remove('picking');
    ui.detections = Array.isArray(state.ai.detections) ? state.ai.detections : [];
    if (switching) {
      ui.previewBitmap = null;
      els.canvasStack?.classList.add('hidden');
      ui.scopesData = null; ui.scopesError = ''; ui.scopeRegion = 'image'; ui.scopesSeq++;
      ui.historyData = null; ui.historySnapshots = null; ui.historySelected = null; ui.historyDetail = null;
      ui.historyLoading = false; ui.historyError = '';
    }
  } else {
    ui.detections = Array.isArray(state.ai.detections) ? state.ai.detections : ui.detections;
  }
  ui.activeSlider = null; ui.activeProp = null;
  ui.maskCache.clear();
  els.docName.value = state.name || 'Untitled';
  if (switching) sessionStart = Date.now();
}

async function openProject(id) {
  try {
    if (state) await flushSync();
    setLoading(true, 'Opening project…');
    const doc = await api(`/api/projects/${id}`);
    history = []; redoStack = []; ui.activeSlider = null;
    adoptDoc(doc);
    ui.tab = 'adjust';
    location.hash = `#p/${id}`;
    els.emptyState.classList.add('hidden');
    els.canvasStack.classList.remove('hidden');
    els.stageHint.classList.remove('hidden');
    closePopovers();
    if (window.innerWidth <= 760) closeDrawer();
    renderAll();
    setSaveState('saved');
    await loadPreview();
    await loadHistogram();
    setCalmMessage('Take your time. Nothing here is final until you export.');
    setStatus(`Opened ${doc.name}`);
  } catch (e) { toast(`Could not open project: ${e.message}`, 'error'); }
  finally { setLoading(false); drawAll(); }
}

async function createFromFile(file) {
  if (!file) return;
  if (!/^image\//i.test(file.type || '') && !/\.(jpe?g|png|webp|tiff?|bmp|gif)$/i.test(file.name || '')) {
    toast('That file is not an image. Try JPEG, PNG, WebP, TIFF or BMP.', 'info'); return;
  }
  try {
    if (state) await flushSync();
    setLoading(true, 'Reading photo…');
    const fd = new FormData(); fd.append('file', file);
    const doc = await api('/api/projects', { method: 'POST', body: fd });
    history = []; redoStack = [];
    const pendingFlow = ui.pendingFlow ? { ...ui.pendingFlow } : null;
    await finishNewProject(doc);
    const skipAuto = !!(pendingFlow && (pendingFlow.template === 'blank_precision' || pendingFlow.task === 'precision'));
    if (!skipAuto && autoEnhanceOnImport() && state?.id === doc.id) await runImportAutoEnhance(doc.id);
    if (pendingFlow && state?.id === doc.id) await applyPendingFlow(doc);
    refreshRecents(true);
  } catch (e) { toast(e.message, 'error'); setStatus('Import failed'); }
  finally { setLoading(false); }
}
async function createDemo() {
  try {
    if (state) await flushSync();
    setLoading(true, 'Preparing the demo valley…');
    const doc = await api('/api/projects/demo', { method: 'POST', body: {} });
    history = []; redoStack = [];
    await finishNewProject(doc);
    refreshRecents(true);
  } catch (e) { toast(e.message, 'error'); setLoading(false); }
}
async function finishNewProject(doc) {
  adoptDoc(doc);
  ui.tab = 'adjust';
  location.hash = `#p/${doc.id}`;
  els.emptyState.classList.add('hidden');
  els.canvasStack.classList.remove('hidden');
  els.stageHint.classList.remove('hidden');
  closePopovers();
  if (window.innerWidth <= 760) closeDrawer();
  renderAll();
  setSaveState('saved');
  await loadPreview(); await loadHistogram();
  setStatus(`Ready — ${doc.canvas.width} × ${doc.canvas.height}`);
  setCalmMessage('A fresh canvas. Your original is safe — edit freely, undo anything.');
}

/* ------------------------------------------------------------------ sync / preview / histogram */
function setSaveState(kind) {
  const pill = els.saveState; const txt = els.saveText;
  pill.dataset.state = kind;
  txt.textContent = kind === 'saving' ? 'Saving…' : kind === 'saved' ? 'Saved locally' : kind === 'error' ? 'Save failed' : 'Local · private';
}
function markChanged({ history: push = false, delay = 80, message = null, operation = 'adjustment', label = null } = {}) {
  if (!state) return;
  if (push) pushHistory();
  queueDiscreteEdit(operation, label || message || canonicalOperationLabel(operation));
  setSaveState('saving');
  if (message) setStatus(message);
  scheduleSync(delay);
  scheduleOverlay();
  updateChrome();
}
function scheduleSync(delay = 90) {
  pendingSync = true;
  if (els.saveState && state) setSaveState('saving');
  if (syncPromise || syncTimer) return;
  syncTimer = setTimeout(() => { syncTimer = null; runSync(); }, delay);
}
async function runSync() {
  if (!state) return;
  if (syncPromise) return syncPromise;
  clearTimeout(syncTimer); syncTimer = null;
  const active = (async () => {
    while (pendingSync) {
      pendingSync = false;
      const cur = state;
      if (!cur) break;
      const meta = pendingMeta || {
        operation: activeEdit?.operation || 'adjustment',
        label: activeEdit?.label || 'Project edited',
        operation_id: activeEdit?.id || newOperationId(),
        finalize: !activeEdit,
      };
      pendingMeta = null;
      const expectedHead = cur._history?.head_revision_id || null;
      setSaveState('saving');
      try {
        const body = {
          layers: cur.layers, selected_layer: cur.selected_layer, transform: cur.transform,
          base_asset: cur.base_asset, name: cur.name, auto_enhance: cur.auto_enhance ?? null,
          operation: meta.operation, label: meta.label, operation_id: meta.operation_id, finalize: !!meta.finalize,
        };
        if (expectedHead) body.expected_head_revision_id = expectedHead;
        const doc = await api(`/api/projects/${cur.id}`, {
          method: 'PUT', body,
          headers: expectedHead ? { 'X-RasterGator-Expected-Head': expectedHead } : {},
        });
        cur.updated_at = doc.updated_at;
        cur.name = doc.name ?? cur.name;
        if (doc._history) cur._history = doc._history;
        if (cur === state) {
          renderHistoryCard();
          if (!pendingSync) {
            setSaveState('saved');
            await Promise.all([loadPreview(), loadHistogram()]);
            if (Date.now() - lastRecentsRefresh > 9000) refreshRecents(true);
          }
        }
      } catch (e) {
        pendingSync = false;
        if (cur === state) {
          setSaveState('error');
          const msg = e.status === 409 ? 'Save conflict - reload this project before continuing.' : `Save failed: ${e.message}`;
          toast(msg, 'error'); setStatus(e.status === 409 ? 'Save conflict - newer revision on server' : 'Save failed - check the console');
        }
        break;
      }
    }
  })();
  syncPromise = active;
  try { await active; } finally { if (syncPromise === active) syncPromise = null; }
}
async function flushSync({ finalize = true } = {}) {
  if (!state) return;
  if (finalize && (activeEdit || pendingMeta)) {
    if (activeEdit) finishEdit();
    pendingSync = true;
  }
  // Drain both an in-flight save and any edits queued while that save (or its preview refresh) was running.
  for (let i = 0; i < 20; i++) {
    if (syncPromise) { await syncPromise; continue; }
    if (pendingSync) {
      clearTimeout(syncTimer); syncTimer = null;
      await runSync();
      continue;
    }
    break;
  }
}
function setLoading(on, text = 'Rendering preview…') {
  if (on) {
    ui.loadingCount++;
    els.loadingText.textContent = text;
    clearTimeout(ui.loadingTimer);
    ui.loadingTimer = setTimeout(() => els.loadingVeil.classList.remove('hidden'), 140);
  } else {
    ui.loadingCount = Math.max(0, ui.loadingCount - 1);
    if (ui.loadingCount === 0) { clearTimeout(ui.loadingTimer); els.loadingVeil.classList.add('hidden'); }
  }
}
async function loadPreview(showSpinner = false) {
  if (!state) return;
  const seq = ++ui.previewSeq;
  if (showSpinner) setLoading(true, 'Rendering preview…');
  const t0 = performance.now();
  const wantAlpha = !!(state.alpha && (state.background?.mode || 'transparent') === 'transparent');
  try {
    const res = await fetch(`/api/projects/${pid()}/render?max_dim=1400${wantAlpha ? '&format=png' : ''}&t=${Date.now()}`, { cache: 'no-store' });
    if (!res.ok) throw new Error(`${res.status}`);
    const blob = await res.blob();
    if (seq !== ui.previewSeq) return;
    const bmp = await createImageBitmap(blob);
    if (ui.previewBitmap && ui.previewBitmap.close) ui.previewBitmap.close();
    ui.previewBitmap = bmp;
    ui.lastRenderMs = Math.round(performance.now() - t0);
    els.statusRender.textContent = `preview ${bmp.width}×${bmp.height} · ${ui.lastRenderMs} ms`;
    els.loadingVeil.classList.add('hidden'); clearTimeout(ui.loadingTimer);
    ui.loadingCount = 0;
    drawAll();
    scheduleScopes(90);
  } catch (e) {
    if (seq === ui.previewSeq) { toast(`Preview could not be rendered: ${e.message}`, 'error'); }
  } finally {
    if (seq === ui.previewSeq) {
      els.loadingVeil.classList.add('hidden'); clearTimeout(ui.loadingTimer);
      if (showSpinner) { ui.loadingCount = 0; }
    }
  }
}
let histTimer = null;
function scheduleHistogram(delay = 140) { clearTimeout(histTimer); histTimer = setTimeout(loadHistogram, delay); }
async function loadHistogram() {
  if (!state) return;
  try {
    const data = await api(`/api/projects/${pid()}/histogram`);
    lastHist = data.histogram;
    drawHistogram(data.histogram);
  } catch (_) {}
}
function drawHistogram(hist) {
  const c = els.histCanvas; if (!c || !hist) return;
  const ctx = c.getContext('2d'); const W = c.width, H = c.height;
  ctx.clearRect(0, 0, W, H);
  const max = Math.max(1, ...hist.r, ...hist.g, ...hist.b);
  // soft luminance fill
  ctx.beginPath(); hist.l.forEach((v, i) => { const x = i / (hist.l.length - 1) * W; const y = H - (v / Math.max(1, Math.max(...hist.l))) * (H * .55); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  ctx.lineTo(W, H); ctx.lineTo(0, H); ctx.closePath(); ctx.fillStyle = 'rgba(130,150,190,.16)'; ctx.fill();
  const draw = (arr, color) => { ctx.beginPath(); arr.forEach((v, i) => { const x = i / (arr.length - 1) * W; const y = H - Math.pow(v / max, .72) * (H - 12) - 4; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); }); ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.globalAlpha = .86; ctx.stroke(); ctx.globalAlpha = 1; };
  draw(hist.r, '#F05D6E'); draw(hist.g, '#2CCB8C'); draw(hist.b, '#3D8BFF');
  const sum = Math.max(1, hist.r.reduce((a, b) => a + b, 0));
  const shadows = Math.round(hist.r.slice(0, 8).reduce((a, b) => a + b, 0) / sum * 100);
  const highs = Math.round(hist.r.slice(-8).reduce((a, b) => a + b, 0) / sum * 100);
  const clip = ((hist.r[0] + hist.r[hist.r.length - 1] + hist.g[0] + hist.g[hist.g.length - 1] + hist.b[0] + hist.b[hist.b.length - 1]) / (3 * sum) * 100);
  els.histShadow.textContent = `Shadows ${shadows}%`;
  els.histClip.textContent = `Clipping ${clip.toFixed(1)}%`;
  els.histHigh.textContent = `Highlights ${highs}%`;
}
async function ensureBefore() {
  if (!state) return;
  const key = JSON.stringify(state.transform || {}) + '|' + state.base_asset + '|' + state.updated_at;
  if (ui.beforeBitmap && ui.beforeKey === key) return;
  try {
    const res = await fetch(`/api/projects/${pid()}/original?max_dim=1400&t=${Date.now()}`, { cache: 'no-store' });
    if (!res.ok) throw new Error(`${res.status}`);
    const bmp = await createImageBitmap(await res.blob());
    if (ui.beforeBitmap && ui.beforeBitmap.close) ui.beforeBitmap.close();
    ui.beforeBitmap = bmp; ui.beforeKey = key;
    scheduleOverlay();
  } catch (e) { toast(`Original preview unavailable: ${e.message}`, 'error'); }
}

/* ------------------------------------------------------------------ helpers */
function selectedLayer() {
  if (!state) return null;
  return state.layers.find((l) => l.id === state.selected_layer) || state.layers[0] || null;
}
function baseLayer() { return state?.layers.find((l) => l.id === 'base') || state?.layers[0] || null; }
function isIdentityTransform(tr = state?.transform) {
  if (!tr) return true;
  return !tr.crop && ((Number(tr.rotate) || 0) % 360 === 0) && !tr.flip_h && !tr.flip_v;
}
function counts() { return { adjustment: 0, sky: 0, image: 0, ref: 0 }; }
function specFor(key) { return META.adjustments.find((s) => s.key === key); }
function defaultFor(key) { return key === 'reference_strength' ? 75 : (specFor(key)?.default ?? 0); }
function fmtVal(spec, v) {
  if (spec.key === 'exposure') return `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}`;
  const n = Math.round(Number(v));
  return (spec.min < 0) ? `${n > 0 ? '+' : ''}${n}` : `${n}`;
}
function rangeFill(spec, v) { return clamp((v - spec.min) / (spec.max - spec.min) * 100, 0, 100); }
function layerTypeLabel(l) {
  if (l.type === 'sky') return 'Sky replacement';
  if (l.type === 'image') return 'Image overlay';
  if (l.reference_asset) return 'Colour reference';
  return l.id === 'base' ? 'Base grade · starts from original' : 'Adjustment layer';
}
function typeIcon(l) { return l.type === 'sky' ? 'cloud' : l.type === 'image' ? 'image' : l.reference_asset ? 'droplet' : 'sliders'; }

/* ------------------------------------------------------------------ chrome & panels */
function updateChrome() {
  const has = !!state;
  els.btnImport.disabled = false;
  els.btnExport.disabled = !has;
  els.docName.disabled = !has;
  els.btnCompare.disabled = !has;
  els.btnBefore.disabled = !has;
  els.btnFocus.disabled = !has && !ui.focus;
  if (els.btnAutoEnhance) {
    els.btnAutoEnhance.disabled = !has || ui.aeBusy;
    els.btnAutoEnhance.classList.toggle('busy', ui.aeBusy);
    els.btnAutoEnhance.title = has && autoLayer() ? 'Re-analyse and replace the Auto Enhance layer' : 'Auto Enhance — one reversible layer, calibrated to the original';
  }
  if (els.btnPrefs) els.btnPrefs.setAttribute('aria-expanded', String(!!(els.popPrefs && !els.popPrefs.classList.contains('hidden'))));
  els.stage.classList.toggle('picking', !!ui.aePick);
  els.btnFocus.setAttribute('aria-pressed', String(ui.focus));
  els.btnCompare.setAttribute('aria-pressed', String(ui.compare));
  els.btnFocusRight.innerHTML = `${icon('leaf', 14)}<span>${ui.focus ? 'Leave Calm Focus' : 'Enter Calm Focus'}</span>`;
  els.btnFocusRight.setAttribute('aria-pressed', String(ui.focus));
  els.btnMotion.setAttribute('aria-pressed', String(ui.reducedMotion));
  els.btnMotion.textContent = ui.reducedMotion ? 'Motion reduced' : 'Reduce motion';
  $$('.rail-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === ui.tab));
  updateHistoryButtons();
  if (els.btnDrawer) els.btnDrawer.setAttribute('aria-expanded', String(isDrawerOpen()));
  if (!has) {
    els.chipDims.textContent = '—'; els.chipLayer.textContent = '—';
    els.factOriginal.textContent = '—'; els.factCanvas.textContent = '—'; els.factLayers.textContent = '—';
    return;
  }
  const W = state.canvas.width, H = state.canvas.height;
  els.chipDims.textContent = `${W} × ${H} px`;
  const sel = selectedLayer();
  els.chipLayer.textContent = sel ? `Editing: ${sel.name}` : '—';
  els.factOriginal.textContent = state.original_name || 'Original';
  const tr = state.transform || {};
  const effects = state.layers.filter(l => l.id !== 'base').length;
  els.factCanvas.textContent = `${W} × ${H}${tr.rotate ? ` · ${tr.rotate}°` : ''}`;
  els.factLayers.textContent = `${state.layers.length} layer${state.layers.length === 1 ? '' : 's'} · ${effects} effect${effects === 1 ? '' : 's'}`;
  // tool / hint state
  $$('.rail-btn').forEach((b) => { if (b.dataset.tab === ui.tab) b.classList.add('active'); else b.classList.remove('active'); });
  const toolNames = { select: 'Select', brush: ui.maskMode === 'subtract' ? 'Remove mask' : 'Mask brush', retouch: 'Retouch' };
  els.toolStatus.innerHTML = ui.tool === 'select' ? '' : `<b>${toolNames[ui.tool]}</b>${ui.tool !== 'select' ? ` · ${Math.round(ui.brushSize / 10)} px brush` : ''}`;
  els.statusTool.innerHTML = ui.tool === 'brush' ? `<span class="swatch" style="background:${ui.maskMode === 'subtract' ? 'var(--danger)' : 'var(--aqua)'}"></span>${toolNames[ui.tool]}${ui.maskMode === 'subtract' ? ' (removes)' : ' (adds)'} · ${ui.showMask ? 'overlay on' : 'overlay off'}` : ui.tool === 'retouch' ? `<span class="swatch" style="background:var(--danger)"></span>Retouch brush · paint to heal a copy` : '';
  els.stage.classList.toggle('tool-brush', ui.tool === 'brush');
  els.stage.classList.toggle('tool-retouch', ui.tool === 'retouch');
  els.stage.classList.toggle('tool-pan', ui.zoom > 1.02 && ui.tool === 'select');
  updateStageHint();
  updateZoomLabel();
}
function updateStageHint() {
  if (!state) return;
  const narrow = window.innerWidth <= 760;
  let txt;
  if (ui.aePick) txt = narrow ? 'Pick neutral · tap an even grey or white surface' : 'Pick neutral · click an even grey or white surface on the photo · Esc cancels';
  else if (!isIdentityTransform()) txt = narrow ? 'Frame changed · reset the frame to paint masks or retouch.' : 'Frame changed — rotate/flip/crop are active. Reset frame to paint masks or retouch.';
  else if (ui.tool === 'brush') txt = narrow ? 'Mask brush · drag over the photo to paint · each stroke can be undone' : `Mask brush · drag over the photo to ${ui.maskMode === 'subtract' ? 'hide (subtract)' : 'add'} mask · [ and ] resize · hold Space to pan`;
  else if (ui.tool === 'retouch') txt = narrow ? 'Retouch brush · paint over a small distraction to heal a copy' : 'Retouch brush · paint over a distraction to heal it · edits use a new copy, original stays safe';
  else if (ui.compare) txt = 'Before / after split · drag the centre handle';
  else if (ui.detections.length) txt = narrow ? 'Objects detected · tap a box to turn it into a mask' : 'Objects detected · click a box or a chip to turn it into a precise mask';
  else txt = narrow ? 'Pinch or double-tap to zoom · tap a tool on the left' : 'Space + drag to pan · scroll to zoom · \\ shows original · / before-after split';
  els.stageHint.textContent = txt;
  els.stageHint.classList.remove('hidden');
}
function updateZoomLabel() { els.zoomLabel.textContent = `${Math.round(ui.zoom * 100)}%`; }

function renderAll() {
  updateChrome();
  renderAeCard();
  renderScopesCard();
  renderHistoryCard();
  renderLeftPanel();
  updateChrome();
  scheduleOverlay();
}
function wireStaticIcons() {
  const set = (id, name, label = '', size = 16) => { const el = document.getElementById(id); if (!el) return; el.innerHTML = `${icon(name, size)}${label ? `<span class="btn-lb">${label}</span>` : ''}`; };
  set('btn-import', 'folder', 'Open'); set('btn-recent', 'clock', 'Recent');
  set('btn-auto-enhance', 'sparkle', 'Auto Enhance');
  set('btn-undo', 'undo'); set('btn-redo', 'redo'); set('btn-before', 'eye', 'Original'); set('btn-compare', 'split', 'Split');
  set('btn-focus', 'leaf', 'Focus'); set('btn-theme', 'palette', 'Themes'); set('btn-prefs', 'sliders', 'Prefs'); set('btn-help', 'help'); set('btn-export', 'download', 'Export');
  set('btn-drawer', 'sliders', 'Tools'); set('btn-drawer-close', 'x');
  set('btn-focus-right', 'leaf'); set('btn-motion', 'leaf');
  set('btn-toggle-left', 'layers'); set('btn-toggle-right', 'sliders');
  const palBtn = document.getElementById('btn-palette');
  if (palBtn) palBtn.innerHTML = `${icon('search', 15)}<kbd class="cmd-kbd">Ctrl K</kbd>`;
  if (els.paletteIcon) els.paletteIcon.innerHTML = icon('search', 18);
  $('#zoom-out').innerHTML = icon('zoomOut', 15); $('#zoom-in').innerHTML = icon('zoomIn', 15); $('#zoom-fit').innerHTML = icon('fit', 15);
  const railIcons = { adjust: 'sliders', layers: 'layers', masks: 'mask', presets: 'sparkle', sky: 'cloud', reference: 'droplet', studio: 'wand' };
  $$('.rail-btn').forEach((b) => { const ic = $('.rail-ic', b); if (ic) ic.innerHTML = icon(railIcons[b.dataset.tab], 21); });
  if (els.emptyDropIc) els.emptyDropIc.innerHTML = icon('upload', 28);
}
function isDrawerOpen() { return window.innerWidth > 760 || ui.drawerOpen; }
function setDrawer(open) {
  ui.drawerOpen = !!open;
  const app = document.getElementById('app');
  if (app) app.classList.toggle('drawer-open', ui.drawerOpen);
  if (els.btnDrawer) els.btnDrawer.setAttribute('aria-expanded', String(isDrawerOpen()));
}
function openDrawer() { setDrawer(true); }
function closeDrawer() { if (window.innerWidth <= 760) { ui.drawerOpen = false; const app = document.getElementById('app'); if (app) app.classList.remove('drawer-open'); if (els.btnDrawer) els.btnDrawer.setAttribute('aria-expanded', 'false'); } }

/* ------------------------------------------------------------------ LEFT PANEL builders */
function panelHead(kicker, title, sub, layerChip = true) {
  const sel = layerChip && state ? selectedLayer() : null;
  return `<div class="panel-head"><p class="panel-kicker">${esc(kicker)}</p><h2 class="panel-title">${esc(title)}</h2>${sub ? `<p class="panel-sub">${sub}</p>` : ''}${sel ? `<div class="layer-chip">${icon(typeIcon(sel), 14)}<span>${esc(sel.name)}</span></div>` : ''}</div>`;
}
function sliderRow(key, value, { prop = false, specOverride = null } = {}) {
  const spec = specOverride || specFor(key) || { key, label: key.replace(/_/g, ' '), min: 0, max: 100, step: 1, default: 0 };
  const v = Number(value ?? spec.default);
  const modified = Math.abs(v - spec.default) > 1e-9;
  const fill = rangeFill(spec, v);
  let outText = fmtVal(spec, v);
  if (spec.key === 'reference_strength' || spec.key === 'sky_strength') outText = `${Math.round(v)}%`;
  else if (spec.key === 'sky_feather') outText = v.toFixed(1);
  return `<div class="slider-row ${modified ? 'modified' : ''}" data-row="${spec.key}">
    <div class="sr-head"><label data-reset-adj="${spec.key}" title="Double-click to reset">${esc(spec.label)}</label><output data-out="${spec.key}">${outText}</output></div>
    <input type="range" ${prop ? `data-prop="${spec.key}"` : `data-adj="${spec.key}"`} min="${spec.min}" max="${spec.max}" step="${spec.step}" value="${v}" style="--fill:${fill}%" aria-label="${esc(spec.label)}">
  </div>`;
}
function renderAdjustPanel() {
  const sel = selectedLayer(); if (!sel) return '';
  let html = panelHead('Light · colour · detail', 'Adjust', 'Fine, reversible changes to the selected layer.');
  html += renderAeInline();
  if (sel.type !== 'adjustment') {
    html += `<div class="notice"><span>${icon('info', 16)}</span><div><b>${esc(sel.name)}</b> is a ${sel.type === 'sky' ? 'sky replacement' : 'image overlay'} layer. Its strength is in Layers, or pick the Base Grade / an adjustment layer to edit light and colour.</div></div>`;
    html += `<div class="section"><div class="btn-row"><button class="btn soft" data-action="select-base">${icon('sliders', 15)} Edit Base Grade</button><button class="btn ghost" data-action="go-layers">${icon('layers', 15)} Layer settings</button></div></div>`;
    return html;
  }
  if (sel.reference_asset) {
    const asset = sel.reference_asset.replace(/^asset:/, '');
    const v = Number(sel.adjustments?.reference_strength ?? 75);
    html += `<div class="section card-soft"><div class="section-title"><span>Colour reference match</span><span class="tag blue">CIELAB</span></div>
      <div class="ref-box"><img src="/api/projects/${pid()}/assets/${encodeURIComponent(asset)}?t=${Date.now()}" alt="Reference"><div class="grow" style="font-size:12px;color:var(--muted)">Palette, contrast and light are gently matched to this reference; textures and composition stay untouched.</div></div>
      ${sliderRow('reference_strength', v, { specOverride: { key: 'reference_strength', label: 'Match strength', min: 0, max: 100, step: 1, default: 75 } })}
      <div class="btn-row" style="margin-top:8px"><button class="btn ghost sm" data-action="select-base">${icon('sliders', 14)} Back to base grade</button><button class="btn quiet sm danger" data-action="delete-layer" data-layer="${sel.id}">${icon('trash', 14)} Remove tone reference</button></div>
      <div class="notice" style="margin-top:9px"><span>${icon('info', 15)}</span><div>Use Layers to add a mask and apply this match to just part of the photo.</div></div></div>`;
    return html;
  }
  html += `<div class="section"><div class="btn-row">
      <button class="btn soft" data-action="auto-tone">${icon('sparkle', 15)} Auto tone</button>
      <button class="btn ghost" data-action="auto-wb">${icon('droplet', 15)} Auto white balance</button>
      <button class="btn quiet" data-action="reset-adj">${icon('restore', 15)} Reset</button>
    </div><div class="notice section-extra" style="margin-top:9px"><span>${icon('shield', 15)}</span><div>Auto tools analyse this photo on your device and only set the sliders — nothing is baked in. Nudge anything afterwards.</div></div></div>`;
  const specCurve = { key: 'tone_curve', label: 'Tone curve' };
  html += `<div class="section"><div class="section-title"><span>Tone curve</span><small>slow, smooth response</small></div><select data-adj="tone_curve" aria-label="Tone curve">${META.tones.map(t => `<option value="${t.id}" ${sel.adjustments.tone_curve === t.id ? 'selected' : ''}>${esc(t.label)}</option>`).join('')}</select></div>`;
  // slider groups
  const groups = ['Light', 'Color', 'Detail', 'Finish'];
  const labels = { Light: 'Light', Color: 'Colour', Detail: 'Detail', Finish: 'Finish' };
  for (const g of groups) {
    const specs = META.adjustments.filter(s => s.group === g);
    html += `<details class="slider-group" open><summary><span>${labels[g]}</span><span class="chev">${icon('chevron', 15)}</span></summary>${specs.map(s => sliderRow(s.key, sel.adjustments?.[s.key] ?? s.default)).join('')}</details>`;
  }
  // transform
  const tr = state.transform || {};
  const cropLabel = tr.crop ? 'Custom crop' : 'No crop';
  const curAspect = currentAspect();
  const rot90 = Number(tr.rotate) % 180 !== 0;
  const cropPresets = [['', 'None'], ['1', '1:1'], ['1.25', '4:5'], ['0.8', '5:4'], ['1.7778', '16:9'], ['1.5', '3:2']];
  html += `<div class="section"><div class="section-title"><span>Frame</span><small>${esc(cropLabel)}</small></div>
    <div class="card-soft"><div class="btn-row">
      <button class="btn ghost sm" data-action="rotate">${icon('rotate', 14)} Rotate 90°</button>
      <button class="btn ghost sm" data-action="flip-h">${icon('flipH', 14)} Flip H</button>
      <button class="btn ghost sm" data-action="flip-v">${icon('flipV', 14)} Flip V</button>
    </div>
    <div class="section-title" style="margin-top:11px"><span>Crop preset</span><small>non-destructive</small></div>
    <div class="btn-row">
      ${cropPresets.map(([a, lb]) => {
        // Crop happens before rotation: pick the pre-rotation aspect that yields the chosen final framing.
        const hw = state.canvas.height / state.canvas.width;
        const want = a === '' ? 0 : (rot90 ? hw / Number(a) : hw * Number(a));
        const active = (a === '' && !tr.crop) || (a !== '' && tr.crop && Math.abs(curAspect - Number(a)) < .02);
        return `<button class="btn sm ${active ? 'active' : 'ghost'}" data-action="crop" data-aspect="${a}" data-crop-aspect="${want}">${lb}</button>`;
      }).join('')}
    </div>
    ${tr.rotate || tr.flip_h || tr.flip_v || tr.crop ? `<div class="row" style="margin-top:8px">${tr.rotate ? `<span class="tag">Rotate ${tr.rotate}°</span>` : ''}${tr.flip_h ? '<span class="tag">Flip H</span>' : ''}${tr.flip_v ? '<span class="tag">Flip V</span>' : ''}${tr.crop ? '<span class="tag">Cropped</span>' : ''}<button class="btn quiet sm" data-action="reset-transform">Reset frame</button></div>` : ''}
    </div>
    <div class="notice"><span>${icon('info', 15)}</span><div>Crop and rotate apply at export and preview. Reset frame to paint masks or use object boxes.</div></div></div>`;
  return html;
}
function currentAspect() {
  if (!state) return 1;
  const W = state.canvas.width, H = state.canvas.height; const tr = state.transform || {};
  const rot90 = Number(tr.rotate || 0) % 180 !== 0;
  let a = rot90 ? H / W : W / H;
  if (tr.crop) a *= rot90 ? tr.crop[3] / tr.crop[2] : tr.crop[2] / tr.crop[3];
  return a;
}

function renderLayersPanel() {
  const sel = selectedLayer();
  const cnt = { adj: state.layers.filter(l => l.type === 'adjustment' && !l.reference_asset).length, sky: state.layers.filter(l => l.type === 'sky').length, img: state.layers.filter(l => l.type === 'image').length, ref: state.layers.filter(l => l.reference_asset).length };
  let html = panelHead('Stack · blend · protect', 'Layers', 'A quiet stack of reversible edits. The original photo sits underneath, untouched.');
  html += `<div class="section"><div class="btn-row">
      <button class="btn soft sm" data-action="add-adjustment">${icon('plus', 14)} Adjustment</button>
      <button class="btn ghost sm" data-action="add-overlay">${icon('image', 14)} Overlay</button>
      <button class="btn ghost sm" data-action="add-reference">${icon('droplet', 14)} Tone ref</button>
      <button class="btn ghost sm" data-action="add-sky-tab">${icon('cloud', 14)} Sky</button>
    </div></div>`;
  html += `<div class="section"><div class="section-title"><span>Stack</span><small>top → bottom · drag grip to reorder</small></div><div class="layer-list" id="layer-list">`;
  const rev = [...state.layers].reverse();
  for (const l of rev) {
    const selected = sel && l.id === sel.id;
    const canDrag = l.id !== 'base';
    const tags = [];
    if (l.type === 'sky') tags.push('Sky');
    if (l.type === 'image') tags.push('Overlay');
    if (l.reference_asset) tags.push('Reference');
    if (l.mask) tags.push('Mask');
    html += `<div class="layer-row ${selected ? 'selected' : ''}" data-layer-row="${esc(l.id)}">
      <button class="eye ${l.visible ? '' : 'off'}" data-action="toggle-visible" data-layer="${esc(l.id)}" title="${l.visible ? 'Hide layer' : 'Show layer'}">${icon(l.visible ? 'eye' : 'eyeOff', 16)}</button>
      <span class="layer-type-ic">${icon(typeIcon(l), 15)}</span>
      <button class="layer-main" data-action="select-layer" data-layer="${esc(l.id)}"><b>${esc(l.name)}</b><small>${esc(layerTypeLabel(l))}${tags.length ? ' · ' + tags.join(' · ') : ''}${Math.round((l.opacity ?? 1) * 100) !== 100 ? ` · ${Math.round(l.opacity * 100)}%` : ''}</small></button>
      <button class="drag-handle" draggable="${canDrag}" data-drag-layer="${esc(l.id)}" title="${canDrag ? 'Drag to reorder · Up / Down also work' : 'Original stays at the bottom'}" aria-label="Drag ${esc(l.name)} to reorder the stack" ${canDrag ? '' : 'disabled'}>${icon('grip', 15)}</button>
      ${l.id !== 'base' ? `<button class="mini-act" data-action="duplicate-layer" data-layer="${esc(l.id)}" title="Duplicate layer">${icon('copy', 14)}</button>` : ''}
    </div>`;
  }
  html += `</div><div class="base-row"><span class="layer-type-ic">${icon('image', 15)}</span><div class="bt"><b>Original photo</b><small>${state.retouched ? 'Healed copy active · source.png preserved' : 'Protected source · never overwritten'}</small></div><span class="tag">${icon('shield', 12)} safe</span></div></div>`;
  if (sel) {
    html += `<div class="section"><div class="section-title"><span>Selected layer</span><small>${esc(layerTypeLabel(sel))}</small></div><div class="card-soft layer-props">
      <div class="field"><span>Layer name</span><input class="text-input" id="layer-name-input" type="text" maxlength="80" value="${esc(sel.name)}" ${sel.id === 'base' ? '' : ''}></div>
      <div class="slider-row" data-row="opacity"><div class="sr-head"><label>Opacity</label><output data-out="opacity">${Math.round((sel.opacity ?? 1) * 100)}%</output></div><input type="range" data-prop="opacity" min="0" max="100" step="1" value="${Math.round((sel.opacity ?? 1) * 100)}" style="--fill:${Math.round((sel.opacity ?? 1) * 100)}%" aria-label="Layer opacity"></div>
      <div class="field inline"><span>Blend mode</span><select data-prop="blend_mode" style="width:auto;min-width:132px">${META.blend_modes.map(m => `<option value="${m}" ${((sel.blend_mode || 'normal') === m) ? 'selected' : ''}>${m.replace('_', ' ')}</option>`).join('')}</select></div>
      ${sel.type === 'sky' ? `${sliderRow('sky_strength', sel.sky_strength ?? 100, { prop: true, specOverride: { key: 'sky_strength', label: 'Sky strength', min: 0, max: 100, step: 1, default: 100 } })}${sliderRow('sky_feather', sel.sky_feather ?? 1.2, { prop: true, specOverride: { key: 'sky_feather', label: 'Mask feather', min: 0, max: 12, step: 0.1, default: 1.2 } })}<label class="field inline" style="margin-top:5px"><span>Flip sky horizontally</span><input type="checkbox" data-prop-check="sky_flip" ${sel.sky_flip ? 'checked' : ''}></label>` : ''}
      ${sel.reference_asset ? sliderRow('reference_strength', sel.adjustments?.reference_strength ?? 75, { specOverride: { key: 'reference_strength', label: 'Reference strength', min: 0, max: 100, step: 1, default: 75 } }) : ''}
      ${sel.mask ? `<div class="notice" style="align-items:center"><span>${icon('mask', 15)}</span><div class="grow">Mask attached · <b>${sel.id === 'base' ? 'localised grade' : 'localised effect'}</b></div><button class="btn quiet sm" data-action="remove-mask" title="Remove mask from this layer">${icon('x', 14)}</button></div><button class="btn ghost sm wide" data-action="edit-mask" style="margin-top:7px">${icon('brush', 14)} Adjust / paint this mask</button>` : `<div class="notice"><span>${icon('mask', 15)}</span><div>No mask — this layer applies to the whole photo. Add a local mask from the Masks tab.</div></div>`}
      <div class="btn-row" style="margin-top:10px">
        ${sel.id !== 'base' ? `<button class="btn ghost sm" data-action="move-up">${icon('up', 14)} Up</button><button class="btn ghost sm" data-action="move-down">${icon('down', 14)} Down</button><button class="btn ghost sm" data-action="duplicate-layer">${icon('copy', 14)} Copy</button><button class="btn quiet sm danger" data-action="delete-layer">${icon('trash', 14)} Delete</button>` : `<button class="btn ghost sm" data-action="duplicate-layer">${icon('copy', 14)} Duplicate as new grade</button>`}
      </div>
    </div></div>`;
  }
  return html;
}

function renderMasksPanel() {
  const sel = selectedLayer();
  const identity = isIdentityTransform();
  const toolLabel = ui.tool === 'brush' ? 'Mask brush' : ui.tool === 'retouch' ? 'Retouch brush' : 'Select';
  let html = panelHead('Selection · local edits · healing', 'Masks', 'Select with care, refine by hand. Masks are stored separately and can be removed any time.');
  if (sel.type === 'sky' && !sel.mask) html += `<div class="notice warn"><span>${icon('info', 15)}</span><div>This sky layer has no mask yet — add a Sky mask to keep it behind the subject.</div></div>`;
  html += `<div class="section"><div class="section-title"><span>Auto selection</span><small>real detection</small></div><div class="mask-grid">
      <button class="mask-btn" data-action="auto-mask" data-kind="subject"><span class="mi">${icon('user', 15)}</span><span>Subject<small>person / main object</small></span></button>
      <button class="mask-btn" data-action="auto-mask" data-kind="sky"><span class="mi">${icon('cloud', 15)}</span><span>Sky<small>blue + clouds, top-connected</small></span></button>
      <button class="mask-btn" data-action="auto-mask" data-kind="background"><span class="mi">${icon('image', 15)}</span><span>Background<small>inverse of subject</small></span></button>
      <button class="mask-btn" data-action="auto-mask" data-kind="skin"><span class="mi">${icon('droplet', 15)}</span><span>Skin<small>warm tones, refined</small></span></button>
      <button class="mask-btn" data-action="auto-mask" data-kind="faces"><span class="mi">${icon('focus', 15)}</span><span>Faces<small>Haar face detector</small></span></button>
      <button class="mask-btn" data-action="detect-objects"><span class="mi">${icon('target', 15)}</span><span>Objects<small>YOLOv8n · pick a box</small></span></button>
    </div>
    <div class="row" style="margin-top:8px"><span class="grow" style="font-size:11px;color:var(--muted)">Edges are refined and feathered, then applied to <b>${esc(sel.name)}</b>.</span><button class="btn quiet sm" data-action="toggle-mask" aria-pressed="${ui.showMask}">${icon(ui.showMask ? 'eye' : 'eyeOff', 14)} ${ui.showMask ? 'Overlay on' : 'Overlay off'}</button></div>
    <div class="slider-row" data-row="autoFeather"><div class="sr-head"><label>Mask feather</label><output data-out="maskFeather">${ui.maskFeather} px</output></div><input type="range" data-ui="maskFeather" min="0" max="20" step="0.5" value="${ui.maskFeather}" style="--fill:${ui.maskFeather / 20 * 100}%" aria-label="Mask feather"></div>
    </div>`;

  if (ui.detections.length) {
    html += `<div class="section"><div class="section-title"><span>Detected objects</span><small>${ui.detections.length} found · click to mask</small></div><div class="chips">
      ${ui.detections.slice(0, 12).map((d, i) => `<button class="chip-pick" data-action="pick-object" data-index="${i}" title="GrabCut mask inside this box">${esc(d.label)} <em>${Math.round(d.confidence * 100)}%</em></button>`).join('')}
      <button class="chip-pick" data-action="clear-detections" title="Dismiss object boxes">${icon('x', 12)} clear</button></div>
      <div class="notice"><span>${icon('target', 15)}</span><div>Boxes are drawn on the photo. Click a box directly on the canvas, or pick a chip — GrabCut turns it into a detailed mask.</div></div></div>`;
  }

  html += `<div class="section"><div class="section-title"><span>Hand tools</span><small>${toolLabel}</small></div><div class="card-soft">
    <div class="segmented" style="width:100%;display:flex">
      <button type="button" style="flex:1;justify-content:center" class="${ui.tool === 'select' ? 'active' : ''}" data-action="tool" data-tool="select">${icon('hand', 14)} Select</button>
      <button type="button" style="flex:1;justify-content:center" class="${ui.tool === 'brush' ? 'active' : ''}" data-action="tool" data-tool="brush">${icon('brush', 14)} Mask</button>
      <button type="button" style="flex:1;justify-content:center" class="${ui.tool === 'retouch' ? 'active' : ''}" data-action="tool" data-tool="retouch">${icon('retouch', 14)} Heal</button>
    </div>
    ${!identity ? `<div class="notice warn" style="margin-top:9px"><span>${icon('info', 15)}</span><div>Reset the frame in Adjust first — brush tools paint on the original canvas coordinates.</div></div>` : ''}
    ${ui.tool === 'brush' ? `<div class="section-title" style="margin-top:12px"><span>Brush mode</span><small>${ui.maskMode === 'add' ? 'reveals the layer effect' : 'hides the layer effect'}</small></div>
      <div class="segmented" style="display:flex"><button type="button" style="flex:1;justify-content:center" class="${ui.maskMode === 'add' ? 'active' : ''}" data-action="mask-mode" data-mode="add"><span class="brush-dot" style="box-shadow:none;margin:0"></span> Add</button><button type="button" style="flex:1;justify-content:center" class="${ui.maskMode === 'subtract' ? 'active' : ''}" data-action="mask-mode" data-mode="subtract"><span class="brush-dot sub" style="box-shadow:none;margin:0"></span> Subtract</button></div>
      <div class="slider-row" data-row="brushSize"><div class="sr-head"><label>Brush size</label><output data-out="brushSize">${Math.round(ui.brushSize / 10)} px</output></div><input type="range" data-ui="brushSize" min="8" max="220" step="2" value="${ui.brushSize}" style="--fill:${(ui.brushSize - 8) / 212 * 100}%" aria-label="Brush size"></div>
      <div class="slider-row" data-row="brushHardness"><div class="sr-head"><label>Brush hardness</label><output data-out="brushHardness">${ui.brushHardness}%</output></div><input type="range" data-ui="brushHardness" min="0" max="100" step="1" value="${ui.brushHardness}" style="--fill:${ui.brushHardness}%" aria-label="Brush hardness"></div>
      <div class="btn-row"><button class="btn ghost sm" data-action="remove-mask" ${sel.mask ? '' : 'disabled'}>${icon('x', 14)} Remove mask</button><button class="btn quiet sm" data-action="tool" data-tool="select">Done</button></div>
      <div class="notice"><span>${icon('brush', 15)}</span><div>Paint over the photo with the blue circle. Hold Space to pan while zoomed. Each stroke is saved as a new mask step — undo brings back the previous shape.</div></div>`
      : ui.tool === 'retouch' ? `<div class="notice" style="margin-top:10px"><span>${icon('retouch', 15)}</span><div>Paint over small distractions such as wires, blemishes or specs. The app heals a new copy and keeps your original untouched; undo restores it.</div></div>
      <div class="slider-row" data-row="brushSize"><div class="sr-head"><label>Retouch brush size</label><output data-out="brushSize">${Math.round(ui.brushSize / 10)} px</output></div><input type="range" data-ui="brushSize" min="8" max="220" step="2" value="${ui.brushSize}" style="--fill:${(ui.brushSize - 8) / 212 * 100}%" aria-label="Retouch brush size"></div>
      <div class="btn-row"><button class="btn quiet sm" data-action="tool" data-tool="select">Done</button></div>`
      : `<div class="notice" style="margin-top:10px"><span>${icon('hand', 15)}</span><div>Select mode: drag to pan when zoomed, click detected boxes to mask objects. Choose <b>Mask</b> to paint a mask, or <b>Heal</b> to retouch.</div></div>`}
    </div></div>`;
  html += `<div class="section"><div class="section-title"><span>Current mask</span><small>${sel.mask ? 'attached' : 'none yet'}</small></div><div class="card-soft"><div class="row between">
      <div class="row"><span class="tag ${sel.mask ? 'blue' : ''}">${icon('mask', 13)} ${sel.mask ? esc(sel.mask.split('_')[0]) + ' mask' : 'No mask'}</span><span style="font-size:11.5px;color:var(--muted)">on ${esc(sel.name)}</span></div>
      ${sel.mask ? `<button class="btn quiet sm danger" data-action="remove-mask">${icon('trash', 14)} Remove</button>` : ''}
    </div>${sel.mask ? `<img alt="Mask preview" src="/api/projects/${pid()}/masks/${esc(sel.mask)}?t=${Date.now()}" style="margin-top:9px;width:100%;max-height:120px;object-fit:contain;background:var(--surface-2);border:1px solid var(--line);border-radius:9px;display:block">` : ''}</div></div>`;
  return html;
}

function renderPresetsPanel() {
  const target = presetTarget();
  let html = panelHead('Starting points', 'Looks', 'A calm starting point — never a locked filter. Every look only sets sliders you can fine-tune.');
  html += `<div class="notice"><span>${icon('sparkle', 15)}</span><div>Looks apply to <b>${esc(target?.name || 'Base Grade')}</b>${target?.id !== 'base' ? ' — the selected adjustment layer.' : '.'} Your previous slider values are kept in history so you can undo.</div></div>`;
  html += `<div class="section" style="margin-top:12px"><div class="preset-grid">${META.presets.map(p => {
    const isActive = isPresetActive(target, p);
    return `<button class="preset-card ${isActive ? 'active' : ''}" data-action="apply-preset" data-preset="${p.id}"><div class="preset-swatch">${p.swatch.map(c => `<i style="background:${c}"></i>`).join('')}</div><b>${esc(p.name)}</b><small>${esc(p.note)}</small></button>`;
  }).join('')}</div></div>`;
  return html;
}
function presetTarget() {
  const sel = selectedLayer();
  if (sel && sel.type === 'adjustment' && !sel.reference_asset) return sel;
  return baseLayer();
}
function isPresetActive(layer, preset) {
  if (!layer) return false;
  const adj = layer.adjustments || {};
  const keys = Object.keys(preset.values);
  if (!keys.length) return META.adjustments.every(s => Math.abs(Number(adj[s.key] ?? 0) - s.default) < 1e-6) && (adj.tone_curve || 'linear') === 'linear' && !keys.length;
  return keys.every(k => k === 'tone_curve' ? (adj[k] || 'linear') === preset.values[k] : Math.abs(Number(adj[k] ?? 0) - Number(preset.values[k])) < 0.6) && META.adjustments.filter(s => !(s.key in preset.values)).every(s => Math.abs(Number(adj[s.key] ?? 0) - s.default) < 0.6);
}

function renderSkyPanel() {
  const skyLayers = state.layers.filter(l => l.type === 'sky');
  let html = panelHead('Atmosphere · clouds · light', 'Sky', 'Swap a flat sky for clean daylight. A precise sky mask is created automatically and kept editable.');
  html += `<div class="section"><div class="card-soft">
    <div class="slider-row" data-row="skyStrength"><div class="sr-head"><label>Sky strength</label><output data-out="skyStrength">${Math.round(ui.skyStrength)}%</output></div><input type="range" data-ui="skyStrength" min="0" max="100" step="1" value="${ui.skyStrength}" style="--fill:${ui.skyStrength}%" aria-label="Sky strength"></div>
    <div class="slider-row" data-row="skyFeather"><div class="sr-head"><label>Edge blend feather</label><output data-out="skyFeather">${Number(ui.skyFeather).toFixed(1)}</output></div><input type="range" data-ui="skyFeather" min="0" max="8" step="0.1" value="${ui.skyFeather}" style="--fill:${ui.skyFeather / 8 * 100}%" aria-label="Sky feather"></div>
    <label class="field inline" style="margin-top:2px"><span>Mirror sky horizontally</span><input type="checkbox" data-ui-check="skyFlip" ${ui.skyFlip ? 'checked' : ''}></label>
    </div><div class="notice"><span>${icon('shield', 15)}</span><div>These settings apply to the next sky you choose. To adjust an existing sky layer, select it in Layers.</div></div></div>`;
  html += `<div class="section"><div class="section-title"><span>Built-in skies</span><small>synthetic plates · upload your own for real skies</small></div><div class="sky-grid">
    ${META.skies.map(s => `<button class="sky-card" data-action="apply-sky" data-sky="${esc(s.id)}" title="Use ${esc(s.name)}"><img src="${s.url}" alt="${esc(s.name)}" loading="lazy"><b>${esc(s.name)}</b></button>`).join('')}
    <button class="sky-card wide" data-action="upload-sky" type="button"><img src="${META.skies[0]?.url || ''}" alt="" style="filter:grayscale(.9)"><span><b style="padding:0;font-size:12px">${icon('upload', 13)} Upload a sky photo</b><span>Your own blue-sky shot gives the most realistic clouds and light. Stored locally.</span></span></button>
  </div></div>`;
  if (skyLayers.length) {
    html += `<div class="section"><div class="section-title"><span>Sky layers</span><small>click to select</small></div><div class="chips">${skyLayers.map(l => `<button class="chip-pick" data-action="select-layer" data-layer="${esc(l.id)}">${icon('cloud', 13)} ${esc(l.name)}</button>`).join('')}</div></div>`;
  }
  html += `<div class="section section-extra"><div class="notice"><span>${icon('info', 15)}</span><div>Sky replacement only changes pixels inside its mask. Foreground edges, glass, and reflections stay as photographed. Remove the mask in Layers to limit or extend where the new sky applies.</div></div></div>`;
  return html;
}

function renderReferencePanel() {
  const refs = state.layers.filter(l => l.reference_asset);
  const sel = selectedLayer();
  let html = panelHead('Palette · contrast · mood', 'Tone reference', 'Match the colour grade and light of a photo you love — textures, faces and composition are untouched.');
  html += `<div class="section"><div class="card-soft"><div class="section-title"><span>Reference grading</span><span class="tag blue">CIELAB statistics</span></div><p style="margin:0 0 10px;font-size:12px;color:var(--muted);line-height:1.5">Upload a reference image. RasterGator reads its light, contrast and colour palette, then maps your photo toward it. Use the strength slider to stay subtle.</p><button class="btn primary wide" data-action="upload-reference">${icon('upload', 15)} Choose reference photo</button><div class="notice"><span>${icon('info', 15)}</span><div>The match is a new adjustment layer — blend it, mask it, lower strength, or undo it. Nothing is baked into the original.</div></div></div></div>`;
  if (refs.length) {
    html += `<div class="section"><div class="section-title"><span>Saved references</span><small>${refs.length} layer${refs.length > 1 ? 's' : ''}</small></div><div class="layer-list">${refs.map(l => {
      const a = l.reference_asset.replace(/^asset:/, '');
      return `<div class="layer-row ${sel?.id === l.id ? 'selected' : ''}" data-layer-row="${esc(l.id)}"><img src="/api/projects/${pid()}/assets/${encodeURIComponent(a)}?t=${Date.now()}" alt="" style="width:42px;height:34px;object-fit:cover;border-radius:7px;border:1px solid var(--line);flex:none"><button class="layer-main" data-action="select-layer" data-layer="${esc(l.id)}"><b>${esc(l.name)}</b><small>strength ${Math.round(l.adjustments?.reference_strength ?? 75)}% · ${l.mask ? 'masked' : 'whole photo'}</small></button><button class="mini-act" data-action="delete-layer" data-layer="${esc(l.id)}" title="Remove reference layer">${icon('trash', 14)}</button></div>`;
    }).join('')}</div></div>`;
  }
  return html;
}


/* ------------------------------------------------------------------ v1.4 AI Studio panel & actions */
function studioSectionOpen(id) {
  if (!ui.studioSections) ui.studioSections = { auto: true, background: true };
  return !!ui.studioSections[id];
}
function expandStudioSection(id) {
  if (!ui.studioSections) ui.studioSections = { auto: true, background: true };
  ui.studioSections[id] = true;
}

function renderStudioPanel() {
  const profiles = META?.studio?.profiles || {};
  const profile = profiles[ui.studioProfile] || Object.values(profiles)[0] || { id: 'natural_correction', name: 'Natural Correction', description: '' };
  const profileOpts = Object.values(profiles).map(p => `<option value="${esc(p.id)}" ${p.id === profile.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('');
  const plan = ui.studioPlan && ui.studioPlan.profile === profile.id ? ui.studioPlan : null;
  const ops = plan ? (plan.operations || []).map(op => `<label class="studio-op ${op.available ? '' : 'disabled'}"><input type="checkbox" data-studio-op value="${esc(op.id)}" ${op.enabled ? 'checked' : ''} ${op.available ? '' : 'disabled'}><span><b>${esc(op.label)}</b><small>${esc(op.reason || '')}</small></span></label>`).join('') : '';
  const diag = plan?.diagnosis ? `<div class="studio-diag"><span>Noise <b>${(plan.diagnosis.noise_confidence * 100).toFixed(0)}%</b></span><span>Face regions <b>${plan.diagnosis.face_regions}</b></span><span>Sky <b>${Math.round(plan.diagnosis.sky_coverage * 100)}%</b></span></div>` : '';
  const sel = selectedLayer();
  const alphaOn = !!state?.alpha;
  const depthMask = state?.depth?.mask || null;
  const textCount = ui.studioTextCandidates?.regions?.length ?? null;
  const runtime = META?.model_runtime || {};
  const provider = runtime.preferred || (runtime.available ? 'CPUExecutionProvider' : 'Runtime unavailable');
  const busy = ui.studioBusy ? 'disabled' : '';
  return `${panelHead('v1.4', 'AI Studio', 'Restore, remove and upscale — each result is a normal reversible layer/asset with history and provenance.', false)}
  <div class="studio-wrap">
    <details class="studio-section" data-studio-section="auto" ${studioSectionOpen('auto') ? 'open' : ''}>
      <summary><span>Auto Enhance v2</span><span class="tag blue">Profile</span></summary>
      <div class="studio-body">
        <label class="field"><span>Starting profile</span><select id="studio-profile">${profileOpts}</select></label>
        <p class="studio-note">${esc(profile.description || '')}</p>
        <p class="studio-note subtle">Natural Correction never runs face reconstruction, neural denoise or upscaling. Restoration stages are separate, optional and previewable.</p>
        ${plan ? `${diag}<div class="studio-ops" id="studio-ops">${ops}</div><p class="studio-note subtle">${esc(plan.plan?.summary || '')}</p>` : ''}
        <div class="btn-row">
          <button class="btn ghost sm" type="button" data-action="studio-analyze" ${busy}>Analyse</button>
          <button class="btn soft sm" type="button" data-action="studio-preview" ${busy}>Preview</button>
          <button class="btn primary sm" type="button" data-action="studio-apply" ${busy}>Apply</button>
        </div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="background" ${studioSectionOpen('background') ? 'open' : ''}>
      <summary><span>Background &amp; transparency</span>${alphaOn ? '<span class="tag green">Alpha active</span>' : ''}</summary>
      <div class="studio-body">
        <label class="field"><span>Matte method</span><select id="studio-bg-method">
          <option value="auto" ${ui.studioBgMethod === 'auto' ? 'selected' : ''}>Auto (BiRefNet if installed, else GrabCut)</option>
          <option value="classic" ${ui.studioBgMethod === 'classic' ? 'selected' : ''}>Classic GrabCut (always available)</option>
          <option value="birefnet" ${ui.studioBgMethod === 'birefnet' ? 'selected' : ''}>BiRefNet Lite (requires explicit model install)</option>
        </select></label>
        <label class="field"><span>Background</span><select id="studio-bg-mode">
          <option value="transparent" ${ui.studioBackgroundMode === 'transparent' ? 'selected' : ''}>Transparent (real alpha)</option>
          <option value="solid" ${ui.studioBackgroundMode === 'solid' ? 'selected' : ''}>Solid colour</option>
          <option value="gradient" ${ui.studioBackgroundMode === 'gradient' ? 'selected' : ''}>Linear gradient</option>
          <option value="image" ${ui.studioBackgroundMode === 'image' ? 'selected' : ''}>Uploaded image</option>
        </select></label>
        <div class="studio-inline"><label class="field"><span>Solid / flattened colour</span><input id="studio-bg-color" type="color" value="${esc(ui.studioBackgroundColor)}"></label>
          <label class="field"><span>Gradient top</span><input id="studio-bg-top" type="color" value="${esc(ui.studioBackgroundTop)}"></label>
          <label class="field"><span>Gradient bottom</span><input id="studio-bg-bottom" type="color" value="${esc(ui.studioBackgroundBottom)}"></label></div>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-bg-upload">${icon('upload', 13)} Background image</button><span class="studio-note subtle">${ui.studioBackgroundAsset ? 'Image background ready' : 'Transparent PNG/WebP preserves real alpha'}</span></div>
        <label class="field"><span>Edge feather (px) <output>${Number(1.2).toFixed(1)}</output></span><input id="studio-bg-feather" type="range" min="0" max="8" step="0.2" value="1.2"></label>
        <button class="btn primary sm wide" type="button" data-action="studio-background" ${busy}>Remove background</button>
      </div>
    </details>

    <details class="studio-section" data-studio-section="cleanup" ${studioSectionOpen('cleanup') ? 'open' : ''}>
      <summary><span>Object, text &amp; watermark cleanup</span></summary>
      <div class="studio-body">
        <label class="field"><span>Inpainting method</span><select id="studio-inpaint-method">
          <option value="auto" ${ui.studioInpaintMethod === 'auto' ? 'selected' : ''}>Auto (MI-GAN if installed, else Telea)</option>
          <option value="telea" ${ui.studioInpaintMethod === 'telea' ? 'selected' : ''}>Telea inpainting (classic)</option>
          <option value="migan" ${ui.studioInpaintMethod === 'migan' ? 'selected' : ''}>MI-GAN (requires explicit model install)</option>
        </select></label>
        <p class="studio-note subtle">Select an explicit region first; inpainting preview/apply never silently erases unselected pixels. Pixels outside the mask stay exact.</p>
        <div class="studio-inline four"><label class="field"><span>Box X</span><input id="studio-box-x" type="number" min="0" max="1" step="0.01" value="0.35"></label><label class="field"><span>Y</span><input id="studio-box-y" type="number" min="0" max="1" step="0.01" value="0.35"></label><label class="field"><span>W</span><input id="studio-box-w" type="number" min="0.01" max="1" step="0.01" value="0.3"></label><label class="field"><span>H</span><input id="studio-box-h" type="number" min="0.01" max="1" step="0.01" value="0.3"></label></div>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-remove-box" ${busy}>Remove boxed region</button><button class="btn ghost sm" type="button" data-action="studio-remove-mask" ${busy} ${sel?.mask ? '' : 'disabled'}>Use selected layer mask</button></div>
        <div class="btn-row"><button class="btn soft sm" type="button" data-action="studio-detect-text" ${busy}>Detect text candidates</button>${textCount ? `<button class="btn ghost sm" type="button" data-action="studio-clean-text" ${busy}>Clean ${textCount} candidate region${textCount === 1 ? '' : 's'}</button>` : ''}</div>
        ${textCount ? `<p class="studio-note subtle">${textCount} text-like region(s) found by classic MSER fallback. Review the list before cleanup; detection is a suggestion, never automatic deletion.</p>` : ''}
      </div>
    </details>

    <details class="studio-section" data-studio-section="heal" ${studioSectionOpen('heal') ? 'open' : ''}>
      <summary><span>Heal &amp; Clone brush</span>${ui.healCloneMode !== 'legacy' ? `<span class="tag blue">${esc(ui.healCloneMode)}</span>` : ''}</summary>
      <div class="studio-body">
        <p class="studio-note subtle">Pick a mode, then paint with the Retouch tool (R). Heal repairs via Telea; Clone copies from the source point onto a new immutable asset. Undo/history apply automatically.</p>
        <div class="studio-inline"><label class="field"><span>Clone source X</span><input id="studio-clone-sx" type="number" min="0" max="1" step="0.01" value="${esc(ui.healCloneSource.x)}"></label><label class="field"><span>Source Y</span><input id="studio-clone-sy" type="number" min="0" max="1" step="0.01" value="${esc(ui.healCloneSource.y)}"></label></div>
        <div class="btn-row"><button class="btn ${ui.healCloneMode === 'heal' ? 'soft' : 'ghost'} sm" type="button" data-action="studio-heal-mode" data-mode="heal">${icon('retouch', 13)} Heal brush</button><button class="btn ${ui.healCloneMode === 'clone' ? 'soft' : 'ghost'} sm" type="button" data-action="studio-heal-mode" data-mode="clone">${icon('copy', 13)} Clone brush</button><button class="btn quiet sm" type="button" data-action="studio-heal-mode" data-mode="legacy">Standard retouch</button></div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="denoise" ${studioSectionOpen('denoise') ? 'open' : ''}>
      <summary><span>AI Denoise</span></summary>
      <div class="studio-body">
        <label class="field"><span>Strength <output id="studio-denoise-strength-out">45%</output></span><input id="studio-denoise-strength" type="range" min="0" max="100" step="1" value="45"></label>
        <label class="field"><span>Noise focus</span><select id="studio-denoise-mode"><option value="balanced">Balanced</option><option value="colour">Colour noise</option><option value="luminance">Luminance noise</option></select></label>
        <label class="field"><span>Texture preservation <output id="studio-denoise-texture-out">55%</output></span><input id="studio-denoise-texture" type="range" min="0" max="100" step="1" value="55"></label>
        <p class="studio-note subtle">FFDNet is not installed by default; this uses deterministic OpenCV non-local means and records the actual method in provenance.</p>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-denoise-preview" ${busy}>Preview</button><button class="btn primary sm" type="button" data-action="studio-denoise-apply" ${busy}>Apply denoise</button></div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="upscale" ${studioSectionOpen('upscale') ? 'open' : ''}>
      <summary><span>Upscale</span></summary>
      <div class="studio-body">
        <div class="studio-inline"><label class="field"><span>Scale</span><select id="studio-upscale-scale"><option value="2">2×</option><option value="4">4×</option><option value="custom">Custom size</option></select></label><label class="field"><span>Width px</span><input id="studio-upscale-width" type="number" min="16" max="16384" placeholder="auto"></label><label class="field"><span>Height px</span><input id="studio-upscale-height" type="number" min="16" max="16384" placeholder="auto"></label></div>
        <label class="studio-check"><input id="studio-upscale-sharpen" type="checkbox" checked> Restrained detail pass</label>
        <p class="studio-note subtle">No cleared neural super-resolution artifact is shipped; deterministic Lanczos upscale is used and labelled honestly. Output updates canvas dimensions and exports at the new size.</p>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-upscale-preview" ${busy}>Preview</button><button class="btn primary sm" type="button" data-action="studio-upscale-apply" ${busy}>Apply upscale</button></div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="face" ${studioSectionOpen('face') ? 'open' : ''}>
      <summary><span>Portrait face detail</span><span class="tag">Opt-in</span></summary>
      <div class="studio-body">
        <label class="field"><span>Strength <output id="studio-face-out">35%</output></span><input id="studio-face-strength" type="range" min="0" max="100" step="1" value="35"></label>
        <p class="studio-note subtle">No generative face restoration model is installed. This locally adjusts contrast/detail inside detected faces only; it cannot recover true missing facial features and never claims to.</p>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-face-preview" ${busy}>Preview</button><button class="btn primary sm" type="button" data-action="studio-face-apply" ${busy}>Apply face detail</button></div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="depth" ${studioSectionOpen('depth') ? 'open' : ''}>
      <summary><span>Depth mask &amp; lens blur</span></summary>
      <div class="studio-body">
        <p class="studio-note subtle">${depthMask ? 'Depth mask generated. Relative depth is approximate.' : 'Generate an editable depth proxy mask, then apply depth-aware blur.'}</p>
        <div class="studio-inline"><label class="field"><span>Focus plane</span><input id="studio-depth-focus" type="number" min="0" max="1" step="0.05" value="0.5"></label><label class="field"><span>Falloff</span><input id="studio-depth-falloff" type="number" min="0.05" max="1" step="0.05" value="0.25"></label><label class="field"><span>Blur strength</span><input id="studio-depth-strength" type="range" min="0" max="100" value="40"></label></div>
        <div class="btn-row"><button class="btn ghost sm" type="button" data-action="studio-depth-generate" ${busy}>Generate depth mask</button><button class="btn soft sm" type="button" data-action="studio-depth-blur" ${busy} ${depthMask ? '' : 'disabled'}>Apply depth blur</button></div>
      </div>
    </details>

    <details class="studio-section" data-studio-section="models" ${studioSectionOpen('models') ? 'open' : ''}>
      <summary><span>Models &amp; hardware</span><span class="tag">${runtime.available ? esc(provider.replace('ExecutionProvider', '')) : 'CPU'}</span></summary>
      <div class="studio-body">
        <p class="studio-note subtle">ONNX Runtime: <b>${runtime.available ? esc(runtime.version || 'available') : 'not available'}</b> · Provider: <b>${esc(provider)}</b>. Models are opt-in downloads with SHA-256 verification; none load at startup.</p>
        <button class="btn soft sm wide" type="button" data-action="models-open">Open Model Manager</button>
      </div>
    </details>
  </div>`;
}

function studioReadNumber(id, fallback) { const el = document.getElementById(id); const v = el ? Number(el.value) : NaN; return Number.isFinite(v) ? v : fallback; }
function studioSelectedOps() {
  if (!ui.studioPlan) return null;
  return $$('#studio-ops input[data-studio-op]:checked').map(i => i.value);
}
function openPreviewModal(title, url, meta = '') {
  ui.modalReturnFocus = document.activeElement;
  ui.modalKind = 'preview';
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = 'preview';
  root.setAttribute('aria-label', title);
  root.innerHTML = `<div class="modal-card wide preview-modal" role="document"><div class="modal-head"><div><h2>${esc(title)}</h2><p>${esc(meta)}</p></div><button class="icon-btn" type="button" data-action="preview-close" aria-label="Close preview">${icon('x', 18)}</button></div><div class="modal-body preview-body" style="background:repeating-conic-gradient(#dfe7f7 0% 25%, #f4f7fd 0% 50%) 50% / 18px 18px"><img src="${url}" alt="${esc(title)} preview" style="max-width:100%;height:auto;display:block;margin:auto;border-radius:8px"></div><div class="modal-foot"><span class="about-foot-note">Preview is not applied to the project until you choose Apply.</span><button class="btn primary" type="button" data-action="preview-close">Close</button></div></div>`;
  root.onclick = (ev) => { if (ev.target === root) closeModalRoot(); };
  $('#modal-close-v14')?.focus?.();
}
async function runStudioProfile(action) {
  if (!state || ui.studioBusy) return;
  const startId = state.id;
  const selEl = document.getElementById('studio-profile');
  const profile = selEl?.value || ui.studioProfile || 'natural_correction';
  ui.studioProfile = profile;
  if (!(await prepareServerAction()) || !state || state.id !== startId) return;
  const prefs = { ...autoAePrefs(), preserve_texture: true };
  const body = { profile, preferences: prefs };
  const checkedOps = studioSelectedOps();
  if (action !== 'analyze' && checkedOps !== null) body.operations = checkedOps;
  ui.studioBusy = true; setStatus(action === 'analyze' ? 'Analysing restoration plan.' : action === 'preview' ? 'Rendering studio preview.' : 'Applying studio plan.');
  let pushed = false;
  try {
    if (action === 'analyze') {
      const plan = await api(`/api/projects/${startId}/studio/auto-enhance/analyze`, { method: 'POST', body });
      if (!state || state.id !== startId) return;
      ui.studioPlan = plan; renderLeftPanel();
      setStatus(`${plan.profile_name} analysed — ${plan.operations.filter(o => o.enabled).length} stage(s) ready`);
      toast(`${plan.profile_name} plan ready. Toggle stages, then Preview or Apply.`, 'success');
    } else if (action === 'preview') {
      const res = await api(`/api/projects/${startId}/studio/auto-enhance/preview`, { method: 'POST', body });
      const blob = await res.blob();
      if (!state || state.id !== startId) return;
      const url = URL.createObjectURL(blob);
      openPreviewModal(`${ui.studioPlan?.profile_name || profile} preview`, url, 'Preview rendered at proxy resolution. Nothing has been committed.');
      setStatus('Preview generated — Apply uses full-resolution assets and a single history revision');
    } else {
      pushHistory(); pushed = true;
      const res = await api(`/api/projects/${startId}/studio/auto-enhance/apply`, { method: 'POST', body });
      if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
      if (!res.changed) { if (pushed) popHistory(); toast('No matching changes were applied.', 'info'); renderAll(); return; }
      adoptDoc(res.project, { preserveView: true }); ui.maskCache.clear(); invalidateViewCaches(true);
      ui.studioPlan = res.plan || null; setSaveState('saved');
      renderAll(); await Promise.all([loadPreview(), loadHistogram()]); scheduleScopes(0);
      const appliedName = res.profile_name || 'Studio profile';
      setStatus(`${appliedName} applied as one reversible revision`);
      toast(`${appliedName} applied. Undo or history restore is available.`, 'success');
    }
  } catch (e) {
    if (pushed) popHistory();
    toast(e.message || 'Studio operation failed', 'error');
  } finally {
    if (state && state.id === startId) { ui.studioBusy = false; renderLeftPanel(); }
    else ui.studioBusy = false;
  }
}
async function runStudioBackground(modeOverride = null) {
  if (!state || ui.studioBusy) return;
  const startId = state.id;
  if (!(await prepareServerAction()) || !state || state.id !== startId) return;
  ui.studioBgMethod = document.getElementById('studio-bg-method')?.value || 'auto';
  ui.studioBackgroundMode = document.getElementById('studio-bg-mode')?.value || 'transparent';
  ui.studioBackgroundColor = document.getElementById('studio-bg-color')?.value || '#ffffff';
  ui.studioBackgroundTop = document.getElementById('studio-bg-top')?.value || '#f5f8ff';
  ui.studioBackgroundBottom = document.getElementById('studio-bg-bottom')?.value || '#cddaf0';
  const mode = modeOverride || ui.studioBackgroundMode;
  const background = mode === 'transparent' ? { mode: 'transparent' } : mode === 'solid' ? { mode: 'solid', color: ui.studioBackgroundColor } : mode === 'gradient' ? { mode: 'gradient', top: ui.studioBackgroundTop, bottom: ui.studioBackgroundBottom } : { mode: 'image', asset: ui.studioBackgroundAsset, scale: 1.0, offset_x: 0, offset_y: 0 };
  if (mode === 'image' && !ui.studioBackgroundAsset) { toast('Upload a background image first.', 'info'); return; }
  ui.studioBusy = true; let pushed = false;
  try {
    pushHistory(); pushed = true;
    const res = await api(`/api/projects/${startId}/studio/background`, { method: 'POST', body: { method: ui.studioBgMethod, feather: studioReadNumber('studio-bg-feather', 1.2), background } });
    if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
    adoptDoc(res.project, { preserveView: true }); ui.maskCache.clear(); invalidateViewCaches(true); setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]); scheduleScopes(0);
    setStatus(`Background removed — ${res.method}${res.provider ? ` (${res.provider})` : ''}`);
    toast('Background removed with real alpha. Export PNG/WebP to keep transparency.', 'success');
  } catch (e) { if (pushed) popHistory(); toast(`Background removal failed: ${e.message}`, 'error'); }
  finally { if (state && state.id === startId) { ui.studioBusy = false; renderLeftPanel(); } else ui.studioBusy = false; }
}
async function runStudioObjectRemove(useMask = false, boxes = null, actionLabel = 'Object removed') {
  if (!state || ui.studioBusy) return;
  const startId = state.id;
  if (useMask) { const l = selectedLayer(); if (!l?.mask) { toast('Selected layer has no mask.', 'info'); return; } }
  if (!(await prepareServerAction()) || !state || state.id !== startId) return;
  const sel = selectedLayer();
  const method = document.getElementById('studio-inpaint-method')?.value || 'auto';
  ui.studioInpaintMethod = method;
  const body = { method };
  if (useMask) body.mask_id = sel.mask;
  else if (boxes) body.boxes = boxes;
  else {
    const x = studioReadNumber('studio-box-x', .35), y = studioReadNumber('studio-box-y', .35), w = studioReadNumber('studio-box-w', .3), h = studioReadNumber('studio-box-h', .3);
    if (w <= 0 || h <= 0) { toast('Box width and height must be positive.', 'info'); return; }
    body.boxes = [[x, y, w, h]];
  }
  ui.studioBusy = true; let pushed = false;
  try {
    pushHistory(); pushed = true;
    const res = await api(`/api/projects/${startId}/studio/object-remove`, { method: 'POST', body });
    if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
    adoptDoc(res.project, { preserveView: true }); ui.maskCache.clear(); invalidateViewCaches(true); setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]); scheduleScopes(0);
    setStatus(`${actionLabel} — ${res.method}${res.provider ? ` (${res.provider})` : ''}`);
    toast(`${actionLabel}. Outside pixels preserved exactly. Undo is available.`, 'success');
  } catch (e) { if (pushed) popHistory(); toast(`Cleanup failed: ${e.message}`, 'error'); }
  finally { if (state && state.id === startId) { ui.studioBusy = false; renderLeftPanel(); } else ui.studioBusy = false; }
}
async function runStudioDetectText() {
  if (!state || ui.studioBusy) return;
  await prepareServerAction();
  ui.studioBusy = true;
  try {
    const res = await api(`/api/projects/${state.id}/studio/detect-text`, { method: 'POST', body: {} });
    ui.studioTextCandidates = res;
    toast(res.count ? `${res.count} candidate text region(s) found — review before cleanup.` : 'No text-like regions found.', 'info');
  } catch (e) { toast(`Text candidate detection failed: ${e.message}`, 'error'); }
  finally { ui.studioBusy = false; renderLeftPanel(); }
}
async function runStudioCleanText() {
  const boxes = (ui.studioTextCandidates?.regions || []).map(r => [r.x, r.y, r.w, r.h]);
  if (!boxes.length) { toast('No text candidates to clean.', 'info'); return; }
  await runStudioObjectRemove(false, boxes, 'Detected text regions cleaned');
  ui.studioTextCandidates = null;
}
async function runStudioBackgroundUpload(file) {
  if (!file || !state) return;
  ui.studioBusy = true;
  try {
    const fd = new FormData(); fd.append('file', file);
    const res = await api(`/api/projects/${state.id}/studio/background-asset`, { method: 'POST', body: fd });
    ui.studioBackgroundAsset = res.asset; ui.studioBackgroundMode = 'image';
    toast('Background image ready — choose Remove background to apply.', 'success');
  } catch (e) { toast(`Background upload failed: ${e.message}`, 'error'); }
  finally { ui.studioBusy = false; renderLeftPanel(); }
}
async function runStudioHealMode(mode) {
  if (!state) return;
  ui.healCloneMode = mode;
  if (mode === 'heal' || mode === 'clone') {
    ui.healCloneSource = { x: studioReadNumber('studio-clone-sx', .75), y: studioReadNumber('studio-clone-sy', .75) };
    if (!isIdentityTransform()) { toast('Reset the frame before using Heal/Clone brush.', 'info'); return; }
    ui.aePick = false; ui.tool = 'retouch'; ui.draft = null; ui.cursor = null;
    setCalmMessage(mode === 'clone' ? 'Clone brush ready. Choose a source point in AI Studio, then paint over the target.' : 'Heal brush ready. Paint over a small defect; it is removed on a safe copy.');
  } else setCalmMessage('Standard retouch mode restored.');
  renderAll(); scheduleOverlay();
}
function studioDenoiseOpts() {
  return { strength: studioReadNumber('studio-denoise-strength', 45), mode: document.getElementById('studio-denoise-mode')?.value || 'balanced', preserve_texture: studioReadNumber('studio-denoise-texture', 55) };
}
function studioUpscaleOpts() {
  const scaleSel = document.getElementById('studio-upscale-scale')?.value || '2';
  const w = document.getElementById('studio-upscale-width')?.value, h = document.getElementById('studio-upscale-height')?.value;
  const body = { scale: scaleSel === 'custom' ? 2 : Number(scaleSel), sharpen: !!document.getElementById('studio-upscale-sharpen')?.checked };
  if (scaleSel === 'custom') { if (w) body.width = Number(w); if (h) body.height = Number(h); if (!w && !h) { body.scale = 2; } }
  return body;
}
async function runStudioSimple(tool, action) {
  if (!state || ui.studioBusy) return;
  const startId = state.id;
  if (!(await prepareServerAction()) || !state || state.id !== startId) return;
  let endpoint = `/api/projects/${startId}/studio/${tool}`;
  let body = tool === 'denoise' ? studioDenoiseOpts() : tool === 'upscale' ? studioUpscaleOpts() : { strength: studioReadNumber('studio-face-strength', 35) };
  if (action === 'preview') body.preview = true;
  ui.studioBusy = true; let pushed = false;
  try {
    if (action === 'preview') {
      const res = await api(endpoint, { method: 'POST', body });
      const blob = await res.blob();
      if (!state || state.id !== startId) return;
      openPreviewModal(`${tool === 'denoise' ? 'AI Denoise' : tool === 'upscale' ? 'Upscale' : 'Face detail'} preview`, URL.createObjectURL(blob), 'Preview only — nothing has been applied to the project.');
      setStatus('Preview ready');
    } else {
      pushHistory(); pushed = true;
      const res = await api(endpoint, { method: 'POST', body });
      if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
      adoptDoc(res.project, { preserveView: false }); ui.maskCache.clear(); invalidateViewCaches(true); setSaveState('saved');
      renderAll(); await Promise.all([loadPreview(), loadHistogram()]); scheduleScopes(0);
      const detail = res.output_size ? ` → ${res.output_size[0]}×${res.output_size[1]}` : '';
      setStatus(`${tool === 'denoise' ? 'Denoise' : tool === 'upscale' ? 'Upscale' : 'Face detail'} applied${detail} (${res.method})`);
      toast(tool === 'face_restore' ? 'Face detail applied with the honest local-detail fallback. No synthetic face model was used.' : 'Applied as a new reversible asset/revision.', 'success');
    }
  } catch (e) { if (pushed) popHistory(); toast(`${tool} failed: ${e.message}`, 'error'); }
  finally { if (state && state.id === startId) { ui.studioBusy = false; renderLeftPanel(); } else ui.studioBusy = false; }
}
async function runStudioDepth(generate) {
  if (!state || ui.studioBusy) return;
  const startId = state.id;
  if (!(await prepareServerAction()) || !state || state.id !== startId) return;
  ui.studioBusy = true; let pushed = false;
  try {
    pushHistory(); pushed = true;
    if (generate) {
      const res = await api(`/api/projects/${startId}/studio/depth`, { method: 'POST', body: {} });
      if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
      ui.studioDepthResult = res; adoptDoc(res.project, { preserveView: true }); setSaveState('saved');
      renderAll(); await loadPreview(); setStatus(`Depth mask ready (${res.method})`);
      toast('Approximate depth mask generated and saved as a revision. Inspect before using lens blur.', 'success');
    } else {
      const body = { focus: studioReadNumber('studio-depth-focus', .5), falloff: studioReadNumber('studio-depth-falloff', .25), strength: studioReadNumber('studio-depth-strength', 40) };
      const res = await api(`/api/projects/${startId}/studio/depth-blur`, { method: 'POST', body });
      if (!state || state.id !== startId) { if (pushed) popHistory(); return; }
      adoptDoc(res.project, { preserveView: true }); ui.maskCache.clear(); invalidateViewCaches(true); setSaveState('saved');
      renderAll(); await Promise.all([loadPreview(), loadHistogram()]); scheduleScopes(0); toast('Depth-aware blur applied as a reversible asset revision.', 'success');
    }
  } catch (e) { if (pushed) popHistory(); toast(`Depth operation failed: ${e.message}`, 'error'); }
  finally { if (state && state.id === startId) { ui.studioBusy = false; renderLeftPanel(); } else ui.studioBusy = false; }
}


/* ------------------------------------------------------------------ v1.4 Model Manager */
function fmtModelBytes(n) {
  n = Number(n) || 0;
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}
function modelsRuntimeText() {
  const rt = (ui.modelsData && ui.modelsData.runtime) || META?.model_runtime || {};
  if (!rt.available) return 'ONNX Runtime not installed — classic fallbacks remain active.';
  return `ONNX Runtime ${rt.version || ''} · preferred ${rt.preferred || 'CPUExecutionProvider'} · available: ${(rt.providers || []).join(', ')}`;
}
function renderModelsModal() {
  if (ui.modalKind !== 'models') return;
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = 'models';
  root.setAttribute('aria-label', 'Model manager and runtime');
  const data = ui.modelsData;
  const job = ui.modelJobData;
  const models = data?.models || [];
  const rows = models.length ? models.map(m => {
    const status = m.status || 'unknown';
    const tone = status === 'installed' ? 'success' : status === 'available' ? 'info' : status === 'disabled' || status === 'restricted' || status === 'license_review' ? 'warning' : 'neutral';
    const actions = [];
    if (m.status === 'installed') {
      actions.push(`<button class="btn ghost sm" type="button" data-action="model-verify" data-model="${esc(m.id)}">Verify</button>`);
      actions.push(`<button class="btn ghost sm" type="button" data-action="model-disable" data-model="${esc(m.id)}">Disable</button>`);
      actions.push(`<button class="btn quiet sm danger" type="button" data-action="model-remove" data-model="${esc(m.id)}">Remove</button>`);
    } else if (m.status === 'disabled') {
      actions.push(`<button class="btn soft sm" type="button" data-action="model-enable" data-model="${esc(m.id)}">Enable</button>`);
      actions.push(`<button class="btn quiet sm danger" type="button" data-action="model-remove" data-model="${esc(m.id)}">Remove</button>`);
    } else if (m.status === 'corrupt') {
      if (m.installable && m.download_url && m.sha256) actions.push(`<button class="btn soft sm" type="button" data-action="model-install" data-model="${esc(m.id)}">Reinstall</button>`);
      actions.push(`<button class="btn quiet sm danger" type="button" data-action="model-remove" data-model="${esc(m.id)}">Remove</button>`);
    } else if (m.installable && m.download_url && m.sha256) {
      actions.push(`<button class="btn primary sm" type="button" data-action="model-install" data-model="${esc(m.id)}">${icon('download', 13)} Install (${fmtModelBytes(m.size_bytes)})</button>`);
    }
    return `<article class="model-row" data-model-row="${esc(m.id)}">
      <div class="model-main">
        <div class="model-title"><b>${esc(m.name)}</b><span class="oc-badge" data-tone="${tone}">${esc(status.replace(/_/g, ' '))}</span><span class="model-task">${esc(m.task || '')}</span></div>
        <p class="model-desc">${esc(m.capability || m.notices || '')}</p>
        <div class="model-meta"><span>${fmtModelBytes(m.size_bytes)}</span><span>Code: ${esc(m.code_license || '—')}</span><span>Weights: ${esc(m.weights_license || '—')}</span><span>Rev: ${esc((m.revision || '—').slice(0, 12))}</span></div>
        ${m.status_detail ? `<div class="model-status-note">${esc(m.status_detail)}</div>` : ''}
        ${m.notices ? `<div class="model-notices">${esc(m.notices)}</div>` : ''}
      </div>
      <div class="model-actions">${actions.join('')}</div>
    </article>`;
  }).join('') : `<div class="pop-empty">Loading model registry…</div>`;
  const jobModel = job?.metadata?.model_id || '';
  const jobHtml = job ? `<div class="model-job" role="status"><div class="row"><b>${esc(job.kind || 'Model task')}</b><span>${esc(job.status)} · ${esc(job.stage || '')} ${Math.round((job.progress || 0) * 100)}%</span></div><div class="history-meter"><i style="width:${Math.round((job.progress || 0) * 100)}%"></i></div><p class="studio-note subtle">${esc(job.message || '')}</p>${job.error ? `<p class="history-warning">${esc(job.error)}</p>` : ''}<div class="btn-row">${job.status === 'queued' || job.status === 'running' ? `<button class="btn ghost sm" type="button" data-action="model-job-cancel">Cancel download</button>` : ''}${(job.status === 'failed' || job.status === 'cancelled') && jobModel ? `<button class="btn soft sm" type="button" data-action="model-install" data-model="${esc(jobModel)}">Retry install</button>` : ''}</div></div>` : '';
  root.innerHTML = `<div class="modal-card wide models-modal" role="document">
    <div class="modal-head"><div><p class="panel-kicker">Local-first model runtime</p><h2>Model Manager</h2><p>Models are optional and never downloaded or loaded automatically. Downloads use pinned HTTPS sources, temporary staging and SHA-256 verification; missing or corrupt models never block the editor.</p></div><button class="icon-btn" type="button" data-action="models-close" aria-label="Close model manager">${icon('x', 18)}</button></div>
    <div class="modal-body models-body">
      <div class="model-runtime"><span>${esc(modelsRuntimeText())}</span><span>${fmtModelBytes(data?.storage_usage_bytes || 0)} used</span></div>
      ${jobHtml}
      <div class="model-list">${rows}</div>
      <p class="history-offline-note">Curated priorities: MI-GAN removal and BiRefNet Lite mattes are installable with verified MIT artifacts. FFDNet, Real-ESRGAN, MediaPipe, GFPGAN, SAM 2, PaddleOCR and other candidates stay non-installable until artifact hashes, runtime adapters and weight licences are verified. Non-commercial/restricted weights (CodeFormer, BRIA RMBG, DFDNet) are never downloaded in the default build.</p>
    </div>
    <div class="modal-foot"><span class="about-foot-note">No model is loaded at startup; sessions are lazily loaded and cache-bounded.</span><button class="btn soft" type="button" data-action="model-unload">Unload sessions</button><button class="btn primary" type="button" data-action="models-close">Close</button></div>
  </div>`;
  root.onclick = (ev) => { if (ev.target === root) closeModalRoot(); };
}
async function loadModelsData() {
  try {
    ui.modelsData = await api('/api/models');
    if (ui.modalKind === 'models') renderModelsModal();
    return ui.modelsData;
  } catch (e) { toast(`Could not load model registry: ${e.message}`, 'error'); return null; }
}
function openModelsModal() {
  closePopovers();
  ui.modalReturnFocus = document.activeElement;
  ui.modalKind = 'models';
  ui.modelsData = ui.modelsData || null;
  renderModelsModal();
  try { document.querySelector('.models-modal .icon-btn')?.focus({ preventScroll: true }); } catch (_) {}
  loadModelsData();
  if (ui.modelInstallJob) pollModelJob(ui.modelInstallJob);
}
let modelPollTimer = null;
async function pollModelJob(jobId) {
  clearTimeout(modelPollTimer);
  if (!jobId) return;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    ui.modelJobData = job;
    if (ui.modalKind === 'models') renderModelsModal();
    if (['queued', 'running'].includes(job.status)) {
      modelPollTimer = setTimeout(() => pollModelJob(jobId), 450);
    } else {
      ui.modelInstallJob = null;
      await loadModelsData();
      if (ui.modalKind === 'models') { ui.modelJobData = job; renderModelsModal(); }
      if (job.status === 'succeeded') toast('Model downloaded and verified.', 'success');
      else if (job.status === 'cancelled') toast('Model download cancelled.', 'info');
      else toast(`Model download failed: ${job.error || 'unknown error'}`, 'error');
    }
  } catch (e) { modelPollTimer = setTimeout(() => pollModelJob(jobId), 900); }
}
async function onModelAction(action, el) {
  const id = el.dataset.model;
  try {
    if (action === 'model-install' && id) {
      const res = await api(`/api/models/${encodeURIComponent(id)}/install`, { method: 'POST', body: {} });
      if (res.already_installed) { toast('Model is already installed and verified.', 'info'); await loadModelsData(); return; }
      ui.modelInstallJob = res.job_id; ui.modelJobData = res.job || null;
      renderModelsModal(); pollModelJob(res.job_id);
    } else if (action === 'model-job-cancel' && ui.modelInstallJob) {
      await api(`/api/jobs/${encodeURIComponent(ui.modelInstallJob)}/cancel`, { method: 'POST', body: {} });
    } else if (action === 'model-remove' && id) {
      if (!confirm('Remove this downloaded model file? The manifest entry stays and can be reinstalled later.')) return;
      const res = await api(`/api/models/${encodeURIComponent(id)}`, { method: 'DELETE' });
      toast(res.removed ? 'Model file removed.' : 'Model was not installed.', 'info');
      await loadModelsData();
    } else if (action === 'model-disable' && id) {
      await api(`/api/models/${encodeURIComponent(id)}/disable`, { method: 'POST', body: {} });
      await loadModelsData(); toast('Model disabled; it will not load until re-enabled.', 'info');
    } else if (action === 'model-enable' && id) {
      await api(`/api/models/${encodeURIComponent(id)}/enable`, { method: 'POST', body: {} });
      await loadModelsData(); toast('Model enabled.', 'info');
    } else if (action === 'model-verify' && id) {
      const res = await api(`/api/models/${encodeURIComponent(id)}/verify`, { method: 'POST', body: {} });
      toast(res.valid ? 'Model checksum verified.' : `Model verification failed: ${res.reason || res.status}`, res.valid ? 'success' : 'error');
      await loadModelsData();
    } else if (action === 'model-unload') {
      const res = await api('/api/models/unload', { method: 'POST', body: {} });
      toast(`Unloaded ${res.unloaded || 0} model session(s).`, 'info');
    } else if (action === 'models-close') {
      closeModalRoot();
    }
  } catch (e) { toast(e.message || 'Model action failed', 'error'); }
}
function onUtilityClick(ev) {
  const tr = ev.target.closest('[data-action]'); if (!tr) return;
  const action = tr.dataset.action || '';
  if (action === 'preview-close') { ev.preventDefault(); closeModalRoot(); return; }
  if (action.startsWith('model-') || action === 'models-close') { ev.preventDefault(); onModelAction(action, tr); }
}

/* ------------------------------------------------------------------ first-launch chooser & templates */
const WELCOME_TASKS = [
  ['enhance', 'Enhance a photo', 'natural_photo'],
  ['restore', 'Restore old / low-quality', 'old_photo'],
  ['portrait', 'Edit a portrait', 'portrait'],
  ['background', 'Remove background', 'transparent_asset'],
  ['remove', 'Remove object or text', 'remove_object'],
  ['product', 'Prepare a product image', 'product_cutout'],
  ['precision', 'Open precision editor', 'blank_precision'],
];
const WELCOME_TEMPLATES = [
  ['natural_photo', 'Natural Photo'], ['portrait', 'Portrait'], ['low_light', 'Low Light'], ['old_photo', 'Old Photo'],
  ['landscape', 'Landscape'], ['product_cutout', 'Product Cutout'], ['social_web', 'Social / Web Image'],
  ['transparent_asset', 'Transparent Asset'], ['print_prep', 'Print Preparation'], ['blank_precision', 'Blank Precision Project'],
];
const welcomeEnabled = () => localStorage.getItem('rg-welcome-enabled') !== '0';
const welcomeDone = () => localStorage.getItem('rg-welcome-done') === '1';
function renderWelcomeChooser(force = false) {
  const el = document.getElementById('welcome-chooser'); if (!el) return;
  const show = !!force || (welcomeEnabled() && !welcomeDone());
  ui.welcomeVisible = show;
  el.classList.toggle('hidden', !show);
  if (!show) return;
  el.innerHTML = `<div class="welcome-card">
    <div class="welcome-head"><b>What would you like to do?</b><button class="btn quiet sm" type="button" data-welcome-skip>Skip</button></div>
    <div class="welcome-tasks">${WELCOME_TASKS.map(([id, label]) => `<button class="welcome-task" type="button" data-welcome-task="${id}">${esc(label)}</button>`).join('')}</div>
    <div class="welcome-templates"><label class="field"><span>Or start from a template</span><select id="welcome-template"><option value="">Choose a template…</option>${WELCOME_TEMPLATES.map(([id, label]) => `<option value="${id}">${esc(label)}</option>`).join('')}</select></label><button class="btn soft sm" type="button" data-welcome-template-go>Open photo</button></div>
    <p class="welcome-note">First-launch help only. Skip remembers your choice; templates create ordinary reversible RasterGator projects.</p>
  </div>`;
  el.querySelector('[data-welcome-skip]').onclick = () => { localStorage.setItem('rg-welcome-done', '1'); renderWelcomeChooser(); };
  el.querySelectorAll('[data-welcome-task]').forEach(b => b.onclick = () => {
    const found = WELCOME_TASKS.find(t => t[0] === b.dataset.welcomeTask);
    if (found) startWelcomeFlow(found[0], found[2]);
  });
  const go = () => { const val = document.getElementById('welcome-template')?.value; if (val) startWelcomeFlow(null, val); else toast('Choose a template first, or pick a task above.', 'info'); };
  el.querySelector('[data-welcome-template-go]').onclick = go;
  document.getElementById('welcome-template').onchange = (ev) => { if (ev.target.value) startWelcomeFlow(null, ev.target.value); };
}
function startWelcomeFlow(task, template) {
  ui.pendingFlow = { task, template: template || 'natural_photo' };
  localStorage.setItem('rg-welcome-done', '1');
  renderWelcomeChooser();
  if (els.fileImport) els.fileImport.click();
}
async function applyPendingFlow(doc) {
  const flow = ui.pendingFlow; ui.pendingFlow = null;
  if (!flow || !state || state.id !== doc.id) return;
  const task = flow.task || '';
  const template = flow.template || '';
  const openStudio = () => openTab('studio', { openDrawerOnMobile: true });
  const profileFor = { restore: 'old_photo_repair', portrait: 'portrait_restore', low_light: 'low_light_recovery', old_photo: 'old_photo_repair', product_cutout: 'product_cutout' };
  if (template === 'blank_precision' || task === 'precision') {
    ui.tab = 'adjust'; renderAll(); return;
  }
  if (template === 'social_web') { ui.exportPreset = 'web_social'; openTab('adjust'); setStatus('Web / Social export preset ready.'); openExportModal(); return; }
  if (template === 'print_prep') { ui.exportPreset = 'print'; openTab('adjust'); setStatus('Print export preset ready.'); openExportModal(); return; }
  if (task === 'background' || template === 'transparent_asset' || task === 'product' || template === 'product_cutout') {
    openTab('studio'); await runStudioBackground('transparent'); return;
  }
  if (task === 'remove' || template === 'remove_object') {
    openTab('studio'); setStatus('Choose box, detect text, or paint a mask, then remove the selected region.'); return;
  }
  const prof = profileFor[template] || profileFor[task] || null;
  if (prof && META?.studio?.profiles?.[prof]) {
    ui.studioProfile = prof; ui.studioPlan = null; openTab('studio');
    setStatus(`${META.studio.profiles[prof].name} workspace ready — analyse or preview before applying.`);
    return;
  }
  ui.tab = 'adjust'; renderAll();
}

function renderLeftPanel() {
  if (!state || !els.leftPanel) {
    if (els.leftPanel) els.leftPanel.innerHTML = `<div class="panel-head"><p class="panel-kicker">RasterGator</p><h2 class="panel-title">Welcome</h2><p class="panel-sub">Open a photo to begin. Edits are layered, local and reversible.</p></div><div class="notice"><span>${icon('leaf', 16)}</span><div>No photo open yet. Use <b>Open a photo</b> or try the demo valley to explore every tool.</div></div>`;
    return;
  }
  const keepScroll = ui.keepPanelScroll; ui.keepPanelScroll = null;
  let html = '';
  if (ui.tab === 'adjust') html = renderAdjustPanel();
  else if (ui.tab === 'layers') html = renderLayersPanel();
  else if (ui.tab === 'masks') html = renderMasksPanel();
  else if (ui.tab === 'presets') html = renderPresetsPanel();
  else if (ui.tab === 'sky') html = renderSkyPanel();
  else if (ui.tab === 'reference') html = renderReferencePanel();
  else if (ui.tab === 'studio') html = renderStudioPanel();
  els.leftPanel.innerHTML = html;
  if (keepScroll != null) els.leftPanel.scrollTop = keepScroll;
}

/* ------------------------------------------------------------------ panel interaction */
function onPanelClick(ev) {
  const tr = ev.target.closest('[data-action]');
  if (tr && (els.leftPanel.contains(tr) || els.aeCard?.contains(tr))) {
    if (tr.disabled || tr.classList.contains('busy')) return;
    handleAction(tr.dataset.action, tr, ev);
    return;
  }
  const row = ev.target.closest('[data-layer-row]');
  if (row && !ev.target.closest('[data-action]')) {
    const id = row.dataset.layerRow;
    if (state && id && state.selected_layer !== id) selectLayer(id);
  }
}
async function handleAction(action, el, ev) {
  if (!state && action !== 'upload-reference' && action !== 'models-open') return;
  const sel = selectedLayer();
  switch (action) {
    case 'select-layer': selectLayer(el.dataset.layer); break;
    case 'select-base': selectLayer('base'); ui.tab = 'adjust'; renderAll(); break;
    case 'go-layers': ui.tab = 'layers'; renderAll(); break;
    case 'toggle-visible': {
      const layer = state.layers.find(l => l.id === el.dataset.layer); if (!layer) break;
      pushHistory(); layer.visible = !layer.visible; markChanged({ operation: 'adjustment', label: `${layer.name} ${layer.visible ? 'shown' : 'hidden'}`, message: `${layer.name} ${layer.visible ? 'shown' : 'hidden'}` }); renderLeftPanel();
      break;
    }
    case 'rotate': pushHistory(); state.transform.rotate = ((Number(state.transform.rotate) || 0) + 90) % 360; invalidateViewCaches(true); ui.tool = 'select'; markChanged({ operation: 'rotate', label: 'Rotated 90° (non-destructive)' }); renderAll(); break;
    case 'flip-h': pushHistory(); state.transform.flip_h = !state.transform.flip_h; invalidateViewCaches(true); ui.tool = 'select'; markChanged({ operation: 'flip', label: 'Flipped horizontally', message: 'Flipped horizontally' }); renderAll(); break;
    case 'flip-v': pushHistory(); state.transform.flip_v = !state.transform.flip_v; invalidateViewCaches(true); ui.tool = 'select'; markChanged({ operation: 'flip', label: 'Flipped vertically', message: 'Flipped vertically' }); renderAll(); break;
    case 'reset-transform': pushHistory(); state.transform = { rotate: 0, flip_h: false, flip_v: false, crop: null }; invalidateViewCaches(true); markChanged({ operation: 'crop', label: 'Frame reset', message: 'Frame reset' }); renderAll(); break;
    case 'crop': {
      const a = el.dataset.aspect; pushHistory();
      if (!a) state.transform.crop = null;
      else {
        // data-crop-aspect is the desired aspect before rotation (inverted for 90°/270° frames).
        const target = Number(el.dataset.cropAspect) || Number(a);
        let cw = 1, ch = 1;
        if (target >= 1) { cw = 1; ch = 1 / target; } else { cw = target; ch = 1; }
        state.transform.crop = [Number(((1 - cw) / 2).toFixed(5)), Number(((1 - ch) / 2).toFixed(5)), Number(cw.toFixed(5)), Number(ch.toFixed(5))];
      }
      invalidateViewCaches(true); ui.tool = 'select'; markChanged({ operation: 'crop', label: a ? `Centre crop ${el.textContent.trim()}` : 'Crop removed', message: a ? `Centre crop ${el.textContent.trim()}` : 'Crop removed' }); renderAll();
      break;
    }
    case 'auto-tone': case 'auto-wb': {
      if (!sel || sel.type !== 'adjustment' || sel.reference_asset) { toast('Select the Base Grade or an adjustment layer first.', 'info'); break; }
      try {
        setBusy(el, true);
        const res = await api(`/api/projects/${pid()}/auto`, { method: 'POST', body: { mode: action === 'auto-tone' ? 'tone' : 'wb', layer_id: sel.id } });
        pushHistory(); Object.assign(sel.adjustments, res.adjustments); markChanged({ operation: action === 'auto-wb' ? 'white_balance_pick' : 'adjustment', label: action === 'auto-tone' ? 'Auto tone applied' : 'Auto white balance applied', message: action === 'auto-tone' ? 'Auto tone applied — sliders are yours to refine' : 'Auto white balance applied' }); renderLeftPanel();
        toast(action === 'auto-tone' ? 'Auto tone set the sliders. Adjust anything that feels off.' : 'White balance balanced from neutral tones.', 'success');
      } catch (e) { toast(e.message, 'error'); } finally { setBusy(el, false); }
      break;
    }
    case 'reset-adj': {
      if (!sel || sel.type !== 'adjustment') break;
      pushHistory(); const keepRef = sel.adjustments?.reference_strength ?? 75; sel.adjustments = { ...META.adjustments.reduce((o, s) => (o[s.key] = s.default, o), {}), tone_curve: 'linear' };
      if (sel.reference_asset) sel.adjustments.reference_strength = keepRef;
      markChanged({ operation: 'adjustment', label: 'Layer reset', message: 'Layer reset' }); renderLeftPanel(); break;
    }
    case 'toggle-mask': ui.showMask = !ui.showMask; renderLeftPanel(); scheduleOverlay(); break;
    case 'mask-mode': ui.maskMode = el.dataset.mode; ui.tool = 'brush'; ensureBrushAllowed(); renderLeftPanel(); updateChrome(); break;
    case 'tool': {
      const tool = el.dataset.tool;
      if ((tool === 'brush' || tool === 'retouch') && !isIdentityTransform()) { toast('Reset the frame first — brush tools use original canvas coordinates.', 'info'); break; }
      ui.aePick = false;
      ui.tool = tool; ui.draft = null; ui.cursor = null; renderLeftPanel(); updateChrome(); scheduleOverlay();
      if (tool === 'brush') setCalmMessage('Mask brush ready. Paint gently — every stroke is a new reversible step.');
      if (tool === 'retouch') setCalmMessage('Retouch paints on a safe copy. The original photo is untouched.');
      break;
    }
    case 'auto-mask': await runAutoMask(el.dataset.kind, el); break;
    case 'detect-objects': await runDetect(el); break;
    case 'pick-object': {
      const d = ui.detections[Number(el.dataset.index)]; if (!d) break;
      await runAutoMask('object', el, d.box);
      break;
    }
    case 'clear-detections': ui.detections = []; renderLeftPanel(); scheduleOverlay(); break;
    case 'remove-mask': {
      if (!sel || !sel.mask) break; pushHistory(); sel.mask = null; ui.maskCache.clear(); markChanged({ operation: 'mask_edit', label: `Mask removed from ${sel.name}`, message: `Mask removed from ${sel.name}` }); renderLeftPanel(); break;
    }
    case 'edit-mask': ui.tool = 'brush'; ui.tab = 'masks'; ensureBrushAllowed(); renderAll(); break;
    case 'add-adjustment': {
      pushHistory(); const n = state.layers.filter(l => l.type === 'adjustment' && !l.reference_asset && l.id !== 'base').length + 1;
      const layer = { id: uid('l_'), type: 'adjustment', name: `Adjustment ${n}`, visible: true, opacity: 1.0, blend_mode: 'normal', mask: null, adjustments: { ...META.adjustments.reduce((o, s) => (o[s.key] = s.default, o), {}), tone_curve: 'linear' }, reference_asset: null };
      state.layers.push(layer); state.selected_layer = layer.id; ui.tab = 'adjust'; markChanged({ operation: 'layer_add', label: 'Adjustment layer added', message: 'Adjustment layer added — edit the sliders, then add a mask if you want it local.' }); renderAll();
      break;
    }
    case 'duplicate-layer': {
      const src = state.layers.find(l => l.id === (el.dataset.layer || sel?.id)); if (!src) break;
      pushHistory(); const idx = state.layers.findIndex(l => l.id === src.id); const copy = clone(src); copy.id = src.id === 'base' ? uid('l_') : uid('l_');
      copy.name = src.id === 'base' ? 'Base Grade copy' : `${src.name} copy`; copy.mask = src.mask || null; if (src.id === 'base') copy.id = uid('l_');
      state.layers.splice(idx + 1, 0, copy); state.selected_layer = copy.id; markChanged({ operation: 'layer_add', label: `${copy.name} created`, message: `${copy.name} created` }); renderAll(); break;
    }
    case 'delete-layer': {
      const id = el.dataset.layer || sel?.id; const layer = state.layers.find(l => l.id === id); if (!layer) break;
      if (layer.id === 'base') { toast('The Base Grade keeps its name and cannot be deleted — use Reset instead.', 'info'); break; }
      pushHistory(); const idx = state.layers.findIndex(l => l.id === id); state.layers.splice(idx, 1); state.selected_layer = state.layers[Math.max(0, idx - 1)]?.id || state.layers[0].id;
      if (id === 'auto_enhance') delete state.auto_enhance;
      markChanged({ operation: 'layer_delete', label: `${layer.name} removed`, message: `${layer.name} removed — undo is available` }); renderAll(); break;
    }
    case 'move-up': case 'move-down': {
      if (!sel) break; const i = state.layers.findIndex(l => l.id === sel.id); const j = action === 'move-up' ? i + 1 : i - 1;
      if (j < 0 || j >= state.layers.length) break; pushHistory(); [state.layers[i], state.layers[j]] = [state.layers[j], state.layers[i]]; markChanged({ operation: 'layer_reorder', label: 'Layer order updated', message: 'Layer order updated' }); renderLeftPanel(); break;
    }
    case 'add-overlay': els.fileOverlay.click(); break;
    case 'add-reference': case 'upload-reference': ui.tab = 'reference'; renderLeftPanel(); els.fileRef.click(); break;
    case 'add-sky-tab': ui.tab = 'sky'; renderAll(); break;
    case 'apply-preset': await applyPreset(el.dataset.preset); break;
    case 'apply-sky': await applySky(el.dataset.sky); break;
    case 'upload-sky': els.fileSky.click(); break;
    case 'ae-apply': await applyAutoEnhance({ prefs: autoAePrefs(), source: 'toolbar' }); break;
    case 'ae-reanalyse': await applyAutoEnhance({ prefs: autoAePrefs(), source: 'reanalyse' }); break;
    case 'ae-intent': {
      const intent = el.dataset.intent;
      if (['natural', 'balanced', 'vivid'].includes(intent)) await reapplyAutoWithPatch({ intent });
      break;
    }
    case 'ae-remove': await removeAutoEnhance(); break;
    case 'ae-analysis': openAutoAnalysisModal(); break;
    case 'ae-wb-pick': toggleAePick(); break;
    case 'ae-prefs': openPrefsPopover(); break;
    case 'studio-analyze': await runStudioProfile('analyze'); break;
    case 'studio-preview': await runStudioProfile('preview'); break;
    case 'studio-apply': await runStudioProfile('apply'); break;
    case 'studio-background': await runStudioBackground(); break;
    case 'studio-bg-upload': els.fileStudioBg?.click(); break;
    case 'studio-remove-box': await runStudioObjectRemove(false); break;
    case 'studio-remove-mask': await runStudioObjectRemove(true); break;
    case 'studio-detect-text': await runStudioDetectText(); break;
    case 'studio-clean-text': await runStudioCleanText(); break;
    case 'studio-heal-mode': await runStudioHealMode(el.dataset.mode); break;
    case 'studio-denoise-preview': await runStudioSimple('denoise', 'preview'); break;
    case 'studio-denoise-apply': await runStudioSimple('denoise', 'apply'); break;
    case 'studio-upscale-preview': await runStudioSimple('upscale', 'preview'); break;
    case 'studio-upscale-apply': await runStudioSimple('upscale', 'apply'); break;
    case 'studio-face-preview': await runStudioSimple('face-restore', 'preview'); break;
    case 'studio-face-apply': await runStudioSimple('face-restore', 'apply'); break;
    case 'studio-depth-generate': await runStudioDepth(true); break;
    case 'studio-depth-blur': await runStudioDepth(false); break;
    case 'models-open': openModelsModal(); break;
    default: break;
  }
}
function setBusy(el, on) { if (!el) return; el.disabled = on; el.classList.toggle('busy', on); }
function selectLayer(id) {
  if (!state || !state.layers.some(l => l.id === id)) return;
  state.selected_layer = id; ui.activeSlider = null; ui.activeProp = null;
  renderAll();
}
function clearLayerDropMarks() {
  $$('.layer-row', els.leftPanel).forEach((r) => r.classList.remove('drop-before', 'drop-after', 'dragging'));
}
function reorderLayers(dragId, targetId, after) {
  if (!state || !dragId || !targetId || dragId === targetId || dragId === 'base') return;
  const moving = state.layers.find((l) => l.id === dragId);
  if (!moving) return;
  // Display order is top -> bottom (reverse of the bottom -> top render array).
  const display = [...state.layers].reverse().map((l) => l.id);
  const from = display.indexOf(dragId);
  if (from < 0 || display.indexOf(targetId) < 0) return;
  display.splice(from, 1);
  const tIdx = display.indexOf(targetId);
  let insertAt = tIdx + (after ? 1 : 0);
  const baseIdx = display.indexOf('base');
  if (baseIdx >= 0 && insertAt > baseIdx) insertAt = baseIdx;   // base stays at the bottom
  display.splice(insertAt, 0, dragId);
  // Normalise so base is always the first layer in the render array.
  const ordered = display.filter((id) => id !== 'base'); ordered.push('base');
  const byId = new Map(state.layers.map((l) => [l.id, l]));
  const next = ordered.reverse().map((id) => byId.get(id)).filter(Boolean);
  if (next.length !== state.layers.length || next.every((l, i) => l.id === state.layers[i].id)) return;
  pushHistory();
  state.layers = next;
  markChanged({ operation: 'layer_reorder', label: `${moving.name} moved in the stack`, message: `${moving.name} moved in the stack` });
  renderAll();
}
function ensureBrushAllowed() {
  if (isIdentityTransform()) return true;
  ui.tool = 'select'; toast('Reset the frame before painting — masks use the original canvas.', 'info'); return false;
}

/* slider / select events */
function liveOutputFor(el, value) {
  const row = el.closest('.slider-row'); if (!row) return;
  const key = el.dataset.adj || el.dataset.prop || el.dataset.ui;
  const out = row.querySelector('output');
  if (out) {
    const spec = el.dataset.adj ? (specFor(key) || { key, min: 0, max: 100, step: 1, default: 0 }) : el.dataset.prop ? { key, min: Number(el.min), max: Number(el.max), step: Number(el.step), default: 1 } : { key, min: Number(el.min), max: Number(el.max), step: Number(el.step), default: 0 };
    if (key === 'exposure') out.textContent = fmtVal(spec, Number(value));
    else if (key === 'opacity' || key === 'skyStrength' || key === 'sky_strength') out.textContent = `${Math.round(Number(value))}%`;
    else if (key === 'brushSize') out.textContent = `${Math.round(Number(value) / 10)} px`;
    else if (key === 'maskFeather') out.textContent = `${Number(value)} px`;
    else if (key === 'skyFeather' || key === 'sky_feather') out.textContent = Number(value).toFixed(1);
    else if (key === 'brushHardness') out.textContent = `${Math.round(Number(value))}%`;
    else out.textContent = (spec.min < 0) ? fmtVal(spec, Number(value)) : `${Math.round(Number(value))}${spec.max === 100 && (key.includes('strength') || key.includes('Hardness')) ? '%' : ''}`;
  }
  const spec = { min: Number(el.min), max: Number(el.max) };
  el.style.setProperty('--fill', `${clamp((Number(value) - spec.min) / Math.max(1e-6, spec.max - spec.min) * 100, 0, 100)}%`);
}
function onPanelInput(ev) {
  const el = ev.target;
  if (!(el instanceof HTMLInputElement || el instanceof HTMLSelectElement)) return;
  if (el.id && el.id.startsWith('studio-')) {
    if (el.id === 'studio-denoise-strength') { const o = document.getElementById('studio-denoise-strength-out'); if (o) o.textContent = `${el.value}%`; }
    if (el.id === 'studio-denoise-texture') { const o = document.getElementById('studio-denoise-texture-out'); if (o) o.textContent = `${el.value}%`; }
    if (el.id === 'studio-face-strength') { const o = document.getElementById('studio-face-out'); if (o) o.textContent = `${el.value}%`; }
    if (el.id === 'studio-bg-method') ui.studioBgMethod = el.value;
    if (el.id === 'studio-inpaint-method') ui.studioInpaintMethod = el.value;
    if (el.id === 'studio-bg-mode') ui.studioBackgroundMode = el.value;
    if (el.id === 'studio-bg-color') ui.studioBackgroundColor = el.value;
    if (el.id === 'studio-bg-top') ui.studioBackgroundTop = el.value;
    if (el.id === 'studio-bg-bottom') ui.studioBackgroundBottom = el.value;
    if (el.id === 'studio-profile') { ui.studioProfile = el.value; ui.studioPlan = null; renderLeftPanel(); }
    return;
  }
  if (el.matches('[data-ae]')) { onAeInput(ev); return; }
  if (el.matches('input[type="range"][data-adj]')) {
    const key = el.dataset.adj; const sel = selectedLayer(); if (!sel || sel.type !== 'adjustment') return;
    if (ui.activeSlider !== key) {
      pushHistory(); ui.activeSlider = key;
      beginEdit('adjustment', `${specFor(key)?.label || key.replace(/_/g, ' ')} adjusted`);
    }
    sel.adjustments[key] = Number(el.value);
    const row = el.closest('.slider-row'); if (row) { row.classList.add('modified'); liveOutputFor(el, el.value); }
    scheduleSync(55); scheduleOverlay();
    // Keep the inspector status honest while the Auto Enhance layer's own sliders are edited.
    if (sel.id === 'auto_enhance') renderAeCard();
    return;
  }
  if (el.matches('input[type="range"][data-prop]')) {
    const key = el.dataset.prop; const sel = selectedLayer(); if (!sel) return;
    if (ui.activeProp !== key) {
      pushHistory(); ui.activeProp = key;
      beginEdit(key.startsWith('sky_') ? 'sky_replace' : 'adjustment',
        key === 'opacity' ? `${sel.name} opacity adjusted` : `${sel.name} adjusted`);
    }
    if (key === 'opacity') sel.opacity = clamp(Number(el.value) / 100, 0, 1);
    else if (key === 'sky_strength') sel.sky_strength = Number(el.value);
    else if (key === 'sky_feather') sel.sky_feather = Number(el.value);
    liveOutputFor(el, el.value); scheduleSync(55); return;
  }
  if (el.matches('input[type="range"][data-ui]')) {
    const key = el.dataset.ui; ui[key] = Number(el.value); liveOutputFor(el, el.value);
    if (key === 'brushSize' || key === 'maskFeather') updateChrome();
    return;
  }
  if (el.matches('input[type="checkbox"][data-prop-check]')) {
    const sel = selectedLayer(); if (!sel) return; pushHistory(); if (el.dataset.propCheck === 'sky_flip') sel.sky_flip = el.checked;
    markChanged({ operation: 'sky_replace', label: `${sel.name} flipped` }); return;
  }
  if (el.matches('input[type="checkbox"][data-ui-check]')) {
    const key = el.dataset.uiCheck; ui[key] = el.checked; return;
  }
  if (el.matches('select[data-adj="tone_curve"]')) {
    const sel = selectedLayer(); if (!sel) return; pushHistory(); sel.adjustments.tone_curve = el.value; markChanged({ operation: 'adjustment', label: `Tone curve: ${el.options[el.selectedIndex].text}` }); renderLeftPanel(); return;
  }
  if (el.matches('select[data-prop="blend_mode"]')) {
    const sel = selectedLayer(); if (!sel) return; pushHistory(); sel.blend_mode = el.value; markChanged({ operation: 'adjustment', label: `Blend mode: ${el.options[el.selectedIndex].text}` }); return;
  }
}
function onPanelChange(ev) {
  const el = ev.target;
  if (!(el instanceof HTMLInputElement || el instanceof HTMLSelectElement)) return;
  if (el.id === 'studio-inpaint-method') { ui.studioInpaintMethod = el.value; return; }
  if (el.id === 'studio-clone-sx' || el.id === 'studio-clone-sy') { ui.healCloneSource = { x: studioReadNumber('studio-clone-sx', .75), y: studioReadNumber('studio-clone-sy', .75) }; return; }
  if (el.id === 'studio-bg-method' || el.id === 'studio-bg-mode') { onPanelInput(ev); return; }
  if (el.id && el.id.startsWith('studio-')) return;
  if (el.matches('[data-ae], [data-ae-check]')) { onAeChange(ev); return; }
  if (el.matches('input[data-adj]') && el.type === 'range') {
    ui.activeSlider = null;
    finalizeActiveEdit();
    const sel = selectedLayer();
    if (sel && sel.id === 'auto_enhance') { if (els.leftPanel) ui.keepPanelScroll = els.leftPanel.scrollTop; renderAll(); }
  }
  else if (el.matches('input[data-prop]') && el.type === 'range') { ui.activeProp = null; finalizeActiveEdit(); }
  else if (el.id === 'layer-name-input') {
    const sel = selectedLayer(); if (!sel) return; const v = el.value.trim() || sel.name; if (v !== sel.name) { pushHistory(); sel.name = v; markChanged({ operation: 'adjustment', label: 'Layer renamed' }); renderLeftPanel(); }
  }
}
function onPanelDblClick(ev) {
  const lab = ev.target.closest('[data-reset-adj]'); if (!lab) return;
  const key = lab.dataset.resetAdj; const sel = selectedLayer(); if (!sel || sel.type !== 'adjustment') return;
  const def = defaultFor(key); if (Math.abs(Number(sel.adjustments?.[key] ?? def) - def) < 1e-9) return;
  pushHistory(); sel.adjustments[key] = def; markChanged({ operation: 'adjustment', label: `${lab.textContent} reset`, message: `${lab.textContent} reset` }); renderAll();
}

let previewTimer = null;
function scheduleOverlay() { if (previewTimer) return; previewTimer = requestAnimationFrame(() => { previewTimer = null; drawOverlay(); }); }

/* ------------------------------------------------------------------ actions calling backend */
async function runAutoMask(kind, el, box = null) {
  if (!state) return; const sel = selectedLayer(); if (!sel) return;
  if (kind === 'object' && !box) return;
  if (!(await prepareServerAction())) return;
  pushHistory();
  try {
    setBusy(el, true); setStatus(`Building ${kind} mask…`); setCalmMessage('Selecting carefully. Nothing is applied until the mask settles.');
    const res = await api(`/api/projects/${pid()}/mask/auto`, { method: 'POST', body: { kind, layer_id: sel.id, feather: ui.maskFeather, box: box || undefined } });
    ui.maskCache.clear();
    adoptDoc(res.project, { preserveView: true });
    if (kind === 'faces' && res.boxes?.length) { ui.detections = res.boxes; ui.showDetections = true; }
    if (kind === 'sky' || kind === 'subject' || kind === 'background') ui.showMask = true;
    setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    setStatus(`${kind[0].toUpperCase() + kind.slice(1)} mask ready · covers ${Math.round((res.covers || 0) * 100)}%`);
    setCalmMessage('Mask created. Refine it with the brush, or remove it any time from Layers.');
  } catch (e) { popHistory(); toast(`Mask failed: ${e.message}`, 'error'); }
  finally { setBusy(el, false); scheduleOverlay(); }
}
async function runDetect(el) {
  try {
    setBusy(el, true); setStatus('Looking for objects on device…');
    const res = await api(`/api/projects/${pid()}/detect`, { method: 'POST' });
    ui.detections = res.detections || []; ui.showDetections = true; ui.tool = 'select';
    renderLeftPanel(); updateChrome(); drawOverlay();
    if (ui.detections.length) { toast(`${ui.detections.length} object${ui.detections.length > 1 ? 's' : ''} found — click a box or chip.`, 'success'); setStatus('Objects detected — click a box to mask it'); }
    else { toast('No common objects found. Try Subject mask or paint the mask yourself.', 'info'); setStatus('No objects detected'); }
  } catch (e) { toast(`Object detection failed: ${e.message}`, 'error'); } finally { setBusy(el, false); }
}
async function applyPreset(presetId) {
  const preset = META.presets.find(p => p.id === presetId); if (!preset) return;
  const target = presetTarget(); if (!target) return;
  pushHistory();
  const defs = META.adjustments.reduce((o, s) => (o[s.key] = s.default, o), {}); defs.tone_curve = 'linear';
  target.adjustments = { ...defs, ...preset.values };
  state.selected_layer = target.id; ui.tab = 'adjust'; ui.activeSlider = null;
  markChanged({ operation: 'preset', label: `Look applied: ${preset.name}`, message: `Look applied: ${preset.name}` }); renderAll();
  toast(preset.id === 'original' ? 'Back to the clean original grade.' : `${preset.name} applied — sliders are ready to refine.`, 'success');
  setCalmMessage('A starting point, not a cage. Nudge any slider until it feels like yours.');
  if (preset.id === 'original') await runSync();
}
async function applySky(skyId) {
  if (!(await prepareServerAction())) return;
  pushHistory();
  try {
    setStatus('Building sky mask and blending sky…'); setLoading(true, 'Blending sky…');
    const res = await api(`/api/projects/${pid()}/sky`, { method: 'POST', body: { sky_asset: skyId, strength: ui.skyStrength, feather: ui.skyFeather, flip: ui.skyFlip } });
    ui.maskCache.clear(); adoptDoc(res.project, { preserveView: true }); ui.showMask = true; setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    toast('Sky layer added. Adjust strength or edit its mask in Layers.', 'success');
    setStatus('Sky replaced — mask is editable'); setCalmMessage('New sky blended. If an edge feels busy, paint its mask gently.');
  } catch (e) { popHistory(); toast(`Sky failed: ${e.message}`, 'error'); }
  finally { setLoading(false); scheduleOverlay(); }
}
async function uploadSkyFile(file) {
  if (!file) return;
  if (!(await prepareServerAction())) return;
  pushHistory();
  try {
    setLoading(true, 'Reading sky photo…'); const fd = new FormData(); fd.append('file', file); fd.append('strength', String(ui.skyStrength)); fd.append('feather', String(ui.skyFeather)); fd.append('flip', String(ui.skyFlip));
    const res = await api(`/api/projects/${pid()}/sky/upload`, { method: 'POST', body: fd });
    ui.maskCache.clear(); adoptDoc(res.project, { preserveView: true }); setSaveState('saved'); renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    toast('Custom sky added and blended.', 'success');
    setStatus('Custom sky blended — adjust its strength in Layers'); setCalmMessage('New sky blended. If an edge feels busy, paint its mask gently.');
  } catch (e) { popHistory(); toast(`Sky upload failed: ${e.message}`, 'error'); } finally { setLoading(false); scheduleOverlay(); }
}
async function uploadReferenceFile(file) {
  if (!file) return;
  const before = state ? snapshot() : null;
  if (!(await prepareServerAction())) return;
  if (state) pushHistory();
  try {
    setLoading(true, 'Reading reference photo…');
    if (!state) { toast('Open a photo first, then add a reference.', 'info'); setLoading(false); return; }
    const fd = new FormData(); fd.append('file', file);
    const doc = await api(`/api/projects/${pid()}/reference`, { method: 'POST', body: fd });
    ui.maskCache.clear(); adoptDoc(doc, { preserveView: true }); ui.tab = 'adjust'; setSaveState('saved'); renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    toast('Reference match added — adjust strength in the Adjust panel.', 'success');
    setStatus('Colour reference match added — strength 75%'); setCalmMessage('Colour reference applied. Lower the strength if it starts to feel unlike your photo.');
  } catch (e) { if (state) popHistory(); toast(`Reference failed: ${e.message}`, 'error'); } finally { setLoading(false); }
}
async function uploadOverlayFile(file) {
  if (!file || !state) return;
  if (!(await prepareServerAction())) return;
  pushHistory();
  try {
    const fd = new FormData(); fd.append('file', file);
    const doc = await api(`/api/projects/${pid()}/overlay`, { method: 'POST', body: fd });
    ui.maskCache.clear(); adoptDoc(doc, { preserveView: true }); ui.tab = 'layers'; setSaveState('saved'); renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    toast('Image layer added. Lower opacity or blend it in Layers.', 'success');
    setStatus('Image overlay layer added — opacity 85%'); setCalmMessage('Overlay added on its own layer. Lower its opacity or blend it to taste.');
  } catch (e) { popHistory(); toast(`Overlay failed: ${e.message}`, 'error'); }
}

/* ------------------------------------------------------------------ Auto Enhance (v1.2, issue #8) */
function autoLayer() { return state?.layers?.find(l => l.id === 'auto_enhance') || null; }
function autoMeta() { return (state && state.auto_enhance && typeof state.auto_enhance === 'object') ? state.auto_enhance : null; }
function defaultAePrefs() {
  const d = META?.auto_enhance?.defaults || {};
  return {
    intent: d.intent || 'natural', amount: Number(d.amount ?? 100),
    preserve_mood: d.preserve_mood !== false, protect_skin: d.protect_skin !== false, preserve_texture: true,
  };
}
function autoAePrefs() {
  const d = defaultAePrefs(); const m = autoMeta()?.preferences || {};
  return {
    intent: ['natural', 'balanced', 'vivid'].includes(m.intent) ? m.intent : d.intent,
    amount: clamp(Number(m.amount ?? d.amount), 0, 100),
    preserve_mood: m.preserve_mood !== undefined ? !!m.preserve_mood : d.preserve_mood,
    protect_skin: m.protect_skin !== undefined ? !!m.protect_skin : d.protect_skin,
    preserve_texture: true,
  };
}
function autoIsManual() {
  const meta = autoMeta(), layer = autoLayer();
  if (!meta || !layer || !meta.plan?.values) return false;
  return JSON.stringify(layer.adjustments || {}) !== JSON.stringify(meta.plan.values);
}
function autoAuditConfidence(meta) {
  const ds = meta?.plan?.decisions || [];
  if (!ds.length) return null;
  const applied = ds.filter(d => d.status === 'applied');
  const source = applied.length ? applied : ds;
  return Math.round(source.reduce((n, d) => n + Number(d.confidence || 0), 0) / source.length * 100);
}
function aeIntentLabel(id) { return id === 'vivid' ? 'Vivid' : id === 'balanced' ? 'Balanced' : 'Natural'; }
function renderAeCardBody() {
  if (!state) return `<div class="card-head"><h3>Auto Enhance</h3><span class="badge-soft">8-bit sRGB</span></div><p class="ae-lead">Open a photo to run a calibrated, reversible Auto Enhance.</p>`;
  const layer = autoLayer(), meta = autoMeta(), busy = !!ui.aeBusy;
  if (!layer) {
    return `<div class="card-head"><h3>Auto Enhance</h3><span class="badge-soft">8-bit sRGB</span></div>
      <p class="ae-lead">One click balances exposure, white balance and colour — texture, clarity and sharpening stay untouched.</p>
      <div class="btn-row"><button class="btn primary sm" type="button" data-action="ae-apply" ${busy ? 'disabled' : ''}>${icon('sparkle', 14)} Auto Enhance</button></div>
      <div class="ae-meta-line"><span class="tag">${icon('shield', 11)} original safe</span><span>Analysis is local &amp; cached</span></div>`;
  }
  const p = autoAePrefs(), manual = autoIsManual();
  const summary = meta?.summary || 'Auto Enhance applied';
  const engine = meta?.engine_version || layer.auto_enhance?.engine_version || META?.auto_enhance?.engine_version || '—';
  const confidence = autoAuditConfidence(meta);
  const intents = META?.auto_enhance?.intents || ['natural', 'balanced', 'vivid'];
  const tags = [];
  if (meta?.protections?.length) tags.push(meta.protections[0]);
  else tags.push('fine detail preserved — clarity, dehaze, sharpening and noise reduction stay 0');
  return `<div class="card-head"><h3>Auto Enhance</h3><span class="ae-status ${manual ? 'manual' : ''}">${manual ? 'Edited' : 'Applied'}</span></div>
    <p class="ae-summary" data-ae-summary>${esc(summary)}</p>
    ${manual ? `<div class="ae-note">${icon('info', 13)}<span>This layer was edited after Auto Enhance. Re-analyse replaces this one layer — it never stacks a second copy.</span></div>` : ''}
    <div class="ae-control">
      <div class="sr-head"><label for="ae-amount-${meta ? 'on' : 'off'}">Amount</label><output data-ae-out="amount">${Math.round(p.amount)}%</output></div>
      <input type="range" data-ae="amount" min="0" max="100" step="1" value="${Math.round(p.amount)}" style="--fill:${Math.round(p.amount)}%" aria-label="Auto Enhance amount" ${busy ? 'disabled' : ''}>
    </div>
    <div class="ae-control">
      <div class="sr-head"><label>Intent</label><small>${p.intent === 'natural' ? 'default, restrained' : p.intent === 'balanced' ? 'slightly more colour' : 'more colour, same protections'}</small></div>
      <div class="ae-intent" role="group" aria-label="Auto Enhance intent">
        ${intents.map(id => `<button type="button" class="${p.intent === id ? 'active' : ''}" data-action="ae-intent" data-intent="${id}" aria-pressed="${p.intent === id}" ${busy ? 'disabled' : ''}>${esc(aeIntentLabel(id))}</button>`).join('')}
      </div>
    </div>
    <div class="ae-checks">
      <label class="ae-check"><input type="checkbox" data-ae-check="preserve_mood" ${p.preserve_mood ? 'checked' : ''} ${busy ? 'disabled' : ''}><span><b>Preserve scene mood</b><small>Keep deliberate warm/cool, night and neon light</small></span></label>
      <label class="ae-check"><input type="checkbox" data-ae-check="protect_skin" ${p.protect_skin ? 'checked' : ''} ${busy ? 'disabled' : ''}><span><b>Protect faces &amp; skin</b><small>Conservative global caps; no smoothing or redraw</small></span></label>
      <label class="ae-check locked" title="Texture and fine detail can never be disabled in Auto Enhance"><input type="checkbox" data-ae-check="preserve_texture" checked disabled><span><b>Preserve texture &amp; detail</b><small>Always on · zero sharpening, denoise, dehaze, clarity</small></span></label>
    </div>
    <div class="ae-tagline">${icon('shield', 12)}<span>${esc(tags[0])}</span></div>
    <div class="ae-actions">
      <button class="btn soft sm" type="button" data-action="ae-reanalyse" ${busy ? 'disabled' : ''}>${icon('refresh', 13)} Re-analyse</button>
      <button class="btn ghost sm ${ui.aePick ? 'active' : ''}" type="button" data-action="ae-wb-pick" aria-pressed="${!!ui.aePick}" ${busy ? 'disabled' : ''}>${icon('droplet', 13)} ${ui.aePick ? 'Click a neutral…' : 'Pick neutral'}</button>
      <button class="btn ghost sm" type="button" data-action="ae-analysis">${icon('info', 13)} Show analysis</button>
      <button class="btn quiet sm danger" type="button" data-action="ae-remove" ${busy ? 'disabled' : ''}>${icon('trash', 13)} Remove</button>
    </div>
    <div class="ae-meta-line"><span class="tag">${icon('shield', 11)} engine ${esc(engine)}</span>${confidence != null ? `<span>Audit confidence ${confidence}%</span>` : ''}<span>8-bit sRGB</span></div>`;
}
function renderAeCard() {
  if (!els.aeCard) return;
  els.aeCard.innerHTML = renderAeCardBody();
  els.aeCard.classList.toggle('ae-busy', !!ui.aeBusy);
}
function renderAeInline() {
  return `<div class="section ae-inline-wrap"><div class="card-soft ae-inline ${ui.aeBusy ? 'ae-busy' : ''}">${renderAeCardBody()}</div></div>`;
}
function setAeBusyUi(on) {
  if (els.btnAutoEnhance) { els.btnAutoEnhance.disabled = !!on || !state; els.btnAutoEnhance.classList.toggle('busy', !!on); }
  $$('[data-action^="ae-"]').forEach(b => { if (on) { if (!b.disabled) b.dataset.aeWasEnabled = '1'; b.disabled = true; } else if (b.dataset.aeWasEnabled) { b.disabled = false; delete b.dataset.aeWasEnabled; } });
  $$('[data-ae], input[data-ae-check]').forEach(i => { i.disabled = !!on || i.dataset.aeCheck === 'preserve_texture'; });
  $$('.ae-inline, #ae-card').forEach(c => c.classList.toggle('ae-busy', !!on));
}
async function runImportAutoEnhance(pid) {
  if (!state || state.id !== pid || !autoEnhanceOnImport()) return false;
  return applyAutoEnhance({ prefs: defaultAePrefs(), source: 'import' });
}
async function applyAutoEnhance({ prefs = null, source = 'toolbar' } = {}) {
  if (!state || ui.aeBusy) return false;
  const startId = state.id, seq = ++ui.aeSeq;
  const usePrefs = { ...autoAePrefs(), ...(prefs || {}), preserve_texture: true };
  ui.aePick = false; ui.aeBusy = true; setAeBusyUi(true); updateChrome();
  let pushed = false;
  try {
    await flushSync();
    if (!state || state.id !== startId) return false;
    if (pendingSync || els.saveState?.dataset.state === 'error') throw new Error('pending edits could not be saved');
    pushHistory(); pushed = true;
    const an = await api(`/api/projects/${startId}/enhance/analyze`, { method: 'POST', body: { preferences: usePrefs } });
    const res = await api(`/api/projects/${startId}/enhance/apply`, { method: 'POST', body: {
      source_hash: an.source_hash, engine_version: an.engine_version, analysis_id: an.analysis_id, preferences: usePrefs } });
    if (!state || state.id !== startId || seq !== ui.aeSeq) return false;
    if (!res.changed) {
      if (pushed) popHistory();
      adoptDoc(res.project, { preserveView: true }); setSaveState('saved');
      ui.aeBusy = false; setAeBusyUi(false); renderAll();
      if (source === 'toolbar') toast('Auto Enhance is already up to date.', 'info');
      return true;
    }
    adoptDoc(res.project, { preserveView: true });
    setSaveState('saved');
    ui.aeBusy = false; setAeBusyUi(false);
    renderAll();
    await Promise.all([loadPreview(), loadHistogram()]);
    setStatus(`Auto Enhance applied · ${res.summary}`);
    setCalmMessage('Auto Enhance is one reversible layer. Lower the amount, change intent or undo to compare with the original.');
    if (source === 'import') toast('Auto Enhance applied on import — undo to see the untouched original.', 'success');
    else if (source === 'toolbar' || source === 'reanalyse') toast('Auto Enhance ready — adjust amount, or pick a neutral surface if needed.', 'success');
    return true;
  } catch (e) {
    if (state && state.id === startId) {
      if (pushed) popHistory();
      ui.aeBusy = false; setAeBusyUi(false);
      renderAll();
      const retryPrefs = usePrefs, retrySource = source, retryProjectId = startId;
      toast(`Auto Enhance could not finish: ${e.message}. Your photo is unchanged.`, 'error', 9000,
        { label: 'Retry', run: () => {
          if (!state || state.id !== retryProjectId) { toast('Open that project to retry Auto Enhance.', 'info'); return; }
          return applyAutoEnhance({ prefs: retryPrefs, source: retrySource });
        } });
    }
    return false;
  } finally {
    if (state && state.id === startId) {
      ui.aeBusy = false; setAeBusyUi(false); updateChrome(); renderAeCard();
    } else ui.aeBusy = false;
  }
}
async function reapplyAutoWithPatch(patch) {
  if (!state || ui.aeBusy) return;
  const prefs = { ...autoAePrefs(), ...(patch || {}), preserve_texture: true };
  await applyAutoEnhance({ prefs, source: 'controls' });
}
async function removeAutoEnhance() {
  if (!state || ui.aeBusy) return;
  const startId = state.id, seq = ++ui.aeSeq;
  ui.aePick = false; ui.aeBusy = true; setAeBusyUi(true); updateChrome();
  let pushed = false;
  try {
    await flushSync();
    if (!state || state.id !== startId) return;
    if (pendingSync || els.saveState?.dataset.state === 'error') throw new Error('pending edits could not be saved');
    pushHistory(); pushed = true;
    const res = await api(`/api/projects/${startId}/enhance`, { method: 'DELETE' });
    if (!state || state.id !== startId || seq !== ui.aeSeq) return;
    if (!res.removed) { if (pushed) popHistory(); ui.aeBusy = false; setAeBusyUi(false); renderAll(); return; }
    adoptDoc(res.project, { preserveView: true });
    if (!state.layers.some(l => l.id === state.selected_layer)) state.selected_layer = res.project.selected_layer || 'base';
    setSaveState('saved');
    ui.aeBusy = false; setAeBusyUi(false); renderAll();
    await Promise.all([loadPreview(), loadHistogram()]);
    setStatus('Auto Enhance removed — original and your layers kept');
    setCalmMessage('Auto Enhance removed. Undo brings it back if you change your mind.');
    toast('Auto Enhance removed. Original and your layers are untouched.', 'success');
  } catch (e) {
    if (state && state.id === startId) {
      if (pushed) popHistory();
      ui.aeBusy = false; setAeBusyUi(false);
      renderAll();
      toast(`Could not remove Auto Enhance: ${e.message}`, 'error', 8000, { label: 'Retry', run: () => {
        if (!state || state.id !== startId) { toast('Open that project to retry removing Auto Enhance.', 'info'); return; }
        return removeAutoEnhance();
      } });
    }
  } finally {
    if (state && state.id === startId) { ui.aeBusy = false; setAeBusyUi(false); updateChrome(); renderAeCard(); }
    else ui.aeBusy = false;
  }
}
function toggleAePick(force = null) {
  if (!state) return;
  ui.aePick = force === null ? !ui.aePick : !!force;
  if (ui.aePick) { ui.tool = 'select'; ui.draft = null; ui.cursor = null; setStatus('Pick neutral — click a grey or white surface on the photo'); }
  else setStatus('Neutral picker cancelled');
  if (els.leftPanel) ui.keepPanelScroll = els.leftPanel.scrollTop;
  renderAll();
}
async function pickNeutralAt(nx, ny) {
  if (!state || ui.aeBusy) return;
  const startId = state.id, seq = ++ui.aeSeq;
  ui.aePick = false; ui.aeBusy = true; setAeBusyUi(true); updateChrome();
  let pushed = false;
  try {
    await flushSync();
    if (!state || state.id !== startId) return;
    if (pendingSync || els.saveState?.dataset.state === 'error') throw new Error('pending edits could not be saved');
    pushHistory(); pushed = true;
    const res = await api(`/api/projects/${startId}/enhance/wb-pick`, { method: 'POST', body: {
      x: clamp(Number(nx) || 0, 0, 1), y: clamp(Number(ny) || 0, 0, 1), radius: 0.03, apply: true } });
    if (!state || state.id !== startId || seq !== ui.aeSeq) return;
    if (!res.applied) {
      if (pushed) popHistory();
      ui.aeBusy = false; setAeBusyUi(false); renderAll();
      toast('That sample is already close to neutral — white balance left unchanged.', 'info');
      return;
    }
    adoptDoc(res.project, { preserveView: true }); setSaveState('saved');
    ui.aeBusy = false; setAeBusyUi(false); renderAll();
    await Promise.all([loadPreview(), loadHistogram()]);
    const d = res.delta || {};
    setStatus(`White balance adjusted · Δ temperature ${d.temperature >= 0 ? '+' : ''}${d.temperature || 0}, Δ tint ${d.tint >= 0 ? '+' : ''}${d.tint || 0}`);
    setCalmMessage('White balance refined from your neutral sample. Undo restores the previous balance.');
    toast(`White balance refined from the picked ${Math.round((res.sample?.neutral_confidence || 0) * 100)}% neutral sample.`, 'success');
  } catch (e) {
    if (state && state.id === startId) {
      if (pushed) popHistory();
      ui.aeBusy = false; setAeBusyUi(false);
      renderAll();
      toast(`Picker: ${e.message}`, 'error', 6500);
    }
  } finally {
    if (state && state.id === startId) { ui.aeBusy = false; setAeBusyUi(false); updateChrome(); renderAeCard(); }
    else ui.aeBusy = false;
  }
}
function onAeInput(ev) {
  const el = ev.target;
  if (!(el instanceof HTMLInputElement)) return;
  if (el.matches('input[data-ae="amount"]')) {
    const v = clamp(Number(el.value), 0, 100);
    $$('input[data-ae="amount"]').forEach(i => { if (i !== el) i.value = v; i.style.setProperty('--fill', `${v}%`); });
    $$('[data-ae-out="amount"]').forEach(o => { o.textContent = `${Math.round(v)}%`; });
  }
}
function onAeChange(ev) {
  const el = ev.target;
  if (!(el instanceof HTMLInputElement)) return;
  if (el.matches('input[data-ae="amount"]')) {
    const v = clamp(Number(el.value), 0, 100);
    const cur = autoAePrefs();
    if (Math.abs(v - cur.amount) < 0.5) return;
    reapplyAutoWithPatch({ amount: v });
    return;
  }
  if (el.matches('input[data-ae-check]')) {
    const key = el.dataset.aeCheck;
    if (key === 'preserve_texture') { el.checked = true; return; }
    if (key === 'preserve_mood' || key === 'protect_skin') reapplyAutoWithPatch({ [key]: el.checked });
  }
}
function aeDecisionValueLabel(key, v) {
  if (key === 'exposure') return `${Number(v) >= 0 ? '+' : ''}${Number(v).toFixed(2)} EV`;
  if (typeof v === 'number') return String(Math.round(v * 100) / 100);
  return String(v);
}
function openAutoAnalysisModal() {
  const meta = autoMeta();
  if (!state) return;
  if (!meta) { toast('Run Auto Enhance first — there is no analysis record for this project yet.', 'info'); return; }
  const a = meta.analysis || {}, plan = meta.plan || {}, lum = a.luminance || {}, clip = a.clipping || {}, col = a.color || {};
  const neutral = a.neutral || {}, regions = a.regions || {}, scenes = a.scenes || {};
  const root = els.modalRoot;
  const sceneTags = Object.entries(scenes).filter(([, v]) => Number(v) >= 0.15).sort((x, y) => y[1] - x[1])
    .map(([k, v]) => `<span class="ae-scene-tag">${esc(k.replace(/_/g, ' '))} <em>${Math.round(v * 100)}%</em></span>`).join('') || '<span class="ae-scene-tag">no strong scene cue <em>neutral</em></span>';
  const decisionRows = (plan.decisions || []).map(d => `<tr>
      <td><b>${esc((specFor(d.key)?.label) || d.key.replace(/_/g, ' '))}</b></td>
      <td class="num">${esc(aeDecisionValueLabel(d.key, d.value))}</td>
      <td><span class="ae-dec-status ${esc(d.status)}">${esc(d.status)}</span></td>
      <td class="num">${Math.round(Number(d.confidence || 0) * 100)}%</td>
      <td>${esc(d.reason || '')}${d.protection ? ` <small>· ${esc(d.protection)}</small>` : ''}</td>
    </tr>`).join('');
  const auditConf = autoAuditConfidence(meta);
  root.innerHTML = `<div class="modal-card wide ae-analysis-modal"><div class="modal-head"><div><h2>Auto Enhance analysis</h2><p>${esc(plan.summary || meta.summary || '')}</p></div><button class="icon-btn" id="modal-close" type="button" aria-label="Close">${icon('x', 18)}</button></div>
    <div class="modal-body ae-analysis-body">
      <div class="row ae-analysis-tags"><span class="stat-pill">${icon('shield', 13)} engine ${esc(meta.engine_version || '—')}</span><span class="stat-pill">${icon('image', 13)} ${esc(a.width || state.canvas.width)} × ${esc(a.height || state.canvas.height)} working source</span><span class="stat-pill">8-bit sRGB</span>${auditConf != null ? `<span class="stat-pill">audit confidence ${auditConf}%</span>` : ''}<span class="stat-pill">${meta.manual_edited || autoIsManual() ? 'manual edits after Auto Enhance' : 'no manual edits'}</span></div>
      <div class="ae-analysis-note">${icon('info', 14)}<span>Analysis reads the immutable original on a downscaled proxy; the edit is one adjustment layer. JPEG white balance is baked into pixels — RAW/HDR/ICC accuracy is out of scope until issue #6.</span></div>
      <div class="ae-scene-cloud"><b>Scene cues</b><div>${sceneTags}</div></div>
      <div class="ae-stat-grid">
        <div><small>Luminance median</small><b>L* ${Number(lum.p50 ?? 0).toFixed(1)}</b><span>p5 ${Number(lum.p5 ?? 0).toFixed(1)} · p95 ${Number(lum.p95 ?? 0).toFixed(1)}</span></div>
        <div><small>Dynamic range</small><b>${Number(lum.dynamic_range ?? 0).toFixed(1)} L*</b><span>shadow clipping ${(Number(clip.any_low || 0) * 100).toFixed(2)}%</span></div>
        <div><small>Highlight clipping</small><b>${(Number(clip.any_high || 0) * 100).toFixed(2)}%</b><span>any channel near 250+</span></div>
        <div><small>Colour</small><b>chroma ${Number(col.mean_chroma ?? 0).toFixed(1)}</b><span>saturation ${Math.round(Number(col.mean_saturation || 0) * 100)}%</span></div>
        <div><small>Neutral evidence</small><b>${Math.round(Number(neutral.confidence || 0) * 100)}% confidence</b><span>${esc(neutral.reason || '—')}</span></div>
        <div><small>Mixed lighting</small><b>${Math.round(Number(neutral.mixed_likelihood || scenes.mixed_lighting || 0) * 100)}%</b><span>abstain gate at high likelihood</span></div>
        <div><small>Faces / skin</small><b>${Number(regions.faces?.count || 0)} face${Number(regions.faces?.count || 0) === 1 ? '' : 's'} · skin ${Math.round(Number(regions.skin?.coverage || 0) * 100)}%</b><span>${regions.skin?.protected ? 'protected (global caps)' : 'no reliable skin region'}</span></div>
        <div><small>Sky / subject</small><b>sky ${Math.round(Number(regions.sky?.coverage || 0) * 100)}% · subject ${Math.round(Number(regions.subject?.coverage || 0) * 100)}%</b><span>analysis cues only — no regional rewrite</span></div>
      </div>
      ${(plan.protections || []).length ? `<div class="ae-protections"><b>Protections &amp; guarantees</b><ul>${plan.protections.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>` : ''}
      ${(plan.abstentions || []).length ? `<div class="ae-protections abstain"><b>Abstentions</b><ul>${plan.abstentions.map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>` : ''}
      <div class="ae-table-wrap"><table class="ae-decisions"><thead><tr><th>Adjustment</th><th>Proposed</th><th>Status</th><th>Conf.</th><th>Why</th></tr></thead><tbody>${decisionRows}</tbody></table></div>
    </div>
    <div class="modal-foot"><span class="ae-modal-source">${esc(meta.source_space || '8-bit sRGB working source')}</span><button class="btn primary" id="ae-analysis-close" type="button">Close</button></div></div>`;
  root.classList.remove('hidden');
  const close = () => { root.classList.add('hidden'); root.innerHTML = ''; root.onclick = null; };
  $('#modal-close').onclick = close; $('#ae-analysis-close').onclick = close;
  root.onclick = (ev) => { if (ev.target === root) close(); };
}
function renderPrefsPopover() {
  if (!els.popPrefs) return;
  const on = autoEnhanceOnImport();
  els.popPrefs.innerHTML = `<div class="pop-title"><h3>Preferences</h3><span>saved on this device</span></div>
    <label class="pref-row"><input type="checkbox" id="pref-auto-import" ${on ? 'checked' : ''}><span><b>Auto-enhance newly opened photos</b><small>Runs once right after a new photo import, as one undoable layer. Never runs on the demo, reopened projects, references, skies or overlays.</small></span></label>
    <label class="pref-row"><input type="checkbox" id="pref-welcome" ${welcomeEnabled() ? 'checked' : ''}><span><b>Show the first-launch task chooser</b><small>Compact, inline start cards for enhancing, restoring, portraits, background removal, cleanup and templates. You can also reopen it from Home, Ctrl+K, or the top-bar Workspace menu.</small></span></label>
    <div class="btn-row" style="margin-top:8px"><button class="btn ghost sm" type="button" id="pref-welcome-reset">Reset chooser &amp; show now</button></div>
    <div class="notice" style="margin-top:9px"><span>${icon('info', 15)}</span><div>Auto Enhance always keeps scene mood and texture protection editable only as protections - texture preservation cannot be disabled.</div></div>`;
  const cb = $('#pref-auto-import', els.popPrefs);
  if (cb) cb.onchange = () => {
    localStorage.setItem(AE_IMPORT_PREF_KEY, cb.checked ? '1' : '0');
    toast(cb.checked ? 'New photos will be auto-enhanced on import.' : 'Auto Enhance on import is off. New photos open untouched.', 'info');
  };
  const wc = $('#pref-welcome', els.popPrefs);
  if (wc) wc.onchange = () => {
    localStorage.setItem('rg-welcome-enabled', wc.checked ? '1' : '0');
    if (wc.checked) localStorage.removeItem('rg-welcome-done');
    toast(wc.checked ? 'First-launch task chooser will appear when no photo is open.' : 'First-launch task chooser hidden. Reopen any time from Home or Ctrl+K.', 'info');
  };
  const wr = $('#pref-welcome-reset', els.popPrefs);
  if (wr) wr.onclick = () => {
    localStorage.setItem('rg-welcome-enabled', '1'); localStorage.removeItem('rg-welcome-done');
    renderPrefsPopover();
    if (!state) { renderWelcomeChooser(true); setStatus('Task chooser shown.'); }
    else toast('Chooser reset — it appears the next time no photo is open, or via Home / Ctrl+K.', 'info');
  };
}

/* ------------------------------------------------------------------ Scopes (v1.2, issue #10) */
let scopesTimer = null;
const SCOPE_TYPES = [['waveform', 'Waveform'], ['parade', 'RGB parade'], ['vectorscope', 'Vectorscope']];
function scopeLabelFor(type) { return type === 'parade' ? 'RGB parade' : type === 'vectorscope' ? 'Vectorscope' : 'Luma waveform'; }
function scopeRegionOptions() {
  const opts = [{ value: 'image', label: 'Whole image' }];
  if (state) {
    const masks = new Map();
    for (const layer of state.layers) {
      if (layer.type === 'adjustment' && layer.mask && !masks.has(layer.mask)) masks.set(layer.mask, layer.name || layer.id);
    }
    if (masks.size) {
      opts.push({ value: 'mask:visible', label: masks.size > 1 ? `All visible masks (${masks.size})` : 'Visible layer mask' });
      for (const [maskId, name] of masks) opts.push({ value: `mask:${maskId}`, label: `Mask · ${name}` });
    }
  }
  opts.push({ value: 'auto:subject', label: 'Auto region · Subject' }, { value: 'auto:sky', label: 'Auto region · Sky' },
    { value: 'auto:skin', label: 'Auto region · Skin' }, { value: 'auto:faces', label: 'Auto region · Faces' });
  return opts;
}
function scopeValidData() {
  const d = ui.scopesData;
  return d && d.region && d.region.key === ui.scopeRegion ? d : null;
}
function scopeTabsHtml() {
  return SCOPE_TYPES.map(([id, label]) => `<button type="button" class="${ui.scopeType === id ? 'active' : ''}" data-action="scope-type" data-scope="${id}" aria-pressed="${ui.scopeType === id}">${label}</button>`).join('');
}
function scopeRegionSelectHtml() {
  const opts = scopeRegionOptions();
  if (!opts.some(o => o.value === ui.scopeRegion)) ui.scopeRegion = 'image';
  return `<select data-scope-region aria-label="Scope sampling region">${opts.map(o => `<option value="${esc(o.value)}" ${o.value === ui.scopeRegion ? 'selected' : ''}>${esc(o.label)}</option>`).join('')}</select>`;
}
function scopeAriaLabel(data) {
  const reg = data?.region?.label || 'whole image';
  const l = data?.stats?.luma || {};
  return `${scopeLabelFor(ui.scopeType)} for ${reg}, ${data?.sample_count || 0} pixels sampled, luma median ${Math.round(l.p50 || 0)} out of 255. Source 8-bit sRGB.`;
}
function scopeFootText(data) {
  const st = data?.stats || {}, l = st.luma || {};
  return `L p5 ${Math.round(l.p5 || 0)} · p50 ${Math.round(l.p50 || 0)} · p95 ${Math.round(l.p95 || 0)} · hi ${((st.channel_high_clip || 0) * 100).toFixed(1)}%`;
}
function renderScopesCard() {
  if (!els.scopesCard) return;
  if (!state) {
    els.scopesCard.innerHTML = `<div class="card-head"><h3>Scopes</h3><span class="badge-soft">8-bit sRGB</span></div><p class="ae-lead">Waveform, RGB parade and Cb/Cr vectorscope appear when a photo is open. Scopes never modify pixels.</p>`;
    return;
  }
  const data = scopeValidData();
  let body;
  if (data) {
    const cov = data.region?.coverage ?? 1;
    body = `<canvas id="scope-canvas" width="560" height="320" role="img" aria-label="${esc(scopeAriaLabel(data))}"></canvas>
      <div class="scope-foot"><span>${esc(data.region.label)} · ${(cov * 100).toFixed(1)}% sampled</span><span>${esc(scopeFootText(data))}</span></div>`;
  } else if (ui.scopesError) {
    body = `<div class="scope-error">${icon('info', 14)}<span>${esc(ui.scopesError)}</span><button class="btn quiet sm" type="button" data-action="scope-refresh">${icon('refresh', 12)} Retry</button></div>`;
  } else {
    body = `<div class="scope-loading"><span class="spinner sm"></span>${ui.scopesLoading ? 'Computing scopes…' : 'Scopes update after the preview renders.'}</div>`;
  }
  els.scopesCard.innerHTML = `<div class="card-head"><h3>Scopes</h3><span class="scope-head-right"><button class="icon-btn sm" type="button" data-action="scope-open" title="Open larger scopes" aria-label="Open larger scopes">${icon('fit', 13)}</button><span class="badge-soft">8-bit sRGB</span></span></div>
    <div class="scope-tabs" role="group" aria-label="Scope type">${scopeTabsHtml()}</div>
    ${scopeRegionSelectHtml()}
    ${body}
    <div class="scope-source">${icon('info', 11)} Working source: 8-bit sRGB · ${state.layers.length > 1 ? 'current layered render' : 'current render'} · no universal skin-tone target line</div>`;
  drawScopesCanvas();
}
function scopeModalOpen() {
  const m = els.modalRoot;
  return !!(m && !m.classList.contains('hidden') && m.querySelector('.scope-modal'));
}
function renderScopesModal() {
  if (!state) return;
  const data = scopeValidData();
  let inner;
  if (data) {
    const cov = data.region?.coverage ?? 1;
    inner = `<canvas id="scope-modal-canvas" width="1120" height="640" role="img" aria-label="${esc(scopeAriaLabel(data))}"></canvas>
      <div class="scope-foot"><span>${esc(data.region.label)} · ${(cov * 100).toFixed(1)}% sampled · ${Number(data.sample_count || 0).toLocaleString()} px</span><span>${esc(scopeFootText(data))}</span></div>`;
  } else if (ui.scopesError) {
    inner = `<div class="scope-error">${icon('info', 14)}<span>${esc(ui.scopesError)}</span><button class="btn quiet sm" type="button" data-action="scope-refresh">${icon('refresh', 12)} Retry</button></div>`;
  } else inner = `<div class="scope-loading"><span class="spinner sm"></span>${ui.scopesLoading ? 'Computing scopes…' : 'Scopes update after the preview renders.'}</div>`;
  els.modalRoot.innerHTML = `<div class="modal-card wide scope-modal"><div class="modal-head"><div><h2>Scopes</h2><p>${esc(scopeLabelFor(ui.scopeType))} sampled from the current render — 8-bit sRGB working source.</p></div><button class="icon-btn" id="scope-modal-x" type="button" aria-label="Close scopes">${icon('x', 18)}</button></div>
    <div class="modal-body">
      <div class="row scope-modal-controls"><div class="scope-tabs" role="group" aria-label="Scope type">${scopeTabsHtml()}</div>${scopeRegionSelectHtml()}</div>
      ${inner}
      <div class="ae-analysis-note">${icon('info', 14)}<span>Waveform maps luma (Rec.709) across the frame; parade shows R, G and B separately; Cb/Cr vectorscope shows chroma only and deliberately draws <b>no universal skin-tone target line</b>. Scopes read the rendered result and never alter pixels. JPEG white balance is baked in; RAW/HDR/ICC handling is pending issue #6.</span></div>
    </div>
    <div class="modal-foot"><span class="ae-modal-source">${esc(data?.colour_space || '8-bit sRGB (IEC 61966-2-1)')}</span><button class="btn primary" id="scope-modal-close" type="button">Close</button></div></div>`;
  els.modalRoot.classList.remove('hidden');
  const close = () => { els.modalRoot.classList.add('hidden'); els.modalRoot.innerHTML = ''; els.modalRoot.onclick = null; };
  $('#scope-modal-x').onclick = close; $('#scope-modal-close').onclick = close;
  els.modalRoot.onclick = (ev) => { if (ev.target === els.modalRoot) close(); };
  drawScopesCanvas();
}
function openScopesModal() {
  if (!state) { toast('Open a photo first to use scopes.', 'info'); return; }
  closePopovers();
  const had = !!scopeValidData();
  ui.scopesError = ''; renderScopesModal();
  if (!had) scheduleScopes(0);
}
function drawScopesCanvas() {
  const data = scopeValidData(); if (!data) return;
  $$('#scope-canvas, #scope-modal-canvas').forEach((canvas) => {
    if (!canvas || !canvas.getContext) return;
    const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    ctx.globalCompositeOperation = 'source-over'; ctx.globalAlpha = 1;
    ctx.fillStyle = '#0B1020'; ctx.fillRect(0, 0, W, H);
    const gridStroke = 'rgba(255,255,255,.09)';
    ctx.lineWidth = Math.max(1, Math.round(W / 700));
    if (ui.scopeType === 'waveform') {
      ctx.strokeStyle = gridStroke;
      for (const t of [0.25, 0.5, 0.75]) { ctx.beginPath(); ctx.moveTo(0, Math.round(H * t) + .5); ctx.lineTo(W, Math.round(H * t) + .5); ctx.stroke(); }
      const g = data.waveform, off = document.createElement('canvas'); off.width = g.cols; off.height = g.rows;
      const octx = off.getContext('2d'), im = octx.createImageData(g.cols, g.rows);
      for (let r = 0; r < g.rows; r++) {
        const row = g.data[r];
        for (let c = 0; c < g.cols; c++) {
          const v = row[c]; if (v <= 0) continue;
          const i = (r * g.cols + c) * 4, a = Math.min(1, 0.16 + 0.95 * Math.pow(v, 0.62));
          im.data[i] = 94; im.data[i + 1] = 238; im.data[i + 2] = 188; im.data[i + 3] = Math.round(255 * a);
        }
      }
      octx.putImageData(im, 0, 0);
      ctx.imageSmoothingEnabled = true; ctx.drawImage(off, 0, 0, W, H);
      ctx.fillStyle = 'rgba(255,255,255,.42)'; ctx.font = `600 ${Math.max(10, Math.round(W / 64))}px ui-monospace, monospace`;
      ctx.fillText('100', 6, 15); ctx.fillText('50', 6, Math.round(H / 2) - 5); ctx.fillText('0', 6, H - 6);
    } else if (ui.scopeType === 'parade') {
      const p = data.parade, third = W / 3, colors = { r: [255, 84, 96], g: [64, 232, 150], b: [90, 150, 255] };
      ctx.strokeStyle = gridStroke;
      for (const t of [0.25, 0.5, 0.75]) { ctx.beginPath(); ctx.moveTo(0, Math.round(H * t) + .5); ctx.lineTo(W, Math.round(H * t) + .5); ctx.stroke(); }
      for (const [i, ch] of ['r', 'g', 'b'].entries()) {
        const g = p.channels[ch]; if (!g) continue;
        const off = document.createElement('canvas'); off.width = p.cols; off.height = p.rows;
        const octx = off.getContext('2d'), im = octx.createImageData(p.cols, p.rows), col = colors[ch];
        for (let r = 0; r < p.rows; r++) {
          const row = g[r];
          for (let c = 0; c < p.cols; c++) {
            const v = row[c]; if (v <= 0) continue;
            const j = (r * p.cols + c) * 4, a = Math.min(1, 0.14 + 0.95 * Math.pow(v, 0.62));
            im.data[j] = col[0]; im.data[j + 1] = col[1]; im.data[j + 2] = col[2]; im.data[j + 3] = Math.round(255 * a);
          }
        }
        octx.putImageData(im, 0, 0);
        ctx.imageSmoothingEnabled = true; ctx.drawImage(off, i * third, 0, third, H);
        ctx.fillStyle = 'rgba(255,255,255,.5)'; ctx.font = `700 ${Math.max(10, Math.round(W / 64))}px ui-monospace, monospace`;
        ctx.fillText(ch.toUpperCase(), i * third + 7, 15);
      }
      ctx.strokeStyle = 'rgba(255,255,255,.18)';
      for (const x of [third, third * 2]) { ctx.beginPath(); ctx.moveTo(Math.round(x) + .5, 0); ctx.lineTo(Math.round(x) + .5, H); ctx.stroke(); }
    } else {
      const v = data.vectorscope, bins = v.bins, side = Math.min(W - 24, H - 16), x0 = (W - side) / 2, y0 = (H - side) / 2;
      const off = document.createElement('canvas'); off.width = bins; off.height = bins;
      const octx = off.getContext('2d'), im = octx.createImageData(bins, bins);
      for (let r = 0; r < bins; r++) {
        const row = v.data[r];
        for (let c = 0; c < bins; c++) {
          const d = row[c]; if (d <= 0) continue;
          const j = (r * bins + c) * 4, a = Math.min(1, 0.14 + 0.95 * Math.pow(d, 0.62));
          im.data[j] = Math.round(92 + 120 * a); im.data[j + 1] = Math.round(210 + 30 * a); im.data[j + 2] = 255; im.data[j + 3] = Math.round(255 * a);
        }
      }
      octx.putImageData(im, 0, 0);
      ctx.imageSmoothingEnabled = true; ctx.drawImage(off, x0, y0, side, side);
      const cx = W / 2, cy = y0 + side / 2;
      ctx.strokeStyle = 'rgba(255,255,255,.25)';
      ctx.beginPath(); ctx.moveTo(x0, cy + .5); ctx.lineTo(x0 + side, cy + .5); ctx.moveTo(cx + .5, y0); ctx.lineTo(cx + .5, y0 + side); ctx.stroke();
      for (const k of [0.125, 0.25, 0.375]) { ctx.beginPath(); ctx.arc(cx, cy, side * k, 0, Math.PI * 2); ctx.stroke(); }
      ctx.fillStyle = 'rgba(255,255,255,.55)'; ctx.font = `600 ${Math.max(10, Math.round(W / 68))}px ui-monospace, monospace`;
      ctx.fillText('Cr ↑', cx + 7, y0 + 14); ctx.fillText('Cb →', x0 + side - 45, cy - 7);
      ctx.fillStyle = 'rgba(255,255,255,.36)'; ctx.fillText('neutral', cx + 7, cy + 15);
      ctx.fillStyle = 'rgba(255,255,255,.42)'; ctx.font = `600 ${Math.max(9, Math.round(W / 74))}px ui-monospace, monospace`;
      ctx.fillText('no skin-tone target line', x0 + 8, y0 + side - 8);
    }
  });
}
function scheduleScopes(delay = 140) {
  if (!state) return;
  clearTimeout(scopesTimer);
  scopesTimer = setTimeout(() => { loadScopes(); }, delay);
}
async function loadScopes() {
  if (!state) return;
  const startId = state.id, region = ui.scopeRegion, seq = ++ui.scopesSeq;
  ui.scopesLoading = true; ui.scopesError = '';
  try {
    const data = await api(`/api/projects/${startId}/scopes?region=${encodeURIComponent(region)}&max_dim=720`);
    if (!state || state.id !== startId || seq !== ui.scopesSeq || region !== ui.scopeRegion) return;
    ui.scopesData = data; ui.scopesLoading = false; ui.scopesError = '';
    renderScopesCard();
    if (scopeModalOpen()) renderScopesModal();
    drawScopesCanvas();
  } catch (e) {
    if (!state || state.id !== startId || seq !== ui.scopesSeq || region !== ui.scopeRegion) return;
    ui.scopesLoading = false; ui.scopesData = null; ui.scopesError = e.message || 'Scopes failed';
    renderScopesCard();
    if (scopeModalOpen()) renderScopesModal();
  }
}
function onScopeClick(ev) {
  const tr = ev.target.closest('[data-action]'); if (!tr) return;
  const action = tr.dataset.action; if (!action || !action.startsWith('scope-')) return;
  if (tr.disabled) return;
  if (action === 'scope-type') {
    ui.scopeType = ['waveform', 'parade', 'vectorscope'].includes(tr.dataset.scope) ? tr.dataset.scope : 'waveform';
    renderScopesCard(); if (scopeModalOpen()) renderScopesModal(); drawScopesCanvas();
  } else if (action === 'scope-open') { openScopesModal(); }
  else if (action === 'scope-refresh') { ui.scopesError = ''; ui.scopesData = null; renderScopesCard(); if (scopeModalOpen()) renderScopesModal(); scheduleScopes(0); }
}
function onScopeChange(ev) {
  const el = ev.target;
  if (el && el.matches && el.matches('select[data-scope-region]')) {
    ui.scopeRegion = el.value; ui.scopesData = null; ui.scopesError = ''; ui.scopesLoading = true;
    renderScopesCard(); if (scopeModalOpen()) renderScopesModal();
    scheduleScopes(0);
  }
}


/* ------------------------------------------------------------------ persistent history panel (v1.3) */
const HISTORY_OP_LABELS = {
  import: 'Import', history_started: 'Migration baseline', adjustment: 'Adjustment', preset: 'Preset',
  auto_enhance: 'Auto Enhance', layer_add: 'Layer added', layer_delete: 'Layer deleted',
  layer_reorder: 'Layer reorder', mask_create: 'Mask created', mask_edit: 'Mask edit', sky_replace: 'Sky replacement',
  reference_match: 'Reference match', overlay_add: 'Overlay', retouch: 'Retouch', crop: 'Crop', rotate: 'Rotate',
  flip: 'Flip', white_balance_pick: 'White-balance picker', undo: 'Undo', redo: 'Redo',
  revision_restore: 'Revision restore', snapshot_restore: 'Snapshot restore', recovery: 'Recovery', other: 'Edit',
  background_remove: 'Background removal', object_remove: 'Object cleanup', denoise: 'AI Denoise', upscale: 'Upscale',
  face_restore: 'Face detail', depth_mask: 'Depth map', depth_blur: 'Depth blur', studio_restore: 'Studio restore',
  heal_clone: 'Heal / Clone',
};
function historyOpLabel(op) { return HISTORY_OP_LABELS[op] || 'Edit'; }
function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}
function fmtHistoryTime(iso) {
  if (!iso) return '-';
  try { return new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }); }
  catch (_) { return iso; }
}
function historyHeadId() { return state?._history?.head_revision_id || null; }
function renderHistoryCard() {
  const el = els.historyCard; if (!el) return;
  if (!state) {
    el.innerHTML = `<div class="card-head"><h3>History</h3><span class="badge-soft">v1.3</span></div><p class="history-card-copy">Open a photo to view its persistent revisions and named snapshots.</p>`;
    return;
  }
  const head = historyHeadId();
  const snapTotal = ui.historySnapshots?.total;
  el.innerHTML = `<div class="card-head"><h3>History</h3><button class="btn soft sm" type="button" data-action="history-open" aria-label="Open revision history and named snapshots">${icon('clock', 13)} Open</button></div>
    <p class="history-card-copy">Persistent, non-destructive revisions stay available after reload. Restoring never deletes later history.</p>
    <div class="history-card-meta"><span class="badge-soft" title="${esc(head || '')}">${head ? 'Current ' + esc(head.slice(0, 10)) : 'Local history'}</span>${typeof snapTotal === 'number' ? `<span class="history-meta-note">${snapTotal} snapshot${snapTotal === 1 ? '' : 's'}</span>` : '<span class="history-meta-note">Named snapshots</span>'}</div>`;
}
function closeModalRoot({ restoreFocus = true } = {}) {
  if (!els.modalRoot) return;
  els.modalRoot.classList.add('hidden'); els.modalRoot.innerHTML = ''; els.modalRoot.onclick = null;
  els.modalRoot.removeAttribute('aria-label'); delete els.modalRoot.dataset.kind;
  ui.modalKind = null; ui.historyModalOpen = false;
  if (restoreFocus && ui.modalReturnFocus && document.contains(ui.modalReturnFocus)) {
    try { ui.modalReturnFocus.focus({ preventScroll: true }); } catch (_) {}
    ui.modalReturnFocus = null;
  } else if (restoreFocus) ui.modalReturnFocus = null;
}
function historyUsageHtml(ret) {
  if (!ret) return '';
  const pct = ret.budget_bytes > 0 ? Math.min(100, Math.round(ret.usage_bytes / ret.budget_bytes * 100)) : 0;
  return `<div class="history-usage ${ret.over_budget ? 'over' : ''}">
    <div class="history-usage-row"><span>${fmtBytes(ret.usage_bytes)} of ${fmtBytes(ret.budget_bytes)} used</span><span>keep ${ret.max_unpinned_revisions} unpinned · max ${ret.max_named_snapshots} snapshots</span></div>
    <div class="history-meter" role="meter" aria-label="History storage usage" aria-valuemin="0" aria-valuemax="${ret.budget_bytes}" aria-valuenow="${Math.min(ret.usage_bytes, ret.budget_bytes)}"><i style="width:${pct}%"></i></div>
    ${ret.over_budget ? '<p class="history-warning" role="alert">History storage is over budget. Named snapshots and the current state were kept; delete snapshots or raise the budget before adding more revisions.</p>' : ''}
  </div>`;
}
function historyRevisionRow(rev, snapNames) {
  const names = rev.snapshot_names || [];
  const selected = ui.historySelected === rev.revision_id;
  const unavailable = rev.snapshot_available === false;
  return `<article class="history-row ${rev.is_head ? 'current' : ''} ${selected ? 'selected' : ''}" data-rev="${esc(rev.revision_id)}">
    <button class="history-main" type="button" data-action="history-select" data-rev="${esc(rev.revision_id)}" aria-pressed="${selected}" aria-label="Inspect revision ${esc(rev.label)}, ${esc(historyOpLabel(rev.operation))}, ${esc(fmtHistoryTime(rev.created_at))}">
      <span class="history-line"><b>${esc(rev.label)}</b>${rev.is_head ? '<span class="history-current">Current</span>' : ''}${names.length ? `<span class="history-pin">${icon('star', 11)} ${esc(names[0])}${names.length > 1 ? ` +${names.length - 1}` : ''}</span>` : ''}${rev.finalized === false ? '<span class="history-draft">In progress</span>' : ''}</span>
      <span class="history-sub">${esc(historyOpLabel(rev.operation))} · ${esc(fmtHistoryTime(rev.created_at))} · rev ${esc(String(rev.sequence).padStart(3, '0'))}${unavailable ? ' · snapshot unavailable' : ''}${rev.truncated_before ? ' · earlier history pruned' : ''}</span>
    </button>
    <button class="btn ghost sm history-restore-btn" type="button" data-action="history-restore" data-rev="${esc(rev.revision_id)}" data-label="${esc(rev.label)}" ${rev.is_head || unavailable ? 'disabled' : ''} aria-label="Restore revision ${esc(rev.label)}">${icon('restore', 13)} Restore</button>
  </article>`;
}
function historyDetailHtml() {
  const d = ui.historyDetail; if (!d) return '';
  if (d.error && !d.revision) return `<div class="history-detail error" role="alert">${esc(ui.historyError || d.error)}</div>`;
  const rev = d.revision || {};
  return `<div class="history-detail" aria-live="polite">
    <div class="history-detail-head"><b>${esc(rev.label || 'Revision')}</b><span class="badge-soft">${esc(historyOpLabel(rev.operation || 'other'))}</span></div>
    <dl class="history-detail-grid">
      <div><dt>Created</dt><dd>${esc(fmtHistoryTime(rev.created_at))}</dd></div>
      <div><dt>Sequence</dt><dd>#${esc(String(rev.sequence || '-'))}</dd></div>
      <div><dt>Revision</dt><dd class="mono">${esc(rev.revision_id || '-')}</dd></div>
      <div><dt>Parent</dt><dd class="mono">${esc(rev.parent_revision_id || 'None')}</dd></div>
      <div><dt>Assets</dt><dd>${(rev.asset_refs || []).length}</dd></div>
      <div><dt>Masks</dt><dd>${(rev.mask_refs || []).length}</dd></div>
    </dl>
    ${d.available === false ? `<p class="history-warning" role="alert">Unavailable: ${esc(d.error || 'snapshot is missing or corrupt')}</p>` : ''}
    ${d.dependency_error ? `<p class="history-warning" role="alert">${esc(d.dependency_error)}</p>` : ''}
    ${rev.restored_from_revision_id ? `<p class="history-meta-note">Restored from <span class="mono">${esc(rev.restored_from_revision_id)}</span></p>` : ''}
  </div>`;
}
function renderHistoryModal() {
  if (ui.modalKind !== 'history') return;
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = 'history';
  root.setAttribute('aria-label', 'Revision history and named snapshots');
  const data = ui.historyData, snaps = ui.historySnapshots;
  const loading = ui.historyLoading && !data;
  let timeline = '';
  if (ui.historyError) {
    timeline = `<div class="history-error" role="alert">${esc(ui.historyError)}<button class="btn soft sm" type="button" data-action="history-refresh">Try again</button></div>`;
  } else if (loading) {
    timeline = `<div class="history-loading" role="status">${icon('clock', 16)} Loading persistent revisions.</div>`;
  } else if (data) {
    const revs = data.revisions || [];
    timeline = revs.length ? revs.map(r => historyRevisionRow(r)).join('') : '<div class="pop-empty">No revisions recorded yet.</div>';
    if (ui.historyHasMore) timeline += `<button class="btn soft sm history-more" type="button" data-action="history-more">Load older revisions</button>`;
  }
  const snapshotRows = snaps?.snapshots?.length ? snaps.snapshots.map(s => `<article class="snapshot-row" data-snapshot="${esc(s.snapshot_id)}">
      <div class="snapshot-main"><b>${esc(s.name)}</b><small>Pinned ${esc(fmtHistoryTime(s.created_at))} · rev ${esc((s.revision_id || '').slice(0, 12))}</small></div>
      <div class="snapshot-actions">
        <button class="btn ghost sm" type="button" data-action="snapshot-restore" data-snapshot="${esc(s.snapshot_id)}" data-label="${esc(s.name)}" aria-label="Restore named snapshot ${esc(s.name)}">${icon('restore', 13)} Restore</button>
        <button class="btn ghost sm" type="button" data-action="snapshot-rename" data-snapshot="${esc(s.snapshot_id)}" data-name="${esc(s.name)}" aria-label="Rename named snapshot ${esc(s.name)}">Rename</button>
        <button class="btn quiet sm danger" type="button" data-action="snapshot-delete" data-snapshot="${esc(s.snapshot_id)}" data-name="${esc(s.name)}" aria-label="Delete named snapshot ${esc(s.name)}">${icon('trash', 13)} Delete</button>
      </div>
    </article>`).join('') : '<div class="pop-empty">No named snapshots yet. Save important editing states as permanent bookmarks.</div>';
  const issues = data?.recovery?.issues || [];
  root.innerHTML = `<div class="modal-card wide history-modal" role="document">
    <div class="modal-head"><div><p class="panel-kicker">Saved on this device</p><h2>History</h2><p>Timeline of immutable project revisions. Restoring a revision creates a new change and keeps later history.</p></div><button class="icon-btn" id="history-close" type="button" data-action="history-close" aria-label="Close history">${icon('x', 18)}</button></div>
    <div class="modal-body history-body">
      ${data ? historyUsageHtml(data.retention) : ''}
      ${issues.length ? `<div class="history-warning" role="status"><b>History recovery notice:</b> ${issues.map(esc).join(' · ')}</div>` : ''}
      <div class="history-columns">
        <section class="history-section" aria-labelledby="history-timeline-title">
          <div class="history-section-head"><h3 id="history-timeline-title">Revision timeline</h3><span class="history-count">${data ? esc(String(data.total)) : '…'} saved</span></div>
          ${historyDetailHtml()}
          <div class="history-list" role="list" aria-label="Revisions newest first">${timeline}</div>
        </section>
        <section class="history-section history-snapshots" aria-labelledby="history-snapshots-title">
          <div class="history-section-head"><h3 id="history-snapshots-title">Named snapshots</h3><button class="btn soft sm" type="button" data-action="snapshot-create" ${state ? '' : 'disabled'}>${icon('star', 13)} New snapshot</button></div>
          <p class="history-offline-note">Snapshots pin a revision without copying the photo. Renaming or deleting a checkpoint never removes image assets.</p>
          <div class="snapshot-list">${snapshotRows}</div>
        </section>
      </div>
    </div>
    <div class="modal-foot"><span class="history-foot-note">${data ? esc(`${data.retention.max_unpinned_revisions} recent revisions retained automatically · named snapshots are never pruned silently`) : ''}</span><button class="btn primary" type="button" data-action="history-close">Close</button></div>
  </div>`;
  // Avoid rebuilding while the user is interacting if a snapshot list is mid-update.
}
async function openHistoryModal({ keepReturnFocus = false } = {}) {
  if (!state) { toast('Open a photo first to view its history.', 'info'); return; }
  if (!ui.modalReturnFocus) ui.modalReturnFocus = document.activeElement;
  await flushSync();
  if (!state) return;
  if (pendingSync || els.saveState?.dataset.state === 'error') {
    toast('Pending edits could not be saved. Resolve the save error before opening history.', 'error');
    if (!ui.modalKind) ui.modalReturnFocus = null;
    return;
  }
  ui.historyModalOpen = true; ui.modalKind = 'history'; ui.historyLoading = true; ui.historyError = '';
  ui.historySelected = null; ui.historyDetail = null; ui.historyData = null; ui.historySnapshots = null;
  renderHistoryModal();
  try { $('#history-close')?.focus({ preventScroll: true }); } catch (_) {}
  const pid = state.id;
  try {
    const [hist, snaps] = await Promise.all([
      api(`/api/projects/${pid}/history?limit=50&offset=0`),
      api(`/api/projects/${pid}/snapshots`),
    ]);
    if (!state || state.id !== pid || ui.modalKind !== 'history') return;
    ui.historyData = hist; ui.historySnapshots = snaps; ui.historyLoading = false;
    ui.historyOffset = hist.revisions.length; ui.historyHasMore = !!hist.has_more;
    if (state._history && hist.head_revision_id) state._history.head_revision_id = hist.head_revision_id;
    renderHistoryModal(); renderHistoryCard();
  } catch (e) {
    if (!state || state.id !== pid || ui.modalKind !== 'history') return;
    ui.historyLoading = false; ui.historyError = e.message || 'Could not load history';
    renderHistoryModal();
  }
}
const DARK_THEMES = new Set(['blue-hour', 'slate-studio', 'midnight-contrast']);
function openAboutModal() {
  if (!META) return;
  closePopovers();
  ui.modalReturnFocus = els.btnHelp || document.activeElement;
  ui.modalKind = 'about';
  const root = els.modalRoot;
  const dark = DARK_THEMES.has(document.documentElement.dataset.theme || 'rastergator');
  const logoSrc = dark ? '/static/img/deveg-logo-light.png' : '/static/img/deveg-logo.png';
  root.classList.remove('hidden'); root.dataset.kind = 'about';
  root.setAttribute('aria-label', 'About RasterGator and credits');
  root.innerHTML = `<div class="modal-card about-modal" role="document">
    <div class="modal-head"><div><p class="panel-kicker">About</p><h2>RasterGator ${esc(META.version)}</h2><p>Calm, local-first photo editing. Your photos and history stay on this computer.</p></div><button class="icon-btn" id="about-close" type="button" data-action="about-close" aria-label="Close about">${icon('x', 18)}</button></div>
    <div class="modal-body about-body">
      <div class="about-intro">
        <img class="about-app-icon" src="/static/img/rastergator.png" alt="" width="46" height="46">
        <div><b>RasterGator</b><small>Version ${esc(META.version)} · local &amp; private</small></div>
      </div>
      <div class="about-credit-card">
        <div class="about-credit-copy">
          <p class="panel-kicker">Created by</p>
          <h3>Designed &amp; developed by Deveg.</h3>
          <p>Independent developer behind RasterGator's calm, capable photo workflow.</p>
        </div>
        <img class="about-deveg-logo" src="${logoSrc}" alt="Deveg" width="160" height="50" decoding="async">
      </div>
      <div class="about-facts">
        <div class="about-fact">${icon('shield', 14)}<span>Non-destructive layers, masks and persistent history</span></div>
        <div class="about-fact">${icon('leaf', 14)}<span>No accounts, cloud, telemetry or CDN dependencies</span></div>
        <div class="about-fact">${icon('info', 14)}<span>MIT-licensed project · third-party notices included</span></div>
      </div>
    </div>
    <div class="modal-foot"><span class="about-foot-note">RasterGator ${esc(META.version)} · Designed &amp; developed by Deveg.</span><button class="btn primary" type="button" data-action="about-close">Close</button></div>
  </div>`;
  try { $('#about-close')?.focus({ preventScroll: true }); } catch (_) {}
}
function onAboutClick(ev) {
  const tr = ev.target.closest('[data-action]'); if (!tr) return;
  const action = tr.dataset.action;
  if (!action || !action.startsWith('about-')) return;
  if (tr.disabled) return;
  ev.preventDefault();
  if (action === 'about-open') openAboutModal();
  else if (action === 'about-close') closeModalRoot();
}
async function loadMoreHistory() {
  if (!state || ui.historyLoading || !ui.historyHasMore) return;
  ui.historyLoading = true;
  const pid = state.id;
  try {
    const hist = await api(`/api/projects/${pid}/history?limit=50&offset=${ui.historyOffset}`);
    if (!state || state.id !== pid || ui.modalKind !== 'history' || !ui.historyData) return;
    const existing = new Set(ui.historyData.revisions.map(r => r.revision_id));
    hist.revisions.forEach(r => { if (!existing.has(r.revision_id)) ui.historyData.revisions.push(r); });
    ui.historyOffset += hist.revisions.length; ui.historyHasMore = !!hist.has_more;
    ui.historyData.total = hist.total; ui.historyData.retention = hist.retention;
    renderHistoryModal();
  } catch (e) { toast(`Could not load older revisions: ${e.message}`, 'error'); }
  finally { ui.historyLoading = false; }
}
async function selectHistoryRevision(revId) {
  if (!state) return;
  ui.historySelected = revId; ui.historyDetail = null;
  renderHistoryModal();
  try {
    const d = await api(`/api/projects/${state.id}/history/${encodeURIComponent(revId)}`);
    if (ui.modalKind === 'history' && ui.historySelected === revId) { ui.historyDetail = d; renderHistoryModal(); }
  } catch (e) {
    if (ui.modalKind === 'history' && ui.historySelected === revId) {
      ui.historyDetail = { error: e.message || 'Revision unavailable' }; renderHistoryModal();
    }
  }
}
function openSnapshotDialog(mode, snapshot = null) {
  if (!state) return;
  if (!ui.modalReturnFocus) ui.modalReturnFocus = document.activeElement;
  ui.modalKind = mode === 'rename' ? 'snapshot-rename' : 'snapshot-create';
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = ui.modalKind;
  const title = mode === 'rename' ? 'Rename named snapshot' : 'Create named snapshot';
  root.setAttribute('aria-label', title);
  root.innerHTML = `<div class="modal-card snapshot-dialog" role="document">
    <div class="modal-head"><div><h2>${title}</h2><p>${mode === 'rename' ? 'Only the snapshot label changes; the pinned revision stays untouched.' : 'Bookmark the current saved revision. You can restore it later without losing newer history.'}</p></div><button class="icon-btn" type="button" data-action="dialog-cancel" aria-label="Close dialog">${icon('x', 18)}</button></div>
    <form id="snapshot-form" class="modal-body" novalidate>
      <label class="field"><span>Snapshot name</span><input id="snapshot-name-input" class="text-input" type="text" maxlength="80" required autocomplete="off" value="${esc(snapshot?.name || '')}" aria-describedby="snapshot-name-help snapshot-name-error"></label>
      <p id="snapshot-name-help" class="history-meta-note">Up to 80 characters. Duplicate names are allowed.</p>
      <p id="snapshot-name-error" class="form-error" role="alert"></p>
    </form>
    <div class="modal-foot"><button class="btn quiet" type="button" data-action="dialog-cancel">Cancel</button><button class="btn primary" type="submit" form="snapshot-form" id="snapshot-save">${mode === 'rename' ? 'Save name' : 'Create snapshot'}</button></div>
  </div>`;
  const input = $('#snapshot-name-input');
  const form = $('#snapshot-form');
  const err = $('#snapshot-name-error');
  const submit = async (ev) => {
    ev?.preventDefault?.();
    const name = (input?.value || '').replace(/\s+/g, ' ').trim();
    if (!name) { err.textContent = 'Enter a non-empty snapshot name.'; input?.focus(); return; }
    if (name.length > 80) { err.textContent = 'Snapshot names must be at most 80 characters.'; input?.focus(); return; }
    if (ui.historyBusy) return; ui.historyBusy = true;
    const saveBtn = $('#snapshot-save'); if (saveBtn) saveBtn.disabled = true;
    err.textContent = '';
    try {
      if (mode === 'rename') {
        await api(`/api/projects/${state.id}/snapshots/${encodeURIComponent(snapshot.snapshot_id)}`, { method: 'PATCH', body: { name } });
        toast('Snapshot renamed.', 'success');
      } else {
        await flushSync();
        if (pendingSync || els.saveState?.dataset.state === 'error') throw new Error('pending edits could not be saved');
        const head = historyHeadId();
        const res = await api(`/api/projects/${state.id}/snapshots`, { method: 'POST', body: { name, expected_head_revision_id: head || undefined } });
        toast(`Named snapshot “${res.snapshot.name}” created.`, 'success');
      }
      ui.historyBusy = false;
      closeModalRoot({ restoreFocus: false });
      await openHistoryModal({ keepReturnFocus: true });
    } catch (e) {
      err.textContent = e.message || 'Could not save snapshot.';
      ui.historyBusy = false; if (saveBtn) saveBtn.disabled = false;
    }
  };
  form.onsubmit = submit;
  input.onkeydown = (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); submit(ev); } };
  try { input.focus({ preventScroll: true }); if (snapshot && mode === 'rename') input.select(); } catch (_) {}
}
function openSnapshotDeleteDialog(snapshot) {
  ui.modalKind = 'snapshot-delete';
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = ui.modalKind;
  root.setAttribute('aria-label', `Delete named snapshot ${snapshot.name}`);
  root.innerHTML = `<div class="modal-card snapshot-dialog" role="document">
    <div class="modal-head"><div><h2>Delete named snapshot?</h2><p>“${esc(snapshot.name)}” will no longer be pinned. Its revision and image assets remain unless later retention removes it.</p></div><button class="icon-btn" type="button" data-action="dialog-cancel" aria-label="Close dialog">${icon('x', 18)}</button></div>
    <div class="modal-foot"><button class="btn quiet" type="button" data-action="dialog-cancel" id="snapshot-delete-cancel">Cancel</button><button class="btn danger" type="button" data-action="snapshot-delete-confirm" data-snapshot="${esc(snapshot.snapshot_id)}" id="snapshot-delete-confirm">Delete snapshot</button></div>
  </div>`;
  try { $('#snapshot-delete-cancel')?.focus({ preventScroll: true }); } catch (_) {}
}
function openRestoreConfirmDialog({ kind, id, label }) {
  ui.modalKind = 'restore-confirm';
  const root = els.modalRoot;
  root.classList.remove('hidden'); root.dataset.kind = ui.modalKind;
  root.setAttribute('aria-label', 'Confirm restore');
  const what = kind === 'snapshot' ? 'named snapshot' : 'revision';
  root.innerHTML = `<div class="modal-card snapshot-dialog restore-dialog" role="document">
    <div class="modal-head"><div><h2>Restore ${what}?</h2><p>Restore “${esc(label || 'revision')}”. This creates a new revision and keeps all newer history; you can undo the restoration.</p></div><button class="icon-btn" type="button" data-action="dialog-cancel" aria-label="Close dialog">${icon('x', 18)}</button></div>
    <div class="modal-foot"><button class="btn quiet" type="button" data-action="dialog-cancel" id="restore-cancel">Cancel</button><button class="btn primary" type="button" data-action="restore-confirm" data-kind="${esc(kind)}" data-id="${esc(id)}" data-label="${esc(label || '')}" id="restore-confirm">${icon('restore', 14)} Restore</button></div>
  </div>`;
  try { $('#restore-cancel')?.focus({ preventScroll: true }); } catch (_) {}
}
async function performRestore({ kind, id, label }) {
  if (!state || ui.historyBusy) return;
  const startId = state.id;
  ui.historyBusy = true; closeModalRoot({ restoreFocus: false });
  try {
    await flushSync();
    if (!state || state.id !== startId) return;
    if (pendingSync || els.saveState?.dataset.state === 'error') throw new Error('pending edits could not be saved');
    const endpoint = kind === 'snapshot'
      ? `/api/projects/${startId}/snapshots/${encodeURIComponent(id)}/restore`
      : `/api/projects/${startId}/history/${encodeURIComponent(id)}/restore`;
    const body = kind === 'snapshot' ? {} : { label: `Restored ${label || 'revision'}` };
    setStatus(kind === 'snapshot' ? 'Restoring named snapshot.' : 'Restoring revision.');
    const res = await api(endpoint, { method: 'POST', body });
    if (!state || state.id !== startId) return;
    if (res.changed) {
      pushHistory();
      adoptDoc(res.project, { preserveView: false });
      invalidateViewCaches(true); ui.maskCache.clear(); ui.tool = 'select';
      renderAll(); setSaveState('saved');
      await Promise.all([loadPreview(), loadHistogram()]);
      scheduleScopes(0);
      setStatus(`Restored ${label || 'revision'}`);
      setCalmMessage('Restored. Later history was kept - Undo returns to the previous state.');
      toast('Restored as a new change. Later revisions are still in history.', 'success');
    } else {
      adoptDoc(res.project, { preserveView: true }); setSaveState('saved'); renderAll();
      toast('That revision is already the current state.', 'info');
    }
    renderHistoryCard();
    ui.historyBusy = false;
    await openHistoryModal({ keepReturnFocus: true });
  } catch (e) {
    ui.historyBusy = false;
    if (state && state.id === startId) {
      setSaveState(pendingSync ? 'saving' : (els.saveState?.dataset.state === 'saving' ? 'saved' : els.saveState?.dataset.state || 'saved'));
      renderAll();
      toast(`Restore failed: ${e.message}`, 'error');
      openHistoryModal({ keepReturnFocus: true });
    }
  }
}
async function restorePreviousRevisionCommand() {
  if (!state) return;
  await flushSync();
  if (!state || pendingSync || els.saveState?.dataset.state === 'error') { toast('Pending edits could not be saved before restoring.', 'error'); return; }
  try {
    const hist = await api(`/api/projects/${state.id}/history?limit=2&offset=0`);
    const prev = (hist.revisions || []).find(r => !r.is_head && r.sequence === hist.revisions[1]?.sequence) || (hist.revisions || [])[1];
    if (!prev) { toast('There is no earlier saved revision yet.', 'info'); return; }
    if (!prev.snapshot_available) { toast('The previous revision snapshot is unavailable.', 'error'); return; }
    openRestoreConfirmDialog({ kind: 'revision', id: prev.revision_id, label: prev.label });
  } catch (e) { toast(`Could not find the previous revision: ${e.message}`, 'error'); }
}
async function onHistoryClick(ev) {
  const tr = ev.target.closest('[data-action]'); if (!tr) return;
  const action = tr.dataset.action;
  if (!action || !(action.startsWith('history-') || action.startsWith('snapshot-') || action.startsWith('restore-') || action === 'dialog-cancel')) return;
  if (tr.disabled) return;
  if (action === 'dialog-cancel') { ev.preventDefault(); closeModalRoot(); return; }
  if (action === 'history-open') { ev.preventDefault(); await openHistoryModal(); return; }
  if (action === 'history-close') { ev.preventDefault(); closeModalRoot(); return; }
  if (action === 'history-refresh') { ev.preventDefault(); await openHistoryModal({ keepReturnFocus: true }); return; }
  if (action === 'history-select') { ev.preventDefault(); await selectHistoryRevision(tr.dataset.rev); return; }
  if (action === 'history-more') { ev.preventDefault(); await loadMoreHistory(); return; }
  if (action === 'history-restore') {
    ev.preventDefault();
    openRestoreConfirmDialog({ kind: 'revision', id: tr.dataset.rev, label: tr.dataset.label });
    return;
  }
  if (action === 'snapshot-create') {
    ev.preventDefault();
    openSnapshotDialog('create');
    return;
  }
  if (action === 'snapshot-rename') {
    ev.preventDefault();
    const snap = (ui.historySnapshots?.snapshots || []).find(s => s.snapshot_id === tr.dataset.snapshot);
    openSnapshotDialog('rename', snap || { snapshot_id: tr.dataset.snapshot, name: tr.dataset.name || '' });
    return;
  }
  if (action === 'snapshot-restore') {
    ev.preventDefault();
    openRestoreConfirmDialog({ kind: 'snapshot', id: tr.dataset.snapshot, label: tr.dataset.label });
    return;
  }
  if (action === 'snapshot-delete') {
    ev.preventDefault();
    const snap = (ui.historySnapshots?.snapshots || []).find(s => s.snapshot_id === tr.dataset.snapshot);
    openSnapshotDeleteDialog(snap || { snapshot_id: tr.dataset.snapshot, name: tr.dataset.name || 'snapshot' });
    return;
  }
  if (action === 'snapshot-delete-confirm') {
    ev.preventDefault();
    const sid = tr.dataset.snapshot, startId = state?.id; if (!startId) return;
    try {
      await api(`/api/projects/${startId}/snapshots/${encodeURIComponent(sid)}`, { method: 'DELETE' });
      toast('Snapshot deleted. Its revision and assets were kept.', 'info');
      closeModalRoot({ restoreFocus: false });
      ui.modalKind = 'history';
      await openHistoryModal({ keepReturnFocus: true });
    } catch (e) { toast(`Could not delete snapshot: ${e.message}`, 'error'); }
    return;
  }
  if (action === 'restore-confirm') {
    ev.preventDefault();
    await performRestore({ kind: tr.dataset.kind, id: tr.dataset.id, label: tr.dataset.label });
  }
}
function focusablesInModal() {
  if (!els.modalRoot) return [];
  return $$('button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])', els.modalRoot)
    .filter(el => el.offsetParent !== null || el === document.activeElement);
}

/* ------------------------------------------------------------------ stage drawing */
function dpr() { return Math.min(2, window.devicePixelRatio || 1); }
function fitSizeCanvases() {
  const st = els.stage; if (!st) return;
  const w = Math.max(1, st.clientWidth), h = Math.max(1, st.clientHeight); const d = dpr();
  for (const c of [els.photoCanvas, els.overlayCanvas]) {
    const W = Math.round(w * d), H = Math.round(h * d);
    if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
  }
}
function stageMetrics(useBefore = false) {
  const st = els.stage; const cw = st.clientWidth, ch = st.clientHeight;
  const bmp = useBefore && ui.beforeBitmap ? ui.beforeBitmap : ui.previewBitmap;
  if (!bmp) return null;
  const bw = bmp.width, bh = bmp.height; const pad = Math.max(18, Math.min(42, cw * .035));
  const fit = Math.min((cw - pad * 2) / bw, (ch - pad * 2) / bh);
  const zoom = clamp(ui.zoom, .25, 18); const s = fit * zoom; const w = bw * s, h = bh * s;
  return { x: cw / 2 + ui.panX - w / 2, y: ch / 2 + ui.panY - h / 2, w, h, s, fit, cw, ch, bw, bh, zoom };
}
function drawPhoto() {
  const cv = els.photoCanvas; const ctx = cv.getContext('2d'); const d = dpr();
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height);
  if (!state || !ui.previewBitmap) return;
  ctx.setTransform(d, 0, 0, d, 0, 0);
  const m = stageMetrics(ui.beforeHold || ui.compare); if (!m) return;
  const mAfter = stageMetrics(false) || m;
  const r = { x: mAfter.x, y: mAfter.y, w: mAfter.w, h: mAfter.h };
  ctx.save();
  ctx.shadowColor = 'rgba(4, 16, 44, 0.32)'; ctx.shadowBlur = 28; ctx.shadowOffsetY = 12;
  ctx.fillStyle = 'rgba(0,0,0,0.01)'; ctx.fillRect(r.x, r.y, r.w, r.h);
  ctx.restore();
  ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
  const before = ui.beforeBitmap;
  if ((ui.compare || ui.beforeHold) && before) {
    const mb = stageMetrics(true);
    const rb = { x: mb.x, y: mb.y, w: mb.w, h: mb.h };
    if (ui.beforeHold) {
      ctx.drawImage(before, r.x, r.y, r.w, r.h);
    } else {
      const sx = r.x + r.w * ui.split;
      ctx.drawImage(before, rb.x, rb.y, rb.w, rb.h);
      // after image clipped to right side of split
      ctx.save(); ctx.beginPath(); ctx.rect(sx, r.y - 2, Math.max(0, r.x + r.w - sx) + 2, r.h + 4); ctx.clip();
      ctx.drawImage(ui.previewBitmap, r.x, r.y, r.w, r.h); ctx.restore();
      // divider
      ctx.save();
      ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = 8;
      ctx.strokeStyle = 'rgba(255,255,255,.95)'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(sx, r.y - 6); ctx.lineTo(sx, r.y + r.h + 6); ctx.stroke();
      ctx.shadowColor = 'transparent';
      const cy = r.y + r.h / 2;
      ctx.fillStyle = 'rgba(255,255,255,.96)'; ctx.beginPath(); ctx.arc(sx, cy, 15, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = 'rgba(20,40,80,.22)'; ctx.lineWidth = 1; ctx.stroke();
      ctx.fillStyle = '#17315E'; ctx.font = '600 11px system-ui, sans-serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('◀ ▶', sx, cy + 0.5);
      ctx.fillStyle = 'rgba(9, 20, 44, .55)'; ctx.font = '700 10px system-ui, sans-serif'; ctx.textAlign = 'left'; ctx.fillText('BEFORE', r.x + 12, r.y + 18);
      ctx.textAlign = 'right'; ctx.fillText('AFTER', r.x + r.w - 12, r.y + 18);
      ctx.restore();
    }
    ctx.save(); ctx.strokeStyle = 'rgba(255,255,255,.22)'; ctx.lineWidth = 1; ctx.strokeRect(r.x + .5, r.y + .5, r.w - 1, r.h - 1); ctx.restore();
  } else {
    ctx.drawImage(ui.previewBitmap, r.x, r.y, r.w, r.h);
    ctx.save(); ctx.strokeStyle = 'rgba(255,255,255,.18)'; ctx.lineWidth = 1; ctx.strokeRect(r.x + .5, r.y + .5, r.w - 1, r.h - 1); ctx.restore();
  }
}
function tintColor() {
  const th = document.documentElement.dataset.theme || 'rastergator';
  return th === 'rastergator' || th === 'paper-calm' || th === 'forest-mist' ? '#0C8BF5' : '#72F2FF';
}
async function ensureMaskTint(maskId) {
  if (!maskId) return null;
  const key = `${pid()}|${maskId}|${document.documentElement.dataset.theme}`;
  if (ui.maskCache.has(key)) return ui.maskCache.get(key);
  try {
    const res = await fetch(`/api/projects/${pid()}/masks/${encodeURIComponent(maskId)}?t=${Date.now()}`, { cache: 'no-store' });
    if (!res.ok) return null;
    const bmp = await createImageBitmap(await res.blob());
    const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height; const cx = c.getContext('2d');
    cx.drawImage(bmp, 0, 0);
    const img = cx.getImageData(0, 0, c.width, c.height); const d = img.data;
    const hex = tintColor(); const r = parseInt(hex.slice(1, 3), 16), g = parseInt(hex.slice(3, 5), 16), b = parseInt(hex.slice(5, 7), 16);
    for (let i = 0; i < d.length; i += 4) { const a = d[i]; d[i] = r; d[i + 1] = g; d[i + 2] = b; d[i + 3] = a; }
    cx.putImageData(img, 0, 0); bmp.close && bmp.close();
    ui.maskCache.set(key, c); return c;
  } catch (_) { return null; }
}
function drawOverlay() {
  const cv = els.overlayCanvas; const ctx = cv.getContext('2d'); const d = dpr();
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, cv.width, cv.height);
  if (!state || !ui.previewBitmap) return;
  ctx.setTransform(d, 0, 0, d, 0, 0);
  const m = stageMetrics(ui.beforeHold && !ui.compare); if (!m) return;
  const rect = m;
  const identity = isIdentityTransform(state.transform);
  const sel = selectedLayer();

  // 1) selected layer mask overlay
  if (identity && !ui.compare && !ui.beforeHold && ui.showMask && sel?.mask) {
    const key = `${pid()}|${sel.mask}|${document.documentElement.dataset.theme}`;
    if (ui.maskCache.has(key)) {
      ctx.save(); ctx.globalAlpha = 0.42; ctx.imageSmoothingEnabled = true; ctx.drawImage(ui.maskCache.get(key), rect.x, rect.y, rect.w, rect.h); ctx.restore();
    } else {
      ensureMaskTint(sel.mask).then(() => drawOverlay());
    }
  }

  // 2) detection boxes
  if (identity && !ui.compare && !ui.beforeHold && ui.detections.length) {
    ui.boxRects = [];
    ui.detections.slice(0, 12).forEach((det, i) => {
      const [bx, by, bw, bh] = det.box; const x = rect.x + bx * rect.w, y = rect.y + by * rect.h, w = bw * rect.w, h = bh * rect.h;
      ui.boxRects.push({ i, x, y, w, h, det });
      ctx.save();
      ctx.fillStyle = 'rgba(10, 180, 255, .07)'; ctx.fillRect(x, y, w, h);
      ctx.lineWidth = 3.2; ctx.strokeStyle = 'rgba(4, 16, 36, .45)'; ctx.strokeRect(x - 1.6, y - 1.6, w + 3.2, h + 3.2);
      ctx.lineWidth = 1.7; ctx.strokeStyle = '#7DF9FF'; ctx.strokeRect(x, y, w, h);
      const label = `${det.label} ${Math.round(det.confidence * 100)}%`;
      ctx.font = '650 11px system-ui, sans-serif'; const tw = ctx.measureText(label).width + 14;
      const ly = Math.max(rect.y + 2, y - 22);
      ctx.fillStyle = 'rgba(5, 20, 40, .88)'; ctx.beginPath(); ctx.roundRect(x, ly, tw, 20, 6); ctx.fill();
      ctx.fillStyle = '#C9FBFF'; ctx.textAlign = 'left'; ctx.textBaseline = 'middle'; ctx.fillText(label, x + 7, ly + 10.5);
      ctx.restore();
    });
  } else ui.boxRects = [];

  // 3) draft brush stroke + cursor
  if (identity && !ui.compare && !ui.beforeHold && (ui.tool === 'brush' || ui.tool === 'retouch')) {
    if (ui.draft && ui.draft.points.length) {
      const pts = ui.draft.points.map(p => [rect.x + p[0] * rect.w, rect.y + p[1] * rect.h]);
      const rad = Math.max(2, ui.brushSize / 1000 * rect.w);
      const col = ui.tool === 'retouch' ? 'rgba(255, 110, 140, .55)' : (ui.maskMode === 'subtract' ? 'rgba(255, 110, 140, .50)' : 'rgba(90, 235, 255, .50)');
      ctx.save(); ctx.strokeStyle = col; ctx.fillStyle = col; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.lineWidth = rad * 2;
      ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]); for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]); ctx.stroke();
      if (pts.length === 1) { ctx.beginPath(); ctx.arc(pts[0][0], pts[0][1], rad, 0, Math.PI * 2); ctx.fill(); }
      ctx.restore();
    }
    if (ui.cursor && ui.cursor.over) {
      const rad = Math.max(2, ui.brushSize / 1000 * rect.w);
      const col = ui.tool === 'retouch' || ui.maskMode === 'subtract' ? '#FF8FA3' : '#7DF9FF';
      ctx.save(); ctx.beginPath(); ctx.arc(ui.cursor.x, ui.cursor.y, rad, 0, Math.PI * 2); ctx.lineWidth = 2.4; ctx.strokeStyle = 'rgba(0,10,25,.55)'; ctx.stroke(); ctx.lineWidth = 1.4; ctx.strokeStyle = col; ctx.stroke();
      ctx.beginPath(); ctx.arc(ui.cursor.x, ui.cursor.y, 2.2, 0, Math.PI * 2); ctx.fillStyle = col; ctx.fill(); ctx.restore();
    }
  }
}
function drawAll() { fitSizeCanvases(); drawPhoto(); drawOverlay(); }

/* ------------------------------------------------------------------ stage interactions */
function imgNorm(ev) {
  const m = stageMetrics(false); if (!m) return null;
  const r = els.stage.getBoundingClientRect(); const mx = ev.clientX - r.left, my = ev.clientY - r.top;
  return { mx, my, m, nx: (mx - m.x) / m.w, ny: (my - m.y) / m.h, inside: mx >= m.x && mx <= m.x + m.w && my >= m.y && my <= m.y + m.h };
}
function zoomAt(mx, my, factor) {
  const m = stageMetrics(false); if (!m) return;
  const nx = (mx - m.x) / m.w, ny = (my - m.y) / m.h;
  const newZoom = clamp(ui.zoom * factor, .3, 16); if (Math.abs(newZoom - ui.zoom) < 1e-4) return;
  ui.zoom = newZoom; const fit = m.fit; const w = m.bw * fit * ui.zoom, h = m.bh * fit * ui.zoom;
  ui.panX = mx - nx * w - m.cw / 2 + w / 2; ui.panY = my - ny * h - m.ch / 2 + h / 2;
  clampPan(m); updateZoomLabel(); updateChrome(); drawAll();
}
function clampPan(m) {
  if (!m) return; const pad = 60;
  const limX = Math.max(0, (m.bw * m.fit * ui.zoom - m.cw) / 2 + pad);
  const limY = Math.max(0, (m.bh * m.fit * ui.zoom - m.ch) / 2 + pad);
  if (ui.zoom <= 1.02) { ui.panX = 0; ui.panY = 0; } else { ui.panX = clamp(ui.panX, -limX, limX); ui.panY = clamp(ui.panY, -limY, limY); }
}
function resetView() { ui.zoom = 1; ui.panX = 0; ui.panY = 0; updateZoomLabel(); updateChrome(); drawAll(); }
function onWheel(ev) {
  if (!state || !ui.previewBitmap) return; ev.preventDefault();
  const r = els.stage.getBoundingClientRect(); zoomAt(ev.clientX - r.left, ev.clientY - r.top, Math.exp(-ev.deltaY * 0.0015));
}
function touchPair() {
  const pts = Array.from(ui.touch.values()).slice(0, 2);
  if (pts.length < 2) return null;
  const [a, b] = pts;
  return { dist: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), cx: (a.x + b.x) / 2, cy: (a.y + b.y) / 2 };
}
function onStageDown(ev) {
  if (!state || !ui.previewBitmap) return;
  els.stage.focus({ preventScroll: true });
  if (ui.aePick) {
    const pp = imgNorm(ev);
    if (ev.button === 0 && pp && pp.inside) {
      ev.preventDefault(); ui.aePick = false; els.stage.classList.remove('picking');
      pickNeutralAt(pp.nx, pp.ny);
    }
    return;
  }
  if (window.innerWidth <= 760 && isDrawerOpen()) { closeDrawer(); return; }
  const p = imgNorm(ev); if (!p) return;
  const isTouch = ev.pointerType === 'touch';

  // --- touch bookkeeping: two-finger pinch zoom/pan and double-tap zoom
  if (isTouch) {
    ui.touch.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (ui.touch.size >= 2) {
      const pair = touchPair();
      if (ui.draft) { ui.draft = null; scheduleOverlay(); }
      ui.panning = null; ui.splitDrag = null; ui.tap = null; ui.lastTap = null;
      els.stage.classList.remove('panning');
      ui.pinch = pair;
      ui.touch.forEach((_, id) => { try { els.stage.setPointerCapture(id); } catch (_) {} });
      ev.preventDefault();
      return;
    }
    ui.pinch = null;
    if (ui.tool === 'select' && ev.isPrimary !== false) {
      ui.tap = { id: ev.pointerId, x: ev.clientX, y: ev.clientY, t: performance.now(), moved: false };
    }
  }

  // split handle drag
  if (ui.compare && !ui.beforeHold) {
    const r = stageMetrics(false);
    const sx = r ? r.x + r.w * ui.split : -1;
    if (Math.abs(p.mx - sx) < 24 && p.my > p.m.y - 16 && p.my < p.m.y + p.m.h + 16) {
      ui.tap = null; ui.splitDrag = { pointerId: ev.pointerId }; els.stage.setPointerCapture(ev.pointerId); ev.preventDefault(); return;
    }
  }
  const left = ev.button === 0;
  // middle button or Space held always pans
  const forcePan = ev.button === 1 || (left && (ui.spaceDown || ev.altKey));
  // clicking a detected object box in Select mode turns it into a mask
  if (!forcePan && left && ui.tool === 'select' && isIdentityTransform() && ui.detections.length && p.inside) {
    const hit = ui.boxRects.find(b => p.mx >= b.x && p.mx <= b.x + b.w && p.my >= b.y && p.my <= b.y + b.h);
    if (hit) { ui.tap = null; runAutoMask('object', null, hit.det.box); ev.preventDefault(); return; }
  }
  // dragging in Select mode while zoomed pans the photo
  const selectPan = left && ui.tool === 'select' && ui.zoom > 1.02 && !ui.compare && p.inside;
  if (forcePan || selectPan) {
    ui.panning = { pointerId: ev.pointerId, sx: ev.clientX, sy: ev.clientY, px: ui.panX, py: ui.panY };
    els.stage.setPointerCapture(ev.pointerId); els.stage.classList.add('panning'); ev.preventDefault(); return;
  }
  if (!left) return;
  // brush / retouch
  if ((ui.tool === 'brush' || ui.tool === 'retouch') && p.inside) {
    if (!ensureBrushAllowed()) return;
    ui.draft = { tool: ui.tool, pointerId: ev.pointerId, points: [[clamp(p.nx, 0, 1), clamp(p.ny, 0, 1)]], lastX: p.mx, lastY: p.my };
    els.stage.setPointerCapture(ev.pointerId); ev.preventDefault(); drawOverlay();
  }
}
function onStageMove(ev) {
  if (!state) return;
  const r = els.stage.getBoundingClientRect(); const mx = ev.clientX - r.left, my = ev.clientY - r.top;
  if (ev.pointerType === 'touch') {
    if (ui.touch.has(ev.pointerId)) ui.touch.set(ev.pointerId, { x: ev.clientX, y: ev.clientY });
    if (ui.tap && ui.tap.id === ev.pointerId && !ui.tap.moved && Math.hypot(ev.clientX - ui.tap.x, ev.clientY - ui.tap.y) > 10) ui.tap.moved = true;
    if (ui.pinch && ui.touch.size >= 2) {
      const pair = touchPair(); if (!pair) return;
      const factor = pair.dist / ui.pinch.dist;
      if (Math.abs(factor - 1) > 0.002) zoomAt(pair.cx - r.left, pair.cy - r.top, factor);
      ui.panX += pair.cx - ui.pinch.cx; ui.panY += pair.cy - ui.pinch.cy;
      clampPan(stageMetrics(false));
      ui.pinch.dist = pair.dist; ui.pinch.cx = pair.cx; ui.pinch.cy = pair.cy;
      updateZoomLabel(); updateChrome(); drawAll();
      return;
    }
  }
  if (ui.splitDrag) {
    const p = imgNorm(ev); if (p) { ui.split = clamp((p.mx - p.m.x) / p.m.w, 0.04, 0.96); drawPhoto(); }
    return;
  }
  if (ui.panning) {
    ui.panX = ui.panning.px + (ev.clientX - ui.panning.sx); ui.panY = ui.panning.py + (ev.clientY - ui.panning.sy);
    clampPan(stageMetrics(false)); drawAll();
    return;
  }
  if (ui.draft) {
    const p = imgNorm(ev); if (!p) return;
    if (Math.hypot(p.mx - ui.draft.lastX, p.my - ui.draft.lastY) >= 2.5) {
      ui.draft.points.push([clamp(p.nx, 0, 1), clamp(p.ny, 0, 1)]); ui.draft.lastX = p.mx; ui.draft.lastY = p.my; drawOverlay();
    }
    return;
  }
  if (ui.tool === 'brush' || ui.tool === 'retouch') {
    const p = imgNorm(ev); ui.cursor = { x: mx, y: my, over: !!p && p.inside };
    scheduleOverlay();
  }
}
async function onStageUp(ev) {
  if (ev.pointerType === 'touch') {
    ui.touch.delete(ev.pointerId);
    const isTap = ui.tap && ui.tap.id === ev.pointerId ? ui.tap : null;
    if (isTap) ui.tap = null;
    if (ui.pinch) {
      if (ui.touch.size < 2) ui.pinch = null;
      try { els.stage.releasePointerCapture(ev.pointerId); } catch (_) {}
      return;
    }
    if (isTap && ev.type !== 'pointercancel' && !isTap.moved && performance.now() - isTap.t < 360 && ui.tool === 'select' && ui.touch.size === 0) {
      if (ui.panning) { ui.panning = null; els.stage.classList.remove('panning'); }
      const now = performance.now(); const last = ui.lastTap;
      if (last && now - last.t < 330 && Math.hypot(isTap.x - last.x, isTap.y - last.y) < 36) {
        ui.lastTap = null;
        if (ui.zoom > 1.05) resetView();
        else { const r = els.stage.getBoundingClientRect(); zoomAt(isTap.x - r.left, isTap.y - r.top, 2.4); }
      } else {
        ui.lastTap = { t: now, x: isTap.x, y: isTap.y };
      }
      try { els.stage.releasePointerCapture(ev.pointerId); } catch (_) {}
      return;
    }
  }
  if (ui.splitDrag) { ui.splitDrag = null; try { els.stage.releasePointerCapture(ev.pointerId); } catch (_) {} return; }
  if (ui.panning) { if (ui.panning.pointerId === ev.pointerId || ev.pointerType !== 'touch') { ui.panning = null; els.stage.classList.remove('panning'); } try { els.stage.releasePointerCapture(ev.pointerId); } catch (_) {} return; }
  if (ui.draft) {
    const draft = ui.draft; ui.draft = null; scheduleOverlay();
    if (draft.points.length === 0) return;
    // simplify stroke points (keep ends, every 2nd) to keep payload small
    let pts = draft.points; if (pts.length > 80) { const step = Math.ceil(pts.length / 60); pts = pts.filter((_, i) => i % step === 0 || i === pts.length - 1); }
    const stroke = { mode: draft.tool === 'retouch' ? 'add' : ui.maskMode, points: pts, radius: clamp(ui.brushSize / 1000, .004, .3), hardness: ui.brushHardness };
    if (draft.tool === 'brush') await submitBrush([stroke]); else await submitRetouch([stroke]);
  }
}
function onStageLeave() { if (ui.cursor) { ui.cursor = null; scheduleOverlay(); } }

async function submitBrush(strokes) {
  const sel = selectedLayer(); if (!sel) return;
  if (!(await prepareServerAction())) return;
  pushHistory();
  try {
    setStatus('Painting mask…');
    const res = await api(`/api/projects/${pid()}/mask/brush`, { method: 'POST', body: { layer_id: sel.id, mask_id: sel.mask || null, strokes, feather: 0 } });
    adoptDoc(res.project, { preserveView: true }); ui.showMask = true; ui.maskCache.clear(); setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    setStatus('Mask stroke saved — undo restores the previous shape');
  } catch (e) { popHistory(); toast(`Brush failed: ${e.message}`, 'error'); }
}
async function submitRetouch(strokes) {
  if (!(await prepareServerAction())) return;
  const studioMode = ui.healCloneMode || 'legacy';
  pushHistory();
  try {
    if (studioMode === 'heal' || studioMode === 'clone') {
      setStatus(studioMode === 'clone' ? 'Cloning from the selected source.' : 'Healing on a safe copy.');
      const body = { mode: studioMode, strokes, radius: 0.02, feather: 1.0 };
      if (studioMode === 'clone') body.source = { x: ui.healCloneSource.x, y: ui.healCloneSource.y };
      const res = await api(`/api/projects/${pid()}/studio/heal-clone`, { method: 'POST', body });
      if (studioMode === 'clone') ui.beforeBitmap = null;
      adoptDoc(res.project, { preserveView: true }); setSaveState('saved');
      renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
      setStatus(`${studioMode === 'clone' ? 'Clone' : 'Heal'} applied as a new asset (${res.method})`);
      toast(`${studioMode === 'clone' ? 'Clone stamp' : 'Heal brush'} applied. Undo restores the previous version.`, 'success');
      return;
    }
    setStatus('Healing a safe copy.'); setCalmMessage('Healing on a copy. If it is not right, undo brings the photo straight back.');
    const res = await api(`/api/projects/${pid()}/retouch`, { method: 'POST', body: { strokes, radius: 6 } });
    ui.beforeBitmap = null; adoptDoc(res.project, { preserveView: true }); setSaveState('saved');
    renderAll(); await Promise.all([loadPreview(), loadHistogram()]);
    setStatus('Retouch applied to a new copy - original still preserved'); toast('Healed a copy. Undo restores the previous version.', 'success');
  } catch (e) { popHistory(); toast(`Retouch failed: ${e.message}`, 'error'); }
}

/* ------------------------------------------------------------------ popovers / recents / theme / help */
function closePopovers() { [els.popRecent, els.popTheme, els.popPrefs, els.popHelp].forEach(p => p && p.classList.add('hidden')); }
function openPrefsPopover() {
  if (!els.popPrefs) return;
  renderPrefsPopover();
  const open = togglePopover(els.popPrefs, els.btnPrefs);
  if (open && els.btnPrefs) els.btnPrefs.setAttribute('aria-expanded', 'true');
}
function positionPopover(el, trigger) {
  if (!trigger) return;
  if (window.innerWidth <= 760) { el.style.left = ''; el.style.right = ''; return; }
  const host = document.querySelector('.topbar').getBoundingClientRect();
  const r = trigger.getBoundingClientRect();
  const w = el.offsetWidth;
  const alignLeft = trigger.dataset.align === 'left';
  const left = clamp(alignLeft ? r.left : r.right - w, 8, Math.max(8, window.innerWidth - w - 8));
  el.style.left = `${left - host.left}px`; el.style.right = 'auto';
}
function togglePopover(el, trigger) {
  const willOpen = el.classList.contains('hidden'); closePopovers();
  if (willOpen) { el.classList.remove('hidden'); positionPopover(el, trigger); }
  return willOpen;
}
async function refreshRecents(silent = false) {
  try {
    const data = await api('/api/projects'); recents = data.projects || []; lastRecentsRefresh = Date.now();
    renderRecentPopover(); renderEmptyRecents();
  } catch (_) { if (!silent) toast('Could not read recent projects.', 'error'); }
}
function fmtDate(iso) {
  if (!iso) return '';
  const d = new Date(iso); const now = new Date(); const diff = (now - d) / 1000;
  if (diff < 60) return 'just now'; if (diff < 3600) return `${Math.round(diff / 60)} min ago`; if (diff < 86400) return `${Math.round(diff / 3600)} h ago`;
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}
function renderRecentPopover() {
  const el = els.popRecent;
  el.innerHTML = `<div class="pop-title"><h3>Recent projects</h3><span>${recents.length} on this device</span></div>` + (recents.length ? recents.slice(0, 12).map(r => `<div class="recent-item" data-recent="${esc(r.id)}" role="button" tabindex="0"><img src="${r.thumb}" alt="" loading="lazy"><div class="ri-main"><b>${esc(r.name)}</b><small>${r.width} × ${r.height} · ${fmtDate(r.updated_at)}</small></div><button class="icon-btn sm ri-del" data-del-recent="${esc(r.id)}" title="Delete project">${icon('trash', 14)}</button></div>`).join('') : '<div class="pop-empty">Nothing here yet. Open a photo or try the demo valley.</div>');
}
function renderEmptyRecents() {
  const el = els.emptyRecents; if (!el) return;
  el.innerHTML = recents.slice(0, 4).map(r => `<button class="empty-recent" data-recent="${esc(r.id)}"><img src="${r.thumb}" alt="" loading="lazy">${esc(r.name)}</button>`).join('');
  if (recents.length && !$('#empty-open')) return;
}
function buildThemePopover() {
  els.popTheme.innerHTML = `<div class="pop-title"><h3>Appearance</h3><span>1 default + 5 calm themes</span></div>` + META.themes.map(t => `<button class="theme-item" data-theme-id="${t.id}" type="button"><span class="theme-swatches">${t.swatch.map(c => `<i style="background:${c}"></i>`).join('')}</span><span><b>${esc(t.name)}${t.id === 'rastergator' ? ' · default' : ''}</b><small>${esc(t.note)}</small></span></button>`).join('') + `<div class="notice" style="margin-top:8px"><span>${icon('leaf', 15)}</span><div>Muted surfaces keep attention on your photo. Colour is saved for meaning: primary actions, masks and warnings. Theme choice stays on this device.</div></div>`;
}
function buildHelpPopover() {
  els.popHelp.innerHTML = `<div class="pop-title"><h3>RasterGator ${esc(META.version)}</h3><span>${META.local_first ? 'local · private' : ''}</span></div>
    <div class="help-section"><h4>Shortcuts</h4>${META.shortcuts.map(s => `<div class="help-row"><kbd>${esc(s.keys)}</kbd><span>${esc(s.action)}</span></div>`).join('')}</div>
    <div class="help-section"><h4>What is real under the hood</h4>
      <div class="help-row"><span>Layers &amp; masks</span><span>non-destructive NumPy / OpenCV</span></div>
      <div class="help-row"><span>Compute core</span><span>${esc(nativeSummary())}</span></div>
      <div class="help-row"><span>Object detection</span><span>YOLOv8n ONNX, on device</span></div>
      <div class="help-row"><span>Sky &amp; subject</span><span>connected colour + GrabCut matte</span></div>
      <div class="help-row"><span>Tone reference</span><span>CIELAB statistics matching</span></div>
      <div class="help-row"><span>Retouch</span><span>OpenCV inpainting on a safe copy</span></div>
      <div class="help-row"><span>Privacy</span><span>no uploads, no accounts, no telemetry</span></div>
    </div>
    <div class="help-section"><h4>Calm by design</h4><p style="margin:0;font-size:11.8px;line-height:1.55;color:var(--muted)">One clear next step, forgiving undo, quiet autosave, restrained colour and reduced-motion support keep cognitive load low - especially when you are working against a clock.</p></div>
    <button class="help-about-link" type="button" data-action="about-open" aria-label="About RasterGator and credits">
      <span class="help-about-main">${icon('info', 16)}<span><b>About RasterGator &amp; credits</b><small>Version, local-first details and developer credit</small></span></span>
      <span class="help-about-arrow">${icon('arrowRight', 14)}</span>
    </button>
`;
}
function nativeSummary() {
  const n = META?.native || {};
  if (!n.available) return 'Python fallback · NumPy / OpenCV';
  return `C++17 native · ${n.compiler || 'compiled'} · ${n.threads} thread${n.threads === 1 ? '' : 's'}`;
}
function renderNativeStatus() {
  const n = META?.native || {};
  if (!els.statusNative) return;
  if (n.available) {
    els.statusNative.dataset.kind = 'native';
    els.statusNative.innerHTML = `${icon('bolt', 11)}<span class="native-full">C++17 · ${n.threads} threads</span><span class="native-short">C++</span>`;
    els.statusNative.title = `Native C++17 core active — ${n.compiler || 'compiled'}, ${n.threads} threads. Kernels: ${(n.kernels || []).join(', ')}`;
  } else {
    els.statusNative.dataset.kind = 'python';
    els.statusNative.innerHTML = `${icon('bolt', 11)}<span class="native-full">Python core</span><span class="native-short">Py</span>`;
    els.statusNative.title = `NumPy / OpenCV fallback active. Build native/build.ps1 with Visual Studio for the C++17 core.${n.error ? ' (' + n.error + ')' : ''}`;
  }
}
function applyTheme(id) {
  if (!META.themes.some(t => t.id === id)) id = 'rastergator';
  document.documentElement.dataset.theme = id; localStorage.setItem('rg-theme', id);
  buildThemePopover();
  $$('.theme-item', els.popTheme).forEach(b => b.classList.toggle('active', b.dataset.themeId === id));
  ui.maskCache.clear(); if (lastHist) drawHistogram(lastHist); scheduleOverlay();
}
function setFocus(on) {
  ui.focus = on; document.documentElement.dataset.focus = on ? 'true' : 'false'; localStorage.setItem('rg-focus', on ? '1' : '0');
  ui.tool = ui.tool === 'select' ? 'select' : ui.tool; updateChrome(); setTimeout(() => { fitSizeCanvases(); drawAll(); }, 80);
  if (on) { setCalmMessage('Calm Focus is on. Only the essentials remain — the photo, your current tools, and export.'); closePopovers(); }
  setStatus(on ? 'Calm Focus mode — essentials only' : 'Calm Focus off');
}
function setReducedMotion(on) {
  ui.reducedMotion = on; document.documentElement.dataset.reducedMotion = on ? 'true' : 'false'; localStorage.setItem('rg-reduced-motion', on ? '1' : '0'); updateChrome();
}

/* ------------------------------------------------------------------ command palette (Fluent command bar) */
function tempButton(dataset = {}) { const b = document.createElement('button'); Object.assign(b.dataset, dataset); return b; }

function commandCatalog() {
  const cmds = [];
  const add = (id, group, title, hint, ic, run, keywords = '', swatch = '') => cmds.push({ id, group, title, hint, icon: ic, run, swatch, keywords: `${title} ${group} ${keywords}`.toLowerCase() });
  add('file-open', 'File', 'Open a photo…', 'Start a new local project from an image', 'folder', () => els.fileImport.click(), 'import upload jpg png');
  add('file-demo', 'File', 'Try the demo valley', 'Create a fresh synthetic demo project', 'image', () => createDemo(), 'sample example synthetic');
  if (state) {
    add('file-save', 'File', 'Save project now', 'Flush pending changes to disk · Ctrl+S', 'shield', () => { runSync(); toast('Saved locally. Nothing leaves this device.', 'success'); }, 'sync autosave flush');
    add('file-export', 'File', 'Export photo…', 'JPEG, PNG or WebP at full resolution · Ctrl+E', 'download', () => openExportModal(), 'download png jpeg webp save as');
  }
  if (state) {
    const tabs = [
      ['adjust', 'Adjust', 'Tone, colour, detail and frame controls', 'sliders'],
      ['layers', 'Layers', 'Stack, blend modes, opacity and masks', 'layers'],
      ['masks', 'Masks', 'Auto selection, object detection and brushes', 'mask'],
      ['presets', 'Looks', 'One-click starting points you can refine', 'sparkle'],
      ['sky', 'Sky', 'Replace the sky with an editable layer', 'cloud'],
      ['reference', 'Tone reference', 'Match the palette and light of another photo', 'droplet'],
      ['studio', 'AI Studio', 'Restoration profiles, background removal, cleanup, denoise, upscale and models', 'wand'],
    ];
    for (const [id, label, hint, ic] of tabs) add(`tab-${id}`, 'Go to', `Go to ${label}`, hint, ic, () => openTab(id, { openDrawerOnMobile: true }), `tab panel ${id} open show`);
    add('edit-undo', 'Edit', 'Undo', 'Step back one change · Ctrl+Z', 'undo', () => undo(), 'back revert previous');
    add('edit-redo', 'Edit', 'Redo', 'Reapply the last undone change · Ctrl+Shift+Z', 'redo', () => redo(), 'forward again');
    add('edit-auto-tone', 'Edit', 'Auto tone', 'Analyse the photo and set the sliders', 'sparkle', () => { openTab('adjust'); handleAction('auto-tone', tempButton()); }, 'automatic exposure ai analyse');
    add('edit-auto-wb', 'Edit', 'Auto white balance', 'Balance temperature and tint from neutral tones', 'droplet', () => { openTab('adjust'); handleAction('auto-wb', tempButton()); }, 'wb temperature tint neutral');
    add('edit-auto-enhance', 'Edit', 'Auto Enhance', 'One calibrated, reversible layer for light and colour', 'wand', () => applyAutoEnhance({ prefs: autoAePrefs(), source: 'palette' }), 'automatic ai enhance one click calibrated exposure colour');
    if (autoLayer()) {
      add('edit-ae-reanalyse', 'Edit', 'Auto Enhance: Re-analyse', 'Replace the one Auto Enhance layer using current settings', 'refresh', () => applyAutoEnhance({ prefs: autoAePrefs(), source: 'reanalyse' }), 'auto enhance refresh replace reapply');
      add('edit-ae-pick', 'Edit', ui.aePick ? 'Auto Enhance: Cancel neutral picker' : 'Auto Enhance: Pick neutral', 'Click a grey or white surface to refine white balance', 'droplet', () => toggleAePick(), 'white balance neutral picker temperature tint');
      add('edit-ae-analysis', 'Edit', 'Auto Enhance: Show analysis', 'Scene cues, confidence, protections and every slider decision', 'info', () => openAutoAnalysisModal(), 'auto enhance inspect analysis diagnostics');
      add('edit-ae-remove', 'Edit', 'Auto Enhance: Remove', 'Delete only the Auto Enhance layer — user layers stay', 'trash', () => removeAutoEnhance(), 'auto enhance delete revert');
    }
    add('edit-add-adjustment', 'Layers', 'Add an adjustment layer', 'New non-destructive tone / colour layer', 'plus', () => handleAction('add-adjustment', tempButton()), 'new layer grade');
    add('edit-add-overlay', 'Layers', 'Add an image overlay…', 'Frame, texture or light-leak PNG', 'image', () => els.fileOverlay.click(), 'png layer texture');
    add('edit-detect', 'Masks', 'Detect objects', 'Run YOLOv8n on-device detection', 'target', () => { openTab('masks'); setTimeout(() => { const b = $('button[data-action="detect-objects"]', els.leftPanel); if (b) b.click(); }, 80); }, 'yolo ai boxes find object');
    add('view-compare', 'View', ui.compare ? 'Exit before / after split' : 'Before / after split', 'Drag the centre handle · /', 'split', () => toggleCompare(), 'original compare');
    add('view-scopes', 'View', 'Show scopes', 'Luma waveform, RGB parade and Cb/Cr vectorscope', 'target', () => openScopesModal(), 'scopes waveform parade vectorscope colour monitor');
    add('history-open', 'History', 'Open Revision History', 'Browse persistent revisions, recovery checkpoints and named snapshots', 'clock', () => openHistoryModal(), 'history revisions timeline restore checkpoint recovery persistent');
    add('history-snapshot', 'History', 'Create Named Snapshot', 'Bookmark the current saved revision without duplicating image assets', 'star', () => openSnapshotDialog('create'), 'named snapshot bookmark pin save state');
    if (state._history?.head_revision_id) {
      add('history-restore-previous', 'History', 'Restore Previous Revision', 'Restore the saved revision before the current head', 'restore', () => restorePreviousRevisionCommand(), 'history previous undo restore revision');
    }
    add('view-focus', 'View', ui.focus ? 'Leave Calm Focus' : 'Enter Calm Focus', 'Keep only the canvas and current tools · F', 'leaf', () => setFocus(!ui.focus), 'zen minimal hide panels');
    add('studio-open', 'Studio', 'Open AI Studio', 'Auto Enhance v2 profiles, background removal and pixel tools', 'wand', () => openTab('studio', { openDrawerOnMobile: true }), 'ai restore studio background remove denoise upscale face depth');
    add('models-open', 'Studio', 'Open Model Manager', 'Optional ONNX models, checksums, runtime providers and storage', 'shield', () => openModelsModal(), 'models onnx runtime migan birefnet download install');
    add('view-fit', 'View', 'Fit photo to screen', 'Reset zoom and pan · 0', 'fit', () => resetView(), 'zoom reset');
    add('view-motion', 'View', ui.reducedMotion ? 'Use normal motion' : 'Reduce motion', 'Minimise animations and transitions', 'leaf', () => setReducedMotion(!ui.reducedMotion), 'animation accessibility');
  }
  for (const t of (META?.themes || [])) {
    add(`theme-${t.id}`, 'Theme', `Use theme: ${t.name}`, t.note, 'palette', () => { applyTheme(t.id); setStatus(`Theme: ${t.name}`); }, `appearance colours ${t.id} ${t.mode}`, t.swatch?.[1] || '');
  }
  add('prefs-open', 'Preferences', 'Open preferences', 'Auto-enhance on import and other saved choices', 'sliders', () => openPrefsPopover(), 'settings preferences local');
  add('welcome-open', 'Preferences', 'Show task chooser / templates', 'Reopen the first-launch workflow chooser and starter templates', 'sparkle', () => { closePalette(); if (state) { ui.tab = 'adjust'; renderAll(); toast('Close this project or open Home to see the chooser; templates can be reopened here any time.', 'info'); } else { renderWelcomeChooser(true); } }, 'welcome start template choose first launch home');
  add('prefs-ae-import', 'Preferences', `Auto-enhance new photos on import: ${autoEnhanceOnImport() ? 'On' : 'Off'}`, 'Toggle the ON-by-default import preference', 'sparkle', () => {
    const next = !autoEnhanceOnImport(); localStorage.setItem(AE_IMPORT_PREF_KEY, next ? '1' : '0'); renderPrefsPopover();
    toast(next ? 'New photos will be auto-enhanced on import.' : 'Auto Enhance on import is off. New photos open untouched.', 'info');
  }, 'auto enhance import new photos preference toggle', autoEnhanceOnImport() ? '#12B8B2' : '#8A94A6');
  add('help-open', 'Help', 'Show shortcuts & about', 'Keyboard reference and what is real under the hood', 'help', () => { togglePopover(els.popHelp, els.btnHelp); }, 'keys help about');
  add('help-about', 'Help', 'About RasterGator & credits', 'Version, local-first details and developer credit', 'info', () => openAboutModal(), 'about credits deveg developer version license');
  return cmds;
}

function filterCommands(query) {
  const all = commandCatalog();
  const q = (query || '').trim().toLowerCase();
  if (!q) return all;
  const tokens = q.split(/\s+/).filter(Boolean);
  return all
    .map((c) => {
      const hay = c.keywords + ' ' + c.id;
      if (!tokens.every((tok) => hay.includes(tok))) return null;
      const exact = c.title.toLowerCase().includes(q) || c.id.includes(q.replace(/\s+/g, '-'));
      const starts = c.title.toLowerCase().startsWith(q);
      return { ...c, score: (exact ? 3 : 0) + (starts ? 2 : 0) };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score)
    .slice(0, 40);
}

function renderPalette() {
  paletteItems = filterCommands(els.paletteInput.value);
  if (paletteIndex >= paletteItems.length) paletteIndex = Math.max(0, paletteItems.length - 1);
  let lastGroup = '';
  let html = '';
  if (!paletteItems.length) {
    html = `<div class="palette-empty">${icon('search', 22)}<b>No commands match “${esc(els.paletteInput.value.trim())}”</b><span>Try “sky”, “theme blue”, “export”, “mask” or “undo”.</span></div>`;
  }
  paletteItems.forEach((c, i) => {
    if (c.group !== lastGroup) { html += `<div class="palette-group" role="presentation">${esc(c.group)}</div>`; lastGroup = c.group; }
    html += `<button type="button" class="palette-item ${i === paletteIndex ? 'active' : ''}" id="pal-opt-${i}" data-palette-index="${i}" role="option" aria-selected="${i === paletteIndex}">
      <span class="pi-icon">${icon(c.icon, 16)}</span>
      <span class="pi-main"><b>${esc(c.title)}</b><small>${esc(c.hint)}</small></span>
      ${c.swatch ? `<i class="pi-swatch" style="background:${esc(c.swatch)}"></i>` : ''}
      ${i === paletteIndex ? `<kbd>${icon('enter', 12)}</kbd>` : ''}
    </button>`;
  });
  els.paletteList.innerHTML = html;
  els.paletteInput.setAttribute('aria-activedescendant', paletteItems.length ? `pal-opt-${paletteIndex}` : '');
  const active = $(`#pal-opt-${paletteIndex}`, els.paletteList);
  if (active) active.scrollIntoView({ block: 'nearest' });
}

function openPalette(prefill = '') {
  if (!META || !els.palette) return;
  closePopovers();
  els.palette.classList.remove('hidden');
  els.paletteInput.value = prefill; paletteIndex = 0;
  renderPalette();
  els.paletteInput.focus({ preventScroll: true }); els.paletteInput.select();
}
function closePalette() {
  if (!els.palette || els.palette.classList.contains('hidden')) return;
  els.palette.classList.add('hidden');
  els.paletteInput.value = ''; els.paletteInput.blur();
}
function paletteMove(delta) {
  if (!paletteItems.length) return;
  paletteIndex = (paletteIndex + delta + paletteItems.length) % paletteItems.length;
  renderPalette();
}
function runPaletteIndex(i) {
  const c = paletteItems[i]; if (!c) return;
  closePalette();
  try { c.run(); } catch (e) { toast(`Command failed: ${e.message}`, 'error'); }
}
function onPaletteKey(ev) {
  if (ev.key === 'ArrowDown') { ev.preventDefault(); paletteMove(1); }
  else if (ev.key === 'ArrowUp') { ev.preventDefault(); paletteMove(-1); }
  else if (ev.key === 'Home') { ev.preventDefault(); paletteIndex = 0; renderPalette(); }
  else if (ev.key === 'End') { ev.preventDefault(); paletteIndex = Math.max(0, paletteItems.length - 1); renderPalette(); }
  else if (ev.key === 'Enter') { ev.preventDefault(); runPaletteIndex(paletteIndex); }
  else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); closePalette(); }
}

/* ------------------------------------------------------------------ export modal */
function exportPresetById(id) { return (META?.export_presets || {})[id] || null; }
function exportOptionsFromForm() {
  const val = (id) => document.getElementById(id)?.value ?? '';
  const checked = (id) => !!document.getElementById(id)?.checked;
  const preset = val('exp-preset');
  const opts = {
    preset: preset && preset !== 'custom' ? preset : null,
    format: val('exp-format') || 'jpeg',
    quality: Number(val('exp-quality') || 92),
    resample: val('exp-resample') || 'lanczos',
    sharpen: checked('exp-sharpen'),
    preserve_exif: checked('exp-exif'),
    preserve_iptc: checked('exp-iptc'),
    preserve_xmp: checked('exp-xmp'),
    preserve_icc: checked('exp-icc'),
    background_color: val('exp-bg-color') || '#ffffff',
  };
  const w = val('exp-width').trim(), h = val('exp-height').trim(), pct = val('exp-percent').trim();
  if (w) opts.width = Number(w);
  if (h) opts.height = Number(h);
  if (pct) opts.percent = Number(pct);
  const alpha = val('exp-alpha');
  if (alpha === 'preserve') opts.preserve_alpha = true;
  else if (alpha === 'flatten') opts.preserve_alpha = false;
  if (preset && preset !== 'custom') opts.preset = preset;
  if (!opts.preset) delete opts.preset;
  return opts;
}
function exportQueryString(opts) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(opts || {})) {
    if (v === null || v === undefined || v === '') continue;
    q.set(k, typeof v === 'boolean' ? (v ? 'true' : 'false') : String(v));
  }
  return q.toString();
}
function applyExportPresetToForm() {
  const id = document.getElementById('exp-preset')?.value;
  const preset = exportPresetById(id);
  if (!preset) return;
  const set = (eid, v) => { const e = document.getElementById(eid); if (e) e.value = v; };
  set('exp-format', preset.format || 'jpeg');
  set('exp-quality', String(preset.quality || 92));
  set('exp-resample', 'lanczos');
  const sh = document.getElementById('exp-sharpen'); if (sh) sh.checked = !!preset.sharpen;
  const alpha = document.getElementById('exp-alpha'); if (alpha) alpha.value = preset.preserve_alpha ? 'preserve' : 'auto';
  // Preset handles max long edge/original dimensions server-side; clear custom pixel fields.
  set('exp-width', ''); set('exp-height', ''); set('exp-percent', '');
  if (preset.format === 'png') set('exp-quality', '100');
  scheduleExportEstimate(0);
}
function renderExportBatchUI() {
  const list = document.getElementById('exp-batch-list'); if (!list) return;
  const q = ui.exportQueue || [];
  list.innerHTML = q.length ? q.map((it, i) => `<div class="batch-row"><span>${esc(it.name || it.project_id)}</span><small>${esc((it.options?.preset || 'custom') + ' · ' + (it.options?.format || 'jpeg'))}</small><button class="icon-btn sm" type="button" data-batch-remove="${i}" aria-label="Remove from batch queue">${icon('x', 13)}</button></div>`).join('') : '<div class="pop-empty small">Batch queue is empty. Add the current project, then run the queue.</div>';
  list.querySelectorAll('[data-batch-remove]').forEach(b => b.onclick = () => { ui.exportQueue.splice(Number(b.dataset.batchRemove), 1); renderExportBatchUI(); });
  const runBtn = document.getElementById('exp-run-batch'); if (runBtn) runBtn.disabled = !q.length || !!ui.exportBatchJob;
  const cancelBtn = document.getElementById('exp-cancel-batch'); if (cancelBtn) cancelBtn.classList.toggle('hidden', !ui.exportBatchJob);
  const prog = document.getElementById('exp-batch-progress');
  if (prog) {
    const job = ui.exportBatchJob;
    prog.innerHTML = job ? `<div class="row"><span>${esc(job.status)} · ${esc(job.stage || '')}</span><span>${Math.round((job.progress || 0) * 100)}%</span></div><div class="history-meter"><i style="width:${Math.round((job.progress || 0) * 100)}%"></i></div>${job.error ? `<p class="history-warning">${esc(job.error)}</p>` : ''}` : '';
  }
  const results = document.getElementById('exp-batch-results');
  if (results) {
    const res = ui.exportBatchResult;
    if (!res) { results.innerHTML = ''; return; }
    const rows = (res.results || []).map(r => r.ok ? `<div class="batch-result ok">${icon('check', 13)} <a href="/api/exports/${encodeURIComponent(res.batch_id || ui.exportBatchToken || '')}/${encodeURIComponent(r.file)}" download>${esc(r.file)}</a><span>${r.width || '?'}×${r.height || '?'} · ${fmtModelBytes(r.bytes || 0)}</span></div>` : `<div class="batch-result fail">${icon('info', 13)} <span>${esc(r.project_id || 'Project')} — ${esc(r.error || 'failed')}</span></div>`).join('');
    const failed = (res.results || []).some(r => !r.ok);
    results.innerHTML = rows + (failed ? `<button class="btn ghost sm" type="button" id="exp-retry-batch">Retry failed</button>` : '');
    const retry = document.getElementById('exp-retry-batch');
    if (retry) retry.onclick = () => {
      const failedIds = new Set((res.results || []).filter(r => !r.ok).map(r => r.project_id));
      const items = (ui.exportBatchLastItems || []).filter(it => failedIds.has(it.project_id));
      if (items.length) runExportBatch(items);
    };
  }
}
let exportEstimateTimer = null;
function scheduleExportEstimate(delay = 250) {
  clearTimeout(exportEstimateTimer);
  exportEstimateTimer = setTimeout(updateExportEstimate, delay);
}
async function updateExportEstimate() {
  if (!state || ui.modalKind !== 'export') return;
  const seq = ++ui.exportEstimateSeq;
  const opts = exportOptionsFromForm();
  const el = document.getElementById('exp-estimate');
  if (el) el.textContent = 'Estimating…';
  try {
    const res = await api(`/api/projects/${state.id}/export/estimate?${exportQueryString(opts)}`);
    if (seq !== ui.exportEstimateSeq || ui.modalKind !== 'export') return;
    const e = res.estimate || {};
    ui.exportEstimate = e;
    if (el) el.innerHTML = `<b>${e.width} × ${e.height} px</b> · ${esc(String(e.format || '').toUpperCase())} · ~${fmtModelBytes(e.estimated_bytes || 0)} · ${e.has_alpha ? 'alpha preserved' : 'opaque output'}`;
  } catch (e) {
    if (seq === ui.exportEstimateSeq && el) el.textContent = e.message || 'Estimate unavailable';
  }
}
async function pollExportBatch(jobId) {
  if (!jobId) return;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    ui.exportBatchJob = ['queued', 'running'].includes(job.status) ? job : null;
    if (['succeeded', 'failed', 'cancelled'].includes(job.status)) {
      ui.exportBatchJob = null;
      ui.exportBatchResult = job.result || (job.status === 'failed' ? { results: [], batch_id: ui.exportBatchToken } : null);
      ui.exportBatchToken = job.result?.batch_id || ui.exportBatchToken;
      ui.exportBatchLastJob = job;
      if (ui.modalKind === 'export') renderExportBatchUI();
      if (job.status === 'succeeded') toast('Batch export complete.', 'success');
      else if (job.status === 'failed') toast(`Batch export failed: ${job.error || ''}`, 'error');
      else if (job.status === 'cancelled') toast('Batch export cancelled.', 'info');
      return;
    }
    if (ui.modalKind === 'export') renderExportBatchUI();
    setTimeout(() => pollExportBatch(jobId), 500);
  } catch (e) { setTimeout(() => pollExportBatch(jobId), 900); }
}
async function runExportBatch(items) {
  if (!items?.length) return;
  ui.exportBatchLastItems = items.map(it => ({ project_id: it.project_id, options: clone(it.options) }));
  const payload = { items: items.map(it => ({ project_id: it.project_id, options: it.options })) };
  try {
    const res = await api('/api/export/batch', { method: 'POST', body: payload });
    ui.exportBatchToken = res.batch_id;
    ui.exportBatchResult = null;
    ui.exportBatchJob = res.job || { status: 'queued', progress: 0.01, stage: 'queued' };
    renderExportBatchUI();
    pollExportBatch(res.job_id);
  } catch (e) { toast(`Could not start batch export: ${e.message}`, 'error'); }
}
function openExportModal() {
  if (!state) return;
  closePopovers();
  ui.modalReturnFocus = document.activeElement;
  ui.modalKind = 'export';
  const W = state.canvas.width, H = state.canvas.height; const tr = state.transform || {};
  const root = els.modalRoot;
  const presets = META?.export_presets || {};
  const presetOptions = `<option value="custom">Custom</option>` + Object.values(presets).map(p => `<option value="${esc(p.id)}" title="${esc(p.description)}">${esc(p.name)}</option>`).join('');
  const selectedPreset = ui.exportPreset && (ui.exportPreset === 'custom' || presets[ui.exportPreset]) ? ui.exportPreset : 'original';
  const currentPreset = presets[selectedPreset] || presets.original || { format: 'jpeg', quality: 95 };
  const alphaAvailable = !!state.alpha;
  root.classList.remove('hidden'); root.dataset.kind = 'export';
  root.setAttribute('aria-label', 'Export photo');
  root.innerHTML = `<div class="modal-card wide export-modal"><div class="modal-head"><div><p class="panel-kicker">Frozen project state</p><h2>Export photo</h2><p>Output uses the current saved project state — layered original and history stay untouched. 8-bit sRGB pipeline.</p></div><button class="icon-btn" id="modal-close" type="button" aria-label="Close export">${icon('x', 18)}</button></div>
    <div class="modal-body export-modal-body">
      <div class="row"><span class="stat-pill">${icon('image', 14)} ${W} × ${H} px canvas</span>${tr.crop || tr.rotate || tr.flip_h || tr.flip_v ? '<span class="stat-pill">Transformed frame</span>' : ''}<span class="stat-pill">${icon('shield', 14)} 8-bit sRGB</span>${alphaAvailable ? '<span class="stat-pill">Alpha available</span>' : ''}</div>
      <div class="export-grid three">
        <label class="field"><span>Preset</span><select id="exp-preset">${presetOptions.replace(`value="${selectedPreset}"`, `value="${selectedPreset}" selected`)}</select></label>
        <label class="field"><span>File format</span><select id="exp-format"><option value="jpeg" ${currentPreset.format === 'jpeg' ? 'selected' : ''}>JPEG · universal</option><option value="png" ${currentPreset.format === 'png' ? 'selected' : ''}>PNG · lossless</option><option value="webp" ${currentPreset.format === 'webp' ? 'selected' : ''}>WebP · compact</option></select></label>
        <label class="field"><span>Quality</span><select id="exp-quality">${[60, 70, 75, 78, 80, 82, 85, 90, 92, 94, 95, 97, 98, 100].map(q => `<option value="${q}" ${q === (currentPreset.quality || 92) ? 'selected' : ''}>${q}</option>`).join('')}</select></label>
      </div>
      <div class="export-grid four">
        <label class="field"><span>Width px</span><input id="exp-width" type="number" min="16" max="20000" placeholder="auto"></label>
        <label class="field"><span>Height px</span><input id="exp-height" type="number" min="16" max="20000" placeholder="auto"></label>
        <label class="field"><span>Percent %</span><input id="exp-percent" type="number" min="5" max="800" step="1" placeholder="auto"></label>
        <label class="field"><span>Resampling</span><select id="exp-resample"><option value="lanczos">Lanczos</option><option value="bicubic">Bicubic</option><option value="bilinear">Bilinear</option><option value="area">Area</option><option value="nearest">Nearest</option></select></label>
      </div>
      <div class="export-checks">
        <label class="studio-check"><input id="exp-sharpen" type="checkbox"> Output sharpening (restrained)</label>
        <label class="studio-check"><input id="exp-exif" type="checkbox" checked> Preserve EXIF</label>
        <label class="studio-check"><input id="exp-iptc" type="checkbox" checked> Preserve IPTC</label>
        <label class="studio-check"><input id="exp-xmp" type="checkbox" checked> Preserve XMP</label>
        <label class="studio-check"><input id="exp-icc" type="checkbox" checked> Preserve ICC segment</label>
      </div>
      <div class="export-grid three">
        <label class="field"><span>Alpha channel</span><select id="exp-alpha"><option value="auto">Auto (PNG/WebP keeps alpha)</option><option value="preserve">Preserve alpha</option><option value="flatten">Flatten to background</option></select></label>
        <label class="field"><span>Flatten background</span><input id="exp-bg-color" type="color" value="#ffffff"></label>
        <div class="field"><span>Estimated output</span><div id="exp-estimate" class="export-estimate">Calculating…</div></div>
      </div>
      <div class="modal-check">${icon('info', 16)}<span id="exp-note">Real alpha is kept for transparent projects in PNG/WebP; JPEG flattens over the chosen background colour. 16-bit/RAW/HDR output is not advertised because the pipeline is 8-bit sRGB.</span></div>
      <details class="export-batch" open>
        <summary>Batch export queue <span class="badge-soft">${(ui.exportQueue || []).length} queued</span></summary>
        <div class="export-batch-body">
          <div class="btn-row"><button class="btn soft sm" type="button" id="exp-add-batch">${icon('plus', 13)} Add current project to batch</button><button class="btn primary sm" type="button" id="exp-run-batch">Run batch</button><button class="btn quiet sm hidden" type="button" id="exp-cancel-batch">Cancel batch</button></div>
          <div id="exp-batch-progress" class="batch-progress" role="status"></div>
          <div id="exp-batch-list" class="batch-list"></div>
          <div id="exp-batch-results" class="batch-results"></div>
          <p class="history-offline-note">Each batch item renders its own frozen project document; batch jobs never change the active layer, selection or project history.</p>
        </div>
      </details>
    </div>
    <div class="modal-foot"><span class="about-foot-note">Export uses current saved state; finish pending edits first if needed.</span><button class="btn quiet" id="modal-cancel" type="button">Not yet</button><button class="btn primary" id="exp-download" type="button">${icon('download', 16)} Download photo</button></div></div>`;
  const close = () => { closeModalRoot(); };
  $('#modal-close').onclick = close; $('#modal-cancel').onclick = close;
  root.onclick = (ev) => { if (ev.target === root) close(); };
  const presetSel = $('#exp-preset');
  // Ensure selected preset displayed reliably.
  presetSel.value = selectedPreset;
  presetSel.onchange = () => { ui.exportPreset = presetSel.value; applyExportPresetToForm(); };
  document.getElementById('exp-format').onchange = (ev) => {
    const q = document.getElementById('exp-quality'); if (q) q.disabled = ev.target.value === 'png';
    scheduleExportEstimate(60);
  };
  ['exp-quality', 'exp-width', 'exp-height', 'exp-percent', 'exp-resample', 'exp-sharpen', 'exp-exif', 'exp-iptc', 'exp-xmp', 'exp-icc', 'exp-alpha', 'exp-bg-color'].forEach(id => {
    const el = document.getElementById(id); if (el) el.addEventListener('input', () => scheduleExportEstimate(260));
    if (el) el.addEventListener('change', () => scheduleExportEstimate(60));
  });
  $('#exp-add-batch').onclick = () => {
    if (!state) return;
    ui.exportQueue = ui.exportQueue || [];
    ui.exportQueue.push({ project_id: state.id, name: state.name || state.id, options: exportOptionsFromForm() });
    renderExportBatchUI();
    toast('Added current project to batch queue.', 'info');
  };
  $('#exp-run-batch').onclick = () => runExportBatch(ui.exportQueue || []);
  $('#exp-cancel-batch').onclick = async () => {
    const jobId = ui.exportBatchJob?.job_id;
    if (!jobId) return;
    try { await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST', body: {} }); toast('Batch cancel requested.', 'info'); } catch (e) { toast(e.message, 'error'); }
  };
  $('#exp-download').onclick = async () => {
    const opts = exportOptionsFromForm();
    const url = `/api/projects/${pid()}/export?${exportQueryString(opts)}`;
    try {
      if (document.getElementById('exp-format').value === 'png') document.getElementById('exp-quality').disabled = true;
      const a = document.createElement('a'); a.href = url; a.download = ''; document.body.appendChild(a); a.click(); a.remove();
      toast('Export prepared - the download should appear in your browser.', 'success'); setStatus('Exporting full-resolution image.');
      setCalmMessage('Exported. Your original, layered project and history remain safe here.');
      close();
    } catch (e) { toast('Export failed. Try PNG or a lower quality setting.', 'error'); }
  };
  renderExportBatchUI();
  updateExportEstimate();
}

/* ------------------------------------------------------------------ keyboard / events */
function openTab(tab, { openDrawerOnMobile = true } = {}) {
  ui.tab = tab; ui.keepPanelScroll = 0;
  if (openDrawerOnMobile && window.innerWidth <= 760) openDrawer();
  renderAll();
}
function isTypingTarget(t) { return t && (t.tagName === 'INPUT' && !['range', 'checkbox'].includes(t.type) || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable); }
function onKeyDown(ev) {
  const typing = isTypingTarget(ev.target);
  const mod = ev.ctrlKey || ev.metaKey;
  if (ev.key === 'Escape') {
    if (!els.palette.classList.contains('hidden')) { closePalette(); return; }
    if (!els.modalRoot.classList.contains('hidden')) { ev.preventDefault(); closeModalRoot(); return; }
    closePopovers();
    if (ui.aePick) { toggleAePick(false); return; }
    if (window.innerWidth <= 760 && isDrawerOpen()) closeDrawer();
    return;
  }
  if (ev.key === 'Tab' && els.modalRoot && !els.modalRoot.classList.contains('hidden')) {
    const f = focusablesInModal();
    if (f.length) {
      const first = f[0], last = f[f.length - 1], active = document.activeElement;
      if (!els.modalRoot.contains(active)) { ev.preventDefault(); first.focus(); return; }
      if (ev.shiftKey && active === first) { ev.preventDefault(); last.focus(); return; }
      if (!ev.shiftKey && active === last) { ev.preventDefault(); first.focus(); return; }
    }
  }
  if (els.modalRoot && !els.modalRoot.classList.contains('hidden')) return;
  if (mod && ev.key.toLowerCase() === 'k') {
    ev.preventDefault();
    if (els.palette.classList.contains('hidden')) openPalette(); else closePalette();
    return;
  }
  if (mod && ev.key.toLowerCase() === 'z') { ev.preventDefault(); if (ev.shiftKey) redo(); else undo(); return; }
  if (mod && ev.key.toLowerCase() === 'y') { ev.preventDefault(); redo(); return; }
  if (mod && ev.key.toLowerCase() === 's') { ev.preventDefault(); if (state) { runSync(); toast('Saved locally. Nothing leaves this device.', 'success'); } return; }
  if (mod && ev.key.toLowerCase() === 'e') { ev.preventDefault(); if (state) openExportModal(); return; }
  if (typing || mod || ev.altKey) return;
  if (ev.code === 'Space') {
    if (['BUTTON', 'A'].includes(ev.target.tagName)) return;
    ev.preventDefault(); if (!ui.spaceDown) { ui.spaceDown = true; els.stage.classList.add('panning'); } return;
  }
  const k = ev.key;
  if (k === '\\') { ev.preventDefault(); if (!state) return; ui.beforeHold = true; ensureBefore(); drawAll(); return; }
  if (k === '/') { ev.preventDefault(); if (state) toggleCompare(); return; }
  const lower = k.length === 1 ? k.toLowerCase() : k;
  if (lower === 'b') { if (state) activateTool('brush'); return; }
  if (lower === 'r') { if (state) activateTool('retouch'); return; }
  if (lower === 'v') { if (state) activateTool('select'); return; }
  if (lower === 't') { if (state) openTab('reference'); return; }
  if (lower === 'f') { ev.preventDefault(); setFocus(!ui.focus); return; }
  if (lower === 'm') { openTab('masks'); return; }
  if (lower === 'a') { openTab('adjust'); return; }
  if (lower === 'l') { openTab('layers'); return; }
  if (lower === 'p') { openTab('presets'); return; }
  if (lower === 'k') { openTab('sky'); return; }
  if (!state) return;
  if (k === '0') { ev.preventDefault(); resetView(); return; }
  if (k === '=' || k === '+') { ev.preventDefault(); stepZoom(1.25); return; }
  if (k === '-' || k === '_') { ev.preventDefault(); stepZoom(0.8); return; }
  if (k === '[' || k === ']') {
    ev.preventDefault(); const delta = k === ']' ? 8 : -8; ui.brushSize = clamp(ui.brushSize + delta, 8, 220);
    $$('input[data-ui="brushSize"]').forEach((el) => { el.value = ui.brushSize; el.style.setProperty('--fill', `${(ui.brushSize - 8) / 212 * 100}%`); liveOutputFor(el, el.value); });
    updateChrome(); scheduleOverlay(); return;
  }
}
function onKeyUp(ev) {
  if (ev.code === 'Space') { ui.spaceDown = false; els.stage.classList.remove('panning'); }
  if (ev.key === '\\') { if (ui.beforeHold) { ui.beforeHold = false; drawAll(); } }
}
function activateTool(tool) {
  if (!state) return;
  if ((tool === 'brush' || tool === 'retouch') && !isIdentityTransform()) { toast('Reset the frame before using the brush tools.', 'info'); return; }
  ui.aePick = false; ui.tool = tool; ui.draft = null; ui.cursor = null; ui.tab = 'masks';
  if (window.innerWidth <= 760) openDrawer();
  renderLeftPanel(); updateChrome(); drawOverlay();
  if (tool === 'brush') setCalmMessage('Mask brush ready. Paint gently — every stroke is a new reversible step.');
  if (tool === 'retouch') setCalmMessage('Retouch paints on a safe copy. The original photo is untouched.');
}
function stepZoom(f) { const m = stageMetrics(false); if (!m) return; zoomAt(m.cw / 2, m.ch / 2, f); }
function toggleCompare() {
  if (!state) return;
  ui.compare = !ui.compare; if (ui.compare) ensureBefore(); drawAll(); updateChrome();
  setStatus(ui.compare ? 'Before / after split — drag the handle to compare' : 'Single view');
}

/* ------------------------------------------------------------------ workspace layout (collapsible panels, resizers) */
const WS_LEFT_KEY = 'rg-left-width', WS_RIGHT_KEY = 'rg-right-width';
function applyWorkspaceLayout() {
  const app = document.getElementById('app'); if (!app) return;
  const lc = localStorage.getItem('rg-left-collapsed') === '1';
  const rc = localStorage.getItem('rg-right-collapsed') === '1';
  app.classList.toggle('left-collapsed', lc); app.classList.toggle('right-collapsed', rc);
  const lw = Number(localStorage.getItem(WS_LEFT_KEY)) || 336; const rw = Number(localStorage.getItem(WS_RIGHT_KEY)) || 292;
  app.style.setProperty('--left-w', `${clamp(lw, 260, 520)}px`); app.style.setProperty('--right-w', `${clamp(rw, 250, 480)}px`);
  const bl = document.getElementById('btn-toggle-left'), br = document.getElementById('btn-toggle-right');
  if (bl) { bl.setAttribute('aria-pressed', String(!lc)); bl.title = lc ? 'Show tools panel' : 'Hide tools panel'; }
  if (br) { br.setAttribute('aria-pressed', String(!rc)); br.title = rc ? 'Show inspector' : 'Hide inspector'; }
  setTimeout(() => { fitSizeCanvases(); clampPan(stageMetrics(false)); drawAll(); }, 30);
}
function toggleWorkspacePanel(side) {
  const key = side === 'left' ? 'rg-left-collapsed' : 'rg-right-collapsed';
  localStorage.setItem(key, localStorage.getItem(key) === '1' ? '0' : '1');
  applyWorkspaceLayout();
}
function wirePanelResizer(el, side) {
  if (!el) return;
  el.addEventListener('pointerdown', (ev) => {
    ev.preventDefault();
    const app = document.getElementById('app'); if (!app) return;
    const key = side === 'left' ? WS_LEFT_KEY : WS_RIGHT_KEY;
    el.setPointerCapture?.(ev.pointerId);
    try { el.setPointerCapture?.(ev.pointerId); } catch (_) {}
    const startX = ev.clientX, startW = side === 'left' ? (parseInt(getComputedStyle(app).getPropertyValue('--left-w')) || 336) : (parseInt(getComputedStyle(app).getPropertyValue('--right-w')) || 292);
    const min = side === 'left' ? 260 : 250, max = side === 'left' ? 520 : 480;
    const move = (e) => {
      const dx = e.clientX - startX;
      const next = clamp(side === 'left' ? startW + dx : startW - dx, min, max);
      app.style.setProperty(side === 'left' ? '--left-w' : '--right-w', `${next}px`);
    };
    const up = (e) => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); window.removeEventListener('pointercancel', up);
      const w = side === 'left' ? (parseInt(getComputedStyle(app).getPropertyValue('--left-w')) || startW) : (parseInt(getComputedStyle(app).getPropertyValue('--right-w')) || startW);
      localStorage.setItem(key, String(Math.round(w)));
      fitSizeCanvases(); clampPan(stageMetrics(false)); drawAll();
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up); window.addEventListener('pointercancel', up);
  });
  el.addEventListener('keydown', (ev) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(ev.key)) return;
    ev.preventDefault();
    const key = side === 'left' ? WS_LEFT_KEY : WS_RIGHT_KEY;
    const cur = Number(localStorage.getItem(key)) || (side === 'left' ? 336 : 292);
    const delta = (ev.key === 'ArrowRight' ? 1 : -1) * (side === 'left' ? 1 : -1) * (ev.shiftKey ? 32 : 16);
    const next = clamp(cur + delta, side === 'left' ? 260 : 250, side === 'left' ? 520 : 480);
    localStorage.setItem(key, String(next)); applyWorkspaceLayout();
  });
}

/* ------------------------------------------------------------------ boot */
const ELEMENT_IDS = {
  leftPanel: 'left-panel', rightPanel: 'right-panel', stage: 'stage', emptyState: 'empty-state', canvasStack: 'canvas-stack',
  photoCanvas: 'photo-canvas', overlayCanvas: 'overlay-canvas', loadingVeil: 'loading-veil', loadingText: 'loading-text',
  dropVeil: 'drop-veil', emptyDropIc: 'drop-veil-ic', stageHint: 'stage-hint', toasts: 'toasts', modalRoot: 'modal-root',
  docName: 'doc-name', saveState: 'save-state', saveText: 'save-text', brandHome: 'brand-home', workspace: 'workspace',
  btnDrawer: 'btn-drawer', btnImport: 'btn-import', btnRecent: 'btn-recent', btnUndo: 'btn-undo', btnRedo: 'btn-redo',
  btnBefore: 'btn-before', btnCompare: 'btn-compare', btnFocus: 'btn-focus', btnTheme: 'btn-theme', btnHelp: 'btn-help', btnExport: 'btn-export',
  btnFocusRight: 'btn-focus-right', btnMotion: 'btn-motion', calmMessage: 'calm-message', calmTimer: 'calm-timer',
  statusMessage: 'status-message', statusRender: 'status-render', statusSession: 'status-session', statusHint: 'status-hint', statusTool: 'status-tool', statusLocal: 'status-local',
  chipDims: 'chip-dims', chipLayer: 'chip-layer', toolStatus: 'tool-status', zoomLabel: 'zoom-label', zoomOut: 'zoom-out', zoomIn: 'zoom-in', zoomFit: 'zoom-fit',
  factOriginal: 'fact-original', factCanvas: 'fact-canvas', factLayers: 'fact-layers',
  histCanvas: 'hist-canvas', histShadow: 'hist-shadow', histClip: 'hist-clip', histHigh: 'hist-high',
  aeCard: 'ae-card', scopesCard: 'scopes-card', historyCard: 'history-card', btnAutoEnhance: 'btn-auto-enhance', btnPrefs: 'btn-prefs', popPrefs: 'pop-prefs',
  popRecent: 'pop-recent', popTheme: 'pop-theme', popHelp: 'pop-help', emptyRecents: 'empty-recents', emptyOpen: 'empty-open', emptyDemo: 'empty-demo',
  fileImport: 'file-import', fileSky: 'file-sky', fileRef: 'file-ref', fileOverlay: 'file-overlay',
  btnPalette: 'btn-palette', statusNative: 'status-native', palette: 'palette', paletteInput: 'palette-input', paletteList: 'palette-list', paletteIcon: 'palette-icon',
  fileStudioBg: 'studio-bg-file', btnToggleLeft: 'btn-toggle-left', btnToggleRight: 'btn-toggle-right', leftResizer: 'left-resizer', rightResizer: 'right-resizer',
};
async function boot() {
  for (const [key, id] of Object.entries(ELEMENT_IDS)) els[key] = document.getElementById(id);
  setDrawer(window.innerWidth > 760);
  wireStaticIcons();
  try { META = await api('/api/meta'); }
  catch (e) {
    document.getElementById('app').classList.remove('booting');
    els.emptyState.querySelector('.empty-copy').textContent = 'The local RasterGator backend is not responding. Start the app with RasterGator.bat (or python -m rastergator) and refresh this page.';
    toast('Backend not reachable. Start RasterGator and refresh.', 'error', 8000); return;
  }
  buildThemePopover(); buildHelpPopover(); renderPrefsPopover();
  renderNativeStatus();
  applyTheme(localStorage.getItem('rg-theme') || 'rastergator');
  ui.focus = localStorage.getItem('rg-focus') === '1'; document.documentElement.dataset.focus = ui.focus ? 'true' : 'false';
  ui.reducedMotion = localStorage.getItem('rg-reduced-motion') === '1'; document.documentElement.dataset.reducedMotion = ui.reducedMotion ? 'true' : 'false';

  // top bar
  els.brandHome.onclick = () => { if (state) openTab('adjust', { openDrawerOnMobile: false }); else { renderWelcomeChooser(true); els.emptyOpen?.focus(); } };
  els.btnImport.onclick = () => els.fileImport.click();
  if (els.btnAutoEnhance) els.btnAutoEnhance.onclick = () => { if (state) applyAutoEnhance({ prefs: autoAePrefs(), source: 'toolbar' }); else toast('Open a photo first, then use Auto Enhance.', 'info'); };
  els.emptyOpen.onclick = () => els.fileImport.click(); els.emptyDemo.onclick = createDemo;
  els.fileImport.onchange = (ev) => { const f = ev.target.files?.[0]; ev.target.value = ''; if (f) createFromFile(f); };
  els.fileSky.onchange = (ev) => { const f = ev.target.files?.[0]; ev.target.value = ''; if (f) uploadSkyFile(f); };
  els.fileRef.onchange = (ev) => { const f = ev.target.files?.[0]; ev.target.value = ''; if (f) uploadReferenceFile(f); };
  els.fileOverlay.onchange = (ev) => { const f = ev.target.files?.[0]; ev.target.value = ''; if (f) uploadOverlayFile(f); };
  if (els.fileStudioBg) els.fileStudioBg.onchange = (ev) => { const f = ev.target.files?.[0]; ev.target.value = ''; if (f) runStudioBackgroundUpload(f); };
  els.fileImport.addEventListener('cancel', () => { ui.pendingFlow = null; });
  applyWorkspaceLayout();
  if (els.btnToggleLeft) els.btnToggleLeft.onclick = () => toggleWorkspacePanel('left');
  if (els.btnToggleRight) els.btnToggleRight.onclick = () => toggleWorkspacePanel('right');
  wirePanelResizer(els.leftResizer, 'left'); wirePanelResizer(els.rightResizer, 'right');
  els.leftPanel.addEventListener('toggle', (ev) => {
    const d = ev.target.closest?.('[data-studio-section]');
    if (!d) return;
    if (!ui.studioSections) ui.studioSections = { auto: true, background: true };
    ui.studioSections[d.dataset.studioSection] = d.open;
  }, true);
  document.addEventListener('click', onUtilityClick);
  els.btnUndo.onclick = undo; els.btnRedo.onclick = redo;
  const holdStart = () => { if (!state) return; ui.beforeHold = true; ensureBefore(); drawAll(); };
  const holdEnd = () => { if (ui.beforeHold) { ui.beforeHold = false; drawAll(); } };
  els.btnBefore.addEventListener('pointerdown', holdStart);
  els.btnBefore.addEventListener('pointerup', holdEnd);
  els.btnBefore.addEventListener('pointercancel', holdEnd);
  els.btnBefore.addEventListener('pointerleave', holdEnd);
  els.btnBefore.addEventListener('click', (ev) => { if (ev.detail === 0) { holdStart(); setTimeout(holdEnd, 700); } });
  els.btnCompare.onclick = toggleCompare;
  els.btnFocus.onclick = () => setFocus(!ui.focus); els.btnFocusRight.onclick = () => setFocus(!ui.focus); els.btnMotion.onclick = () => setReducedMotion(!ui.reducedMotion);
  els.btnExport.onclick = openExportModal;
  els.btnTheme.onclick = (ev) => { ev.stopPropagation(); togglePopover(els.popTheme, els.btnTheme); };
  if (els.btnPrefs) els.btnPrefs.onclick = (ev) => { ev.stopPropagation(); openPrefsPopover(); };
  els.btnHelp.onclick = (ev) => { ev.stopPropagation(); togglePopover(els.popHelp, els.btnHelp); };
  els.btnRecent.onclick = async (ev) => { ev.stopPropagation(); const open = togglePopover(els.popRecent, els.btnRecent); if (open) await refreshRecents(); };
  if (els.btnDrawer) els.btnDrawer.onclick = () => { if (isDrawerOpen()) closeDrawer(); else openDrawer(); };
  if (els.btnPalette) els.btnPalette.onclick = () => { if (els.palette.classList.contains('hidden')) openPalette(); else closePalette(); };
  if (els.paletteInput) els.paletteInput.addEventListener('input', () => { paletteIndex = 0; renderPalette(); });
  if (els.paletteInput) els.paletteInput.addEventListener('keydown', onPaletteKey);
  if (els.paletteList) els.paletteList.addEventListener('click', (ev) => { const b = ev.target.closest('[data-palette-index]'); if (b) runPaletteIndex(Number(b.dataset.paletteIndex)); });
  if (els.palette) els.palette.addEventListener('mousedown', (ev) => { if (ev.target === els.palette) closePalette(); });
  els.popTheme.onclick = (ev) => { ev.stopPropagation(); const t = ev.target.closest('[data-theme-id]'); if (t) applyTheme(t.dataset.themeId); };
  els.popRecent.addEventListener('click', async (ev) => {
    const del = ev.target.closest('[data-del-recent]');
    if (del) {
      ev.stopPropagation(); const id = del.dataset.delRecent;
      try {
        await api(`/api/projects/${id}`, { method: 'DELETE' });
        if (state?.id === id) {
          pendingSync = false; clearTimeout(syncTimer); syncTimer = null;
          state = null; history = []; redoStack = []; ui.previewBitmap = null; ui.beforeBitmap = null;
          els.emptyState.classList.remove('hidden'); els.canvasStack.classList.add('hidden'); els.stageHint.classList.add('hidden');
          els.docName.value = 'No photo open'; els.chipDims.textContent = '—'; els.chipLayer.textContent = '—';
          els.factOriginal.textContent = '—'; els.factCanvas.textContent = '—'; els.factLayers.textContent = '—';
          els.btnExport.disabled = true; els.docName.disabled = true; els.btnCompare.disabled = true; els.btnBefore.disabled = true;
          els.btnUndo.disabled = true; els.btnRedo.disabled = true; els.histCanvas.getContext('2d').clearRect(0, 0, els.histCanvas.width, els.histCanvas.height);
          els.statusRender.textContent = ''; els.statusSession.textContent = ''; els.calmMessage.textContent = 'Take your time. Nothing here is final until you export.';
          history.length = 0;
          if (location.hash) history.replaceState(null, '', location.pathname);
          renderAll(); drawAll(); renderWelcomeChooser();
        }
        await refreshRecents(true); renderRecentPopover();
        toast('Project deleted from this device.', 'info');
      } catch (e) { toast(e.message, 'error'); }
      return;
    }
    const item = ev.target.closest('[data-recent]'); if (item) openProject(item.dataset.recent);
  });
  els.popRecent.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { const item = ev.target.closest('[data-recent]'); if (item && !ev.target.closest('[data-del-recent]')) openProject(item.dataset.recent); }
  });
  els.emptyRecents.addEventListener('click', (ev) => { const b = ev.target.closest('[data-recent]'); if (b) openProject(b.dataset.recent); });
  document.addEventListener('click', (ev) => { if (!ev.target.closest('.popover') && !ev.target.closest('#btn-theme,#btn-help,#btn-recent,#btn-prefs')) closePopovers(); });

  // left panel + Auto Enhance inspector events
  els.leftPanel.addEventListener('click', onPanelClick);
  els.leftPanel.addEventListener('input', onPanelInput);
  els.leftPanel.addEventListener('change', onPanelChange);
  els.leftPanel.addEventListener('dblclick', onPanelDblClick);
  if (els.aeCard) {
    els.aeCard.addEventListener('click', onPanelClick);
    els.aeCard.addEventListener('input', onAeInput);
    els.aeCard.addEventListener('change', onAeChange);
  }
  document.addEventListener('click', onScopeClick);
  document.addEventListener('change', onScopeChange);
  document.addEventListener('click', onHistoryClick);
  document.addEventListener('click', onAboutClick);
  // Fluent-style drag-to-reorder for the layer stack (grip handle). Up/Down buttons remain for keyboard/touch.
  els.leftPanel.addEventListener('dragstart', (ev) => {
    const handle = ev.target.closest('[data-drag-layer]');
    if (!handle || handle.disabled) { ev.preventDefault(); return; }
    ui.layerDrag = handle.dataset.dragLayer;
    const row = handle.closest('.layer-row');
    try {
      ev.dataTransfer.effectAllowed = 'move';
      ev.dataTransfer.setData('text/plain', ui.layerDrag);
      if (row) ev.dataTransfer.setDragImage(row, 28, 24);
    } catch (_) {}
    setTimeout(() => { if (row) row.classList.add('dragging'); }, 0);
  });
  els.leftPanel.addEventListener('dragover', (ev) => {
    if (!ui.layerDrag) return;
    const row = ev.target.closest('.layer-row');
    if (!row || !row.dataset.layerRow) return;
    ev.preventDefault();
    try { ev.dataTransfer.dropEffect = 'move'; } catch (_) {}
    const targetId = row.dataset.layerRow;
    if (targetId === ui.layerDrag) { row.classList.remove('drop-before', 'drop-after'); return; }
    const rect = row.getBoundingClientRect();
    const after = ev.clientY > rect.top + rect.height / 2 && targetId !== 'base';
    $$('.layer-row', els.leftPanel).forEach((r) => { if (r !== row) r.classList.remove('drop-before', 'drop-after'); });
    row.classList.toggle('drop-after', after);
    row.classList.toggle('drop-before', !after);
  });
  els.leftPanel.addEventListener('drop', (ev) => {
    if (!ui.layerDrag) return;
    const row = ev.target.closest('.layer-row');
    if (!row || !row.dataset.layerRow) return;
    ev.preventDefault();
    const targetId = row.dataset.layerRow;
    const rect = row.getBoundingClientRect();
    const after = ev.clientY > rect.top + rect.height / 2 && targetId !== 'base';
    const dragId = ui.layerDrag; ui.layerDrag = null;
    clearLayerDropMarks();
    reorderLayers(dragId, targetId, after);
  });
  els.leftPanel.addEventListener('dragend', () => { ui.layerDrag = null; clearLayerDropMarks(); });
  $$('.rail-btn').forEach((b) => b.addEventListener('click', () => {
    const tab = b.dataset.tab;
    if (state && ui.tab === tab) {
      if (window.innerWidth <= 760) { if (isDrawerOpen()) closeDrawer(); else openDrawer(); }
      return;
    }
    openTab(tab);
  }));

  // stage events
  els.stage.addEventListener('wheel', onWheel, { passive: false });
  els.stage.addEventListener('pointerdown', onStageDown);
  els.stage.addEventListener('pointermove', onStageMove);
  els.stage.addEventListener('pointerup', onStageUp);
  els.stage.addEventListener('pointercancel', onStageUp);
  els.stage.addEventListener('pointerleave', onStageLeave);
  els.stage.addEventListener('contextmenu', (ev) => { if (state) ev.preventDefault(); });
  els.zoomIn.onclick = () => stepZoom(1.25); els.zoomOut.onclick = () => stepZoom(0.8); els.zoomFit.onclick = resetView; els.zoomLabel.onclick = resetView;

  window.addEventListener('keydown', onKeyDown); window.addEventListener('keyup', onKeyUp);
  window.addEventListener('blur', () => { ui.spaceDown = false; els.stage.classList.remove('panning'); if (ui.beforeHold) { ui.beforeHold = false; drawAll(); } });
  const onResize = () => {
    if (window.innerWidth > 760) { ui.drawerOpen = true; document.getElementById('app')?.classList.add('drawer-open'); }
    else if (!ui.drawerOpen) document.getElementById('app')?.classList.remove('drawer-open');
    closePopovers();
    fitSizeCanvases(); clampPan(stageMetrics(false)); drawAll();
  };
  window.addEventListener('resize', onResize);
  document.addEventListener('visibilitychange', () => { if (document.hidden && state && pendingSync) flushSync(); });
  window.addEventListener('beforeunload', () => {
    if (!state || !pendingSync) return;
    try {
      const meta = pendingMeta || (activeEdit ? { operation: activeEdit.operation, label: activeEdit.label, operation_id: activeEdit.id, finalize: true } : { operation: 'adjustment', label: 'Project edited', operation_id: newOperationId(), finalize: true });
      const body = JSON.stringify({
        layers: state.layers, selected_layer: state.selected_layer, transform: state.transform,
        base_asset: state.base_asset, name: state.name, auto_enhance: state.auto_enhance ?? null,
        operation: meta.operation, label: meta.label, operation_id: meta.operation_id, finalize: true,
        expected_head_revision_id: state._history?.head_revision_id || undefined,
      });
      fetch(`/api/projects/${pid()}`, { method: 'PUT', headers: { 'Content-Type': 'application/json', ...(state._history?.head_revision_id ? { 'X-RasterGator-Expected-Head': state._history.head_revision_id } : {}) }, body, keepalive: true }).catch(() => {});
    } catch (_) {}
  });
  if (window.ResizeObserver) new ResizeObserver(() => { fitSizeCanvases(); clampPan(stageMetrics(false)); drawAll(); }).observe(els.stage);
  els.docName.addEventListener('change', () => {
    if (!state) return; const v = els.docName.value.trim() || 'Untitled'; state.name = v; els.docName.value = v;
    scheduleSync(0); setSaveState('saving'); setStatus('Project renamed');
  });
  els.docName.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') els.docName.blur(); if (ev.key === 'Escape') { els.docName.value = state?.name || ''; els.docName.blur(); } });

  // drag & drop (file import anywhere)
  const hasFiles = (ev) => ev.dataTransfer && Array.from(ev.dataTransfer.types || []).includes('Files');
  window.addEventListener('dragenter', (ev) => { if (!hasFiles(ev)) return; ev.preventDefault(); ui.dragDepth++; els.dropVeil.classList.remove('hidden'); });
  window.addEventListener('dragover', (ev) => { if (!hasFiles(ev)) return; ev.preventDefault(); ev.dataTransfer.dropEffect = 'copy'; });
  window.addEventListener('dragleave', (ev) => { if (!hasFiles(ev)) return; ui.dragDepth = Math.max(0, ui.dragDepth - 1); if (ui.dragDepth === 0) els.dropVeil.classList.add('hidden'); });
  window.addEventListener('drop', (ev) => {
    if (!hasFiles(ev)) return; ev.preventDefault(); ui.dragDepth = 0; els.dropVeil.classList.add('hidden');
    const f = ev.dataTransfer.files?.[0]; if (f) createFromFile(f);
  });

  // session clock
  const tick = () => {
    const elapsed = Math.floor((Date.now() - sessionStart) / 1000); const mm = String(Math.floor(elapsed / 60)).padStart(2, '0'); const ss = String(elapsed % 60).padStart(2, '0');
    if (els.calmTimer) els.calmTimer.textContent = state ? `${mm}:${ss}` : '00:00';
    if (els.statusSession) els.statusSession.textContent = state ? `session ${mm}:${ss}` : '';
  };
  setInterval(tick, 1000);

  // tiny test / debugging hooks
  window.RasterGator = { getState: () => state, getUi: () => ui, openProject, createDemo, createFromFile, openExportModal, api, flushSync, toast,
    applyAutoEnhance, removeAutoEnhance, openAutoAnalysisModal, toggleAePick, autoAePrefs, openHistoryModal, openSnapshotDialog,
    restorePreviousRevisionCommand, getHistory: () => ui.historyData, getSnapshots: () => ui.historySnapshots, openModelsModal, loadModelsData, renderWelcomeChooser, runStudioBackground, runStudioProfile, toggleWorkspacePanel, applyPortal: null };

  await refreshRecents(true);
  renderAll();
  fitSizeCanvases(); drawPhoto();
  tick();
  const m = location.hash.match(/^#p\/([a-f0-9]{8,32})$/);
  if (m) await openProject(m[1]); else if (!state) { els.emptyState.classList.remove('hidden'); renderWelcomeChooser(); }
  requestAnimationFrame(() => document.getElementById('app').classList.remove('booting'));
}

boot().catch((e) => {
  console.error(e);
  try {
    document.getElementById('app')?.classList.remove('booting');
    document.getElementById('toasts').innerHTML = `<div class="toast error">${icon('info', 17)}<div><b>Startup error.</b> ${esc(e.message)}</div></div>`;
  } catch (_) {}
});
