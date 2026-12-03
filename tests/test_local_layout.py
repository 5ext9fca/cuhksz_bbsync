from contextlib import closing
from types import SimpleNamespace

import pytest

from bbsync import cli, sync
from bbsync.config import AppPaths
from bbsync.downloader import mirror
from bbsync.locking import lock
from bbsync.store import Store


def test_local_layout_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    monkeypatch.setattr(
        "bbsync.cli_account._authed", lambda: (_ for _ in ()).throw(AssertionError("offline"))
    )
    root = tmp_path / "material"
    (tmp_path / "config.toml").write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    root.mkdir(exist_ok=True)
    config = root / "rules.toml"
    config.write_text(
        "course_id = 'CS'\n[[rules]]\nfilename_contains=['unused', 'Lab1']\ndirectory='labs/1'\n"
    )
    db = tmp_path / "state-v2.db"
    for index in (1, 2):
        old = root / str(index) / "Lab1.pdf"
        old.parent.mkdir(parents=True)
        old.write_bytes(bytes([index]))
        with closing(Store(db)) as store:
            store.attachments.record_download(
                str(index), "_c", str(old), "m1", 1, "t", layout_root=str(root)
            )
            store.attachments.remember_origin(str(index), "CS", old.name, [str(index)])
    assert cli.main(["files", "preview"]) == 0
    preview = capsys.readouterr().out
    assert not (root / "labs").exists()
    assert "规则 1" in preview and "Lab1 (2).pdf" in preview
    assert cli.main(["files", "apply"]) == 0
    assert capsys.readouterr().out.replace("执行：", "预览：") == preview
    assert (root / "labs/1/Lab1 (2).pdf").read_bytes() == bytes([2])
    assert (root / "archive/2/Lab1.pdf").read_bytes() == bytes([2])
    assert cli.main(["files", "apply", "CS"]) == 0
    assert "已就位 2" in capsys.readouterr().out
    with closing(Store(db)) as store:
        assert not store.attachments.need_download("1", "m1", 1)
        assert store.attachments.need_download("1", "m2", 1)
        assert store.reports.online_report() is None
    config.unlink()
    (tmp_path / "config.toml").write_text(f"[download]\ndest='{tmp_path}/new'")
    assert cli.main(["files", "apply", "CS"]) == 0
    assert (tmp_path / "new/CS/2/Lab1.pdf").is_file()
    assert (root / "labs/1/Lab1 (2).pdf").is_file()
    with lock(AppPaths(tmp_path), "work"):
        assert cli.main(["files", "apply"]) == 1


def test_apply_finishes_previously_discovered_attachment(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    root = tmp_path / "CS"
    old = root / "other" / "Lab1.pdf"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"annotated")
    target = root / "labs/Lab1.pdf"
    (tmp_path / "config.toml").write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    root.mkdir(exist_ok=True)
    (root / "rules.toml").write_text(
        "course_id='CS'\n[[rules]]\nfilename_contains='Lab'\ndirectory='labs'\n"
    )
    db = tmp_path / "state-v2.db"
    with closing(Store(db)) as store:
        store.attachments.record_download(
            "key",
            "CS",
            str(old),
            "m",
            9,
            "t",
            layout_root=str(root),
            rule_directory="labs",
            discovered_for=str(target.parent),
            origin=("CS", old.name, ["Content"]),
        )
    assert cli.main(["files", "preview", "CS"]) == 0
    assert old.exists() and not target.exists()
    assert cli.main(["files", "apply", "CS"]) == 0
    assert not old.exists()
    assert target.read_bytes() == (root / "archive/other/Lab1.pdf").read_bytes() == b"annotated"
    with closing(Store(db)) as store:
        row = store.attachments.get_download("key")
        assert row["local_path"] == str(target)
        assert row["discovered_for"] is None


