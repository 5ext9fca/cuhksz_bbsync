import json
import re
import threading
import urllib.request
from urllib.error import HTTPError

import pytest

from bbsync.dashboard.server import DashboardState, serve
from bbsync.diff import diff_columns
from bbsync.models import Column, ColumnStatus
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"


def _seed_db(db):
    s = Store(db)
    s.scans.establish_baseline("_c", "columns", NOW)
    for ch in diff_columns(
        {},
        [Column("_h1", "HW1", "2026-07-10T15:59:00.000Z")],
        {"_h1": ColumnStatus("None")},
        cid="_c",
        suppress=False,
    ):
        s.scans.apply_change(ch, NOW, "_c", 1)
    s.close()


def test_dashboard_http_get_and_toggle(tmp_path):
    db = tmp_path / "state.db"
    _seed_db(db)
    state = DashboardState(store_factory=lambda: Store(db), now_fn=lambda: NOW)
    httpd, port = serve(state, port=0)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    try:
        base = f"http://127.0.0.1:{port}"
        d = json.loads(urllib.request.urlopen(base + "/api/tasks", timeout=5).read())
        assert len(d["tasks"]) == 1 and d["tasks"][0]["done"] is False
        ek = d["tasks"][0]["entity_key"]
        assert "online_report" not in d and "scan" not in d
        for endpoint, payload, status in (
            ("done", b"{", 400),
            ("done", b"[]", 400),
            ("hide", b"{}", 400),
            ("done", json.dumps({"entity_key": ek, "done": "false"}).encode(), 400),
            ("hide", b'{"entity_key":"unknown","hidden":true}', 404),
        ):
            with pytest.raises(HTTPError) as error:
                urllib.request.urlopen(base + "/api/" + endpoint, data=payload, timeout=5)
            assert error.value.code == status

        req = urllib.request.Request(
            base + "/api/done",
            data=json.dumps({"entity_key": ek, "done": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=5)

        d2 = json.loads(urllib.request.urlopen(base + "/api/tasks", timeout=5).read())
        assert d2["tasks"][0]["done"] is True  # 勾选已回写

        def get(path):
            with urllib.request.urlopen(base + path, timeout=5) as response:
                return json.load(response)

        assert get("/api/courses")["items"][0]["id"] == "_c"
        assert get("/api/runs/latest") is None
        assert get("/api/scan")["state"] == "idle"
        assert get("/api/schedule?month=2026-07&course=_c")["items"][0]["done"]
        assert not get("/api/schedule?month=2026-06")["items"]
        assert get("/api/contents?course=_c") == get("/api/announcements") == {"items": []}

        html = urllib.request.urlopen(base + "/", timeout=5).read().decode()
        assert "bbsync" in html
        assets = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
        assert {path.rsplit(".", 1)[1] for path in assets} == {"css", "js"}
        for path in assets:
            with urllib.request.urlopen(base + path, timeout=5) as response:
                mime = "text/css" if path.endswith(".css") else "text/javascript"
                assert response.headers.get_content_type() == mime
                assert response.read()
    finally:
        httpd.shutdown()
