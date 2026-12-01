"""Observed Blackboard facts and the events derived from them."""

from dataclasses import dataclass, field

from .models import Announcement, Column, ColumnStatus, Content


@dataclass(frozen=True)
class Assignment:
    column: Column
    grade: ColumnStatus
    course_code: str | None = None

    @property
    def trackable(self):
        return (
            self.column.score_possible != 0
            and self.column.due_utc is not None
            and not self.grade.is_done
        )

    @property
    def pending(self):
        return (
            self.column.score_possible != 0
            and self.grade.status == "NeedsGrading"
            and not self.grade.is_graded
        )


@dataclass(frozen=True)
class ContentSnapshot:
    content: Content
    position: int


@dataclass(frozen=True)
class Event:
    kind: str
    variant: str | None = None


@dataclass(frozen=True)
class Change:
    key: str
    snapshot: Assignment | Announcement | ContentSnapshot
    events: list[Event] = field(default_factory=list)
