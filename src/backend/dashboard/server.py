"""本地任务清单网页：仅绑 127.0.0.1。GET / 页面；/api/tasks 数据；/api/done 勾选回写；
/api/scan 触发后台扫描。核心逻辑在 DashboardState(可单测)，HTTP 处理是薄壳。
页面与静态资源由 bbsync.frontend 提供。"""

from __future__ import annotations

import json
import socket
import uuid
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit

from .. import recovery
from .scan_job import finished_scan, running_scan, scan_status

FRONTEND = files("bbsync.frontend")
STATIC_DIR = FRONTEND / "static"
STATIC_TYPES = {"css": "text/css", "js": "text/javascript"}
ASSETS = {
    f"/static/{path.name}": (path.read_bytes(), STATIC_TYPES[path.name.rsplit(".", 1)[-1]])
    for path in STATIC_DIR.iterdir()
    if path.is_file() and path.name.endswith((".js", ".css"))
}
INDEX_HTML = (FRONTEND / "index.html").read_text(encoding="utf-8")


class DashboardState:
    def __init__(self, store_factory, now_fn, scan_trigger=None, scan_job=None, paths=None):
        self._paths = paths
        self._sf = store_factory
        self._now = now_fn
        self._scan = scan_trigger
        self._scan_job = scan_job
        self._scan_state = scan_status()

    def browse(self, view, query):
        store = self._sf()
        try:
            if view == "courses":
                return store.browse.browse_roster()
            items = store.browse.browse_items(
                view, *(query.get(k, [""])[0] for k in ("course", "parent", "month"))
            )
            return {"items": [asdict(item) for item in items]}
        finally:
            store.close()

    def downloads_payload(self):
        store = self._sf()
        try:
            return {"items": recovery.download_queue(store, self._paths)}
        finally:
            store.close()

    def online_report(self, store):
        return recovery.online_report(store, self._paths)

    def latest_run(self):
        store = self._sf()
        try:
            return self.online_report(store)
        finally:
            store.close()

    def tasks_payload(self) -> dict:
        from ..summary import format_session_summary

        store = self._sf()
        try:
            tasks = store.tasks.actionable_tasks()
            last = store.scans.last_scan_time()
            now = self._now()
            return {
                "tasks": tasks,
                "pending": store.tasks.submitted_ungraded(),  # 已提交待批改
                "hidden": store.tasks.hidden_tasks(),  # 已删除(回收站)
                "last_scan": last,
                "summary": format_session_summary(
                    [task for task in tasks if not task["done"]],
                    last,
                    len(store.tasks.grading_backlog(now)),
                    now,
                ),
            }
        finally:
            store.close()

    def set_done(self, entity_key: str, done: bool) -> dict:
        store = self._sf()
        try:
            if not store.tasks.task_exists(entity_key):
                raise KeyError(entity_key)
            store.tasks.mark_manual_done(entity_key, done, self._now())
            return {"ok": True}
        finally:
            store.close()

    def set_hidden(self, entity_key: str, hidden: bool) -> dict:
        store = self._sf()
        try:
            if not store.tasks.task_exists(entity_key):
                raise KeyError(entity_key)
            store.tasks.set_hidden(entity_key, hidden, self._now())
            return {"ok": True}
        finally:
            store.close()

    def trigger_scan(self) -> dict:
        if self._scan_job is not None:
            status = self._scan_job.start()
        elif self._scan is not None:
            # Retain synchronous callbacks for embedded dashboards and fixtures.
            self._scan_state = running_scan(self._now(), "正在扫描。")
            try:
                self._scan()
                state, message = "succeeded", "扫描完成，清单已更新。"
            except Exception:  # noqa: BLE001
                state, message = "failed", "扫描失败，请检查登录与网络。"
            self._scan_state = finished_scan(self._scan_state, state, self._now(), message)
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
            self._send(
                code,
                json.dumps(obj, ensure_ascii=False).encode(),
                "application/json; charset=utf-8",
            )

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
            elif self.path == "/api/runs/latest":
                self._json(state.latest_run())
            elif self.path == "/api/scan":
                self._json(state.scan_status())
            elif self.path == "/api/tasks":
                self._json(state.tasks_payload())
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path in ("/api/done", "/api/hide"):
                field = "done" if self.path == "/api/done" else "hidden"
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    if length <= 0:
                        raise ValueError
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict) or type(body.get(field)) is not bool:
                        raise ValueError
                    key = body.get("entity_key")
                    if not isinstance(key, str) or not key:
                        raise ValueError
                except (ValueError, UnicodeError):
                    self._json({"error": "无效的任务参数"}, 400)
                    return
                write = state.set_done if field == "done" else state.set_hidden
                try:
                    self._json(write(key, body[field]))
                except KeyError:
                    self._json({"error": "任务不存在"}, 404)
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
        unpublish = None
        instance_id = uuid.uuid4().hex

        def service_actions(self):
            # Runs even when the browser is closed, enforcing the scan timeout.
            state.scan_status()

        def server_close(self):
            try:
                state.close()
            finally:
                super().server_close()
                if self.unpublish:
                    self.unpublish()

    actual = find_port(port, host) if port else 0
    httpd = DashboardServer((host, actual), make_handler(state))
    return httpd, httpd.server_address[1]
