"""Browser scripts: nothing loads from other hosts (except Pyodide for the Python preview, from one pinned CDN
path), vendored files match their integrity hashes, and the in-browser Python run is only a preview: learner code
is graded only in backend/sandbox.py."""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

import pytest

from backend.api import VENDOR_FILES, app
from backend.security.middleware import PYODIDE_CDN

UI = Path(__file__).resolve().parents[1] / "UI and UX"
PAGES = sorted(UI.glob("*.html"))
SCRIPTS = sorted(list(UI.glob("*.js")) + list((UI / "ex").glob("*.js")))
URL = re.compile(r"""https?://[^\s'"`)]+""")
SCRIPT_TAG = re.compile(r"<script\b[^>]*\bsrc=\"([^\"]+)\"[^>]*>", re.IGNORECASE)


def _sri(data: bytes) -> str:
    return "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_pages_load_scripts_only_from_this_server(page):
    for src in SCRIPT_TAG.findall(page.read_text(encoding="utf-8")):
        assert not re.match(r"^(https?:)?//", src), f"{page.name} loads a script from another host: {src}"


def test_every_vendored_script_is_pinned_and_served_unchanged():
    client = app.test_client()
    seen = set()
    for page in PAGES:
        for tag in re.findall(r"<script\b[^>]*>", page.read_text(encoding="utf-8")):
            src = re.search(r'src="(/vendor/[^"]+)"', tag)
            if not src:
                continue
            integrity = re.search(r'integrity="([^"]+)"', tag)
            assert integrity, f"{page.name}: {src.group(1)} has no integrity hash"
            served = client.get(src.group(1))
            assert served.status_code == 200
            assert served.headers["Content-Type"].startswith("text/javascript")
            assert "max-age" in served.headers["Cache-Control"]
            assert _sri(served.data) == integrity.group(1), f"{src.group(1)} does not match its integrity hash"
            seen.add(src.group(1).rsplit("/", 1)[1])
    # three.js is loaded with import() from ex/three-kit.js (import() takes no integrity attribute), so its
    # hash is pinned in vendor/README.md instead.
    kit = (UI / "ex" / "three-kit.js").read_text(encoding="utf-8")
    assert "import('/vendor/three-0.170.0.module.min.js')" in kit
    readme = (UI / "vendor" / "README.md").read_text(encoding="utf-8")
    served = client.get("/vendor/three-0.170.0.module.min.js")
    assert served.status_code == 200 and _sri(served.data)[len("sha384-"):] in readme
    seen.add("three-0.170.0.module.min.js")
    assert seen == set(VENDOR_FILES)


def test_scripts_import_nothing_from_other_hosts_except_pinned_pyodide():
    for f in SCRIPTS:
        for url in URL.findall(f.read_text(encoding="utf-8")):
            if url.startswith(("http://www.w3.org/", "https://www.w3.org/")):
                continue  # SVG namespace strings, not loads
            assert url.startswith(PYODIDE_CDN), f"{f.name} references {url}"


def test_vendor_route_serves_only_the_listed_files():
    client = app.test_client()
    for path in ("/vendor/README.md", "/vendor/model-viewer.LICENSE", "/vendor/..%2Fapp.js", "/vendor/other.js"):
        assert client.get(path).status_code == 404, path


def test_csp_allows_only_the_pinned_pyodide_path():
    csp = app.test_client().get("/").headers["Content-Security-Policy"]
    script_src = next(d for d in csp.split(";") if d.strip().startswith("script-src")).split()[1:]
    others = [s for s in script_src if s.startswith("http")]
    assert others == [PYODIDE_CDN]
    assert PYODIDE_CDN.endswith("/pyodide/v0.26.4/full/")  # a versioned path, never the whole CDN
    assert "'unsafe-eval'" not in script_src and "*" not in " ".join(script_src)


def test_browser_python_is_a_preview_and_never_grades():
    """Run-and-trace may run Python in a worker, but only the server grades: the preview must not submit or verify."""
    assert not (UI / "python-worker.js").exists()
    for f in SCRIPTS:
        text = f.read_text(encoding="utf-8").lower()
        if "pyodide" in text:
            assert f.name in ("pytrace-worker.js", "pyplay.js"), f.name
            assert "/api/practice/" not in text and "/api/gamification" not in text, f.name
