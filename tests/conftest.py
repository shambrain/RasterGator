import os
import sys
import tempfile

# Make imports work when pytest is invoked from the repo root without installation,
# and keep the default data directory out of the repository.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.environ.setdefault("RASTERGATOR_DATA", tempfile.mkdtemp(prefix="rastergator-test-data-"))

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    from rastergator.app import create_app

    data_dir = tmp_path_factory.mktemp("rastergator-app-data")
    return create_app(str(data_dir))


@pytest.fixture()
def client(app):
    return TestClient(app)


@pytest.fixture()
def demo(client):
    r = client.post("/api/projects/demo", json={})
    assert r.status_code == 201, r.text
    doc = r.json()
    return doc


def _pattern_rgb(w=480, h=320, seed=1):
    """Colourful synthetic RGB image used across tests."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = x / w, y / h
    r = 80 + 120 * u + 30 * np.sin(v * 6)
    g = 60 + 110 * v + 45 * np.cos(u * 5)
    b = 200 - 90 * v + 30 * np.sin((u + v) * 7)
    rgb = np.stack([r, g, b], axis=2)
    rgb += rng.normal(0, 4, rgb.shape)
    return np.clip(rgb, 0, 255).astype(np.uint8)


@pytest.fixture(scope="session")
def rgb_pattern():
    return _pattern_rgb()


@pytest.fixture()
def photo_bytes(rgb_pattern):
    import io

    img = Image.fromarray(_pattern_rgb(320, 240, seed=3))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def warm_reference_bytes():
    import io

    w, h = 300, 200
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack([210 - 30 * y / h + 0 * x, 120 + 30 * x / w, 50 + 20 * y / h], axis=2)
    buf = io.BytesIO()
    Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).save(buf, "JPEG", quality=92)
    return buf.getvalue()


@pytest.fixture()
def small_png_bytes():
    import io
    from PIL import ImageDraw

    img = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 56, 40), fill=(255, 180, 80, 220))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture()
def sky_bytes():
    import io

    w, h = 400, 260
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb = np.stack([60 + 0 * x, 120 + 0 * x, 235 - 20 * y / h + 0 * x], axis=2)
    rgb[80:110, 60:150] = (250, 250, 250)
    buf = io.BytesIO()
    Image.fromarray(rgb.astype(np.uint8)).save(buf, "JPEG", quality=90)
    return buf.getvalue()
