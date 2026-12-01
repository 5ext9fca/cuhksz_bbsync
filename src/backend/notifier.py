"""通知投递。成功→NOTIFIED（同条目不再 claim，去重）；失败→有限退避重投，
满 max_attempts→FAILED_NOTIFY 终态（附录 C M3）。"""

from __future__ import annotations

import json
import subprocess
from typing import Protocol


class Notifier(Protocol):
    def send(self, title: str, message: str) -> None:  # 失败抛异常
        ...


class MacNotifier:
    def send(self, title: str, message: str) -> None:
        script = f"display notification {json.dumps(message)} with title {json.dumps(title)}"
        subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=10)


def deliver_pending(store, notifier: Notifier, now: str) -> int:
    sent = 0
    for ev in store.notifications.claim_pending_events(now):
        try:
            notifier.send(ev["title"], ev["detail"] or "")
            store.notifications.mark_notified(ev["id"], now)
            sent += 1
        except Exception:  # noqa: BLE001  失败→退避重投，不丢
            store.notifications.mark_failed(ev["id"], now, backoff_s=300)
    return sent


def event_text(event, fact):
    from .extract import announcement_is_important

    if event.kind == "new_announcement":
        important = announcement_is_important(fact.title + " " + (fact.body or ""))
        return ("📢[重要] " if important else "") + f"新公告: {fact.title}", (fact.body or "")[:140]
    if event.kind == "graded":
        score = fact.grade.score
        return f"已出分: {fact.column.name}", f"分数 {score}" if score is not None else "已批改"
    if event.kind in ("new_assignment", "deadline_changed"):
        title, label = (
            ("新作业", "截止") if event.kind == "new_assignment" else ("作业改期", "新截止")
        )
        due = fact.column.due_utc
        return f"{title}: {fact.column.name}", f"{label}(UTC) {due}" if due else "未设置截止日期"
    content = fact.content
    if event.kind == "material_updated":
        return f"课件更新: {content.title}", content.modified
    return f"新课件: {content.title}", content.handler or ""
