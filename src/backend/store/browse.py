from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup

from .snapshots import decode


def _announcement_text(body: str) -> str:
    if "<" not in body:
        return body
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(["p", "div", "li", "br", "h1", "h2", "h3"]):
        tag.insert_after("\n")
    return soup.get_text().strip()


@dataclass(frozen=True)
class CalendarItem:
    id: str
    course: str
    name: str
    due: str
    done: bool
    content_id: str | None
    score_possible: float | None
    course_code: str | None


@dataclass(frozen=True)
class AnnouncementItem:
    id: str
    course: str
    title: str
    created: str
    body: str


@dataclass(frozen=True)
class DirectoryItem:
    id: str
    course: str
    title: str
    handler: str | None
    modified: str | None
    parent: str | None
    folder: bool
    position: int


class BrowseQueries:
    def __init__(self, connection):
        self._conn = connection

    def browse_roster(self):
        row = self._conn.execute("SELECT value FROM meta WHERE key='latest_scope'").fetchone()
        if row:
            items = self._conn.execute(
                "SELECT d.* FROM course_directory d JOIN scan_scope s "
                "ON s.course_id=d.id WHERE scan_id=? ORDER BY s.rowid",
                (row[0],),
            )
            return {"items": [dict(r) for r in items], "synced": True}
        legacy = self._conn.execute("SELECT DISTINCT course_id FROM seen_entity ORDER BY course_id")
        return {
            "items": [{"id": r[0], "name": r[0], "code": r[0]} for r in legacy],
            "synced": False,
        }

    def browse_items(self, view, course, parent, month):
        dimension, kind = {
            "contents": ("contents", "content"),
            "announcements": ("announcements", "announcement"),
            "schedule": ("columns", "column"),
        }[view]
        roster = self.browse_roster()
        names = {c["id"]: c["name"] or c["code"] for c in roster["items"]}
        rows = self._conn.execute(
            """
            SELECT s.*, g.scan_id, o.manual_done FROM seen_entity s
            LEFT JOIN browse_generation g ON g.course_id=s.course_id AND g.dimension=?
            LEFT JOIN task_override o USING(entity_key)
            LEFT JOIN task_hidden h USING(entity_key)
            WHERE s.kind=? AND (?='' OR s.course_id=?)
              AND (g.scan_id IS NULL OR g.scan_id=s.last_seen_scan)
              AND (? !='schedule' OR (s.archived=0 AND h.entity_key IS NULL
                   AND strftime('%Y-%m', s.due_utc, '+8 hours')=?))
            """,
            (dimension, kind, course, course, view, month),
        )
        items = []
        for r in rows:
            if r["course_id"] not in names:
                continue
            fact = decode(r)
            label = names[r["course_id"]]
            if view == "contents":
                content = fact.content
                if r["scan_id"] is None or (content.parent_id or "") != parent:
                    continue
                items.append(
                    DirectoryItem(
                        content.id,
                        label,
                        content.title,
                        content.handler,
                        content.modified,
                        content.parent_id,
                        content.has_children,
                        fact.position,
                    )
                )
            elif view == "announcements":
                items.append(
                    AnnouncementItem(
                        fact.id, label, fact.title, fact.created, _announcement_text(fact.body)
                    )
                )
            else:
                col = fact.column
                items.append(
                    CalendarItem(
                        col.id,
                        label,
                        col.name,
                        col.due_utc,
                        bool(r["manual_done"] or fact.grade.is_done),
                        col.content_id,
                        col.score_possible,
                        fact.course_code,
                    )
                )
        key = {"contents": "position", "announcements": "created", "schedule": "due"}[view]
        items.sort(key=lambda item: getattr(item, key), reverse=view == "announcements")
        return items
