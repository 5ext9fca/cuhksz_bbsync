from pathlib import Path

from bbsync import placement
from bbsync.downloader import mirror
from bbsync.models import Attachment, Content, Course
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"
COURSE = Course("_c1", "MAT3007:Opt", "Opt", "_t1", "Student", "Yes", "Classic")


class FakeClient:
    def __init__(self, tree, atts):
        self.tree = tree  # list[(ancestors, Content)]
        self.atts = atts  # {content_id: [Attachment]}

    def walk_contents(self, cid):
        return iter(self.tree)

    def list_attachments(self, cid, content_id):
        return self.atts.get(content_id, [])

    def download_attachment(self, cid, content_id, att_id, path, *, progress=None):
        data = f"data-{att_id}".encode()
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)
        return len(data)


def test_need_download_logic():
    s = Store(":memory:")
    assert s.attachments.need_download("att:1", "m1", 10) is True
    s.attachments.record_download("att:1", "_c", "/p", "m1", 10, NOW)
    assert s.attachments.need_download("att:1", "m1", 10) is False
    assert s.attachments.need_download("att:1", "m2", 10) is True  # modified 变
    assert s.attachments.need_download("att:1", "m1", 20) is True  # size 变


def test_mirror_incremental(tmp_path):
    s = Store(":memory:")
    c = Content("_d1", "Slides 1", "resource/x-bb-document", modified="2026-06-01T00:00:00.000Z")
    cli = FakeClient(tree=[(["Content"], c)], atts={"_d1": [Attachment("_a1", "slides1.pdf")]})

    r1 = mirror(cli, s, COURSE, tmp_path, now=NOW)
    assert r1.downloaded == 1 and r1.skipped == 0
    f = tmp_path / "MAT3007_Opt" / "Content" / "slides1.pdf"
    assert f.exists() and f.read_bytes() == b"data-_a1"

    r2 = mirror(cli, s, COURSE, tmp_path, now=NOW)
    assert r2.downloaded == 0 and r2.skipped == 1  # 增量：不重下

    c2 = Content("_d1", "Slides 1", "resource/x-bb-document", modified="2026-06-09T00:00:00.000Z")
    cli.tree = [(["Content"], c2)]
    r3 = mirror(cli, s, COURSE, tmp_path, now=NOW)
    assert r3.downloaded == 1  # modified 变 → 重下


def test_filename_collision_suffixed(tmp_path):
    s = Store(":memory:")
    c1 = Content("_d1", "Doc1", "resource/x-bb-document", modified="m")
    c2 = Content("_d2", "Doc2", "resource/x-bb-document", modified="m")
    cli = FakeClient(
        tree=[([], c1), ([], c2)],
        atts={"_d1": [Attachment("_a1", "hw.pdf")], "_d2": [Attachment("_a2", "hw.pdf")]},
    )
    r = mirror(cli, s, COURSE, tmp_path, now=NOW)
    assert r.downloaded == 2
    names = sorted(p.name for p in (tmp_path / "MAT3007_Opt").glob("*.pdf"))
    assert names == ["hw (2).pdf", "hw.pdf"]


def test_windows_reserved_names_are_made_safe(monkeypatch):
    monkeypatch.setattr(placement, "is_windows", lambda: True)
    assert placement._safe("CON.txt") == "_CON.txt"
    assert placement._safe("Lpt1") == "_Lpt1"
    assert placement._safe("lecture?.pdf") == "lecture_.pdf"


def test_online_and_offline_choose_same_paths(tmp_path, monkeypatch):
    from contextlib import closing

    from bbsync import cli
    from bbsync.config import AppPaths
    from bbsync.course_layout import load_course_layout

    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    directory = paths.root / "courses"
    directory.mkdir(exist_ok=True)
    (directory / "MAT3007.toml").write_text("[[rules]]\nfilename_contains='hw'\ndirectory='work'")
    layout = load_course_layout(directory, COURSE.course_id)
    client = FakeClient(
        [([key], Content(key, key, "document", modified="m")) for key in ("a", "b")],
        {key: [Attachment(key, "hw.pdf")] for key in ("a", "b")},
    )
    online = tmp_path / "online"
    with closing(Store()) as store:
        assert mirror(client, store, COURSE, online, now=NOW, layout=layout).downloaded == 2
        expected = {
            r["att_key"]: Path(r["local_path"]).relative_to(online)
            for r in store.attachments.local_attachments()
        }
    offline = tmp_path / "offline"
    paths.config_path.write_text(f"[download]\ndest='{offline}'")
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    with closing(Store(paths.db_path)) as store:
        assert mirror(client, store, COURSE, offline, now=NOW).downloaded == 2
        assert cli.main(["files", "preview"]) == cli.main(["files", "apply"]) == 0
        assert {
            r["att_key"]: Path(r["local_path"]).relative_to(offline)
            for r in store.attachments.local_attachments()
        } == expected
