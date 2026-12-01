from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup

SCHEMA_VERSION = 7
_SCHEMA = Path(__file__).parent / "schema.sql"


def _announcement_text(body: str) -> str:
    if "<" not in body:
        return body
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(["p", "div", "li", "br", "h1", "h2", "h3"]):
        tag.insert_after("\n")
    return soup.get_text().strip()


def now_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_utc(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _add_seconds(iso: str, secs: int) -> str:
    return (parse_utc(iso) + timedelta(seconds=secs)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


@dataclass
class Change:
    """diff 的产物：一个实体的快照 + 0..n 个待发事件。整体单事务落库。"""

    seen: dict
    events: list[dict] = field(default_factory=list)


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        # isolation_level=None → 自动提交模式，便于显式 BEGIN IMMEDIATE 控制原子性
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self) -> None:
        # 所有建表为 CREATE IF NOT EXISTS，对新库与旧库均幂等（加表即迁移）。
        self._conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        cur = int(row["value"]) if row else 0
        if cur == 0:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
        elif cur < SCHEMA_VERSION:
            self._migrate(cur)
            self._conn.execute(
                "UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),)
            )

    def _migrate(self, from_version: int) -> None:
        if from_version < 7:
            with self._transaction():
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(download)")}
                for name in ("layout_root", "rule_directory"):
                    if name not in columns:
                        self._conn.execute(f"ALTER TABLE download ADD COLUMN {name} TEXT")

    def schema_version(self) -> int:
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return int(row["value"]) if row else 0

    def remember_origin(self, key, course_code, filename, ancestors):
        self._conn.execute("INSERT OR REPLACE INTO attachment_origin VALUES (?, ?, ?, ?)",
                           (key, course_code, filename, json.dumps(ancestors)))

    def local_attachments(self):
        return self._conn.execute("""
            SELECT d.*, o.course_code, o.filename, o.ancestors
            FROM download d LEFT JOIN attachment_origin o USING(att_key)
            WHERE d.status='done' ORDER BY d.course_id, d.att_key
        """).fetchall()

    def record_issue(self, scan_id, course, dimension, error):
        self._conn.execute("INSERT OR REPLACE INTO scan_issue VALUES(?,?,?,?)",
                           (scan_id, course, dimension, error))

    def online_report(self):
        row = self._conn.execute("SELECT value FROM meta WHERE key='online_report'").fetchone()
        report = json.loads(row[0]) if row else None
        latest = self._conn.execute("SELECT * FROM scan_run ORDER BY id DESC LIMIT 1").fetchone()
        if not report:
            if not latest:
                return None
            report = dict(kind="scan", state=latest["status"], started_at=latest["started_at"],
                          finished_at=latest["finished_at"], message="", previous_scan=latest["id"]-1)
        roster = {c["id"]: c["code"] for c in self.browse_roster()["items"]}
        dimensions = {(cid, dim): dict(course=code or cid, dimension=dim, updated=None)
                      for cid, code in roster.items() for dim in ("columns", "announcements", "contents")}
        for r in self._conn.execute("""
            SELECT g.course_id, g.dimension, s.finished_at, s.started_at
            FROM browse_generation g JOIN scan_run s ON s.id=g.scan_id
        """):
            cid, dim = r["course_id"], r["dimension"]
            dimensions[cid, dim] = dict(course=roster.get(cid) or cid, dimension=dim,
                                        updated=r["finished_at"] or r["started_at"])
        if latest and latest["id"] > report["previous_scan"]:
            for r in self._conn.execute("SELECT * FROM scan_issue WHERE scan_id=?", (latest["id"],)):
                cid, dim = r["course_id"], r["dimension"]
                item = dimensions.setdefault((cid, dim), dict(course=roster.get(cid) or cid,
                                                              dimension=dim, updated=None))
                item["error"] = r["error"]
        downloads = [dict(r) for r in self._conn.execute(
            "SELECT * FROM mirror_status WHERE attempt=? ORDER BY course_code",
            (report.get("attempt", 0),))]
        return dict(report, dimensions=list(dimensions.values()), downloads=downloads)

    def record_mirror_status(self, course, message, failed, now):
        row = self._conn.execute("SELECT value FROM meta WHERE key='online_report'").fetchone()
        if not row:
            return
        attempt = json.loads(row[0])["attempt"]
        self._conn.execute("""
            INSERT INTO mirror_status VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(course_id) DO UPDATE SET course_code=excluded.course_code,
            attempt=excluded.attempt, last_success=COALESCE(excluded.last_success, mirror_status.last_success),
            message=excluded.message, failed=excluded.failed
        """, (course.id, course.course_id or course.id, attempt, None if failed else now, message, failed))

    def begin_online(self, kind, now):
        previous = self._conn.execute("SELECT COALESCE(MAX(id),0) FROM scan_run").fetchone()[0]
        row = self._conn.execute("SELECT value FROM meta WHERE key='online_report'").fetchone()
        attempt = json.loads(row[0]).get("attempt", 0) + 1 if row else 1
        report = dict(kind=kind, attempt=attempt, started_at=now, finished_at=None, state="running",
                      previous_scan=previous, message="")
        self.save_online(report)
        return report

    def save_online(self, report):
        self._conn.execute("INSERT OR REPLACE INTO meta VALUES ('online_report', ?)",
                           (json.dumps(report, ensure_ascii=False),))

    def save_roster(self, courses):
        roster = [{"id": c.id, "code": c.course_id, "name": c.name} for c in courses]
        self._conn.execute("INSERT OR REPLACE INTO meta VALUES ('course_roster', ?)",
                           (json.dumps(roster, ensure_ascii=False),))

    def browse_roster(self):
        row = self._conn.execute("SELECT value FROM meta WHERE key='course_roster'").fetchone()
        if row:
            return {"items": json.loads(row[0]), "synced": True}
        legacy = self._conn.execute("SELECT DISTINCT course_id FROM seen_entity ORDER BY course_id")
        return {"items": [{"id": r[0], "name": r[0], "code": r[0]} for r in legacy], "synced": False}

    def apply_dimension(self, changes, now, cid, dimension, scan_id):
        with self._transaction():
            inserted = sum(self._apply_change(change, now) for change in changes)
            self._conn.execute("INSERT OR REPLACE INTO browse_generation VALUES (?, ?, ?)",
                               (cid, dimension, scan_id))
        return inserted

    def browse_items(self, view, course, parent, month):
        dimension, kind = {"contents": ("contents", "content"),
                           "announcements": ("announcements", "announcement"),
                           "schedule": ("columns", "column")}[view]
        roster = self.browse_roster()
        names = {c["id"]: c["name"] or c["code"] for c in roster["items"]}
        rows = self._conn.execute("""
            SELECT s.*, g.scan_id, o.manual_done FROM seen_entity s
            LEFT JOIN browse_generation g ON g.course_id=s.course_id AND g.dimension=?
            LEFT JOIN task_override o USING(entity_key)
            LEFT JOIN task_hidden h USING(entity_key)
            WHERE s.kind=? AND (?='' OR s.course_id=?)
              AND (g.scan_id IS NULL OR g.scan_id=s.last_seen_scan)
              AND (? !='schedule' OR (s.archived=0 AND h.entity_key IS NULL
                   AND strftime('%Y-%m', s.due_utc, '+8 hours')=?))
            """, (dimension, kind, course, course, view, month))
        items = []
        for r in rows:
            if r["course_id"] not in names:
                continue
            data = json.loads(r["payload_json"])
            if view == "contents" and (r["scan_id"] is None or (data.get("parent") or "") != parent):
                continue
            if view == "announcements":
                data["body"] = _announcement_text(data.get("body") or "")
            if view == "schedule":
                data.update(due=r["due_utc"], done=bool(r["manual_done"] or
                            r["grade_status"] in ("NeedsGrading", "Graded") or r["grade_score"] is not None))
            items.append(dict(data, id=r["bb_id"], course=names[r["course_id"]]))
        key = {"contents": "position", "announcements": "created", "schedule": "due"}[view]
        items.sort(key=lambda i: i[key], reverse=view == "announcements")
        return {"items": items}

    def close(self) -> None:
        self._conn.close()

    # ---------------- scan runs ----------------
    def start_scan(self, now: str) -> int:
        cur = self._conn.execute(
            "INSERT INTO scan_run(started_at, status) VALUES(?, 'running')", (now,)
        )
        return cur.lastrowid

    def finish_scan(self, scan_id: int, status: str, now: str) -> None:
        self._conn.execute(
            "UPDATE scan_run SET finished_at=?, status=? WHERE id=?", (now, status, scan_id)
        )

    # ---------------- 认证熔断(附录 C.3) ----------------
    def _auth_row(self) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM auth_state WHERE id=1").fetchone()
        if row is None:
            self._conn.execute("INSERT INTO auth_state(id, fail_count) VALUES(1, 0)")
            row = self._conn.execute("SELECT * FROM auth_state WHERE id=1").fetchone()
        return row

    def auth_circuit_open(self, now: str) -> bool:
        row = self._auth_row()
        until = row["circuit_open_until"]
        return until is not None and parse_utc(now) < parse_utc(until)

    def record_auth_failure(self, now: str, threshold: int = 3, open_seconds: int = 3600) -> bool:
        """记一次凭据失败；达阈值则开启熔断。返回是否已熔断。"""
        self._auth_row()
        self._conn.execute("UPDATE auth_state SET fail_count = fail_count + 1 WHERE id=1")
        row = self._auth_row()
        if row["fail_count"] >= threshold:
            self._conn.execute(
                "UPDATE auth_state SET circuit_open_until=? WHERE id=1",
                (_add_seconds(now, open_seconds),),
            )
            return True
        return False

    def reset_auth_failures(self) -> None:
        self._auth_row()
        self._conn.execute(
            "UPDATE auth_state SET fail_count=0, circuit_open_until=NULL WHERE id=1"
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

    @contextmanager
    def _transaction(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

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

    # ---------------- 任务清单 ----------------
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

    # ---------------- 下载登记（增量） ----------------
    def enqueue_download(self, course, filename):
        return self._conn.execute(
            "INSERT INTO download_queue(course,filename) VALUES(?,?)", (course, filename)
        ).lastrowid

    def update_transfer(self, item, written, total):
        self._conn.execute("UPDATE download_queue SET written=?,total=? WHERE id=?",
                           (written, total, item))

    def set_transfer_state(self, item, state, error=None):
        self._conn.execute("UPDATE download_queue SET state=?,error=? WHERE id=?",
                           (state, error, item))

    def interrupt_transfers(self):
        self._conn.execute("UPDATE download_queue SET state='interrupted' "
                           "WHERE state IN ('waiting','downloading','copying')")
        self.trim_transfers()

    def trim_transfers(self):
        self._conn.execute("DELETE FROM download_queue WHERE id IN (SELECT id FROM download_queue "
                           "WHERE state NOT IN ('waiting','downloading','copying') "
                           "ORDER BY id DESC LIMIT -1 OFFSET 20)")

    def download_queue(self):
        rows = self._conn.execute("SELECT * FROM download_queue ORDER BY "
                                  "CASE state WHEN 'downloading' THEN 0 WHEN 'copying' THEN 0 "
                                  "WHEN 'waiting' THEN 1 ELSE 2 END, "
                                  "CASE WHEN state='waiting' THEN id ELSE -id END")
        return [dict(row) for row in rows]

    def get_download(self, att_key: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM download WHERE att_key=?", (att_key,)
        ).fetchone()

    def path_owner(self, local_path: str) -> str | None:
        row = self._conn.execute(
            "SELECT att_key FROM download WHERE local_path=?", (local_path,)
        ).fetchone()
        return row["att_key"] if row else None

    def need_download(self, att_key: str, src_modified: str | None, size: int | None) -> bool:
        row = self.get_download(att_key)
        if row is None or row["status"] != "done":
            return True
        if src_modified and row["src_modified_utc"] != src_modified:
            return True
        return size is not None and row["size"] is not None and row["size"] != size

    def search_downloads(self, keyword: str) -> list[str]:
        like = f"%{keyword}%"
        rows = self._conn.execute(
            "SELECT local_path FROM download WHERE status='done' "
            "AND (local_path LIKE ? OR course_id LIKE ?) ORDER BY local_path",
            (like, like),
        ).fetchall()
        return [r["local_path"] for r in rows]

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

    def is_pending_archive_path(self, path):
        return self._conn.execute(
            "SELECT 1 FROM pending_archive WHERE source=? OR destination=? LIMIT 1", (path, path)
        ).fetchone() is not None

    def pending_archives(self, course_id, root=None):
        return self._conn.execute(
            "SELECT p.* FROM pending_archive p JOIN download d USING(att_key) "
            "WHERE d.course_id=? AND (? IS NULL OR p.root=?)", (course_id, root, root)
        ).fetchall()

    def finish_archive(self, key):
        self._conn.execute("DELETE FROM pending_archive WHERE att_key=?", (key,))

    def set_archive_destination(self, key, destination):
        self._conn.execute("UPDATE pending_archive SET destination=? WHERE att_key=?", (destination, key))

    def remember_layout(self, key, root, rule):
        self._conn.execute("UPDATE download SET layout_root=?, rule_directory=? WHERE att_key=?",
                           (root, rule, key))

    def record_download(
        self, att_key, course_id, local_path, src_modified, size, now, status="done", *,
        layout_root=None, rule_directory=None, archive=None, origin=None,
    ) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO download(att_key, course_id, local_path, src_modified_utc, size, "
                "status, updated_at, layout_root, rule_directory) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(att_key) DO UPDATE SET local_path=excluded.local_path, "
                "src_modified_utc=excluded.src_modified_utc, size=excluded.size, "
                "status=excluded.status, updated_at=excluded.updated_at, "
                "layout_root=excluded.layout_root, rule_directory=excluded.rule_directory",
                (att_key, course_id, local_path, src_modified, size, status, now, layout_root, rule_directory),
            )
            if origin is not None:
                self.remember_origin(att_key, *origin)
            if archive:
                self._conn.execute(
                    "INSERT INTO pending_archive(att_key, root, current_path, source, destination, identity) "
                    "VALUES(?, ?, ?, ?, ?, ?)", (att_key, layout_root, local_path, *archive),
                )
