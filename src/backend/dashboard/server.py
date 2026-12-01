"""本地任务清单网页：仅绑 127.0.0.1。GET / 页面；/api/tasks 数据；/api/done 勾选回写；
/api/scan 触发后台扫描。核心逻辑在 DashboardState(可单测)，HTTP 处理是薄壳。
页面与静态资源由 bbsync.frontend 提供。"""
from __future__ import annotations

import json
import socket
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

FRONTEND = files("bbsync.frontend")
STATIC_DIR = FRONTEND / "static"
STATIC_TYPES = {"css": "text/css", "js": "text/javascript"}
ASSETS = {
    f"/static/{path.name}": (path.read_bytes(), STATIC_TYPES[path.name.rsplit(".", 1)[-1]])
    for path in STATIC_DIR.iterdir() if path.is_file() and path.name.endswith((".js", ".css"))
}
INDEX_HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")


class DashboardState:
    def __init__(self, store_factory, now_fn, scan_trigger=None, scan_job=None, paths=None):
        self._paths = paths
        self._sf = store_factory
        self._now = now_fn
        self._scan = scan_trigger
        self._scan_job = scan_job
        self._scan_state = {
            "id": None, "state": "idle", "started_at": None,
            "finished_at": None, "message": "",
        }

    def browse(self, view, query):
        store = self._sf()
        try:
            if view == "courses":
                return store.browse_roster()
            return store.browse_items(view, *(query.get(k, [""])[0]
                                              for k in ("course", "parent", "month")))
        finally:
            store.close()

    def downloads_payload(self):
        from ..locking import Busy, lock

        store = self._sf()
        try:
            items = store.download_queue()
            if self._paths and any(row["state"] in ("waiting", "copying", "downloading")
                                   for row in items):
                try:
                    with lock(self._paths, "work"):
                        store.interrupt_transfers()
                        items = store.download_queue()
                except Busy:
                    pass
            return {"items": items}
        finally:
            store.close()

    def online_report(self, store):
        from ..locking import Busy, lock

        report = store.online_report()
        if self._paths and report and report["state"] == "running":
            try:
                with lock(self._paths, "work"):
                    report = store.online_report()
                    if report and report["state"] == "running":
                        report["state"] = "interrupted"
                        store.save_online({k: v for k, v in report.items() if k not in ("dimensions", "downloads")})
            except Busy:
                pass
        return report

    def tasks_payload(self) -> dict:
        from ..summary import format_session_summary

        scan_status = self.scan_status()
        store = self._sf()
        try:
            tasks = store.actionable_tasks()
            last = store.last_scan_time()
            now = self._now()
            return {
                "tasks": tasks,
                "pending": store.submitted_ungraded(),  # 已提交待批改
                "hidden": store.hidden_tasks(),          # 已删除(回收站)
                "last_scan": last,
                "online_report": self.online_report(store),
                "summary": format_session_summary(
                    [task for task in tasks if not task["done"]], last, len(store.grading_backlog(now)), now,
                ),
                "scan": scan_status,
            }
        finally:
            store.close()

    def set_done(self, entity_key: str, done: bool) -> dict:
        store = self._sf()
        try:
            store.mark_manual_done(entity_key, done, self._now())
            return {"ok": True}
        finally:
            store.close()

    def set_hidden(self, entity_key: str, hidden: bool) -> dict:
        store = self._sf()
        try:
            store.set_hidden(entity_key, hidden, self._now())
            return {"ok": True}
        finally:
            store.close()

    def trigger_scan(self) -> dict:
        if self._scan_job is not None:
            status = self._scan_job.start()
        elif self._scan is not None:
            # Retain synchronous callbacks for embedded dashboards and fixtures.
            self._scan_state = {
                "id": uuid.uuid4().hex, "state": "running", "started_at": self._now(),
                "finished_at": None, "message": "正在扫描。",
            }
            try:
                self._scan()
                self._scan_state.update(state="succeeded", message="扫描完成，清单已更新。")
            except Exception:  # noqa: BLE001
                self._scan_state.update(state="failed", message="扫描失败，请检查登录与网络。")
            self._scan_state["finished_at"] = self._now()
            status = dict(self._scan_state)
        else:
            self._scan_state.update(state="failed", message="扫描功能未配置，请重新启动看板。")
            status = dict(self._scan_state)
        return {"ok": status["state"] != "failed", "scan": status}

    def scan_status(self) -> dict:
        return self._scan_job.snapshot() if self._scan_job is not None else dict(self._scan_state)

    def close(self) -> None:
        if self._scan_job is not None:
            self._scan_job.close()


def make_handler(state: DashboardState):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path in ("/api/courses", "/api/contents", "/api/announcements", "/api/schedule"):
                self._json(state.browse(url.path.split("/")[-1], parse_qs(url.query)))
            elif self.path == "/" or self.path.startswith("/index"):
                self._send(200, INDEX_HTML.encode(), "text/html; charset=utf-8")
            elif url.path in ASSETS:
                body, content_type = ASSETS[url.path]
                self._send(200, body, f"{content_type}; charset=utf-8")
            elif self.path == "/api/instance":
                self._json(self.server.instance_id)
            elif self.path == "/api/downloads":
                self._json(state.downloads_payload())
            elif self.path == "/api/tasks":
                self._json(state.tasks_payload())
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except ValueError:
                body = {}
            if self.path == "/api/done":
                self._json(state.set_done(body.get("entity_key"), bool(body.get("done"))))
            elif self.path == "/api/hide":
                self._json(state.set_hidden(body.get("entity_key"), bool(body.get("hidden"))))
            elif self.path == "/api/scan":
                self._json(state.trigger_scan())
            else:
                self._send(404, b"not found", "text/plain")

        def log_message(self, *a):  # 静默
            return

    return Handler


def find_port(preferred: int, host: str = "127.0.0.1") -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    return 0  # 交给系统分配


def serve(state: DashboardState, host: str = "127.0.0.1", port: int = 8765):
    class DashboardServer(ThreadingHTTPServer):
        instance_id = uuid.uuid4().hex

        def service_actions(self):
            # Runs even when the browser is closed, enforcing the scan timeout.
            state.scan_status()

        def server_close(self):
            try:
                state.close()
            finally:
                super().server_close()

    actual = find_port(port, host) if port else 0
    httpd = DashboardServer((host, actual), make_handler(state))
    return httpd, httpd.server_address[1]
