"""开工待办摘要：用于清单页横幅。
纯函数，便于测试。"""

from __future__ import annotations

from datetime import timedelta

from .store import parse_utc


def build_session_summary(store, now: str, *, top_n: int = 5, stale_hours: int = 12) -> str:
    return format_session_summary(
        store.tasks.outstanding_tasks(),
        store.scans.last_scan_time(),
        len(store.tasks.grading_backlog(now)),
        now,
        top_n=top_n,
        stale_hours=stale_hours,
    )


def format_session_summary(tasks, last, backlog_count, now, *, top_n=5, stale_hours=12) -> str:
    now_dt = parse_utc(now)
    lines: list[str] = []

    if not tasks:
        lines.append("📚 bbsync：当前没有未完成作业 ✓")
    else:
        lines.append(f"📚 bbsync：你有 {len(tasks)} 项未完成作业，最近截止：")
        for t in tasks[:top_n]:
            due = parse_utc(t["due_utc"])
            local = due + timedelta(hours=8)
            dh = (due - now_dt).total_seconds() / 3600
            if dh < 0:
                tag = "已逾期"
            elif dh <= 48:
                tag = f"剩{int(dh)}h"
            else:
                tag = "充裕"
            course = t.get("course") or t["course_id"]
            lines.append(f"  • {t['name']}（{course}）{local.strftime('%m-%d %H:%M')} [{tag}]")

    if last is None:
        lines.append("（尚未扫描过，运行 bbsync scan 开始监控）")
    else:
        gap_h = (now_dt - parse_utc(last)).total_seconds() / 3600
        soon = [
            t for t in tasks if 0 <= (parse_utc(t["due_utc"]) - now_dt).total_seconds() / 3600 <= 72
        ]
        if gap_h > stale_hours and soon:
            lines.append(
                f"⚠ 距上次扫描已约 {int(gap_h)} 小时，且有临近截止——建议 bbsync scan 刷新。"
            )

    if backlog_count:
        lines.append(f"⏳ {backlog_count} 项已交作业逾 2 周未出分（可催老师）")
    return "\n".join(lines)
