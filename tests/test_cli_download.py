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

            failure.setattr("bbsync.downloader.shutil.copy2", copy_error)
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
    monkeypatch.setattr(cli, "_authed", lambda: (client, store, paths))
    cli.cmd_download(SimpleNamespace(ref="MAT3007", dest=None))
    summary = capsys.readouterr().out
    root = tmp_path / "Course/MAT3007"
    assert str(root) in summary
    assert (root / "Content/slides1.pdf").is_file()
