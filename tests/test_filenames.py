import sqlite3

from bbsync.filenames import apply_entry, clean_name, plan


def test_repair_resumes_preserving_local_content(tmp_path):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE download(att_key TEXT, local_path TEXT)")
    for name, local in [("slides", "download"), ("hw", "edited")]:
        source = tmp_path / f"{name}_123_1.pdf"
        source.write_text("download")
        (tmp_path / f"{name}.pdf").write_text(local)
        db.execute("INSERT INTO download VALUES (?,?)", (f"att:{name}:_123_1", str(source)))
    (tmp_path / "hw (2).pdf").write_text("other")
    changes, skipped = plan(db)
    assert not skipped
    assert clean_name(tmp_path / "2025_321_1.pdf", "att:_123_1") is None
    for entry in changes:
        apply_entry(db, entry)
        apply_entry(db, entry)
    assert (tmp_path / "hw (3).pdf").read_text() == "download"
    assert (tmp_path / "hw.pdf").read_text() == "edited"
    assert plan(db) == ([], [])


def test_repair_rechecks_pending_archive_before_replay(tmp_path):
    import pytest

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE download(att_key TEXT, local_path TEXT)")
    db.execute("CREATE TABLE pending_archive(att_key,current_path,source,destination)")
    source = tmp_path / "slides_123_1.pdf"
    source.write_bytes(b"slides")
    key = "att:slides:_123_1"
    db.execute("INSERT INTO download VALUES (?,?)", (key, str(source)))
    changes, _ = plan(db)
    db.execute(
        "INSERT INTO pending_archive VALUES (?,?,?,?)",
        (key, str(source), str(tmp_path / "old"), str(tmp_path / "archive")),
    )
    assert not plan(db)[0]
    with pytest.raises(ValueError, match="待办归档"):
        apply_entry(db, changes[0])
    assert source.read_bytes() == b"slides"
    db.execute("DELETE FROM pending_archive")
    apply_entry(db, changes[0])
    assert (tmp_path / "slides.pdf").read_bytes() == b"slides"
