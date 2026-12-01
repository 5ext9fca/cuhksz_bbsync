from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta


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
