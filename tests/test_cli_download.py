from pathlib import Path

import pytest

from bbsync.cli import format_courses, pick_course, run_download
from bbsync.models import Attachment, Content, Course
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"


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
        return iter([(["Content"], Content("_d1", "Slides", "resource/x-bb-document", modified="m"))])

    def list_attachments(self, cid, content_id):
        return [Attachment("_a1", "slides1.pdf")]

    def download_attachment(self, cid, content_id, att_id, path, *, progress=None):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"x")
        return 1


def test_run_download_summary(tmp_path):
    s = Store(":memory:")
    out = run_download(DLClient(), s, _course("MAT3007:Opt"), tmp_path, now=NOW)
    assert "新下载 1" in out
    assert (tmp_path / "MAT3007_Opt" / "Content" / "slides1.pdf").exists()


def test_course_layout_reorganizes_existing_download(tmp_path, monkeypatch):
    from bbsync.config import AppPaths

    paths = AppPaths(tmp_path)
    courses = paths.root / "courses"
    courses.mkdir()
    store = Store(":memory:")
    course = _course("MAT3007:Opt")
    client = DLClient()
    dest = tmp_path / "default"

    def download(**kwargs):
        return run_download(client, store, course, dest, now=NOW, paths=paths, **kwargs)

    download()
    old = dest / "MAT3007_Opt/Content/slides1.pdf"
    root = tmp_path / "mapped"
    config = courses / "mat3007.toml"
    config.write_text(f'root = "{root.as_posix()}"\n' + """
[[rules]]
filename_contains = "SLIDES"
directory = "Lectures"
[[rules]]
filename_contains = "slides"
directory = "Other"
""")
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
            assert "失败 1" in download()
            assert store.search_downloads("slides") == [str(old)]
        assert "本机复制 1" in download()
        assert "跳过(已最新) 1" in download()
    assert [row["state"] for row in store.download_queue()] == ["copied", "failed", "done"]
    relocated = lectures / "slides1 (2).pdf"
    assert store.search_downloads("slides") == [str(relocated)]
    assert relocated.read_bytes() == old.read_bytes()
    assert conflict.read_bytes() == b"user"
    relocated.unlink()
    assert "新下载 1" in download()
    assert "本机复制 1" in download(explicit_dest=True)
    assert (dest / "MAT3007_Opt/Lectures/slides1.pdf").is_file()


@pytest.mark.parametrize("folder", ["../outside", "/absolute", "C:/outside"])
def test_invalid_course_rule_directory(tmp_path, folder):
    from bbsync.config import load_course_layout

    (tmp_path / "ECE3200.toml").write_text(
        f'[[rules]]\nfilename_contains = "lecture"\ndirectory = "{folder}"'
    )
    assert load_course_layout(tmp_path, "ECE32001") is None
    with pytest.raises(ValueError, match=r"ECE3200.toml.*directory"):
        load_course_layout(tmp_path, "ece3200:Signals")


