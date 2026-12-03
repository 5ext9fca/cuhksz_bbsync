import zipfile
from contextlib import closing
from pathlib import Path

from bbsync import cli, sync
from bbsync.config import AppPaths
from bbsync.dashboard.server import DashboardState
from bbsync.models import Attachment, Column, ColumnStatus, Content, Course, Me
from bbsync.store import Store, now_utc


class Blackboard:
    columns = [Column("first", "First", "2099-12-01T00:00:00Z")]

    def get_me(self):
        return Me("student", "student")

    def list_courses(self, uid):
        return [
            Course(cid, "CS", name, None, "Student", "Yes", "Classic")
            for cid, name in (("a", "Morning"), ("b", "Evening"))
        ]

    def list_columns(self, cid):
        return self.columns if cid == "a" else []

    def get_column_status(self, cid, col, uid):
        return ColumnStatus("None")

    def list_announcements(self, cid):
        return []

    def walk_contents(self, cid):
        if cid == "a":
            yield [], Content("document", "Handout", "document", modified="m1")

    def list_attachments(self, cid, content):
        return [Attachment("file", "lab.pdf")]

    def download_attachment(self, cid, content, attachment, path, *, progress):
        Path(path).write_bytes(b"course handout")


def test_profile_workflow(tmp_path, monkeypatch, capsys):
    paths = AppPaths(tmp_path)
    root = tmp_path / "handouts"
    paths.ensure_dirs()
    paths.config_path.write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    legacy = tmp_path / "state.db"
    legacy.write_bytes(b"existing profile")
    package = tmp_path / "config.zip"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("manifest.json", '{"version":1}')
        archive.writestr("courses/CS.toml", f"root='{root.as_posix()}'")
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    assert cli.main(["config", "import", str(package)]) == 0
    client = Blackboard()
    sent = []
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    monkeypatch.setattr(sync.MacNotifier, "send", lambda _, title, detail: sent.append(title))

    baseline = sync.run_online(paths, "sync")
    assert set(baseline.courses) == {"a", "b"}
    assert baseline.state == "ok" and not sent
    assert cli.main(["tasks"]) == 0
    assert "[col:a:first]" in capsys.readouterr().out
    client.columns = [*client.columns, Column("urgent", "Urgent", "2099-01-01T00:00:00Z")]
    incremental = sync.run_online(paths, "sync")
    assert incremental.run_id != baseline.run_id
    assert sent == ["新作业: Urgent"]
    assert cli.main(["done", "col:a:first"]) == 0

    with (root / "rules.toml").open("a") as config:
        config.write("\n[[rules]]\nfilename_contains='lab'\ndirectory='labs'\n")
    assert cli.main(["files", "preview"]) == 0
    assert not (root / "labs").exists()
    assert cli.main(["files", "apply"]) == 0
    assert (root / "labs/lab.pdf").read_bytes() == (root / "archive/lab.pdf").read_bytes()

    board = DashboardState(lambda: Store(paths.db_path), now_utc, paths=paths)
    assert [(row["name"], row["done"]) for row in board.tasks_payload()["tasks"]] == [
        ("Urgent", False),
        ("First", True),
    ]
    latest = board.latest_run()
    assert latest["run_id"] == incremental.run_id
    assert {row["course_id"] for row in latest["downloads"]} == {"a", "b"}
    with closing(Store(paths.db_path)) as store:
        store.reports.begin_online("pull", now_utc())
        store.attachments.enqueue_download("CS", "unfinished.pdf")
    assert board.latest_run()["state"] == "interrupted"
    assert any(row["state"] == "interrupted" for row in board.downloads_payload()["items"])
    assert legacy.read_bytes() == b"existing profile"
