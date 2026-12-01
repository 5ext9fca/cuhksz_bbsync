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
