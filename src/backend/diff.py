"""Compare a course's observed facts with its committed snapshots."""

from .facts import Assignment, Change, ContentSnapshot, Event
from .models import ColumnStatus

_FOLDER = "resource/x-bb-folder"


def col_entity_key(cid, colid):
    return f"col:{cid}:{colid}"


def ann_entity_key(cid, aid):
    return f"ann:{cid}:{aid}"


def diff_columns(known, columns, statuses, *, cid, suppress, course_code=None):
    changes = []
    for column in columns:
        key = col_entity_key(cid, column.id)
        fact = Assignment(column, statuses.get(column.id, ColumnStatus("None")), course_code)
        previous = known.get(key)
        events = []
        if not suppress:
            if previous is None:
                events.append(Event("new_assignment"))
            else:
                if previous.column.due_utc != column.due_utc:
                    events.append(Event("deadline_changed", column.due_utc))
                if fact.grade.is_graded and not previous.grade.is_graded:
                    events.append(Event("graded"))
        changes.append(Change(key, fact, events))
    return changes


def diff_announcements(known, announcements, *, cid, suppress):
    changes = []
    for announcement in announcements:
        key = ann_entity_key(cid, announcement.id)
        new = announcement.id and key not in known and not suppress
        changes.append(Change(key, announcement, [Event("new_announcement")] if new else []))
    return changes


def diff_contents(known, contents, *, cid, suppress):
    changes = []
    for position, content in enumerate(contents):
        key = f"content:{cid}:{content.id}"
        previous = known.get(key)
        events = []
        if not suppress and content.handler != _FOLDER:
            if previous is None:
                events.append(Event("new_material"))
            elif content.modified and previous.content.modified != content.modified:
                events.append(Event("material_updated", content.modified))
        changes.append(Change(key, ContentSnapshot(content, position), events))
    return changes
