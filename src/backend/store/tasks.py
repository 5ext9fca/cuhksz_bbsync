from __future__ import annotations

import json
from datetime import UTC, datetime
from .common import _add_seconds, parse_utc


class TaskStore:
    def actionable_tasks(self) -> list[dict]:
        """可手动跟踪的作业：带 due、未归档、且**未被系统判定为已完成(出分/已交)**的列。
        其完成状态由手动勾选(task_override.manual_done)控制，故可来回切换。
        每项含 done(bool, =手动已完成)。按截止升序。"""
        rows = self._conn.execute(
            "SELECT * FROM seen_entity WHERE kind='column' AND archived=0 "
            "AND due_utc IS NOT NULL ORDER BY due_utc ASC"
        ).fetchall()
        hidden = self._hidden_keys()
        out: list[dict] = []
        for r in rows:
            if r["entity_key"] in hidden:
                continue  # 用户已删除(隐藏)
            payload = json.loads(r["payload_json"])
            if payload.get("score_possible") == 0:
                continue  # 0 分占位列(如 Course Schedule Dates)非真作业
            auto_done = (r["grade_status"] in ("NeedsGrading", "Graded")) or (
                r["grade_score"] is not None
            )
            if auto_done:
                continue  # 系统已知完成(出分/已交)，无需手动管理
            ov = self._conn.execute(
                "SELECT manual_done FROM task_override WHERE entity_key=?", (r["entity_key"],)
            ).fetchone()
            out.append(
                {
                    "entity_key": r["entity_key"],
                    "course_id": r["course_id"],
                    "course": payload.get("course_code") or r["course_id"],  # 人类可读课程代码
                    "content_id": payload.get("content_id"),  # 深链到具体作业页
                    "name": payload.get("name"),
                    "due_utc": r["due_utc"],
                    "done": bool(ov and ov["manual_done"]),
                }
            )
        return out

    def outstanding_tasks(self) -> list[dict]:
        """未完成作业(供 scan 摘要)：actionable 中未手动完成的。"""
        return [t for t in self.actionable_tasks() if not t["done"]]

    def archive_overdue(self, now: str, weeks: int) -> int:
        """归档逾期超过 weeks 周且未完成的作业(减少清单杂乱)。归档行仍留在 diff 已知集，
        不影响去重(M6)，仅从 actionable/outstanding 隐藏。返回归档数。"""
        if weeks <= 0:
            return 0
        cutoff = _add_seconds(now, -weeks * 7 * 86400)
        rows = self._conn.execute(
            "SELECT entity_key, grade_status, grade_score FROM seen_entity "
            "WHERE kind='column' AND archived=0 AND due_utc IS NOT NULL AND due_utc < ?",
            (cutoff,),
        ).fetchall()
        n = 0
        for r in rows:
            auto_done = (r["grade_status"] in ("NeedsGrading", "Graded")) or (
                r["grade_score"] is not None
            )
            ov = self._conn.execute(
                "SELECT manual_done FROM task_override WHERE entity_key=?", (r["entity_key"],)
            ).fetchone()
            if auto_done or (ov and ov["manual_done"]):
                continue  # 已完成的不必归档(不算杂乱)
            self._conn.execute(
                "UPDATE seen_entity SET archived=1 WHERE entity_key=?", (r["entity_key"],)
            )
            n += 1
        return n

    def mark_manual_done(self, entity_key: str, done: bool, now: str) -> None:
        self._conn.execute(
            "INSERT INTO task_override(entity_key, manual_done, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(entity_key) DO UPDATE SET manual_done=excluded.manual_done, "
            "updated_at=excluded.updated_at",
            (entity_key, 1 if done else 0, now),
        )

    # ---------------- 删除/恢复（隐藏，回收站） ----------------
    def _hidden_keys(self) -> set:
        return {
            r["entity_key"]
            for r in self._conn.execute("SELECT entity_key FROM task_hidden").fetchall()
        }

    def set_hidden(self, entity_key: str, hidden: bool, now: str) -> None:
        if hidden:
            self._conn.execute(
                "INSERT OR IGNORE INTO task_hidden(entity_key, updated_at) VALUES(?, ?)",
                (entity_key, now),
            )
        else:
            self._conn.execute("DELETE FROM task_hidden WHERE entity_key=?", (entity_key,))

    def hidden_tasks(self) -> list[dict]:
        """已删除(隐藏)的作业，供回收站展示/恢复。按删除时间倒序。"""
        rows = self._conn.execute(
            "SELECT s.entity_key, s.course_id, s.due_utc, s.payload_json, h.updated_at "
            "FROM task_hidden h JOIN seen_entity s ON s.entity_key = h.entity_key "
            "WHERE s.kind='column' ORDER BY h.updated_at DESC"
        ).fetchall()
        out: list[dict] = []
        for r in rows:
            p = json.loads(r["payload_json"])
            out.append(
                {
                    "entity_key": r["entity_key"],
                    "course_id": r["course_id"],
                    "course": p.get("course_code") or r["course_id"],
                    "content_id": p.get("content_id"),
                    "name": p.get("name"),
                    "due_utc": r["due_utc"],
                }
            )
        return out


    def grading_backlog(self, now: str, days: int = 14) -> list[dict]:
        """已交但久未出分(确实无分数 且截止已过 days 天)的作业，可催老师。
        排除已带分数(BB 的 NeedsGrading 不可靠)与 0 分占位列。"""
        cutoff = _add_seconds(now, -days * 86400)
        rows = self._conn.execute(
            "SELECT entity_key, payload_json, due_utc FROM seen_entity "
            "WHERE kind='column' AND archived=0 AND grade_status='NeedsGrading' "
            "AND grade_score IS NULL AND due_utc IS NOT NULL AND due_utc < ?",
            (cutoff,),
        ).fetchall()
        out: list[dict] = []
        for r in rows:
            p = json.loads(r["payload_json"])
            if p.get("score_possible") == 0:
                continue  # 0 分占位列非真作业
            out.append({"entity_key": r["entity_key"], "name": p.get("name"), "due_utc": r["due_utc"]})
        return out

    def submitted_ungraded(self) -> list[dict]:
        """已提交但**确实未出分**的作业，按截止升序。每项含 waited_days(交后等待天数)。
        注意 BB 的 status 不可靠：NeedsGrading 却带分数即已批改 → 必须 grade_score 为空;
        0 分占位列(如 Course Schedule Dates)非真作业 → 排除。"""
        rows = self._conn.execute(
            "SELECT * FROM seen_entity WHERE kind='column' AND archived=0 "
            "AND grade_status='NeedsGrading' AND grade_score IS NULL ORDER BY due_utc ASC"
        ).fetchall()
        hidden = self._hidden_keys()
        now_dt = datetime.now(UTC)
        out: list[dict] = []
        for r in rows:
            if r["entity_key"] in hidden:
                continue
            payload = json.loads(r["payload_json"])
            if payload.get("score_possible") == 0:
                continue  # 0 分占位列非真作业
            waited = None
            if r["due_utc"]:
                waited = max(0, int((now_dt - parse_utc(r["due_utc"])).total_seconds() // 86400))
            out.append(
                {
                    "entity_key": r["entity_key"],
                    "course_id": r["course_id"],
                    "course": payload.get("course_code") or r["course_id"],
                    "content_id": payload.get("content_id"),
                    "name": payload.get("name"),
                    "due_utc": r["due_utc"],
                    "waited_days": waited,
                }
            )
        return out
