from __future__ import annotations

from datetime import UTC, datetime, timedelta


def now_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse_utc(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _add_seconds(iso: str, secs: int) -> str:
    return (parse_utc(iso) + timedelta(seconds=secs)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
