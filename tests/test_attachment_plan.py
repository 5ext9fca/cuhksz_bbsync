from bbsync.files.plan import AttachmentSource, RegisteredFile, plan


def test_unregistered_attachment_uses_remote_folder(tmp_path):
    source = AttachmentSource("att:c:i:a", "notes.pdf", tmp_path / "lectures")
    placement = plan(source, RegisteredFile(None, None), tmp_path, None)
    assert placement.directory == source.folder
    assert placement.relocate is False
