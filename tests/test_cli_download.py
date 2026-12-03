from pathlib import Path

import pytest

from bbsync import sync
from bbsync.cli_online import cmd_download, format_courses
from bbsync.course_layout import CourseLayouts
from bbsync.downloader import mirror
from bbsync.models import Attachment, Content, Course
from bbsync.store import Store
from bbsync.sync import pick_course

NOW = "2026-06-28T00:00:00.000Z"


def run_download(client, store, course, dest, *, now, explicit_dest=False):
    layout = CourseLayouts(dest).lookup(course.course_id)
    return mirror(client, store, course, dest, now=now, layout=layout, explicit_dest=explicit_dest)


def _course(code):
    return Course(f"_{code}", code, code, "_t1", "Student", "Yes", "Classic")


def test_format_courses_numbered():
    out = format_courses([_course("MAT3007:Opt"), _course("CSC3001:Discrete")])
    assert out.splitlines()[0] == "[1] MAT3007:Opt"
    assert out.splitlines()[1] == "[2] CSC3001:Discrete"


def test_pick_course_by_index_and_code():
    cs = [_course("MAT3007:Opt"), _course("CSC3001:Discrete")]
    assert pick_course(cs, "1").course_id == "MAT3007:Opt"
    assert pick_course(cs, "csc3001").course_id == "CSC3001:Discrete"
    with pytest.raises(ValueError):
        pick_course(cs, "9")
    with pytest.raises(ValueError):
        pick_course(cs, "ZZZ")


class DLClient:
    def walk_contents(self, cid):
        return iter(
            [(["Content"], Content("_d1", "Slides", "resource/x-bb-document", modified="m"))]
        )

    def list_attachments(self, cid, content_id):
        return [Attachment("_a1", "slides1.pdf")]

    def download_attachment(self, cid, content_id, att_id, path, *, progress=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"x")
        return 1


def test_run_download_summary(tmp_path):
    s = Store(":memory:")
    out = run_download(DLClient(), s, _course("MAT3007:Opt"), tmp_path, now=NOW)
    assert out.downloaded == 1
    assert (tmp_path / "MAT3007_Opt" / "Content" / "slides1.pdf").exists()


def test_course_layout_reorganizes_existing_download(tmp_path, monkeypatch):
    store = Store(":memory:")
    course = _course("MAT3007:Opt")
    client = DLClient()
    dest = tmp_path / "default"

    def download(**kwargs):
        return run_download(client, store, course, dest, now=NOW, **kwargs)

    download()
    old = dest / "MAT3007_Opt/Content/slides1.pdf"
    root = dest / "mapped"
    root.mkdir()
    config = root / "rules.toml"
    config.write_text(
        'course_id = "mat3007"\n'
        + """
[[rules]]
filename_contains = ["unused", "SLIDES"]
directory = "Lectures"
[[rules]]
filename_contains = "slides"
directory = "Other"
"""
    )
    lectures = root / "Lectures"
    lectures.mkdir(parents=True)
    conflict = lectures / "slides1.pdf"
    conflict.write_bytes(b"user")
    with monkeypatch.context() as m:
        m.setattr(client, "download_attachment", lambda *_: pytest.fail("unexpected download"))
        with m.context() as failure:

            def copy_error(*args):
                raise OSError("disk full")

            failure.setattr("bbsync.files.execute.shutil.copy2", copy_error)
            assert download().failed == 1
            assert store.attachments.search_downloads("slides") == [str(old)]
        assert download().copied == 1
        assert download().skipped == 1
    assert [row["state"] for row in store.attachments.download_queue()] == [
        "copied",
        "failed",
        "done",
    ]
    relocated = lectures / "slides1 (2).pdf"
    assert store.attachments.search_downloads("slides") == [str(relocated)]
    assert relocated.read_bytes() == old.read_bytes()
    assert conflict.read_bytes() == b"user"
    relocated.unlink()
    assert download().skipped == 1
    assert store.attachments.search_downloads("slides") == [str(conflict)]
    assert download(explicit_dest=True).copied == 1
    assert (dest / "MAT3007_Opt/Lectures/slides1.pdf").is_file()


