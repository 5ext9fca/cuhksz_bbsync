"""Local configuration snapshots."""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

import tomlkit

from .config import AppPaths, load_config
from .course_layout import parse_layout, read_rules, rule_files
from .locking import lock
from .placement import _safe


def safe_component(name):
    path = PureWindowsPath(name)
    return (
        bool(name)
        and name not in (".", "..")
        and "/" not in name
        and "\\" not in name
        and not path.drive
        and (
            os.name != "nt"
            or not any(c in name for c in '<>:"|?*')
            and not path.is_reserved()
            and not name.endswith((" ", "."))
        )
    )


def convert_legacy(raw, code):
    document = tomlkit.parse(raw)
    value = document.pop("root", None)
    folder = None
    if value is not None:
        if not isinstance(value, str):
            raise ValueError("root 必须是路径")
        if value == "~":
            folder = Path.home().name
        elif value.startswith("~/") or PurePosixPath(value).is_absolute():
            folder = PurePosixPath(value).name
        elif value.startswith("~\\") or PureWindowsPath(value).is_absolute():
            folder = PureWindowsPath(value).name
        else:
            raise ValueError("root 必须是绝对路径或 ~/ 路径")
    document["course_id"] = code
    return folder if folder is not None else _safe(code), tomlkit.dumps(document).encode("utf-8")


def confirm(args):
    if args.yes:
        return
    if not sys.stdin.isatty():
        raise ValueError("覆盖已有文件需要 --yes")
    if input("确认覆盖？[y/N] ").strip().lower() != "y":
        raise ValueError("已取消")


def export_snapshot(root, dest, args):
    config = root / "config.toml"
    if config.is_symlink():
        raise ValueError("配置文件不能是符号链接")
    files = [(config, "config.toml")] if config.is_file() else []
    for path in rule_files(load_config(config).download.dest):
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"配置路径包含符号链接：{path}")
        files.append((path, f"courses/{path.parent.name}/rules.toml"))
    if any(dest.resolve() == path.resolve() for path, _ in files):
        raise ValueError("请选择独立的快照文件路径")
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
            out.writestr("manifest.json", '{"version":2}')
            for path, name in files:
                out.write(path, name)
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
        or manifest["version"] not in (1, 2)
    ):
        raise ValueError("快照版本无效")
    files = []
    directory.mkdir(parents=True, exist_ok=True)
    for entry in archive.infolist():
        name = entry.filename
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise ValueError(f"快照包含符号链接 {name}")
        if name == "manifest.json":
            continue
        raw = archive.read(entry)
        try:
            if name == "config.toml":
                path = directory / name
                path.write_bytes(raw)
                load_config(path)
            else:
                parts = name.split("/")
                if len(parts) < 2 or parts[0] != "courses" or not safe_component(parts[1]):
                    raise ValueError("无效的配置路径")
                if manifest["version"] == 1 and len(parts) == 2 and parts[1].endswith(".toml"):
                    code = parts[1][:-5]
                    folder, raw = convert_legacy(raw, code)
                elif manifest["version"] == 2 and len(parts) == 3 and parts[2] == "rules.toml":
                    folder = parts[1]
                else:
                    raise ValueError("无效的配置路径")
                if not safe_component(folder):
                    raise ValueError("无效的课程目录")
                name = f"courses/{folder}/rules.toml"
                if name.casefold() in {item.casefold() for item in files}:
                    raise ValueError("课程目录重名")
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                parse_layout(path, read_rules(path))
        except Exception as exc:
            raise ValueError(f"{name} 配置无效：{exc}") from exc
        files.append(name)
    if not files:
        raise ValueError("快照没有配置文件")
    return files


def replace_bytes(target, data):
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        staged = Path(staging) / "config"
        staged.write_bytes(data)
        os.replace(staged, target)


def import_snapshot(root, source, args):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        directory = Path(tmp)
        with zipfile.ZipFile(source) as archive:
            names = stage(archive, directory)
        config = (directory if "config.toml" in names else root) / "config.toml"
        dest = Path(load_config(config).download.dest)
        targets = {
            name: root / name
            if name == "config.toml"
            else dest / Path(name).parent.name / "rules.toml"
            for name in names
        }
        changes = []
        originals = {}
        for name in names:
            target = targets[name]
            if target.parent.is_symlink() or target.is_symlink():
                raise ValueError(f"目标包含符号链接 {name}")
            if name != "config.toml" and (
                dest.is_symlink()
                or any(
                    p.name != target.parent.name
                    and p.name.casefold() == target.parent.name.casefold()
                    for p in dest.glob("*")
                )
            ):
                raise ValueError(f"目标存在大小写冲突 {name}")
            if target.exists():
                data = target.read_bytes()
                if data == (directory / name).read_bytes():
                    print(f"跳过 {name}")
                    continue
                originals[name] = data
                print(f"覆盖 {target}")
            else:
                print(f"新增 {target}")
            changes.append(name)
        if originals:
            confirm(args)
        applied = []
        try:
            for name in changes:
                target = targets[name]
                target.parent.mkdir(parents=True, exist_ok=True)
                replace_bytes(target, (directory / name).read_bytes())
                applied.append(name)
        except OSError:
            for name in reversed(applied):
                if name in originals:
                    replace_bytes(targets[name], originals[name])
                else:
                    targets[name].unlink()
            raise
    print("配置快照导入完成")


def run_snapshot(args):
    paths = AppPaths()
    with lock(paths, "work"):
        operation = export_snapshot if args.action == "export" else import_snapshot
        operation(paths.root, args.snapshot.expanduser(), args)
    return 0