def test_missing_and_legacy_are_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    root = tmp_path / "CS"
    (tmp_path / "config.toml").write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    root.mkdir(exist_ok=True)
    (root / "rules.toml").write_text(
        "course_id='CS'\n[[rules]]\nfilename_contains='lab'\ndirectory='labs'"
    )
    old = tmp_path / "lab.pdf"
    old.touch()
    with closing(Store(tmp_path / "state-v2.db")) as store:
        for source in (old, tmp_path / "missing"):
            store.attachments.record_download(source.name, "CS", str(source), "m", 0, "t")
    assert cli.main(["files", "apply"]) == 1
    output = capsys.readouterr().out
    assert "缺少原始附件信息" in output and "本地源文件缺失" in output
    assert old.exists()


@pytest.mark.parametrize("online", [False, True])
def test_resume_interrupted_archive(tmp_path, monkeypatch, online):

    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    root = tmp_path / "files"
    (tmp_path / "config.toml").write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    root.mkdir(exist_ok=True)
    (root / "rules.toml").write_text(
        "course_id='CS'\n[[rules]]\nfilename_contains='lab'\ndirectory='labs'\n"
    )
    old = root / "lab.pdf"
    old.write_bytes(b"original")
    with closing(Store(tmp_path / "state-v2.db")) as store:
        store.attachments.record_download(
            "key", "cid", str(old), "remote", 8, "t", layout_root=str(root)
        )
        store.attachments.remember_origin("key", "CS", old.name, [])

    def interrupted(*_):
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("bbsync.files.execute.finish_archive", interrupted)
        assert cli.main(["files", "apply"]) == 3
    assert old.exists()
    new_root = tmp_path / "new"
    new_root.mkdir()
    (root / "rules.toml").unlink()
    (new_root / "rules.toml").write_text("course_id='CS'")
    if online:
        with closing(Store(tmp_path / "state-v2.db")) as store:
            result = mirror(
                None,
                store,
                SimpleNamespace(id="cid", course_id="CS"),
                new_root,
                now="later",
                contents=[],
            )
            assert result.archived == 1 and result.failed == 0
    else:
        assert cli.main(["files", "apply"]) == 0
        assert (new_root / "lab.pdf").read_bytes() == b"original"
    assert not old.exists()
    assert (root / "labs/lab.pdf").read_bytes() == (root / "archive/lab.pdf").read_bytes()


def test_persisted_online_failure_and_interrupted_run(tmp_path, monkeypatch):
    from bbsync.dashboard.server import DashboardState

    paths = AppPaths(tmp_path)
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))

    def unavailable():
        raise RuntimeError("登录失败")

    monkeypatch.setattr(sync, "load_credentials", unavailable)
    assert cli.main(["sync"]) == 1
    state = DashboardState(lambda: Store(paths.db_path), lambda: "2026-12-01", paths=paths)
    with closing(Store(paths.db_path)) as store:
        report = state.online_report(store)
        assert report["state"] == "failed"
        assert report["finished_at"] and "登录失败" in report["message"]
        store.reports.begin_online("daemon", "2026-12-01")
        with lock(paths, "work"):
            assert state.online_report(store)["state"] == "running"
        assert state.online_report(store)["state"] == "interrupted"
    with closing(Store(paths.db_path)) as store:
        assert store.reports.online_report()["state"] == "interrupted"


def test_preview_preserves_profile_and_queue(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    db = tmp_path / "state-v2.db"
    local = tmp_path / "original.pdf"
    local.write_bytes(b"original")
    with closing(Store(db)) as store:
        store.attachments.record_download("k", "CS", str(local), "m", 8, "now")
        store.attachments.remember_origin("k", "CS", local.name, [])
        store.attachments.enqueue_download("CS", "waiting.pdf")

    def snapshot():
        with closing(sqlite3.connect(db)) as connection:
            return list(connection.iterdump())

    before = snapshot()
    assert cli.main(["files", "preview", "CS"]) == 0
    assert snapshot() == before
    assert local.read_bytes() == b"original"
