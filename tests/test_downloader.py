from pathlib import Path

import pytest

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


@pytest.mark.parametrize("explicit_dest", [False, True])
def test_discover_apply_and_refresh_at_target(tmp_path, explicit_dest):
    store = Store(":memory:")
    content = Content("doc", "Slides", "document", modified="v1")
    client = FakeClient([(["BB"], content)], {"doc": [Attachment("a", "slides.pdf")]})
    root = tmp_path / "MAT3007_Opt"
    original = root / "personal" / "slides.pdf"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"local annotations")

    def sync():
        return mirror(client, store, COURSE, tmp_path, now=NOW, explicit_dest=explicit_dest)

    result = sync()
    target = root / "BB/slides.pdf"
    assert (result.copied, result.archived, result.downloaded, result.failed) == (1, 1, 0, 0)
    assert not original.exists()
    assert (root / "archive/personal/slides.pdf").read_bytes() == b"local annotations"
    assert sync().skipped == 1
    assert [item["state"] for item in store.attachments.download_queue()] == ["copied"]
    (row,) = store.attachments.local_attachments()
    assert (row["local_path"], row["size"], row["src_modified_utc"]) == (
        str(target),
        len(b"local annotations"),
        "v1",
    )
    assert target.read_bytes() == b"local annotations"
    client.tree = [(["BB"], Content("doc", "Slides", "document", modified="v2"))]
    assert sync().downloaded == 1
    assert target.read_bytes() == b"data-a"
    assert sync().skipped == 1


def test_later_attachment_keeps_its_preferred_local_file(tmp_path):
    store = Store(":memory:")
    root = tmp_path / "MAT3007_Opt"
    local = root / "Week2" / "slides.pdf"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"annotated week two")
    client = FakeClient(
        [([week], Content(week, week, "document", modified="v1")) for week in ("Week1", "Week2")],
        {week: [Attachment(week, "slides.pdf")] for week in ("Week1", "Week2")},
    )
    result = mirror(client, store, COURSE, tmp_path, now=NOW)
    assert (result.skipped, result.downloaded, result.failed) == (1, 1, 0)
    assert local.read_bytes() == b"annotated week two"
    for row in store.attachments.local_attachments():
        assert Path(row["local_path"]).parent.name == row["att_key"].split(":")[-1]


def test_discovery_prefers_planned_path_and_excludes_archives(tmp_path):
    store = Store(":memory:")
    root = tmp_path / "MAT3007_Opt"
    for directory in ("archive", "A", "Z"):
        folder = root / directory
        folder.mkdir(parents=True)
        (folder / "slides.pdf").write_bytes(directory.encode())
    (root / "archive/old.pdf").touch()
    client = FakeClient(
        [(["Z"], Content("doc", "Slides", "document", modified="v1"))],
        {
            "doc": [
                Attachment("a", "slides.pdf"),
                Attachment("b", "slides.pdf"),
                Attachment("c", "old.pdf"),
            ]
        },
    )
    result = mirror(client, store, COURSE, tmp_path, now=NOW)
    assert (result.skipped, result.copied, result.archived, result.downloaded, result.failed) == (
        1,
        1,
        1,
        1,
        0,
    )
    assert not (root / "A/slides.pdf").exists()
    assert (root / "Z/slides (2).pdf").read_bytes() == b"A"
    assert [
        Path(row["local_path"]).relative_to(root).as_posix()
        for row in store.attachments.local_attachments()
    ] == [
        "Z/slides.pdf",
        "Z/slides (2).pdf",
        "Z/old.pdf",
    ]


def test_windows_reserved_names_are_made_safe(monkeypatch):
    monkeypatch.setattr(placement, "is_windows", lambda: True)
    assert placement._safe("CON.txt") == "_CON.txt"
    assert placement._safe("Lpt1") == "_Lpt1"
    assert placement._safe("lecture?.pdf") == "lecture_.pdf"


def test_online_and_offline_choose_same_paths(tmp_path, monkeypatch):
    from contextlib import closing

    from bbsync import cli
    from bbsync.config import AppPaths
    from bbsync.course_layout import CourseLayouts

    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    online = tmp_path / "online"
    directory = online / "MAT3007_Opt"
    directory.mkdir(parents=True)
    (directory / "rules.toml").write_text(
        "course_id='MAT3007'\n[[rules]]\nfilename_contains='hw'\ndirectory='work'"
    )
    layout = CourseLayouts(online).lookup(COURSE.course_id)
    client = FakeClient(
        [([key], Content(key, key, "document", modified="m")) for key in ("a", "b")],
        {key: [Attachment(key, "hw.pdf")] for key in ("a", "b")},
    )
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
        (offline / "MAT3007_Opt/rules.toml").write_bytes((directory / "rules.toml").read_bytes())
        assert cli.main(["files", "preview"]) == cli.main(["files", "apply"]) == 0
        assert {
            r["att_key"]: Path(r["local_path"]).relative_to(offline)
            for r in store.attachments.local_attachments()
        } == expected