def test_download_entry_uses_course_config(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace

    from bbsync import cli
    from bbsync.config import AppPaths

    course = _course("MAT3007:Opt")
    client = DLClient()
    client.get_me = lambda: SimpleNamespace(id="u")
    client.list_courses = lambda _: [course]
    paths = AppPaths(tmp_path)
    directory = paths.root / "courses"
    directory.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (directory / "MAT3007.toml").write_text('root = "~/Course/MAT3007"')
    store = Store(":memory:")
    from contextlib import nullcontext
    monkeypatch.setattr(cli, "_authed", lambda: nullcontext((client, store, paths)))
    cli.cmd_download(SimpleNamespace(ref="MAT3007", dest=None))
    summary = capsys.readouterr().out
    root = tmp_path / "Course/MAT3007"
    assert str(root) in summary
    assert (root / "Content/slides1.pdf").is_file()


def test_regex_download_uses_numbered_directory(tmp_path):
    from bbsync.config import AppPaths

    paths = AppPaths(tmp_path)
    courses = tmp_path / "courses"
    courses.mkdir()
    (courses / "MAT3007.toml").write_text("""
[[rules]]
filename_regex = '^SLIDES(?P<num>[0-9]+)'
directory = 'Labs/Lab{num}'
[[rules]]
filename_contains = 'slides'
directory = 'Other'
""")
    run_download(DLClient(), Store(":memory:"), _course("MAT3007"), tmp_path, now=NOW, paths=paths)
    assert (tmp_path / "MAT3007/Labs/Lab1/slides1.pdf").read_bytes() == b"x"


@pytest.mark.parametrize("pattern,folder", [
    ("(", "Lab"), ("Lab", "{missing}"), ("Lab", "{unclosed"),
    ("Lab", "../outside"),
])
def test_invalid_regex_rule(tmp_path, pattern, folder):
    from bbsync.config import load_course_layout

    (tmp_path / "X.toml").write_text(f"[[rules]]\nfilename_regex = '{pattern}'\ndirectory = '{folder}'")
    with pytest.raises(ValueError, match=r"X.toml: rules\[1\]"):
        load_course_layout(tmp_path, "X")


def test_regex_capture_cannot_inject_path(tmp_path):
    from bbsync.config import load_course_layout

    (tmp_path / "X.toml").write_text("[[rules]]\nfilename_regex = '(?P<name>.+)'\ndirectory = '{name}'")
    layout = load_course_layout(tmp_path, "X")
    with pytest.raises(ValueError, match="directory"):
        layout.match_directory("../outside")


@pytest.fixture
def archive_course(tmp_path):
    from bbsync.config import AppPaths

    paths = AppPaths(tmp_path)
    directory = tmp_path / "courses"
    directory.mkdir()
    course = _course("MAT3007")
    root = tmp_path / course.course_id
    store = Store(tmp_path / "test.db")
    client = DLClient()

    def sync(folder=None, **kwargs):
        text = f'root = "{root.as_posix()}"\n'
        if folder:
            text += f'[[rules]]\nfilename_contains = "slides"\ndirectory = "{folder}"'
        (directory / "MAT3007.toml").write_text(text)
        return run_download(client, store, course, tmp_path, now=NOW, paths=paths, **kwargs)

    sync()
    return root, store, client, sync


def test_archive_follows_rule_changes(archive_course):
    root, store, _, sync = archive_course
    old = root / "Content/slides1.pdf"
    first = root / "Lectures/slides1.pdf"
    conflict = root / "archive/Content/slides1.pdf"
    conflict.parent.mkdir(parents=True)
    conflict.write_bytes(b"user")
    assert "归档 1" in sync("Lectures")
    assert not old.exists()
    assert first.read_bytes() == conflict.with_name("slides1 (2).pdf").read_bytes() == b"x"
    assert conflict.read_bytes() == b"user"
    assert "归档 1" in sync("Slides")
    assert not first.exists()
    assert (root / "archive/Lectures/slides1.pdf").read_bytes() == b"x"
    assert "归档 1" in sync()
    assert (root / "archive/Slides/slides1.pdf").read_bytes() == old.read_bytes()
    assert store.search_downloads("slides") == [str(old)]
    assert "归档 0" in sync()


def test_archive_remote_update_and_missing_source(archive_course, monkeypatch):
    root, _, client, sync = archive_course
    old = root / "Content/slides1.pdf"
    old.write_bytes(b"previous version")
    monkeypatch.setattr(client, "walk_contents", lambda _: iter([
        (["Content"], Content("_d1", "Slides", "resource/x-bb-document", modified="new"))
    ]))
    assert "归档 1" in sync("Lectures")
    assert (root / "archive/Content/slides1.pdf").read_bytes() == b"previous version"
    current = root / "Lectures/slides1.pdf"
    assert current.read_bytes() == b"x"
    current.unlink()
    assert "归档 0" in sync("Slides")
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
            m.setattr(store, "finish_archive", fail)
        assert "失败 1" in sync("Lectures")
    assert store.search_downloads("slides") == [str(root / "Lectures/slides1.pdf")]
    assert "归档 1" in sync("Lectures")
    assert "归档 0" in sync("Lectures")
    assert not (root / "Content/slides1.pdf").exists()
    assert list((root / "archive/Content").iterdir()) == [root / "archive/Content/slides1.pdf"]


def test_archive_refuses_symlink_and_replaced_source(archive_course):
    root, _, _, sync = archive_course
    outside = root.parent / "elsewhere"
    outside.mkdir()
    archive = root / "archive"
    archive.symlink_to(outside, target_is_directory=True)
    assert "失败 1" in sync("Lectures")
    assert not list(outside.iterdir())
    old = root / "Content/slides1.pdf"
    assert old.read_bytes() == b"x"
    archive.unlink()
    old.unlink()
    old.write_bytes(b"user")
    assert "失败 1" in sync("Lectures")
    assert old.read_bytes() == b"user"


def test_explicit_dest_preserves_source_even_within_root(archive_course):
    root, _, _, sync = archive_course
    # The explicit parent happens to select the same course root.
    assert "归档 0" in sync("Export", explicit_dest=True)
    assert (root / "Content/slides1.pdf").read_bytes() == b"x"
    assert "归档 0" in sync("Lectures")
    assert (root / "Export/slides1.pdf").read_bytes() == b"x"


def test_failed_local_copy_keeps_original_mapping(archive_course, monkeypatch):
    root, store, _, sync = archive_course
    def fail(*args):
        raise OSError("disk full")
    with monkeypatch.context() as m:
        m.setattr("bbsync.files.execute.shutil.copy2", fail)
        assert "失败 1" in sync("Lectures")
    assert store.search_downloads("slides") == [str(root / "Content/slides1.pdf")]
    assert not (root / "archive").exists()
    assert "归档 1" in sync("Lectures")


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
        assert "失败 1" in sync("Lectures")
    archived = root / "archive/Content/slides1.pdf"
    assert not archived.samefile(source)
    assert "归档 1" in sync("Lectures")
    assert not source.exists()
    assert list(archived.parent.iterdir()) == [archived]
