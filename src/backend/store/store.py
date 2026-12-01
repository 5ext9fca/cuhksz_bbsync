from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .attachments import AttachmentStore
from .browse import BrowseQueries
from .common import _add_seconds, parse_utc
from .reports import RunReports
from .scans import NotificationStore, ScanStore
from .tasks import TaskStore

SCHEMA_VERSION = 8
_SCHEMA = Path(__file__).parent / "schema.sql"


class Store(BrowseQueries, TaskStore, RunReports, AttachmentStore):
    def __init__(self, path: str | Path = ":memory:"):
        # isolation_level=None → 自动提交模式，便于显式 BEGIN IMMEDIATE 控制原子性
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self.scans = ScanStore(self._conn, self._transaction)
        self.notifications = NotificationStore(self._conn)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def __getattr__(self, name):
        # Existing Python clients can still access the original repository methods.
        if name.startswith("_") or "scans" not in self.__dict__:
            raise AttributeError(name)
        for repository in (self.scans, self.notifications):
            if hasattr(type(repository), name):
                return getattr(repository, name)
        raise AttributeError(name)

    @classmethod
    def preview(cls, path):
        """Migrate an in-memory snapshot so preview never writes the profile."""
        from contextlib import closing

        snapshot = cls()
        try:
            with closing(
                sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)
            ) as source:
                source.backup(snapshot._conn)
            snapshot._init_schema()
        except BaseException:
            snapshot.close()
            raise
        return snapshot

    def _init_schema(self) -> None:
        # 所有建表为 CREATE IF NOT EXISTS，对新库与旧库均幂等（加表即迁移）。
        self._conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        cur = int(row["value"]) if row else 0
        if cur == 0:
            self._conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
        elif cur < SCHEMA_VERSION:
            self._migrate(cur)
            self._conn.execute(
                "UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),)
            )

    def _migrate(self, from_version: int) -> None:
        if from_version < 7:
            with self._transaction():
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(download)")}
                for name in ("layout_root", "rule_directory"):
                    if name not in columns:
                        self._conn.execute(f"ALTER TABLE download ADD COLUMN {name} TEXT")

    def schema_version(self) -> int:
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return int(row["value"]) if row else 0

    def close(self) -> None:
        self._conn.close()

    def _auth_row(self) -> sqlite3.Row:
        row = self._conn.execute("SELECT * FROM auth_state WHERE id=1").fetchone()
        if row is None:
            self._conn.execute("INSERT OR IGNORE INTO auth_state(id, fail_count) VALUES(1, 0)")
            row = self._conn.execute("SELECT * FROM auth_state WHERE id=1").fetchone()
        return row

    def auth_circuit_open(self, now: str) -> bool:
        row = self._auth_row()
        until = row["circuit_open_until"]
        return until is not None and parse_utc(now) < parse_utc(until)

    def record_auth_failure(self, now: str, threshold: int = 3, open_seconds: int = 3600) -> bool:
        """记一次凭据失败；达阈值则开启熔断。返回是否已熔断。"""
        with self._transaction():
            self._auth_row()
            self._conn.execute("UPDATE auth_state SET fail_count = fail_count + 1 WHERE id=1")
            row = self._auth_row()
            if row["fail_count"] >= threshold:
                self._conn.execute(
                    "UPDATE auth_state SET circuit_open_until=? WHERE id=1",
                    (_add_seconds(now, open_seconds),),
                )
                return True
            return False

    def reset_auth_failures(self) -> None:
        self._auth_row()
        self._conn.execute("UPDATE auth_state SET fail_count=0, circuit_open_until=NULL WHERE id=1")

    @contextmanager
    def _transaction(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
