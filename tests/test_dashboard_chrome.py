"""Exercise dashboard request ordering and controls in a desktop browser."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_desktop_scan_lifecycle(tmp_path):
    chrome = (
        os.environ.get("BBSYNC_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
    )
    if not chrome:
        chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    if not Path(chrome).is_file():
        if os.environ.get("BBSYNC_REQUIRE_BROWSER"):
            pytest.fail("Chrome is required for desktop acceptance")
        pytest.skip("Chrome or Chromium is required")
    frontend = Path(__file__).resolve().parents[1] / "src/frontend"
    html = (frontend / "index.html").read_text()
    for path in (frontend / "static").glob("*.js"):
        html = html.replace(
            f'<script src="/static/{path.name}"></script>',
            "<script>" + path.read_text() + "</script>",
        )
    scenario = (Path(__file__).parent / "fixtures/desktop-scan.js").read_text()
    setup, exercise = scenario.split("// Exercise the loaded application.")
    html = html.replace("<head>", "<head><script>" + setup + "</script>")
    html = html.replace("</body>", "<script>" + exercise + "</script></body>")
    page = tmp_path / "dashboard.html"
    page.write_text(html)
    result = subprocess.run(
        [
            chrome,
            "--headless",
            "--disable-gpu",
            "--no-first-run",
            "--disable-background-networking",
            f"--user-data-dir={tmp_path / 'chrome'}",
            "--virtual-time-budget=1000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        timeout=40,
        check=True,
    )
    assert '<output id="result">passed</output>' in result.stdout, result.stdout.split("<output")[
        -1
    ][:400]
