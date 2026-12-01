"""本地任务清单网页：仅绑 127.0.0.1。GET / 页面；/api/tasks 数据；/api/done 勾选回写；
/api/scan 触发后台扫描。核心逻辑在 DashboardState(可单测)，HTTP 处理是薄壳。
页面与静态资源由 bbsync.frontend 提供。"""

from __future__ import annotations

from dataclasses import asdict

from .. import recovery
from .scan_job import finished_scan, running_scan, scan_status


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
