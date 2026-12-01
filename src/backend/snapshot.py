"""Local configuration snapshots."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PureWindowsPath

from .config import AppPaths, load_config
from .course_layout import load_course_layout
from .locking import lock


def course_name(name):
    parts = name.split("/")
    return (
        len(parts) == 2
        and parts[0] == "courses"
        and parts[1].endswith(".toml")
        and len(parts[1]) > 5
        and "\\" not in name
        and not PureWindowsPath(parts[1]).drive
        and (os.name != "nt" or ":" not in parts[1])
    )


def confirm(args):
    if args.yes:
        return
    if not sys.stdin.isatty():
        raise ValueError("覆盖已有文件需要 --yes")
    if input("确认覆盖？[y/N] ").strip().lower() != "y":
        raise ValueError("已取消")


def export_snapshot(root, dest, args):
    courses = root / "courses"
    if courses.is_symlink():
        raise ValueError("课程目录不能是符号链接")
    files = [root / "config.toml", *sorted(courses.glob("*.toml"))]
    if any(p.is_symlink() for p in files):
        raise ValueError("配置文件不能是符号链接")
    files = [p for p in files if p.is_file()]
    if not files:
        raise ValueError("没有可导出的配置文件")
    if dest.is_symlink() or (
        dest.resolve().is_relative_to(root.resolve())
        and (dest.parent.resolve() != root.resolve() or dest.suffix.lower() != ".zip")
    ):
        raise ValueError("请选择独立的快照文件路径")
    if dest.exists():
        confirm(args)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        archive = Path(tmp) / "snapshot"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr("manifest.json", '{"version":1}')
            for p in files:
                out.write(p, p.relative_to(root).as_posix())
        os.replace(archive, dest)
    print(f"已导出 {len(files)} 个配置文件至 {dest}")


def stage(archive, directory):
    names = archive.namelist()
    if len(set(n.casefold() for n in names)) != len(names):
        raise ValueError("快照中有重名文件")
    manifest = json.loads(archive.read("manifest.json")) if "manifest.json" in names else {}
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("version")) is not int
        or manifest["version"] != 1
    ):
        raise ValueError("快照版本无效")
    files = []
    for entry in archive.infolist():
        name = entry.filename
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError(f"快照包含符号链接 {name}")
        if name == "manifest.json":
            continue
        if name != "config.toml" and not course_name(name):
            raise ValueError(f"无效的配置路径 {name}")
        path = directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(archive.read(entry))
        try:
            if name == "config.toml":
                load_config(path)
            else:
                load_course_layout(path.parent, path.stem)
        except Exception as exc:
            raise ValueError(f"{name} 配置无效：{exc}") from exc
        files.append(name)
    if not files:
        raise ValueError("快照没有配置文件")
    return files


def import_snapshot(root, source, args):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        directory = Path(tmp)
        with zipfile.ZipFile(source) as archive:
            names = stage(archive, directory)
        changes = []
        originals = {}
        for name in names:
            target = root / name
            if target.parent.is_symlink() or target.is_symlink():
                raise ValueError(f"目标包含符号链接 {name}")
            if course_name(name) and any(
                p.name != target.name and p.name.casefold() == target.name.casefold()
                for p in target.parent.glob("*")
            ):
                raise ValueError(f"目标存在大小写冲突 {name}")
            if target.exists():
                data = target.read_bytes()
                if data == (directory / name).read_bytes():
                    print(f"跳过 {name}")
                    continue
                originals[name] = data
                print(f"覆盖 {name}")
            else:
                print(f"新增 {name}")
            changes.append(name)
        if originals:
            confirm(args)
        applied = []
        try:
            for name in changes:
                target = root / name
                target.parent.mkdir(exist_ok=True)
                os.replace(directory / name, target)
                applied.append(name)
        except OSError:
            for name in reversed(applied):
                if name in originals:
                    backup = directory / name
                    backup.write_bytes(originals[name])
                    os.replace(backup, root / name)
                else:
                    (root / name).unlink()
            raise
    print("配置快照导入完成")


def run_snapshot(args):
    paths = AppPaths()
    with lock(paths, "work"):
        operation = export_snapshot if args.action == "export" else import_snapshot
        operation(paths.root, args.snapshot.expanduser(), args)
    return 0
