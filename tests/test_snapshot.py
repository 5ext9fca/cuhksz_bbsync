import os
import zipfile

from bbsync.cli import main


def test_snapshot_roundtrip(tmp_path, monkeypatch):
    source = tmp_path / "src"
    (source / "courses").mkdir(parents=True)
    data = b'# comment\nroot = "~/Course"\n'
    (source / "courses/A.toml").write_bytes(data)
    archive = str(tmp_path / "backup.zip")
    monkeypatch.setenv("BBSYNC_HOME", str(source))
    assert main(["config", "export", archive]) == 0
    target = tmp_path / "target"
    (target / "courses").mkdir(parents=True)
    extra = target / "courses/B.toml"
    extra.write_bytes(b"# original")
    monkeypatch.setenv("BBSYNC_HOME", str(target))
    cmd = ["config", "import", archive]
    assert main(cmd) == main(cmd) == 0
    assert (target / "courses/A.toml").read_bytes() == data
    assert extra.read_bytes() == b"# original"
    assert not (target / "config.toml").exists()


def test_snapshot_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    archive = tmp_path / "snap.zip"
    original = tmp_path / "config.toml"
    original.write_bytes(b"# old")
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("manifest.json", '{"version":1}')
        out.writestr("config.toml", "# new")
        out.writestr("courses/A.toml", "")
    replace = os.replace

    def fail(src, dst):
        if dst.name == "A.toml":
            raise OSError("injected")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", fail)
    assert main(["config", "import", str(archive), "--yes"]) == 1
    assert original.read_bytes() == b"# old"
    assert not (tmp_path / "courses/A.toml").exists()


def test_invalid_archive_preserves_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    archive = tmp_path / "snap.zip"
    config = tmp_path / "config.toml"
    config.write_bytes(b"# old")
    command = ["config", "import", str(archive), "--yes"]
    archive.write_bytes(b"invalid")
    assert main(command) == 1
    for version, name, content in [
        (2, "courses/A.toml", ""),
        (1, "../outside", ""),
        (1, "courses/A.toml", "rules = 1"),
    ]:
        with zipfile.ZipFile(archive, "w") as out:
            out.writestr("manifest.json", '{"version":%d}' % version)
            out.writestr("config.toml", "# new")
            out.writestr(name, content)
        assert main(command) == 1
        assert config.read_bytes() == b"# old"


def test_export_and_import_confirmation(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    archive = tmp_path / "snapshot.zip"
    export = ["config", "export", str(archive)]
    assert main(export) == 1
    assert not archive.exists()
    config = tmp_path / "config.toml"
    config.write_bytes(b"# first")
    assert main(export) == 0
    config.write_bytes(b"# second")
    assert main(export) == 1
    restore = ["config", "import", str(archive)]
    assert main(restore) == 1
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert main(restore) == 1
    assert config.read_bytes() == b"# second"
    assert main(restore + ["--yes"]) == 0
    assert config.read_bytes() == b"# first"


def test_snapshot_and_local_config_report_the_same_invalid_field(tmp_path):
    import pytest

    from bbsync.config import load_config
    from bbsync.snapshot import stage

    config = tmp_path / "config.toml"
    config.write_text('[scan]\nexclude="MAT"')
    with pytest.raises(ValueError, match=r"scan\.exclude") as local:
        load_config(config)
    archive = tmp_path / "invalid.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("manifest.json", '{"version":1}')
        out.writestr("config.toml", config.read_bytes())
    with zipfile.ZipFile(archive) as source, pytest.raises(ValueError) as imported:
        stage(source, tmp_path / "stage")
    assert str(local.value) in str(imported.value)
