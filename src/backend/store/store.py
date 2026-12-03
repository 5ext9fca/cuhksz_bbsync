from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .attachments import AttachmentStore
from .auth import AuthStore
from .browse import BrowseQueries
from .reports import RunReports
from .scans import NotificationStore, ScanStore
from .tasks import TaskStore

SCHEMA_VERSION = 9
_SCHEMA = Path(__file__).parent / "schema.sql"


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        # isolation_level=None → 自动提交模式，便于显式 BEGIN IMMEDIATE 控制原子性
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self.tasks = TaskStore(self._conn)
        self.browse = BrowseQueries(self._conn)
        self.reports = RunReports(self._conn, self._transaction)
        self.attachments = AttachmentStore(self._conn, self._transaction)
        self.auth = AuthStore(self._conn, self._transaction)
        self.scans = ScanStore(self._conn, self._transaction)
        self.notifications = NotificationStore(self._conn)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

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
        if from_version < 9:
            with self._transaction():
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(download)")}
                for name in ("layout_root", "rule_directory", "discovered_for"):
                    if name not in columns:
                        self._conn.execute(f"ALTER TABLE download ADD COLUMN {name} TEXT")

    def schema_version(self) -> int:
        row = self._conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        return int(row["value"]) if row else 0

    def close(self) -> None:
        self._conn.close()

    @contextmanager
    def _transaction(self):
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
