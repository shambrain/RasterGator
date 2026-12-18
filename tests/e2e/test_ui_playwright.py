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
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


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
        st = page.evaluate("() => { const s = window.RasterGator.getState(); return { id: s.id, canvas: s.canvas, layers: s.layers.length }; }")
        assert st["canvas"] == {"width": 1600, "height": 1067} and st["layers"] == 1
        pid = st["id"]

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

        # six themes are available and switch the active palette
        page.click("#btn-theme")
        page.wait_for_selector("#pop-theme:not(.hidden)")
        assert page.locator("#pop-theme .theme-item").count() == 6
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
