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

    def online_record(self):
        row = self._conn.execute("SELECT value FROM meta WHERE key='online_report'").fetchone()
        report = json.loads(row[0]) if row else None
        if not report:
            latest = self._conn.execute("SELECT * FROM scan_run ORDER BY id DESC LIMIT 1").fetchone()
            if not latest:
                return None
            report = dict(kind="scan", state=latest["status"], started_at=latest["started_at"],
                          finished_at=latest["finished_at"], message="", previous_scan=latest["id"]-1)
        return report

    def online_report(self):
        report = self.online_record()
        if not report:
            return None
        latest = self._conn.execute("SELECT * FROM scan_run ORDER BY id DESC LIMIT 1").fetchone()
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
