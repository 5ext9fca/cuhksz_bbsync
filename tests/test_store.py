from pathlib import Path

from bbsync.store import Store, now_utc, parse_utc


def test_memory_store_schema_version():
    s = Store(":memory:")
    assert s.schema_version() == 8
    s.close()


def test_file_store_persists_and_no_rebuild(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    s.scans.establish_baseline("_c1", "columns", now_utc())
    s.close()
    s2 = Store(db)
    assert s2.schema_version() == 8
    assert s2.scans.baseline_established("_c1", "columns") is True
    s2.close()


def test_wal_mode(tmp_path):
    s = Store(tmp_path / "state.db")
    mode = s._conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"
    s.close()


def test_parse_utc_handles_zulu():
    dt = parse_utc("2026-06-30T15:59:00.000Z")
    assert dt.year == 2026 and dt.tzinfo is not None


def test_migration_from_v6_preserves_legacy_attachment(tmp_path):
    import sqlite3

    from bbsync.course_layout import CourseLayout
    from bbsync.downloader import mirror
    from bbsync.models import Attachment, Content, Course

    root = tmp_path / "course"
    root.mkdir()
    source = root / "slides.pdf"
    source.write_bytes(b"x")
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO meta VALUES ('schema_version', '6');
            CREATE TABLE download(att_key TEXT PRIMARY KEY, course_id TEXT, local_path TEXT,
                src_modified_utc TEXT, size INTEGER, status TEXT, updated_at TEXT);
        """)
        db.execute(
            "INSERT INTO download VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("att:course:doc:slides", "course", str(source), "m", 1, "done", "now"),
        )
    store = Store(path)
    assert store.schema_version() == 8
    assert store.attachments.get_download("att:course:doc:slides")["layout_root"] is None
    assert store.attachments.search_downloads("slides") == [str(source)]

    class Client:
        def walk_contents(self, cid):
            return [([], Content("doc", "Slides", "document", modified="m"))]

        def list_attachments(self, cid, content):
            return [Attachment("slides", "slides.pdf")]

    course = Course("course", "CS", "CS", None, "Student", "Yes", "Classic")
    from bbsync.course_layout import ContainsRule

    layout = CourseLayout(root, [ContainsRule("slides", Path("lectures"))])
    result = mirror(Client(), store, course, tmp_path, now=now_utc(), layout=layout)
    assert (result.copied, result.archived, result.failed) == (1, 1, 0)
    assert store.attachments.search_downloads("slides") == [str(root / "lectures/slides.pdf")]
    assert (root / "archive/slides.pdf").read_bytes() == b"x"
    assert store.attachments.pending_archives("course") == []
    store.close()


def test_archive_registration_failure_preserves_previous_download(tmp_path):
    import sqlite3
    from contextlib import closing

    import pytest

    with closing(Store(tmp_path / "state.db")) as store:
        store.attachments.record_download("key", "course", "old", "m1", 1, "t")
        store._conn.execute("""
            CREATE TRIGGER reject_archive AFTER INSERT ON pending_archive
            BEGIN SELECT RAISE(ABORT, 'archive failure'); END
        """)
        with pytest.raises(sqlite3.IntegrityError, match="archive failure"):
            store.attachments.record_download(
                "key",
                "course",
                "new",
                "m2",
                2,
                "t",
                layout_root="/root",
                origin=("CS", "slides", []),
                archive=("old", "archived", "id"),
            )
        assert store.attachments.get_download("key")["local_path"] == "old"
        assert store.attachments.local_attachments()[0]["filename"] is None
        assert store.attachments.pending_archives("course") == []