@pytest.mark.parametrize("folder", ["../outside", "/absolute", "C:/outside"])
def test_invalid_course_rule_directory(tmp_path, folder):
    (tmp_path / "ECE3200").mkdir()
    (tmp_path / "ECE3200/rules.toml").write_text(
        'course_id = "ECE3200"\n'
        + f'[[rules]]\nfilename_contains = "lecture"\ndirectory = "{folder}"'
    )
    assert CourseLayouts(tmp_path).lookup("ECE32001") is None
    with pytest.raises(ValueError, match=r"rules.toml.*directory"):
        CourseLayouts(tmp_path).lookup("ece3200:Signals")


def test_download_entry_uses_course_config(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from bbsync.config import AppPaths

    course = _course("MAT3007:Opt")
    client = DLClient()
    client.get_me = lambda: SimpleNamespace(id="u")
    client.list_courses = lambda _: [course]
    paths = AppPaths(tmp_path)
    directory = tmp_path / "Course/MAT3007"
    directory.mkdir(parents=True)
    paths.config_path.write_text("[download]\ndest='~/Course'")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (directory / "rules.toml").write_text('course_id = "MAT3007"')
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    cmd_download(SimpleNamespace(ref="MAT3007", dest=None))
    summary = capsys.readouterr().out
    root = tmp_path / "Course/MAT3007"
    assert str(root) in summary
    assert (root / "Content/slides1.pdf").is_file()


def test_regex_download_uses_numbered_directory(tmp_path):
    courses = tmp_path / "MAT3007"
    courses.mkdir()
    (courses / "rules.toml").write_text("""course_id = "MAT3007"
[[rules]]
filename_regex = '^SLIDES(?P<num>[0-9]+)'
directory = 'Labs/Lab{num}'
[[rules]]
filename_contains = 'slides'
directory = 'Other'
""")
    run_download(DLClient(), Store(":memory:"), _course("MAT3007"), tmp_path, now=NOW)
    assert (tmp_path / "MAT3007/Labs/Lab1/slides1.pdf").read_bytes() == b"x"


@pytest.mark.parametrize(
    "pattern,folder",
    [
        ("(", "Lab"),
        ("Lab", "{missing}"),
        ("Lab", "{unclosed"),
        ("Lab", "../outside"),
    ],
)
def test_invalid_regex_rule(tmp_path, pattern, folder):
    (tmp_path / "X").mkdir()
    (tmp_path / "X/rules.toml").write_text(
        'course_id = "X"\n' + f"[[rules]]\nfilename_regex = '{pattern}'\ndirectory = '{folder}'"
    )
    with pytest.raises(ValueError, match=r"rules.toml: rules\[1\]"):
        CourseLayouts(tmp_path).lookup("X")


def test_regex_capture_cannot_inject_path(tmp_path):
    (tmp_path / "X").mkdir()
    (tmp_path / "X/rules.toml").write_text(
        'course_id = "X"\n' + "[[rules]]\nfilename_regex = '(?P<name>.+)'\ndirectory = '{name}'"
    )
    layout = CourseLayouts(tmp_path).lookup("X")
    with pytest.raises(ValueError, match="directory"):
        layout.match_directory("../outside")


@pytest.fixture
def archive_course(tmp_path):
    course = _course("MAT3007")
    root = tmp_path / course.course_id
    root.mkdir()
    store = Store(tmp_path / "test.db")
    client = DLClient()

    def sync(folder=None, **kwargs):
        text = 'course_id = "mat3007"\n'
        if folder:
            text += f'[[rules]]\nfilename_contains = "slides"\ndirectory = "{folder}"'
        (root / "rules.toml").write_text(text)
        return run_download(client, store, course, tmp_path, now=NOW, **kwargs)

    sync()
    return root, store, client, sync


def test_archive_follows_rule_changes(archive_course):
    root, store, _, sync = archive_course
    old = root / "Content/slides1.pdf"
    first = root / "Lectures/slides1.pdf"
    conflict = root / "archive/Content/slides1.pdf"
    conflict.parent.mkdir(parents=True)
    conflict.write_bytes(b"user")
    assert sync("Lectures").archived == 1
    assert not old.exists()
    assert first.read_bytes() == conflict.with_name("slides1 (2).pdf").read_bytes() == b"x"
    assert conflict.read_bytes() == b"user"
    assert sync("Slides").archived == 1
    assert not first.exists()
    assert (root / "archive/Lectures/slides1.pdf").read_bytes() == b"x"
    assert sync().archived == 1
    assert (root / "archive/Slides/slides1.pdf").read_bytes() == old.read_bytes()
    assert store.attachments.search_downloads("slides") == [str(old)]
    assert sync().archived == 0


def test_archive_remote_update_and_missing_source(archive_course, monkeypatch):
    root, _, client, sync = archive_course
    old = root / "Content/slides1.pdf"
    old.write_bytes(b"previous version")
    monkeypatch.setattr(
        client,
        "walk_contents",
        lambda _: iter(
            [(["Content"], Content("_d1", "Slides", "resource/x-bb-document", modified="new"))]
        ),
    )
    assert sync("Lectures").archived == 1
    assert (root / "archive/Content/slides1.pdf").read_bytes() == b"previous version"
    current = root / "Lectures/slides1.pdf"
    assert current.read_bytes() == b"x"
    current.unlink()
    assert sync("Slides").archived == 0
    assert (root / "Slides/slides1.pdf").read_bytes() == b"x"


@pytest.mark.parametrize("interruption", ["before_move", "before_commit"])
def test_archive_recovers_once(archive_course, monkeypatch, interruption):
    root, store, _, sync = archive_course

    def fail(*args):
        raise OSError("archive interrupted")

    with monkeypatch.context() as m:
        if interruption == "before_move":
            m.setattr("bbsync.files.execute.finish_archive", fail)
        else:
            m.setattr(store.attachments, "finish_archive", fail)
        assert sync("Lectures").failed == 1
    assert store.attachments.search_downloads("slides") == [str(root / "Lectures/slides1.pdf")]
    assert sync("Lectures").archived == 1
    assert sync("Lectures").archived == 0
    assert not (root / "Content/slides1.pdf").exists()
    assert list((root / "archive/Content").iterdir()) == [root / "archive/Content/slides1.pdf"]


def test_archive_refuses_symlink_and_replaced_source(archive_course):
    root, _, _, sync = archive_course
    outside = root.parent / "elsewhere"
    outside.mkdir()
    archive = root / "archive"
    archive.symlink_to(outside, target_is_directory=True)
    assert sync("Lectures").failed == 1
    assert not list(outside.iterdir())
    old = root / "Content/slides1.pdf"
    assert old.read_bytes() == b"x"
    archive.unlink()
    old.unlink()
    old.write_bytes(b"user")
    assert sync("Lectures").failed == 1
    assert old.read_bytes() == b"user"


def test_explicit_dest_preserves_source_even_within_root(archive_course):
    root, _, _, sync = archive_course
    # The explicit parent happens to select the same course root.
    assert sync("Export", explicit_dest=True).archived == 0
    assert (root / "Content/slides1.pdf").read_bytes() == b"x"
    assert sync("Lectures").archived == 0
    assert (root / "Export/slides1.pdf").read_bytes() == b"x"


def test_failed_local_copy_keeps_original_mapping(archive_course, monkeypatch):
    root, store, _, sync = archive_course

    def fail(*args):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr("bbsync.files.execute.shutil.copy2", fail)
        assert sync("Lectures").failed == 1
    assert store.attachments.search_downloads("slides") == [str(root / "Content/slides1.pdf")]
    assert not (root / "archive").exists()
    assert sync("Lectures").archived == 1


def test_cross_device_archive_recovers_after_copy(archive_course, monkeypatch):
    import errno
    import os

    root, _, _, sync = archive_course
    source = root / "Content/slides1.pdf"
    link = os.link
    unlink = Path.unlink

    def cross_device(old, new):
        if old == source:
            raise OSError(errno.EXDEV, "cross-device link")
        return link(old, new)

    def interrupt(path, *args, **kwargs):
        if path == source:
            raise OSError("interrupted before removing source")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr("bbsync.archive.os.link", cross_device)
        m.setattr(Path, "unlink", interrupt)
        assert sync("Lectures").failed == 1
    archived = root / "archive/Content/slides1.pdf"
    assert not archived.samefile(source)
    assert sync("Lectures").archived == 1
    assert not source.exists()
    assert list(archived.parent.iterdir()) == [archived]


def test_pending_archive_recovers_under_original_root_after_config_change(
    archive_course, monkeypatch
):
    root, store, client, sync = archive_course

    def interrupt(*args):
        raise OSError("archive interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("bbsync.files.execute.finish_archive", interrupt)
        assert sync("Lectures").failed == 1
    new_root = root.parent / "new"
    new_root.mkdir()
    (root / "rules.toml").unlink()
    (new_root / "rules.toml").write_text("course_id='MAT3007'")
    result = run_download(client, store, _course("MAT3007"), root.parent, now=NOW)
    assert (result.archived, result.copied, result.failed) == (1, 1, 0)
    assert (root / "archive/Content/slides1.pdf").read_bytes() == b"x"
    assert store.attachments.search_downloads("slides") == [str(new_root / "Content/slides1.pdf")]


@pytest.mark.parametrize("value", ["[]", "['ok', 1]", "['  ']", "''"])
def test_invalid_contains_keywords(tmp_path, value):
    (tmp_path / "X").mkdir()
    (tmp_path / "X/rules.toml").write_text(
        'course_id = "X"\n' + f"[[rules]]\nfilename_contains={value}\ndirectory='.'"
    )
    with pytest.raises(ValueError, match=r"rules.toml: rules\[1\].filename_contains"):
        CourseLayouts(tmp_path).lookup("X")


def test_literal_keywords(tmp_path):
    (tmp_path / "X").mkdir()
    (tmp_path / "X/rules.toml").write_text(
        'course_id = "X"\n'
        + "[[rules]]\nfilename_contains=['straße', 'a2.pdf', 'Assignment ']\ndirectory='.'"
    )
    layout = CourseLayouts(tmp_path).lookup("X")
    assert layout is not None
    for name in ("STRASSE", "a2.pdf", "Assignment 1"):
        assert str(layout.match_directory(name)) == "."
    for name in ("a2Xpdf", "Assignments"):
        assert layout.match_directory(name) is None


def test_course_id_lookup_prioritizes_exact_then_reports_ambiguity(tmp_path):
    for folder, key in (("short", "CS"), ("current", "cs:signals"), ("another", "cs")):
        directory = tmp_path / folder
        directory.mkdir()
        (directory / "rules.toml").write_text(f"course_id='{key}'")
    layouts = CourseLayouts(tmp_path)
    assert layouts.lookup("CS:Signals").root == tmp_path / "current"
    with pytest.raises(ValueError) as exc:
        layouts.lookup("CS:Other")
    assert "short" in str(exc.value) and "another" in str(exc.value)


def test_remote_rules_attachment_cannot_be_adopted_as_config(tmp_path):
    root = tmp_path / "short"
    root.mkdir()
    config = root / "rules.toml"
    data = b"course_id='CS'\n"
    config.write_bytes(data)
    client = DLClient()
    client.walk_contents = lambda _: [([], Content("item", "item", "document", modified="v1"))]
    client.list_attachments = lambda *_: [Attachment("_a1", "rules.toml")]
    result = mirror(
        client,
        Store(":memory:"),
        _course("CS"),
        tmp_path,
        now=NOW,
        layout=CourseLayouts(tmp_path).lookup("CS"),
    )
    assert result.downloaded == 1
    assert (root / "rules (2).toml").read_bytes() == b"x"
    assert config.read_bytes() == data
