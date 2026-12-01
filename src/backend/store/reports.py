from __future__ import annotations

import json


class RunReports:
    def __init__(self, connection, transaction):
        self._conn = connection
        self._transaction = transaction

    def record_mirror_status(self, run_id, course, result, message, now):
        success = now
        if result.failed:
            success = self._conn.execute(
                "SELECT MAX(last_success) FROM course_mirror WHERE course_id=?", (course.id,)
            ).fetchone()[0]
        self._conn.execute(
            "INSERT INTO course_mirror VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                course.id,
                course.course_id,
                result.downloaded,
                result.copied,
                result.archived,
                result.skipped,
                result.failed,
                json.dumps(result.errors),
                message,
                success,
            ),
        )

    def interrupt_runs(self, now):
        with self._transaction():
            self._conn.execute(
                "UPDATE scan_run SET status='interrupted', finished_at=? WHERE status='running'",
                (now,),
            )
            self._conn.execute(
                "UPDATE online_run SET state='interrupted', finished_at=? WHERE state='running'",
                (now,),
            )

    def begin_online(self, kind, now):
        self._conn.execute(
            "INSERT INTO online_run(kind,state,started_at) VALUES (?,'running',?)", (kind, now)
        )
        return self.online_record()

    def save_online(self, report):
        self._conn.execute(
            "UPDATE online_run SET state=:state, message=:message, "
            "finished_at=:finished_at WHERE run_id=:run_id",
            report,
        )

    def online_record(self):
        row = self._conn.execute("SELECT * FROM online_run ORDER BY run_id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def online_report(self):
        report = self.online_record()
        if not report:
            return None
        latest = self._conn.execute(
            "SELECT scan_id FROM run_scan WHERE run_id=?", (report["run_id"],)
        ).fetchone()
        roster = {
            r["id"]: r["name"] or r["code"]
            for r in self._conn.execute(
                "SELECT d.* FROM course_directory d JOIN scan_scope s ON d.id=s.course_id "
                "WHERE s.scan_id=?",
                (latest["scan_id"] if latest else None,),
            )
        }
        dimensions = {
            (cid, dim): dict(course_id=cid, course=code or cid, dimension=dim, updated=None)
            for cid, code in roster.items()
            for dim in ("columns", "announcements", "contents")
        }
        for r in self._conn.execute("""
            SELECT g.course_id, g.dimension, s.finished_at, s.started_at
            FROM browse_generation g JOIN scan_run s ON s.id=g.scan_id
        """):
            cid, dim = r["course_id"], r["dimension"]
            if cid not in roster:
                continue
            dimensions[cid, dim] = dict(
                course_id=cid,
                course=roster.get(cid) or cid,
                dimension=dim,
                updated=r["finished_at"] or r["started_at"],
            )
        if latest:
            for r in self._conn.execute(
                "SELECT * FROM scan_issue WHERE scan_id=?", (latest["scan_id"],)
            ):
                cid, dim = r["course_id"], r["dimension"]
                item = dimensions.setdefault(
                    (cid, dim),
                    dict(course_id=cid, course=roster.get(cid) or cid, dimension=dim, updated=None),
                )
                item["error"] = r["error"]
        downloads = [
            dict(r)
            for r in self._conn.execute(
                "SELECT * FROM course_mirror WHERE run_id=? ORDER BY course_code,course_id",
                (report["run_id"],),
            )
        ]
        for row in downloads:
            row["errors"] = json.loads(row["errors"])
        return dict(report, dimensions=list(dimensions.values()), downloads=downloads)
