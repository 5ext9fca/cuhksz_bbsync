from __future__ import annotations

import json
import sqlite3
from .common import Change, _add_seconds


class ScanStore:
    def record_issue(self, scan_id, course, dimension, error):
        self._conn.execute("INSERT OR REPLACE INTO scan_issue VALUES(?,?,?,?)",
                           (scan_id, course, dimension, error))

    def save_roster(self, courses):
        roster = [{"id": c.id, "code": c.course_id, "name": c.name} for c in courses]
        self._conn.execute("INSERT OR REPLACE INTO meta VALUES ('course_roster', ?)",
                           (json.dumps(roster, ensure_ascii=False),))

    def apply_dimension(self, changes, now, cid, dimension, scan_id):
        with self._transaction():
            inserted = sum(self._apply_change(change, now) for change in changes)
            self._conn.execute("INSERT OR REPLACE INTO browse_generation VALUES (?, ?, ?)",
                               (cid, dimension, scan_id))
            if not self.baseline_established(cid, dimension):
                self.establish_baseline(cid, dimension, now)
        return inserted

    def start_scan(self, now: str) -> int:
        cur = self._conn.execute(
            "INSERT INTO scan_run(started_at, status) VALUES(?, 'running')", (now,)
        )
        return cur.lastrowid

    def finish_scan(self, scan_id: int, status: str, now: str) -> None:
        self._conn.execute(
            "UPDATE scan_run SET finished_at=?, status=? WHERE id=?", (now, status, scan_id)
        )


    def last_scan_time(self) -> str | None:
        """最近一次成功或部分完成的扫描；失败尝试不代表数据已更新。"""
        row = self._conn.execute(
            "SELECT finished_at FROM scan_run WHERE finished_at IS NOT NULL "
            "AND status IN ('ok', 'partial', 'success') "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row["finished_at"] if row else None

    # ---------------- baseline (per course/dimension) ----------------
    def baseline_established(self, course_id: str, dimension: str) -> bool:
        return (
            self._conn.execute(
                "SELECT 1 FROM course_baseline WHERE course_id=? AND dimension=?",
                (course_id, dimension),
            ).fetchone()
            is not None
        )

    def establish_baseline(self, course_id: str, dimension: str, now: str) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO course_baseline(course_id, dimension, established_at) "
            "VALUES(?, ?, ?)",
            (course_id, dimension, now),
        )

    # ---------------- known set (含 archived，附录 C M6) ----------------
    def known_entities(self, course_id: str, kind: str) -> dict[str, sqlite3.Row]:
        rows = self._conn.execute(
            "SELECT * FROM seen_entity WHERE course_id=? AND kind=?", (course_id, kind)
        ).fetchall()
        return {r["entity_key"]: r for r in rows}

    def mark_archived(self, entity_key: str) -> None:
        self._conn.execute("UPDATE seen_entity SET archived=1 WHERE entity_key=?", (entity_key,))

    # ---------------- core: 单事务写 seen + 事件 ----------------
    def apply_change(self, change: Change, now: str) -> int:
        """单事务: upsert seen_entity + INSERT OR IGNORE 每个事件。返回新插入事件数。"""
        with self._transaction():
            return self._apply_change(change, now)

    def _apply_change(self, change, now):
        self._upsert_seen(change.seen, now)
        inserted = 0
        for ev in change.events:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO event"
                "(dedup_key, entity_key, event_type, state, title, detail, created_at) "
                "VALUES(?, ?, ?, 'PENDING_NOTIFY', ?, ?, ?)",
                (ev["dedup_key"], ev["entity_key"], ev["event_type"], ev["title"],
                 ev.get("detail"), now),
            )
            if cur.rowcount > 0:
                inserted += 1
        return inserted

    def _upsert_seen(self, seen: dict, now: str) -> None:
        params = {
            "entity_key": seen["entity_key"],
            "kind": seen["kind"],
            "course_id": seen["course_id"],
            "bb_id": seen["bb_id"],
            "due_utc": seen.get("due_utc"),
            "grade_status": seen.get("grade_status"),
            "grade_score": seen.get("grade_score"),
            "payload_json": json.dumps(seen["payload"], ensure_ascii=False),
            "scan_id": seen.get("scan_id"),
            "now": now,
        }
        self._conn.execute(
            """INSERT INTO seen_entity
                 (entity_key, kind, course_id, bb_id, due_utc, grade_status, grade_score,
                  payload_json, archived, first_seen_scan, last_seen_scan, created_at)
               VALUES
                 (:entity_key, :kind, :course_id, :bb_id, :due_utc, :grade_status, :grade_score,
                  :payload_json, 0, :scan_id, :scan_id, :now)
               ON CONFLICT(entity_key) DO UPDATE SET
                  due_utc=excluded.due_utc,
                  grade_status=excluded.grade_status,
                  grade_score=excluded.grade_score,
                  payload_json=excluded.payload_json,
                  archived=0,
                  last_seen_scan=excluded.last_seen_scan""",
            params,
        )

    # ---------------- 通知 outbox ----------------
    def claim_pending_events(self, now: str, limit: int = 50) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM event WHERE state='PENDING_NOTIFY' "
            "AND (next_retry_at IS NULL OR next_retry_at<=?) ORDER BY id LIMIT ?",
            (now, limit),
        ).fetchall()

    def mark_notified(self, event_id: int, now: str) -> None:
        self._conn.execute("UPDATE event SET state='NOTIFIED' WHERE id=?", (event_id,))

    def mark_failed(self, event_id: int, now: str, backoff_s: int = 300, max_attempts: int = 5) -> None:
        row = self._conn.execute(
            "SELECT notify_attempts FROM event WHERE id=?", (event_id,)
        ).fetchone()
        attempts = (row["notify_attempts"] if row else 0) + 1
        if attempts >= max_attempts:
            self._conn.execute(
                "UPDATE event SET state='FAILED_NOTIFY', notify_attempts=? WHERE id=?",
                (attempts, event_id),
            )
        else:
            self._conn.execute(
                "UPDATE event SET notify_attempts=?, next_retry_at=? WHERE id=?",
                (attempts, _add_seconds(now, backoff_s * attempts), event_id),
            )
