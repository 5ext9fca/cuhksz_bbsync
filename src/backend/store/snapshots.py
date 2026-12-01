"""SQLite payload codec for the three scan dimensions."""

import json

from ..facts import Assignment, ContentSnapshot
from ..models import Announcement, Column, ColumnStatus, Content


def decode(row):
    p = json.loads(row["payload_json"])
    ident = row["bb_id"]
    if row["kind"] == "column":
        return Assignment(
            Column(
                ident,
                p.get("name", ident),
                row["due_utc"],
                p.get("content_id"),
                p.get("score_possible"),
            ),
            ColumnStatus(row["grade_status"] or "None", row["grade_score"]),
            p.get("course_code"),
        )
    if row["kind"] == "announcement":
        return Announcement(ident, p["title"], p["created"], p.get("body", ""))
    return ContentSnapshot(
        Content(
            ident,
            p["title"],
            p["handler"],
            p["folder"],
            modified=p["modified"],
            parent_id=p["parent"],
        ),
        p["position"],
    )


def encode(fact):
    if isinstance(fact, Assignment):
        col = fact.column
        payload = dict(
            name=col.name,
            content_id=col.content_id,
            score_possible=col.score_possible,
            course_code=fact.course_code,
        )
        return "column", col.id, col.due_utc, fact.grade.status, fact.grade.score, payload
    if isinstance(fact, Announcement):
        return (
            "announcement",
            fact.id,
            None,
            None,
            None,
            dict(title=fact.title, created=fact.created, body=fact.body or ""),
        )
    c = fact.content
    payload = dict(
        title=c.title,
        handler=c.handler,
        modified=c.modified,
        parent=c.parent_id,
        folder=c.has_children or c.handler == "resource/x-bb-folder",
        position=fact.position,
    )
    return "content", c.id, None, None, None, payload
