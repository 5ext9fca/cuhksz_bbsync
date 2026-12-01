from bbsync.store import Store, now_utc, parse_utc


def test_memory_store_schema_version():
    s = Store(":memory:")
    assert s.schema_version() == 7
    s.close()


def test_file_store_persists_and_no_rebuild(tmp_path):
    db = tmp_path / "state.db"
    s = Store(db)
    s.establish_baseline("_c1", "columns", now_utc())
    s.close()
    s2 = Store(db)
    assert s2.schema_version() == 7
    assert s2.baseline_established("_c1", "columns") is True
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

    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO meta VALUES ('schema_version', '6');
            CREATE TABLE download(att_key TEXT PRIMARY KEY, course_id TEXT, local_path TEXT,
                src_modified_utc TEXT, size INTEGER, status TEXT, updated_at TEXT);
            INSERT INTO download VALUES ('key','course','slides.pdf','m',1,'done','now');
        """)
    store = Store(path)
    assert store.schema_version() == 7
    assert store.get_download("key")["layout_root"] is None
    assert store.search_downloads("slides") == ["slides.pdf"]
    assert store.pending_archives("course", "/course") == []
    store.close()
