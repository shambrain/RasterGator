"""Browser UI checks for RasterGator (optional; excluded from the default test run).

Run with:
    set RG_E2E=1            (PowerShell: $env:RG_E2E="1")
    python -m pytest tests/e2e -q -s
Needs the `playwright` package and Google Chrome installed (or `playwright install chromium`).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pytestmark = pytest.mark.e2e

if os.environ.get("RG_E2E") != "1":
    pytest.skip("Set RG_E2E=1 to run browser UI tests (optional).", allow_module_level=True)

playwright_api = pytest.importorskip("playwright.sync_api")


def _free_port() -> int:
    # Chrome refuses a set of historically unsafe TCP ports (including 2049); avoid them in E2E servers.
    blocked = {2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566, 6665, 6666, 6667, 6668, 6669, 10080}
    for _ in range(20):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        if port not in blocked:
            return port
    raise RuntimeError("Could not allocate a browser-safe local port")


@pytest.fixture(scope="module")
def server():
    port = _free_port()
    env = dict(os.environ, RASTERGATOR_DATA=tempfile.mkdtemp(prefix="rg-e2e-data-"), PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "rastergator.app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("Server exited early:\n" + (proc.stdout.read() if proc.stdout else ""))
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=2) as r:
                if r.status == 200:
                    break
        except Exception:
            time.sleep(0.25)
    else:
        proc.terminate()
        raise RuntimeError("Server did not become healthy in time")
    yield base
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except Exception:
        proc.kill()


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            try:
                b = p.chromium.launch(headless=True)
            except Exception as exc:  # pragma: no cover - environment dependent
                pytest.skip(f"No Chrome/Chromium available for Playwright: {exc}")
        yield b
        b.close()


def _new_page(browser, width, height, mobile=False, scale=1):
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=scale, is_mobile=mobile, has_touch=mobile)
    page = ctx.new_page()
    page.set_default_timeout(30000)
    errors = []
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    return ctx, page, errors


def _wait_saved(page):
    page.wait_for_function("() => document.querySelector('#save-state')?.dataset.state === 'saved'")


def _set_range(page, selector, value):
    page.locator(selector).first.evaluate(
        "(el, v) => { el.value = String(v); el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); }",
        value,
    )


def _drag(page, x0, y0, x1, y1, steps=10):
    page.mouse.move(x0, y0)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
        page.wait_for_timeout(12)
    page.mouse.up()


def test_desktop_editing_flow(browser, server):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        page.goto(server, wait_until="networkidle")
        page.click("#empty-demo")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        _wait_saved(page)
        # Developer credit is secondary and on-demand: About & credits lives under Help and in the palette.
        page.click("#btn-help")
        page.wait_for_selector("#pop-help:not(.hidden) .help-about-link")
        page.click("#pop-help .help-about-link")
        page.wait_for_selector("#modal-root:not(.hidden) .about-modal .about-deveg-logo")
        about_text = page.locator(".about-modal").inner_text().lower()
        assert "designed & developed by deveg" in about_text and "created by" in about_text
        page.wait_for_function("() => { const img = document.querySelector('.about-modal .about-deveg-logo'); return img && img.complete && img.naturalWidth > 0; }")
        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")
        st = page.evaluate("() => { const s = window.RasterGator.getState(); return { id: s.id, canvas: s.canvas, layers: s.layers.length }; }")
        assert st["canvas"] == {"width": 1600, "height": 1067} and st["layers"] == 1
        pid = st["id"]

        # native compute badge reflects whether the C++17 extension is built (both paths are valid)
        badge = page.locator("#status-native")
        assert badge.get_attribute("data-kind") in ("native", "python")
        assert ("C++" in badge.inner_text()) or ("Python" in badge.inner_text())

        # Fluent command palette (Ctrl+K): fuzzy search, keyboard run, theme + navigation
        page.keyboard.press("Control+k")
        page.wait_for_selector("#palette:not(.hidden)")
        page.keyboard.type("blue hour")
        page.wait_for_timeout(120)
        assert "Blue Hour" in page.locator(".palette-item").first.inner_text()
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.documentElement.dataset.theme === 'blue-hour'")
        assert page.locator("#palette").is_hidden()
        page.keyboard.press("Control+k")
        page.keyboard.type("rastergator day")
        page.wait_for_timeout(120)
        page.keyboard.press("Enter")
        page.wait_for_function("() => document.documentElement.dataset.theme === 'rastergator'")
        page.keyboard.press("Control+k")
        page.keyboard.type("masks")
        page.wait_for_timeout(120)
        page.keyboard.press("Enter")
        assert page.evaluate("() => window.RasterGator.getUi().tab") == "masks"
        page.click('.rail-btn[data-tab="adjust"]')

        # adjust + autosave to the local project file
        _set_range(page, 'input[data-adj="contrast"]', 24)
        _wait_saved(page)
        srv = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id)", pid)
        assert srv["layers"][0]["adjustments"]["contrast"] == 24

        # looks preset resets to the Look and stays editable
        page.click('.rail-btn[data-tab="presets"]')
        page.click('.preset-card[data-preset="daylight"]')
        page.wait_for_function("() => window.RasterGator.getState().layers[0].adjustments.temperature === 7")
        _wait_saved(page)

        # masks: automatic sky mask, then a hand-painted brush stroke, then undo restores the mask
        page.click('.rail-btn[data-tab="masks"]')
        page.click('.mask-btn[data-kind="sky"]')
        page.wait_for_function("() => (window.RasterGator.getState().layers[0].mask || '').startsWith('sky_')")
        _wait_saved(page)
        sky_mask = page.evaluate("() => window.RasterGator.getState().layers[0].mask")
        page.click('button[data-tool="brush"]')
        page.wait_for_selector('input[data-ui="brushSize"]')
        box = page.locator("#stage").bounding_box()
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        _drag(page, cx - 30, cy, cx + 40, cy + 10)
        page.wait_for_function("(m) => { const l = window.RasterGator.getState().layers[0]; return l.mask && l.mask !== m; }", arg=sky_mask)
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers[0].mask").startswith("brush_")
        page.locator("#stage").click(position={"x": 24, "y": 24})
        page.keyboard.press("Control+z")
        page.wait_for_function("(m) => window.RasterGator.getState().layers[0].mask === m", arg=sky_mask)

        # sky replacement adds an editable layer with its own mask
        page.click('.rail-btn[data-tab="sky"]')
        n_before = page.evaluate("() => window.RasterGator.getState().layers.length")
        page.click('.sky-card[data-sky="builtin:golden_calm.jpg"]')
        page.wait_for_function("(n) => window.RasterGator.getState().layers.length === n + 1", arg=n_before)
        _wait_saved(page)
        sky = page.evaluate("() => window.RasterGator.getState().layers.slice(-1)[0]")
        assert sky["type"] == "sky" and sky["sky_asset"] == "builtin:golden_calm.jpg" and sky["mask"].startswith("sky_")

        # ten themes (the original six + four v1.4 themes) are available and switch the active palette
        page.click("#btn-theme")
        page.wait_for_selector("#pop-theme:not(.hidden)")
        assert page.locator("#pop-theme .theme-item").count() == 10
        for tid in ("crimson-studio", "old-master", "graphite-blue", "lagoon-calm"):
            assert page.locator(f'#pop-theme .theme-item[data-theme-id="{tid}"]').count() == 1
        page.click('#pop-theme .theme-item[data-theme-id="blue-hour"]')
        assert page.evaluate("() => document.documentElement.dataset.theme") == "blue-hour"
        page.keyboard.press("Escape")
        page.click("#btn-theme"); page.click('#pop-theme .theme-item[data-theme-id="rastergator"]'); page.keyboard.press("Escape")

        # calm focus hides the inspector; reduce motion persists as an attribute
        page.locator("#stage").click(position={"x": 24, "y": 24})
        page.keyboard.press("f")
        assert page.evaluate("() => document.documentElement.dataset.focus") == "true"
        assert page.locator("#right-panel").is_hidden()
        page.keyboard.press("f")

        # before / after compare mode loads the original preview
        page.keyboard.press("/")
        page.wait_for_function("() => window.RasterGator.getUi().beforeBitmap")
        assert page.evaluate("() => window.RasterGator.getUi().compare") is True
        page.keyboard.press("/")

        # export dialog downloads a real PNG at full resolution
        page.keyboard.press("Control+e")
        page.wait_for_selector("#modal-root:not(.hidden) #exp-download")
        page.select_option("#exp-format", "png")
        with page.expect_download() as dl:
            page.click("#exp-download")
        download = dl.value
        out = os.path.join(tempfile.mkdtemp(prefix="rg-export-"), "export.png")
        download.save_as(out)
        with open(out, "rb") as fh:
            head = fh.read(24)
        assert head[:8] == b"\x89PNG\r\n\x1a\n"
        w = int.from_bytes(head[16:20], "big"); h = int.from_bytes(head[20:24], "big")
        assert (w, h) == (1600, 1067) and os.path.getsize(out) > 50000

        # reload restores the layered project from its local files
        n_layers = page.evaluate("() => window.RasterGator.getState().layers.length")
        assert n_layers == 2
        page.wait_for_timeout(300)
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        restored = page.evaluate("() => { const s = window.RasterGator.getState(); return { id: s.id, layers: s.layers.map(l => [l.type, l.name]), contrast: s.layers[0].adjustments.contrast, theme: document.documentElement.dataset.theme }; }")
        assert restored["id"] == pid and len(restored["layers"]) == 2
        assert restored["layers"][1][0] == "sky" and restored["contrast"] == 12
        assert not errors, errors
    finally:
        ctx.close()


def test_layer_stack_drag_reorder(browser, server):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        page.goto(server, wait_until="networkidle")
        page.click("#empty-demo")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        _wait_saved(page)
        # add two adjustment layers through the command palette
        for _ in range(2):
            page.keyboard.press("Control+k")
            page.wait_for_selector("#palette:not(.hidden)")
            page.keyboard.type("add an adjustment layer")
            page.wait_for_timeout(120)
            page.keyboard.press("Enter")
            page.wait_for_timeout(300)
        page.wait_for_function("() => window.RasterGator.getState().layers.length === 3")
        _wait_saved(page)
        page.keyboard.press("Control+k")
        page.keyboard.type("go to layers")
        page.wait_for_timeout(120)
        page.keyboard.press("Enter")
        page.wait_for_selector("#left-panel .layer-row .drag-handle")
        before = page.evaluate("() => window.RasterGator.getState().layers.map(l => l.name)")
        assert before[0] == "Base Grade" and before[2] == "Adjustment 2"

        # drag the top card (Adjustment 2) by its grip onto the upper half of the base row
        handle = page.locator("#left-panel .layer-row").nth(0).locator(".drag-handle")
        target = page.locator('#left-panel .layer-row[data-layer-row="base"]')
        hb = handle.bounding_box(); tb = target.bounding_box()
        page.mouse.move(hb["x"] + hb["width"] / 2, hb["y"] + hb["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(120)
        page.mouse.move(tb["x"] + tb["width"] / 2, tb["y"] + 8, steps=12)
        page.wait_for_timeout(150)
        page.mouse.up()
        page.wait_for_function("() => window.RasterGator.getState().layers[1].name === 'Adjustment 2'")
        _wait_saved(page)
        after = page.evaluate("() => window.RasterGator.getState().layers.map(l => l.name)")
        assert after == ["Base Grade", "Adjustment 2", "Adjustment 1"]
        # Undo restores the previous stack order
        page.locator("#stage").click(position={"x": 24, "y": 24})
        page.keyboard.press("Control+z")
        page.wait_for_function("() => window.RasterGator.getState().layers[2].name === 'Adjustment 2'")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.map(l => l.name)") == before
        assert not errors, errors
    finally:
        ctx.close()


def test_mobile_layout_and_drawer(browser, server):
    ctx, page, errors = _new_page(browser, 390, 844, mobile=True, scale=2)
    try:
        page.goto(server, wait_until="networkidle")
        page.wait_for_timeout(300)
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")  # no horizontal overflow
        page.tap("#empty-demo")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        page.wait_for_timeout(500)
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is False
        assert page.locator("#left-panel").is_hidden()
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")

        # tapping a rail tab opens the tools drawer without overflowing the viewport
        page.locator('.rail-btn[data-tab="masks"]').tap()
        page.wait_for_timeout(450)
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is True
        assert page.locator("#left-panel").is_visible()
        assert page.evaluate("() => { const r = document.getElementById('left-panel').getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1; }")

        # tapping the visible strip of photo closes the drawer again
        page.mouse.click(376, 320)
        page.wait_for_timeout(350)
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is False

        # theme sheet fits on screen and selecting a theme works
        page.tap("#btn-theme")
        page.wait_for_selector("#pop-theme:not(.hidden)")
        box = page.locator("#pop-theme").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390 + 1
        page.locator('#pop-theme .theme-item[data-theme-id="paper-calm"]').tap()
        assert page.evaluate("() => document.documentElement.dataset.theme") == "paper-calm"
        page.keyboard.press("Escape")
        page.wait_for_timeout(150)

        # command palette on phone: fits the viewport and opens the chosen tool in the drawer
        page.tap("#btn-palette")
        page.wait_for_selector("#palette:not(.hidden)")
        pbox = page.locator(".palette-panel").bounding_box()
        assert pbox["x"] >= 0 and pbox["x"] + pbox["width"] <= 390 + 1 and pbox["y"] >= 0
        page.locator("#palette-input").fill("sky")
        page.wait_for_timeout(150)
        assert "Sky" in page.locator(".palette-item").first.inner_text()
        page.locator(".palette-item").first.tap()
        page.wait_for_timeout(350)
        assert page.evaluate("() => window.RasterGator.getUi().tab") == "sky"
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is True
        page.keyboard.press("Escape")
        page.wait_for_timeout(350)
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is False

        # About & credits is reachable from the palette on phone and fits within the viewport.
        page.tap("#btn-palette")
        page.wait_for_selector("#palette:not(.hidden)")
        page.locator("#palette-input").fill("about rastergator")
        page.wait_for_timeout(160)
        assert "About RasterGator & credits" in page.locator(".palette-item").first.inner_text()
        page.locator(".palette-item").first.tap()
        page.wait_for_selector("#modal-root:not(.hidden) .about-modal .about-deveg-logo")
        about_box = page.locator(".about-modal").bounding_box()
        assert about_box["x"] >= 0 and about_box["x"] + about_box["width"] <= 390 + 1 and about_box["y"] >= 0
        page.wait_for_function("() => { const img = document.querySelector('.about-modal .about-deveg-logo'); return img && img.complete && img.naturalWidth > 0; }")
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        page.keyboard.press("Escape")
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")

        # double-tap zooms in around the tap and zooms back out
        sbox = page.locator("#stage").bounding_box()
        tx, ty = sbox["x"] + sbox["width"] / 2, sbox["y"] + sbox["height"] / 2
        page.touchscreen.tap(tx, ty)
        page.touchscreen.tap(tx, ty)
        page.wait_for_timeout(350)
        assert page.evaluate("() => window.RasterGator.getUi().zoom") > 2.0
        page.touchscreen.tap(tx, ty)
        page.touchscreen.tap(tx, ty)
        page.wait_for_timeout(350)
        assert page.evaluate("() => window.RasterGator.getUi().zoom") == 1

        # export sheet fits and can be dismissed
        page.tap("#btn-export")
        page.wait_for_selector("#modal-root:not(.hidden) #exp-download")
        mbox = page.locator(".modal-card").bounding_box()
        assert mbox["x"] >= 0 and mbox["x"] + mbox["width"] <= 390 + 1
        page.tap("#modal-cancel")
        page.wait_for_timeout(200)
        assert page.locator("#modal-root").is_hidden()

        # landscape phone still has no horizontal overflow
        page.set_viewport_size({"width": 740, "height": 360})
        page.wait_for_timeout(450)
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        assert page.locator("#stage").bounding_box()["height"] > 120
        assert not errors, errors
    finally:
        ctx.close()


def _fixture_path(name: str) -> str:
    return os.path.join(ROOT, "tests", "fixtures", "photo_quality", name)


def _wait_scope(page, region=None, timeout=30000):
    pred = "() => { const u = window.RasterGator.getUi(); const d = u.scopesData; return !!d && !u.scopesLoading" + (f" && d.region.key === {json.dumps(region)}" if region else "") + "; }"
    page.wait_for_function(pred, timeout=timeout)


def test_auto_enhance_full_flow_desktop(browser, server):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        page.goto(server, wait_until="networkidle")
        # Import new photo -> preference ON by default runs Auto Enhance once as one undoable layer
        page.set_input_files("#file-import", _fixture_path("syn_cool_cast_neutral_wall.jpg"))
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s && s.layers.length === 2 && s.layers[1].id === 'auto_enhance' && s.auto_enhance; }")
        page.wait_for_function("() => window.RasterGator.getUi().previewBitmap")
        _wait_saved(page)
        pid = page.evaluate("() => window.RasterGator.getState().id")
        st = page.evaluate("() => { const s = window.RasterGator.getState(); const l = s.layers.find(x => x.id === 'auto_enhance'); return { ids: s.layers.map(x => x.id), temp: l.adjustments.temperature, tint: l.adjustments.tint, clarity: l.adjustments.clarity, sharpen: l.adjustments.sharpen, noise: l.adjustments.noise_reduction, dehaze: l.adjustments.dehaze, exposure: l.adjustments.exposure, amount: s.auto_enhance.amount, engine: s.auto_enhance.engine_version, summary: s.auto_enhance.summary, space: s.auto_enhance.source_space }; }")
        assert st["ids"] == ["base", "auto_enhance"]
        assert st["temp"] > 10 and st["clarity"] == 0 and st["sharpen"] == 0 and st["noise"] == 0 and st["dehaze"] == 0 and st["exposure"] == 0
        assert st["amount"] == 100 and st["engine"] and st["summary"] and "8-bit sRGB" in st["space"]
        assert page.locator("#btn-auto-enhance").is_visible() and page.locator("#btn-auto-enhance").is_enabled()
        assert "applied" in page.locator("#ae-card").inner_text().lower() and "8-bit sRGB" in page.locator("#ae-card").inner_text()
        # inline status card in the Adjust tab also has enabled controls
        inline_btn = page.locator('#left-panel .ae-inline [data-action="ae-reanalyse"]')
        assert inline_btn.is_visible() and inline_btn.is_enabled()
        # one Ctrl+Z removes the whole enhancement; redo restores layer + metadata
        page.locator("#stage").click(position={"x": 20, "y": 20})
        page.keyboard.press("Control+z")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s.layers.length === 1 && !s.auto_enhance; }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers[0].id") == "base"
        page.keyboard.press("Control+Shift+z")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s.layers.length === 2 && s.layers[1].id === 'auto_enhance' && !!s.auto_enhance; }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().auto_enhance.amount") == 100
        # persisted metadata after undo/redo round-trip
        srv = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id)", pid)
        assert [l["id"] for l in srv["layers"]] == ["base", "auto_enhance"] and srv["auto_enhance"]["amount"] == 100

        # Unsaved base-layer edit made immediately before a server Auto Enhance action is flushed, not overwritten.
        page.click('.rail-btn[data-tab="layers"]')
        page.click('#left-panel .layer-row[data-layer-row="base"] .layer-main')
        page.click('.rail-btn[data-tab="adjust"]')
        page.locator('#left-panel input[data-adj="contrast"]').evaluate(
            "(el) => { el.value = '9'; el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); }")
        page.click("#btn-auto-enhance")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return window.RasterGator.getUi().aeBusy === false && s.layers[0].adjustments.contrast === 9 && s.layers.length === 2 && s.layers[1].id === 'auto_enhance' && !!s.auto_enhance; }")
        _wait_saved(page)
        flushed = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id)", pid)
        assert flushed["layers"][0]["adjustments"]["contrast"] == 9 and [l["id"] for l in flushed["layers"]] == ["base", "auto_enhance"]

        # Amount 50% re-plans toward neutral, never stacking a layer
        full_temp = st["temp"]
        _set_range(page, '#ae-card input[data-ae="amount"]', 50)
        page.wait_for_function("() => window.RasterGator.getState().auto_enhance?.amount === 50 && window.RasterGator.getState().layers.length === 2")
        _wait_saved(page)
        page.wait_for_timeout(350)
        half = page.evaluate("() => { const s = window.RasterGator.getState(); return { temp: s.layers.find(l => l.id === 'auto_enhance').adjustments.temperature, temp2: s.layers.find(l => l.id === 'auto_enhance').adjustments.temperature, n: s.layers.length, manual: s.auto_enhance.manual_edited }; }")
        assert half["n"] == 2 and abs(half["temp"] - full_temp * 0.5) <= 1.5 and half["manual"] is False

        # Intent Balanced re-plans the single layer and records the preference
        page.click('#ae-card [data-action="ae-intent"][data-intent="balanced"]')
        page.wait_for_function("() => window.RasterGator.getState().auto_enhance?.intent === 'balanced'")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.length") == 2
        # Toggle Preserve scene mood off; value persists and layer count stays one auto layer
        box = page.locator('#ae-card input[data-ae-check="preserve_mood"]')
        box.uncheck()
        page.wait_for_function("() => window.RasterGator.getState().auto_enhance?.preferences?.preserve_mood === false")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.length") == 2

        # Pick neutral: stage click refines white balance on the auto layer and records manual edit
        temp_before_pick = page.evaluate("() => window.RasterGator.getState().layers.find(l => l.id === 'auto_enhance').adjustments.temperature")
        page.click('#ae-card [data-action="ae-wb-pick"]')
        page.wait_for_function("() => window.RasterGator.getUi().aePick === true && document.getElementById('stage').classList.contains('picking')")
        box = page.locator("#stage").bounding_box()
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        page.wait_for_function("() => (window.RasterGator.getState().auto_enhance?.wb_picks || []).length >= 1")
        _wait_saved(page)
        picked = page.evaluate("() => { const s = window.RasterGator.getState(); return { temp: s.layers.find(l => l.id === 'auto_enhance').adjustments.temperature, manual: s.auto_enhance.manual_edited, n: s.layers.length, pick: s.auto_enhance.wb_picks[0] }; }")
        assert picked["n"] == 2 and picked["manual"] is True and picked["temp"] != temp_before_pick
        assert "edited" in page.locator("#ae-card").inner_text().lower()

        # Show analysis modal: 18 decisions, confidence, protections and source-space labels
        page.click('#ae-card [data-action="ae-analysis"]')
        page.wait_for_selector("#modal-root:not(.hidden) .ae-analysis-modal")
        modal_text = page.locator(".ae-analysis-modal").inner_text()
        assert "Auto Enhance analysis" in modal_text and "8-bit sRGB" in modal_text and "Protections" in modal_text
        assert page.locator(".ae-analysis-modal .ae-decisions tbody tr").count() == 18
        assert page.locator(".ae-analysis-modal .ae-dec-status").count() == 18
        page.keyboard.press("Escape")
        assert page.locator("#modal-root").is_hidden()

        # Re-analyse replaces the same layer and clears manual flags
        page.click('#ae-card [data-action="ae-reanalyse"]')
        page.wait_for_function("() => window.RasterGator.getState().auto_enhance?.manual_edited === false && !(window.RasterGator.getState().auto_enhance?.wb_picks || []).length")
        _wait_saved(page)
        after_re = page.evaluate("() => { const s = window.RasterGator.getState(); return { n: s.layers.length, amount: s.auto_enhance.amount, intent: s.auto_enhance.intent, mood: s.auto_enhance.preferences.preserve_mood }; }")
        assert after_re == {"n": 2, "amount": 50.0, "intent": "balanced", "mood": False}

        # Remove deletes only the auto layer; undo restores it; toolbar one-click brings it back
        page.click('#ae-card [data-action="ae-remove"]')
        page.wait_for_function("() => window.RasterGator.getState().layers.length === 1 && !window.RasterGator.getState().auto_enhance")
        _wait_saved(page)
        page.locator("#stage").click(position={"x": 18, "y": 18})
        page.keyboard.press("Control+z")
        page.wait_for_function("() => window.RasterGator.getState().layers.some(l => l.id === 'auto_enhance') && !!window.RasterGator.getState().auto_enhance")
        _wait_saved(page)
        page.click('#ae-card [data-action="ae-remove"]')
        page.wait_for_function("() => window.RasterGator.getState().layers.length === 1 && !window.RasterGator.getState().auto_enhance")
        _wait_saved(page)
        page.click("#btn-auto-enhance")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s.layers.length === 2 && s.layers[1].id === 'auto_enhance' && !!s.auto_enhance; }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.length") == 2

        # Preference ON by default: disable it from Preferences, then a new import stays untouched
        page.click("#btn-prefs")
        page.wait_for_selector("#pop-prefs:not(.hidden)")
        assert page.locator("#pref-auto-import").is_checked()
        assert "Auto-enhance newly opened photos" in page.locator("#pop-prefs").inner_text()
        page.locator("#pref-auto-import").uncheck()
        page.keyboard.press("Escape")
        page.set_input_files("#file-import", _fixture_path("syn_already_good_daylight.jpg"))
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s && s.layers.length === 1 && s.layers[0].id === 'base' && !s.auto_enhance; }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.length") == 1
        # Preference off persists across reload and still leaves the reopened photo untouched
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        page.wait_for_function("() => window.RasterGator.getState().layers.length === 1 && !window.RasterGator.getState().auto_enhance")
        page.click("#btn-prefs")
        page.wait_for_selector("#pop-prefs:not(.hidden)")
        assert not page.locator("#pref-auto-import").is_checked(), "auto-enhance-on-import preference must persist as OFF across reload"
        page.keyboard.press("Escape")
        # demo never auto-enhances either
        page.click("#brand-home")
        page.wait_for_function("() => window.RasterGator.getUi().tab === 'adjust'")
        assert not errors, errors
    finally:
        ctx.close()


def test_auto_enhance_import_failure_leaves_clean_project_and_offers_retry(browser, server):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        state = {"failed": False}
        def handler(route):
            if not state["failed"]:
                state["failed"] = True
                route.fulfill(status=500, content_type="application/json", body='{"detail":"simulated analysis failure"}')
            else:
                route.continue_()
        page.route("**/enhance/analyze", handler)
        page.goto(server, wait_until="networkidle")
        page.set_input_files("#file-import", _fixture_path("syn_already_good_daylight.jpg"))
        page.wait_for_function("() => window.RasterGator.getState() && window.RasterGator.getState().layers.length === 1")
        page.wait_for_selector(".toast.error .toast-act")
        assert "unchanged" in page.locator(".toast.error").inner_text().lower()
        _wait_saved(page)
        failed = page.evaluate("() => { const s = window.RasterGator.getState(); return { layers: s.layers.map(l => l.id), hasMeta: !!s.auto_enhance }; }")
        assert failed == {"layers": ["base"], "hasMeta": False}
        srv = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id)", page.evaluate("() => window.RasterGator.getState().id"))
        assert [l["id"] for l in srv["layers"]] == ["base"] and "auto_enhance" not in srv
        # click Retry in the toast -> same project receives Auto Enhance, no partial state, one layer
        page.locator(".toast.error .toast-act").click()
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s.layers.length === 2 && s.layers[1].id === 'auto_enhance' && !!s.auto_enhance; }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers[0].adjustments.contrast") == 0
        real_errors = [e for e in errors if "simulated analysis failure" not in e and "500 (Internal Server Error)" not in e]
        assert not real_errors, real_errors
    finally:
        ctx.close()


def test_scopes_card_modal_and_mobile(browser, server):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        page.goto(server, wait_until="networkidle")
        page.click("#empty-demo")
        page.wait_for_function("() => window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        _wait_saved(page)
        _wait_scope(page, "image")
        assert page.locator("#scopes-card").is_visible()
        card_txt = page.locator("#scopes-card").inner_text().lower()
        assert "scopes" in card_txt and "8-bit srgb" in card_txt and "no universal skin-tone target line" in card_txt
        data = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert data["region"]["kind"] == "image" and "8-bit sRGB" in data["source_space"]
        assert data["waveform"]["rows"] == len(data["waveform"]["data"]) and "skin_tone_line" not in data["vectorscope"]
        # switch scope types and ensure each renders non-empty pixels onto the canvas
        for kind in ("parade", "vectorscope", "waveform"):
            page.click(f'#scopes-card [data-action="scope-type"][data-scope="{kind}"]')
            page.wait_for_function("(k) => window.RasterGator.getUi().scopeType === k", arg=kind)
            nonbg = page.evaluate("() => { const c = document.getElementById('scope-canvas'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) { if (Math.abs(d[i] - 11) > 8 || Math.abs(d[i + 1] - 16) > 8 || Math.abs(d[i + 2] - 32) > 8) n++; } return n; }")
            assert nonbg > 200, (kind, nonbg)
        # add an editable sky mask, then sample only that region for scopes
        page.click('.rail-btn[data-tab="masks"]')
        page.click('.mask-btn[data-kind="sky"]')
        page.wait_for_function("() => (window.RasterGator.getState().layers[0].mask || '').startsWith('sky_')")
        _wait_saved(page)
        mask_id = page.evaluate("() => window.RasterGator.getState().layers[0].mask")
        page.select_option('#scopes-card select[data-scope-region]', f"mask:{mask_id}")
        _wait_scope(page, f"mask:{mask_id}")
        md = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert md["region"]["kind"] == "mask" and md["region"]["label"] == "Mask · Base Grade"
        assert 0 < md["region"]["coverage"] < 0.95 and "Mask · Base Grade" in page.locator("#scopes-card").inner_text()
        # Full-image vs regional scope data are distinct and labelled
        assert md["sample_count"] < data["sample_count"] and md["stats"]["mean_rgb"] != data["stats"]["mean_rgb"]
        # Transformed-mask workflow through the real UI: rotate 90° + flip horizontally in Adjust.
        # The sky mask must follow the transformed rendered image, so regional sample count/colour/luma stay invariant.
        page.click('.rail-btn[data-tab="adjust"]')
        page.click('#left-panel [data-action="rotate"]')
        reg_key = f"mask:{mask_id}"
        page.wait_for_function(
            "(k) => { const u = window.RasterGator.getUi(); const d = u.scopesData; return window.RasterGator.getState().transform.rotate === 90 && d && d.region.key === k && d.image.width === 480 && d.image.height === 720 && !u.scopesLoading; }",
            arg=reg_key)
        _wait_saved(page)
        rot = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert (rot["image"]["width"], rot["image"]["height"]) == (480, 720)
        assert rot["region"]["label"] == "Mask · Base Grade"
        assert abs(rot["region"]["coverage"] - md["region"]["coverage"]) < 0.003
        assert abs(rot["sample_count"] - md["sample_count"]) <= max(12, int(0.01 * md["sample_count"]))
        for a, b in zip(rot["stats"]["mean_rgb"], md["stats"]["mean_rgb"]):
            assert abs(a - b) < 0.8, ("rotated mask region changed colour", md["stats"]["mean_rgb"], rot["stats"]["mean_rgb"])
        assert abs(rot["stats"]["luma"]["mean"] - md["stats"]["luma"]["mean"]) < 0.8
        page.evaluate("() => { window.__wfBeforeFlip = JSON.stringify(window.RasterGator.getUi().scopesData.waveform.data); }")
        page.click('#left-panel [data-action="flip-h"]')
        page.wait_for_function(
            "(k) => { const u = window.RasterGator.getUi(); const d = u.scopesData; return window.RasterGator.getState().transform.flip_h === true && d && d.region.key === k && !u.scopesLoading && JSON.stringify(d.waveform.data) !== window.__wfBeforeFlip; }",
            arg=reg_key)
        _wait_saved(page)
        flipped = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert flipped["region"]["label"] == "Mask · Base Grade"
        assert abs(flipped["sample_count"] - rot["sample_count"]) <= max(12, int(0.01 * rot["sample_count"]))
        for a, b in zip(flipped["stats"]["mean_rgb"], rot["stats"]["mean_rgb"]):
            assert abs(a - b) < 0.8, ("flipped mask region changed colour", rot["stats"]["mean_rgb"], flipped["stats"]["mean_rgb"])
        # Full-image scopes after transform are re-sampled for the new 480x720 render (not stale pre-transform data)
        page.select_option('#scopes-card select[data-scope-region]', "image")
        page.wait_for_function(
            "() => { const u = window.RasterGator.getUi(); const d = u.scopesData; return !u.scopesLoading && d && d.region.key === 'image' && d.image.width === 480 && d.image.height === 720; }")
        full_t = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert full_t["region"]["label"] == "Whole image" and full_t["sample_count"] > md["sample_count"]
        assert full_t["waveform"]["data"] != data["waveform"]["data"]
        # auto region sampling is labelled
        page.select_option('#scopes-card select[data-scope-region]', "auto:subject")
        _wait_scope(page, "auto:subject")
        ad = page.evaluate("() => window.RasterGator.getUi().scopesData")
        assert ad["region"]["kind"] == "auto_region" and ad["region"]["label"] == "Auto region · Subject" and ad["sample_count"] > 0
        # modal is accessible from the card and fits viewport
        page.click('#scopes-card [data-action="scope-open"]')
        page.wait_for_selector("#modal-root:not(.hidden) .scope-modal #scope-modal-canvas")
        page.wait_for_timeout(250)
        mb = page.locator(".scope-modal").bounding_box()
        assert mb["x"] >= 0 and mb["x"] + mb["width"] <= 1440 + 1 and mb["y"] >= 0
        assert "no universal skin-tone target line" in page.locator(".scope-modal").inner_text().lower()
        page.keyboard.press("Escape")
        assert page.locator("#modal-root").is_hidden()
        # palette opens the scopes modal too (also the mobile entry point)
        page.keyboard.press("Control+k")
        page.keyboard.type("show scopes")
        page.wait_for_timeout(150)
        page.keyboard.press("Enter")
        page.wait_for_selector("#modal-root:not(.hidden) .scope-modal #scope-modal-canvas")
        page.keyboard.press("Escape")
        assert not errors, errors
    finally:
        ctx.close()

    # narrow/mobile: modal fits and import auto-enhance is still reachable from the visible toolbar
    mctx, mpage, merrors = _new_page(browser, 390, 844, mobile=True, scale=2)
    try:
        mpage.goto(server, wait_until="networkidle")
        mpage.set_input_files("#file-import", _fixture_path("syn_cool_cast_neutral_wall.jpg"))
        mpage.wait_for_function("() => { const s = window.RasterGator.getState(); return s && s.layers.some(l => l.id === 'auto_enhance') && s.auto_enhance; }")
        mpage.wait_for_function("() => document.querySelector('#save-state')?.dataset.state === 'saved'")
        assert mpage.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        assert mpage.locator("#btn-auto-enhance").is_visible()
        # palette command opens scopes modal on mobile and it fits the screen
        mpage.tap("#btn-palette")
        mpage.wait_for_selector("#palette:not(.hidden)")
        mpage.locator("#palette-input").fill("scopes")
        mpage.wait_for_timeout(160)
        mpage.locator(".palette-item").first.tap()
        mpage.wait_for_selector("#modal-root:not(.hidden) .scope-modal #scope-modal-canvas")
        mpage.wait_for_function("() => window.RasterGator.getUi().scopesData && !window.RasterGator.getUi().scopesLoading")
        mbox = mpage.locator(".scope-modal").bounding_box()
        assert mbox["x"] >= 0 and mbox["x"] + mbox["width"] <= 390 + 1 and mbox["y"] >= 0
        assert mpage.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        mpage.keyboard.press("Escape")
        assert not merrors, merrors
    finally:
        mctx.close()

class _LiveServer:
    """Restartable local backend used by the persistent-history restart scenario."""
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.proc = None
        self.base = None

    def start(self):
        port = _free_port()
        env = dict(os.environ, RASTERGATOR_DATA=self.data_dir, PYTHONIOENCODING="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "rastergator.app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        self.base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 30
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("Server exited early:\n" + (self.proc.stdout.read() if self.proc.stdout else ""))
            try:
                with urllib.request.urlopen(self.base + "/api/health", timeout=2) as r:
                    if r.status == 200:
                        return self.base
            except Exception:
                time.sleep(0.25)
        self.stop()
        raise RuntimeError("Server did not become healthy in time")

    def stop(self):
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=8)
        except Exception:
            self.proc.kill()
        self.proc = None


def _open_history(page):
    page.keyboard.press("Control+k")
    page.wait_for_selector("#palette:not(.hidden)")
    page.locator("#palette-input").fill("open revision history")
    page.wait_for_timeout(160)
    page.keyboard.press("Enter")
    page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
    page.wait_for_function("() => window.RasterGator.getHistory() && window.RasterGator.getSnapshots() && !window.RasterGator.getUi().historyLoading")


def _create_snapshot(page, name):
    page.locator('.history-modal [data-action="snapshot-create"]').click()
    page.wait_for_selector("#modal-root:not(.hidden) .snapshot-dialog #snapshot-name-input")
    page.locator("#snapshot-name-input").fill(name)
    page.locator("#snapshot-save").click()
    page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
    page.wait_for_function("(n) => (window.RasterGator.getSnapshots()?.snapshots || []).some(s => s.name === n)", arg=name)


def _open_tab_ui(page, tab, mobile):
    page.locator(f'.rail-btn[data-tab="{tab}"]').click()
    page.wait_for_timeout(260 if mobile else 60)


def _close_history(page):
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")


@pytest.mark.parametrize("mobile", [False, True], ids=["desktop", "mobile"])
def test_persistent_history_snapshot_restore_undo_redo_and_backend_restart(browser, mobile):
    data_dir = tempfile.mkdtemp(prefix="rg-history-e2e-")
    live = _LiveServer(data_dir)
    server = live.start()
    width, height = (390, 844) if mobile else (1440, 900)
    ctx, page, errors = _new_page(browser, width, height, mobile=mobile, scale=2 if mobile else 1)
    try:
        page.goto(server, wait_until="networkidle")
        # 1) Import photograph (preference ON applies Auto Enhance once, one revision)
        page.set_input_files("#file-import", _fixture_path("syn_cool_cast_neutral_wall.jpg"))
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s && s.layers.some(l => l.id === 'auto_enhance') && s.auto_enhance; }")
        page.wait_for_function("() => window.RasterGator.getUi().previewBitmap")
        _wait_saved(page)
        pid = page.evaluate("() => window.RasterGator.getState().id")
        # 2) Auto Enhance is present from import; run it once explicitly through the toolbar to cover the server mutation.
        page.locator("#btn-auto-enhance").click()
        page.wait_for_function("() => window.RasterGator.getUi().aeBusy === false && window.RasterGator.getState().auto_enhance")
        _wait_saved(page)
        # 3) Change exposure on the Base Grade (grouped slider input + change)
        _open_tab_ui(page, "layers", mobile)
        page.locator('#left-panel .layer-row[data-layer-row="base"] .layer-main').click()
        _open_tab_ui(page, "adjust", mobile)
        _set_range(page, '#left-panel input[data-adj="exposure"]', 0.35)
        page.wait_for_function("() => Math.abs(window.RasterGator.getState().layers.find(l => l.id === 'base').adjustments.exposure - 0.35) < 1e-6")
        _wait_saved(page)
        # Grouped slider autosaves (multiple input events with autosaves in between) coalesce into one revision.
        hist_before_drag = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id + '/history?limit=200').then(h => h.total)", pid)
        contrast = page.locator('#left-panel input[data-adj="contrast"]')
        for v in (5, 10, 15):
            contrast.evaluate("(el, v) => { el.value = String(v); el.dispatchEvent(new Event('input', {bubbles:true})); }", v)
            page.wait_for_timeout(140)
        contrast.evaluate("(el) => el.dispatchEvent(new Event('change', {bubbles:true}))")
        page.wait_for_function("() => window.RasterGator.getState().layers.find(l => l.id === 'base').adjustments.contrast === 15")
        _wait_saved(page)
        hist_after_drag = page.evaluate("(id) => window.RasterGator.api('/api/projects/' + id + '/history?limit=200').then(h => h.total)", pid)
        assert hist_after_drag == hist_before_drag + 1, (hist_before_drag, hist_after_drag)
        # 4) Add a sky mask to the base layer
        _open_tab_ui(page, "masks", mobile)
        page.locator('.mask-btn[data-kind="sky"]').click()
        page.wait_for_function("() => (window.RasterGator.getState().layers.find(l => l.id === 'base').mask || '').startsWith('sky_')")
        _wait_saved(page)
        before_snapshot = page.evaluate("() => { const s = window.RasterGator.getState(); return { layers: s.layers.map(l => l.id), order: s.layers.map(l => l.name), mask: s.layers.find(l => l.id === 'base').mask, maskIds: s.layers.map(l => l.mask).filter(Boolean), exposure: s.layers.find(l => l.id === 'base').adjustments.exposure, head: s._history?.head_revision_id }; }")
        # 5) Create named snapshot "Before sky" via an accessible dialog
        # Ctrl+K exposes all persistent-history commands.
        page.keyboard.press("Control+k")
        page.wait_for_selector("#palette:not(.hidden)")
        for query, expected in (("create named snapshot", "Create Named Snapshot"), ("restore previous revision", "Restore Previous Revision")):
            page.locator("#palette-input").fill(query)
            page.wait_for_timeout(140)
            assert expected in page.locator(".palette-item").first.inner_text()
        page.keyboard.press("Escape")
        _open_history(page)
        _create_snapshot(page, "Before sky")
        _close_history(page)
        # 6) Add a sky layer
        _open_tab_ui(page, "sky", mobile)
        page.locator('.sky-card[data-sky="builtin:golden_calm.jpg"]').click()
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s && s.layers.some(l => l.type === 'sky' && l.sky_asset === 'builtin:golden_calm.jpg'); }")
        _wait_saved(page)
        # 7) Change layer opacity on the new sky layer
        _open_tab_ui(page, "layers", mobile)
        _set_range(page, '#left-panel input[data-prop="opacity"]', 65)
        page.wait_for_function("() => { const s = window.RasterGator.getState(); const l = s.layers.find(x => x.type === 'sky'); return l && Math.abs(l.opacity - 0.65) < 0.011; }")
        _wait_saved(page)
        # 8) Explicit save (Ctrl+S) then wait
        page.keyboard.press("Control+s")
        _wait_saved(page)
        # 9) Reload the browser application
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        assert page.evaluate("() => window.RasterGator.getState().layers.some(l => l.type === 'sky')")
        # 10) Open project history
        _open_history(page)
        assert page.locator(".history-modal .history-row").count() >= 4
        if mobile:
            mb = page.locator(".history-modal").bounding_box()
            assert mb["x"] >= 0 and mb["x"] + mb["width"] <= 390 + 1 and mb["y"] >= 0
            assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        # 11) Restore the "Before sky" named snapshot through explicit confirmation
        row = page.locator(".snapshot-row", has_text="Before sky")
        assert row.count() == 1
        row.locator('[data-action="snapshot-restore"]').click()
        page.wait_for_selector("#modal-root:not(.hidden) #restore-confirm")
        page.locator("#restore-confirm").click()
        page.wait_for_function("() => window.RasterGator.getState().layers.length === 2 && !window.RasterGator.getState().layers.some(l => l.type === 'sky')")
        page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
        page.wait_for_function("() => !window.RasterGator.getUi().historyBusy && window.RasterGator.getHistory()")
        _wait_saved(page)
        # 12) Verify restored editable state: layers, order, mask, exposure
        restored = page.evaluate("() => { const s = window.RasterGator.getState(); return { layers: s.layers.map(l => l.id), names: s.layers.map(l => l.name), mask: s.layers.find(l => l.id === 'base').mask, maskIds: s.layers.map(l => l.mask).filter(Boolean), exposure: s.layers.find(l => l.id === 'base').adjustments.exposure }; }")
        assert restored["layers"] == before_snapshot["layers"]
        assert restored["names"] == before_snapshot["order"]
        assert restored["mask"] == before_snapshot["mask"] and restored["maskIds"] == before_snapshot["maskIds"]
        assert abs(restored["exposure"] - before_snapshot["exposure"]) < 1e-6
        assert page.evaluate("() => window.RasterGator.getHistory().revisions[0].operation") == "snapshot_restore"
        # 13) Undo restoration recovers the pre-restoration sky state
        _close_history(page)
        page.keyboard.press("Control+z")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return s.layers.some(l => l.type === 'sky'); }")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.find(l => l.type === 'sky').opacity") == 0.65
        # 14) Redo restoration removes the sky again
        page.keyboard.press("Control+Shift+z")
        page.wait_for_function("() => { const s = window.RasterGator.getState(); return !s.layers.some(l => l.type === 'sky'); }")
        _wait_saved(page)
        # 15) Create another snapshot, 16) rename it, 17) delete it
        _open_history(page)
        _create_snapshot(page, "Delivery candidate")
        page.locator(".snapshot-row", has_text="Delivery candidate").locator('[data-action="snapshot-rename"]').click()
        page.wait_for_selector("#modal-root:not(.hidden) .snapshot-dialog #snapshot-name-input")
        page.locator("#snapshot-name-input").fill("Client approved")
        page.locator("#snapshot-save").click()
        page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
        page.wait_for_function("() => (window.RasterGator.getSnapshots()?.snapshots || []).some(s => s.name === 'Client approved')")
        page.locator(".snapshot-row", has_text="Client approved").locator('[data-action="snapshot-delete"]').click()
        page.wait_for_selector("#modal-root:not(.hidden) #snapshot-delete-confirm")
        page.locator("#snapshot-delete-confirm").click()
        page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
        page.wait_for_function("() => !(window.RasterGator.getSnapshots()?.snapshots || []).some(s => s.name === 'Client approved')")
        _close_history(page)
        _wait_saved(page)
        # 18) Restart the backend process and reload the app from the same local data directory
        live.stop()
        server2 = live.start()
        page.goto(f"{server2}/#p/{pid}", wait_until="networkidle")
        page.wait_for_function("(id) => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getState().id === id && window.RasterGator.getUi().previewBitmap", arg=pid)
        # 19) Remaining history is valid after the backend restart
        _open_history(page)
        hist = page.evaluate("() => window.RasterGator.getHistory()")
        snaps = page.evaluate("() => window.RasterGator.getSnapshots()")
        assert hist["total"] >= 5 and hist["head_revision_id"]
        assert hist["recovery"]["degraded"] is False, hist["recovery"]
        names = [s["name"] for s in snaps["snapshots"]]
        assert "Before sky" in names and "Client approved" not in names and "Delivery candidate" not in names
        # Inspect the current revision detail through the UI (no silent project change on selection)
        head_before = page.evaluate("() => window.RasterGator.getState()._history.head_revision_id")
        page.locator(".history-row .history-main").first.click()
        page.wait_for_selector(".history-detail")
        assert page.evaluate("() => window.RasterGator.getState()._history.head_revision_id") == head_before
        # Restore the remaining snapshot still works after restart.
        page.locator(".snapshot-row", has_text="Before sky").locator('[data-action="snapshot-restore"]').click()
        page.wait_for_selector("#modal-root:not(.hidden) #restore-confirm")
        page.locator("#restore-confirm").click()
        page.wait_for_function("() => !window.RasterGator.getState().layers.some(l => l.type === 'sky')")
        page.wait_for_selector("#modal-root:not(.hidden) .history-modal")
        page.wait_for_function("() => !window.RasterGator.getUi().historyBusy && window.RasterGator.getHistory()")
        _close_history(page)
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState().layers.map(l => l.id)") == before_snapshot["layers"]
        _wait_saved(page)
        assert not errors, errors
    finally:
        live.stop()
        ctx.close()


# =========================================================================== v1.4 AI Studio, themes, export, welcome & workspace

def _v14_subject_file(tmp_path, name="subject_v14.png"):
    import numpy as np
    from PIL import Image
    w, h = 384, 288
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.stack([180 - 25 * y / h, 165 + 15 * x / w, 80 + 10 * y / h], 2)
    circ = ((x - w * 0.5) ** 2 + (y - h * 0.5) ** 2) < (min(w, h) * 0.30) ** 2
    img[circ] = [235, 75, 45]
    p = tmp_path / name
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(p, "PNG")
    return str(p)


def test_v14_welcome_studio_models_export_and_workspace(browser, server, tmp_path):
    ctx, page, errors = _new_page(browser, 1440, 900)
    try:
        page.goto(server, wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && !document.getElementById('app').classList.contains('booting')")
        # First-launch task chooser appears inline and is compact; Skip persists across reloads.
        assert page.locator("#welcome-chooser").is_visible()
        assert page.locator("#welcome-chooser .welcome-task").count() == 7
        wbox = page.locator("#welcome-chooser .welcome-card").bounding_box()
        assert wbox["width"] <= 600 and wbox["height"] < 300
        # existing primary actions stay clickable above the chooser
        assert page.locator("#empty-demo").is_visible()
        page.click("[data-welcome-skip]")
        assert page.locator("#welcome-chooser").is_hidden()
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && !document.getElementById('app').classList.contains('booting')")
        assert page.locator("#welcome-chooser").is_hidden()
        # Preferences can reset and show it again.
        page.click("#btn-prefs")
        page.wait_for_selector("#pop-prefs:not(.hidden)")
        assert page.locator("#pref-welcome").is_checked()
        page.click("#pref-welcome-reset")
        page.keyboard.press("Escape")
        page.wait_for_selector("#welcome-chooser:not(.hidden)")
        assert page.locator("#welcome-chooser .welcome-task").count() == 7

        # Pick the "Remove background" task: file chooser -> import -> Studio tab -> transparent cutout.
        subject = _v14_subject_file(tmp_path)
        with page.expect_file_chooser() as fc:
            page.click('[data-welcome-task="background"]')
        fc.value.set_files(subject)
        page.wait_for_function("() => { const s = window.RasterGator.getState(); const u = window.RasterGator.getUi(); return !!s && u.tab === 'studio' && !!s.alpha && s.background?.mode === 'transparent' && !u.pendingFlow; }", timeout=45000)
        _wait_saved(page)
        st = page.evaluate("() => { const s = window.RasterGator.getState(); return { pid: s.id, alpha: s.alpha, ai: s.ai, background: s.background, canvas: s.canvas }; }")
        assert st["background"]["mode"] == "transparent" and st["alpha"]["mask"]
        assert st["ai"]["last_restoration"]["operation"] == "background_remove"
        assert page.locator("#welcome-chooser").is_hidden()
        assert page.locator("#empty-state").is_hidden()
        # Studio panel rendered with collapsible sections.
        assert page.locator("#left-panel .studio-section").count() >= 9
        assert page.locator('#left-panel .studio-section[data-studio-section="background"]').is_visible()
        auto_summary = page.locator('[data-studio-section="auto"] > summary')
        page.click('[data-studio-section="auto"] > summary')  # toggle closed
        page.wait_for_function("() => !document.querySelector('[data-studio-section=\"auto\"]').open")
        page.click('[data-studio-section="auto"] > summary')
        page.wait_for_function("() => document.querySelector('[data-studio-section=\"auto\"]').open")
        assert page.locator("#studio-profile").input_value() == "natural_correction"

        # Auto Enhance v2: analyse -> choose plan -> preview modal -> apply as one revision.
        page.click('[data-action="studio-analyze"]')
        page.wait_for_selector("#studio-ops .studio-op")
        assert page.locator("#studio-ops .studio-op").count() == 1
        assert "Calibrated exposure & colour correction" in page.locator("#studio-ops").inner_text()
        page.click('[data-action="studio-preview"]')
        page.wait_for_selector("#modal-root:not(.hidden) .preview-modal img")
        assert "/studio/auto-enhance/preview" in page.locator(".preview-modal img").get_attribute("src") or page.locator(".preview-modal img").get_attribute("src").startswith("blob:")
        page.click('.preview-modal .modal-foot [data-action="preview-close"]')
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")
        head_before = page.evaluate("() => window.RasterGator.getState()._history.head_revision_id")
        page.click('[data-action="studio-apply"]')
        page.wait_for_function("() => window.RasterGator.getState().studio_last_plan?.profile === 'natural_correction'")
        _wait_saved(page)
        assert page.evaluate("() => window.RasterGator.getState()._history.head_revision_id") != head_before
        assert page.evaluate("() => window.RasterGator.getState().layers.some(l => l.id === 'auto_enhance')")

        # Object & text cleanup section: remove an explicit boxed region.
        page.click('[data-studio-section="cleanup"] > summary')
        page.fill("#studio-box-x", "0.42")
        page.fill("#studio-box-y", "0.38")
        page.fill("#studio-box-w", "0.16")
        page.fill("#studio-box-h", "0.2")
        page.click('[data-action="studio-remove-box"]')
        page.wait_for_function("() => window.RasterGator.getState().ai?.last_restoration?.operation === 'object_remove'")
        _wait_saved(page)
        last_ai = page.evaluate("() => window.RasterGator.getState().ai.last_restoration")
        assert last_ai["method"] == "opencv_telea_fallback" and last_ai["synthesized"] is False

        # Heal/clone mode buttons arm the retouch brush without mutating pixels yet.
        page.click('[data-studio-section="heal"] > summary')
        page.click('[data-action="studio-heal-mode"][data-mode="heal"]')
        assert page.evaluate("() => ({ mode: window.RasterGator.getUi().healCloneMode, tool: window.RasterGator.getUi().tool })") == {"mode": "heal", "tool": "retouch"}
        # Upscale preview is non-destructive (modal only).
        page.click('[data-studio-section="upscale"] > summary')
        head_before = page.evaluate("() => window.RasterGator.getState()._history.head_revision_id")
        canvas_before = page.evaluate("() => window.RasterGator.getState().canvas")
        page.click('[data-action="studio-upscale-preview"]')
        page.wait_for_selector("#modal-root:not(.hidden) .preview-modal img")
        page.wait_for_function("() => { const i = document.querySelector('.preview-modal img'); return i && i.complete && i.naturalWidth > i.naturalHeight; }")
        page.click('.preview-modal .modal-foot [data-action="preview-close"]')
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")
        assert page.evaluate("() => window.RasterGator.getState().canvas") == canvas_before
        assert page.evaluate("() => window.RasterGator.getState()._history.head_revision_id") == head_before

        # Model Manager opens on demand, lists curated statuses and never starts downloads itself.
        page.click('[data-studio-section="models"] > summary')
        page.click('[data-action="models-open"]')
        page.wait_for_selector("#modal-root:not(.hidden) .models-modal .model-row")
        assert page.locator(".models-modal .model-row").count() >= 10
        assert page.locator('.models-modal .model-row[data-model-row="migan_inpaint"] [data-action="model-install"]').count() == 1
        assert page.locator('.models-modal .model-row[data-model-row="birefnet_lite"] [data-action="model-install"]').count() == 1
        assert page.locator('.models-modal .model-row[data-model-row="codeformer"] [data-action="model-install"]').count() == 0
        assert "restricted" in page.locator('.models-modal .model-row[data-model-row="codeformer"]').inner_text().lower()
        assert "onnx runtime" in page.locator(".models-modal .model-runtime").inner_text().lower()
        page.click('.models-modal .modal-foot [data-action="models-close"]')
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")

        # Collapsible workspace panels + keyboard-adjustable resizer persist choices.
        page.click("#btn-toggle-left")
        assert page.evaluate("() => document.getElementById('app').classList.contains('left-collapsed')")
        assert page.locator("#left-panel").is_hidden()
        page.click("#btn-toggle-left")
        assert page.locator("#left-panel").is_visible()
        page.click("#btn-toggle-right")
        assert page.locator("#right-panel").is_hidden()
        page.click("#btn-toggle-right")
        assert page.locator("#right-panel").is_visible()
        before_w = page.evaluate("() => parseInt(getComputedStyle(document.getElementById('app')).getPropertyValue('--left-w')) || 336")
        page.focus("#left-resizer")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
        after_w = page.evaluate("() => parseInt(getComputedStyle(document.getElementById('app')).getPropertyValue('--left-w')) || 336")
        assert after_w == before_w + 32
        assert page.evaluate("() => localStorage.getItem('rg-left-width')") == str(after_w)

        # Expanded export modal: presets, live estimate, resize, metadata toggles and batch queue.
        page.click("#btn-export")
        page.wait_for_selector("#modal-root:not(.hidden) .export-modal")
        assert page.locator("#exp-preset option").count() == 8
        page.select_option("#exp-preset", "web_social")
        page.wait_for_function("() => { const e = document.getElementById('exp-estimate'); return e && /\\d+ × \\d+ px/.test(e.textContent) && !/Estimating|Calculating/.test(e.textContent); }")
        assert page.locator("#exp-format").input_value() == "jpeg" and page.locator("#exp-quality").input_value() == "82"
        page.fill("#exp-width", "240")
        page.wait_for_function("() => document.getElementById('exp-estimate').textContent.includes('240 ×')")
        assert page.locator("#exp-exif").is_checked() and page.locator("#exp-iptc").is_checked() and page.locator("#exp-xmp").is_checked() and page.locator("#exp-icc").is_checked()
        page.uncheck("#exp-exif")
        page.click("#exp-add-batch")
        assert page.locator("#exp-batch-list .batch-row").count() == 1
        page.click("#exp-run-batch")
        page.wait_for_selector("#exp-batch-results .batch-result.ok a", timeout=30000)
        href = page.locator("#exp-batch-results .batch-result.ok a").first.get_attribute("href")
        assert href.startswith("/api/exports/") and href.endswith(".jpg")
        fetched = page.evaluate("(u) => fetch(u).then(async r => ({ status: r.status, ct: r.headers.get('content-type'), n: (await r.arrayBuffer()).byteLength }))", href)
        assert fetched["status"] == 200 and fetched["ct"] == "image/jpeg" and fetched["n"] > 200
        page.click("#modal-cancel")
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")
        assert not errors, errors
    finally:
        ctx.close()


def test_v14_template_flow_and_new_themes_persist(browser, server, tmp_path):
    ctx, page, errors = _new_page(browser, 1280, 860)
    try:
        page.goto(server, wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && !document.getElementById('app').classList.contains('booting')")
        assert page.locator("#welcome-chooser").is_visible()
        # Choosing a template triggers the chooser, imports the photo and opens the matching Studio profile.
        subject = _v14_subject_file(tmp_path, "template_subject.png")
        with page.expect_file_chooser() as fc:
            page.select_option("#welcome-template", "old_photo")
        fc.value.set_files(subject)
        page.wait_for_function("() => { const s = window.RasterGator.getState(); const u = window.RasterGator.getUi(); return !!s && u.tab === 'studio' && u.studioProfile === 'old_photo_repair' && !u.pendingFlow; }", timeout=45000)
        _wait_saved(page)
        assert page.locator("#studio-profile").input_value() == "old_photo_repair"
        assert "Old Photo Repair" in page.locator("#studio-profile option:checked").inner_text()
        assert "AI Studio" in page.locator(".panel-title").inner_text()
        # Old Photo Repair plan surfaces opt-in face stage as unavailable when no face is detected, and other stages available.
        page.click('[data-action="studio-analyze"]')
        page.wait_for_selector("#studio-ops .studio-op")
        ops = page.locator("#studio-ops .studio-op")
        assert ops.count() == 3
        assert ops.nth(0).locator("input").is_checked() and ops.nth(1).locator("input").is_checked()
        assert ops.nth(2).locator("input").is_disabled()

        # Four new themes apply, are selectable and persist after reload.
        page.click("#btn-theme")
        page.wait_for_selector("#pop-theme:not(.hidden)")
        assert page.locator("#pop-theme .theme-item").count() == 10
        expected_bg = [("crimson-studio", "#0F1115"), ("old-master", "#F1E7D6"), ("lagoon-calm", "#E9F7F6"), ("graphite-blue", "#0F1318")]
        for tid, bg in expected_bg:
            page.click(f'#pop-theme .theme-item[data-theme-id="{tid}"]')
            assert page.evaluate("() => document.documentElement.dataset.theme") == tid
            assert page.evaluate("() => localStorage.getItem('rg-theme')") == tid
            assert page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim().toUpperCase()") == bg
            assert page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--surface').trim().length > 0")
        page.keyboard.press("Escape")
        # New theme tokens are actually applied to rendered surfaces (no stale default day colours).
        surface = page.evaluate("() => getComputedStyle(document.querySelector('.left-panel')).backgroundColor")
        assert surface and surface != "rgb(255, 255, 255)"
        page.reload(wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && document.getElementById('app').classList.contains('drawer-open')")
        assert page.evaluate("() => document.documentElement.dataset.theme") == "graphite-blue"
        assert page.evaluate("() => getComputedStyle(document.documentElement).getPropertyValue('--bg').trim().toUpperCase()") == "#0F1318"
        # restores default theme for later tests sharing the browser? contexts are isolated, but keep tidy.
        page.evaluate("() => { localStorage.setItem('rg-theme', 'rastergator'); }")
        assert not errors, errors
    finally:
        ctx.close()


def test_v14_mobile_studio_export_and_model_sheets(browser, server):
    ctx, page, errors = _new_page(browser, 390, 844, mobile=True, scale=2)
    try:
        page.goto(server, wait_until="networkidle")
        page.wait_for_function("() => window.RasterGator && !document.getElementById('app').classList.contains('booting')")
        assert page.evaluate("() => window.innerWidth") <= 391
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        # First-launch chooser is compact on a phone and does not cause horizontal overflow.
        assert page.locator("#welcome-chooser").is_visible()
        wb = page.locator("#welcome-chooser .welcome-card").bounding_box()
        assert wb["x"] >= 0 and wb["x"] + wb["width"] <= 391
        page.locator("#welcome-chooser [data-welcome-skip]").tap()
        page.tap("#empty-demo")
        page.wait_for_function("() => window.RasterGator && window.RasterGator.getState() && window.RasterGator.getUi().previewBitmap")
        page.wait_for_timeout(400)
        assert page.evaluate("() => window.innerWidth") <= 391
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert page.locator("#left-panel").is_hidden()

        # Studio rail tab opens the tools drawer without overflowing the phone viewport.
        page.locator('.rail-btn[data-tab="studio"]').tap()
        page.wait_for_function("() => document.getElementById('app').classList.contains('drawer-open')")
        page.wait_for_timeout(350)
        assert page.locator("#left-panel").is_visible()
        assert page.locator("#left-panel .studio-section").count() >= 9
        assert page.evaluate("() => { const r = document.getElementById('left-panel').getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1; }")
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        # Studio sections remain tappable/expandable in the drawer.
        page.locator('[data-studio-section="background"] > summary').tap()
        page.wait_for_timeout(120)
        # Closing drawer by tapping the visible photo strip.
        page.mouse.click(376, 320)
        page.wait_for_timeout(350)
        assert page.evaluate("() => document.getElementById('app').classList.contains('drawer-open')") is False

        # Export modal fits the viewport on mobile.
        page.tap("#btn-export")
        page.wait_for_selector("#modal-root:not(.hidden) .export-modal")
        eb = page.locator(".export-modal").bounding_box()
        assert eb["x"] >= -1 and eb["x"] + eb["width"] <= 391 and eb["y"] >= -1 and eb["y"] + eb["height"] <= 845
        page.tap("#modal-cancel")
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")

        # Command palette opens Model Manager; the sheet fits the viewport and can be scrolled.
        page.tap("#btn-palette")
        page.wait_for_selector("#palette:not(.hidden)")
        page.locator("#palette-input").fill("model manager")
        page.wait_for_timeout(160)
        assert "Model Manager" in page.locator(".palette-item").first.inner_text()
        page.locator(".palette-item").first.tap()
        page.wait_for_selector("#modal-root:not(.hidden) .models-modal .model-row")
        mb = page.locator(".models-modal").bounding_box()
        assert mb["x"] >= -1 and mb["x"] + mb["width"] <= 391 and mb["y"] >= -1 and mb["y"] + mb["height"] <= 845
        assert page.locator(".models-modal .model-row").count() >= 10
        page.locator('.models-modal .modal-foot [data-action="models-close"]').tap()
        page.wait_for_function("() => document.getElementById('modal-root').classList.contains('hidden')")
        assert page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth + 1")
        assert not errors, errors
    finally:
        ctx.close()
