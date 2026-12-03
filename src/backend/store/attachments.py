from __future__ import annotations

import json
import sqlite3
from pathlib import Path

ACTIVE_TRANSFERS = ("waiting", "downloading", "copying")
_ACTIVE_SQL = "(" + ",".join("?" for _ in ACTIVE_TRANSFERS) + ")"


class AttachmentStore:
    def __init__(self, connection, transaction):
        self._conn = connection
        self._transaction = transaction

    def remember_origin(self, key, course_code, filename, ancestors):
        self._conn.execute(
            "INSERT OR REPLACE INTO attachment_origin VALUES (?, ?, ?, ?)",
            (key, course_code, filename, json.dumps(ancestors)),
        )

    def local_attachments(self):
        return self._conn.execute("""
            SELECT d.*, o.course_code, o.filename, o.ancestors
            FROM download d LEFT JOIN attachment_origin o USING(att_key)
            WHERE d.status='done' ORDER BY d.course_id, d.att_key
        """).fetchall()

    def enqueue_download(self, course, filename):
        return self._conn.execute(
            "INSERT INTO download_queue(course,filename) VALUES(?,?)", (course, filename)
        ).lastrowid

    def update_transfer(self, item, written, total):
        self._conn.execute(
            "UPDATE download_queue SET written=?,total=? WHERE id=? AND state IN ('downloading','copying')",
            (written, total, item),
        )

    def start_transfer(self, item, copied):
        self._conn.execute(
            "UPDATE download_queue SET state=? WHERE id=? AND state='waiting'",
            ("copying" if copied else "downloading", item),
        )

    def fail_transfer(self, item, error):
        self._conn.execute(
            f"UPDATE download_queue SET state='failed',error=? WHERE id=? AND state IN {_ACTIVE_SQL}",
            (error, item, *ACTIVE_TRANSFERS),
        )

    def complete_transfer(self, item, size, copied):
        self._conn.execute(
            "UPDATE download_queue SET written=?,total=?,state=?,error=NULL WHERE id=? AND state=?",
            (
                size,
                size,
                "copied" if copied else "done",
                item,
                "copying" if copied else "downloading",
            ),
        )

    def interrupt_transfers(self):
        self._conn.execute(
            f"UPDATE download_queue SET state='interrupted' WHERE state IN {_ACTIVE_SQL}",
            ACTIVE_TRANSFERS,
        )
        self.trim_transfers()

    def trim_transfers(self):
        self._conn.execute(
            "DELETE FROM download_queue WHERE id IN (SELECT id FROM download_queue "
            f"WHERE state NOT IN {_ACTIVE_SQL} "
            "ORDER BY id DESC LIMIT -1 OFFSET 20)",
            ACTIVE_TRANSFERS,
        )

    def download_queue(self):
        rows = self._conn.execute(
            "SELECT * FROM download_queue ORDER BY "
            "CASE state WHEN 'downloading' THEN 0 WHEN 'copying' THEN 0 "
            "WHEN 'waiting' THEN 1 ELSE 2 END, "
            "CASE WHEN state='waiting' THEN id ELSE -id END"
        )
        return [dict(row) for row in rows]

    def get_download(self, att_key: str) -> sqlite3.Row | None:
        return self._conn.execute("SELECT * FROM download WHERE att_key=?", (att_key,)).fetchone()

    def path_owner(self, local_path: str) -> str | None:
        row = self._conn.execute(
            "SELECT att_key FROM download WHERE local_path=?", (local_path,)
        ).fetchone()
        return row["att_key"] if row else None

    def need_download(self, att_key: str, src_modified: str | None, size: int | None) -> bool:
        row = self.get_download(att_key)
        if row is None or row["status"] != "done":
            return True
        if src_modified and row["src_modified_utc"] != src_modified:
            return True
        return size is not None and row["size"] is not None and row["size"] != size

    def search_downloads(self, keyword: str) -> list[str]:
        like = f"%{keyword}%"
        rows = self._conn.execute(
            "SELECT local_path FROM download WHERE status='done' "
            "AND (local_path LIKE ? OR course_id LIKE ?) ORDER BY local_path",
            (like, like),
        ).fetchall()
        return [r["local_path"] for r in rows]

    def is_pending_archive_path(self, path):
        return (
            self._conn.execute(
                "SELECT 1 FROM pending_archive WHERE source=? OR destination=? LIMIT 1",
                (path, path),
            ).fetchone()
            is not None
        )

    def pending_archives(self, course_id, root=None):
        return self._conn.execute(
            "SELECT p.* FROM pending_archive p JOIN download d USING(att_key) "
            "WHERE d.course_id=? AND (? IS NULL OR p.root=?)",
            (course_id, root, root),
        ).fetchall()

    def finish_archive(self, key):
        self._conn.execute("DELETE FROM pending_archive WHERE att_key=?", (key,))

    def set_archive_destination(self, key, destination):
        self._conn.execute(
            "UPDATE pending_archive SET destination=? WHERE att_key=?", (destination, key)
        )

    def remember_layout(self, key, root, rule):
        self._conn.execute(
            "UPDATE download SET layout_root=?, rule_directory=?, discovered_for=NULL WHERE att_key=?",
            (root, rule, key),
        )

    def record_download(
        self,
        att_key,
        course_id,
        local_path,
        src_modified,
        size,
        now,
        status="done",
        *,
        layout_root=None,
        rule_directory=None,
        discovered_for=None,
        archive=None,
        archive_root=None,
        origin=None,
    ) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO download(att_key, course_id, local_path, src_modified_utc, size, "
                "status, updated_at, layout_root, rule_directory, discovered_for) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(att_key) DO UPDATE SET local_path=excluded.local_path, "
                "src_modified_utc=excluded.src_modified_utc, size=excluded.size, "
                "status=excluded.status, updated_at=excluded.updated_at, "
                "layout_root=excluded.layout_root, rule_directory=excluded.rule_directory, "
                "discovered_for=excluded.discovered_for",
                (
                    att_key,
                    course_id,
                    local_path,
                    src_modified,
                    size,
                    status,
                    now,
                    layout_root,
                    rule_directory,
                    discovered_for,
                ),
            )
            if origin is not None:
                self.remember_origin(att_key, *origin)
            if archive:
                self._conn.execute(
                    "INSERT INTO pending_archive(att_key, root, current_path, source, destination, identity) "
                    "VALUES(?, ?, ?, ?, ?, ?)",
                    (att_key, archive_root or layout_root, local_path, *archive),
                )


class AttachmentPaths:
    def __init__(self, connection):
        self._conn = connection

    def tracked_paths(self):
        return self._conn.execute(
            "SELECT att_key, local_path FROM download ORDER BY att_key"
        ).fetchall()

    def archive_reservations(self):
        if not self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_archive'"
        ).fetchone():
            return set(), set()
        keys, paths = set(), set()
        for key, current, source, destination in self._conn.execute(
            "SELECT att_key,current_path,source,destination FROM pending_archive"
        ):
            keys.add(key)
            paths.update(map(Path, (current, source, destination)))
        return keys, paths

    def verify_mapping(self, key, old, new):
        if self._conn.execute(
            "SELECT 1 FROM download WHERE local_path IN (?, ?) AND att_key IS NOT ?",
            (str(old), str(new), key),
        ).fetchone():
            raise ValueError(f"映射已变化：{old}")
        if key:
            row = self._conn.execute(
                "SELECT local_path FROM download WHERE att_key=?", (key,)
            ).fetchone()
            if not row or row[0] not in (str(old), str(new)):
                raise ValueError(f"映射已变化：{old}")

    def update_mapping(self, key, new):
        with self._conn:
            self._conn.execute("UPDATE download SET local_path=? WHERE att_key=?", (str(new), key))
