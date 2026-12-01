from __future__ import annotations

import json


class RunReports:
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
