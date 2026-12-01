from bbsync.files.plan import AttachmentSource, RegisteredFile, plan


def test_unregistered_attachment_uses_remote_folder(tmp_path):
    source = AttachmentSource("att:c:i:a", "notes.pdf", tmp_path / "lectures")
    placement = plan(source, RegisteredFile(None, None), tmp_path, None)
    assert placement.directory == source.folder
    assert placement.relocate is False


def test_retry_after_publication_preserves_unrelated_file(tmp_path, monkeypatch):
    from bbsync.downloader import MirrorResult
    from bbsync.files.execute import Transfer, execute
    from bbsync.store import Store
    import pytest

    store = Store(tmp_path / "state.db")
    existing = tmp_path / "slides.pdf"
    existing.write_bytes(b"personal")
    transfer = Transfer("key", "course", existing.name, "m", None, tmp_path, tmp_path,
                        str(tmp_path), None, None)
    def download(path):
        path.write_bytes(b"remote")
    def interrupt(*args, **kwargs):
        raise OSError("registration interrupted")
    with monkeypatch.context() as patch:
        patch.setattr(store, "record_download", interrupt)
        with pytest.raises(OSError):
            execute(store, transfer, "now", MirrorResult(), download)
    execute(store, transfer, "now", MirrorResult(), download)
    reused = tmp_path / "slides (2).pdf"
    assert store.search_downloads("slides") == [str(reused)]
    assert reused.read_bytes() == b"remote"
    assert existing.read_bytes() == b"personal"
    assert len(list(tmp_path.glob("*.pdf"))) == 2
    store.close()
