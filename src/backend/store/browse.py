from __future__ import annotations

import json
from ..models import ColumnStatus
from bs4 import BeautifulSoup


def _announcement_text(body: str) -> str:
    if "<" not in body:
        return body
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(["p", "div", "li", "br", "h1", "h2", "h3"]):
        tag.insert_after("\n")
    return soup.get_text().strip()


class BrowseQueries:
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

    def browse_roster(self):
        row = self._conn.execute("SELECT value FROM meta WHERE key='course_roster'").fetchone()
        if row:
            return {"items": json.loads(row[0]), "synced": True}
        legacy = self._conn.execute("SELECT DISTINCT course_id FROM seen_entity ORDER BY course_id")
        return {"items": [{"id": r[0], "name": r[0], "code": r[0]} for r in legacy], "synced": False}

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
                            ColumnStatus(r["grade_status"] or "None", r["grade_score"]).is_done))
            items.append(dict(data, id=r["bb_id"], course=names[r["course_id"]]))
        key = {"contents": "position", "announcements": "created", "schedule": "due"}[view]
        items.sort(key=lambda i: i[key], reverse=view == "announcements")
        return {"items": items}
