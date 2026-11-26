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
