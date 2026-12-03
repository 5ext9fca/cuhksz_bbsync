"""Publish one attachment and journal its optional archive before moving the source."""

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ..archive import ArchiveAction, finish_archive, prepare_archive
from ..filenames import digest
from ..placement import available_target


class AttachmentOrigin(NamedTuple):
    course_code: str
    filename: str
    ancestors: list[str]


@dataclass
class Transfer:
    key: str
    course_id: str
    filename: str
    modified: str | None
    previous: Path | None
    directory: Path
    root: Path
    layout_root: str
    rule: str | None
    archive: ArchiveAction | None
    action: str = "download"
    origin: AttachmentOrigin | None = None
    target: Path | None = None
    previous_identity: tuple[int, int, int, int] | None = None


def _identity(path):
    if path is None:
        return None
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def prepare_transfer(
    store,
    decision,
    *,
    key,
    course_id,
    filename,
    modified,
    previous,
    root,
    layout_root,
    origin=None,
    target=None,
    reserved=(),
):
    archive = None
    if decision.relocate:
        archive = prepare_archive(root, previous.relative_to(root), key, store, reserved)
    action = decision.action
    if action == "copy" and decision.relocate and archive is None:
        action = "download"
    return Transfer(
        key,
        course_id,
        filename,
        modified,
        previous,
        decision.directory,
        root,
        layout_root,
        decision.rule,
        archive,
        action,
        origin,
        target,
        _identity(previous),
    )


@dataclass(frozen=True)
class CompletedTransfer:
    action: str
    path: Path
    size: int
    archived: bool
    archive_error: str | None = None


def execute(store, transfer, now, download=None):
    t = transfer
    if not t.directory.resolve().is_relative_to(t.root.resolve()):
        raise ValueError(f"目标目录已变化 {t.directory}")
    if t.action == "copy" and _identity(t.previous) != t.previous_identity:
        raise ValueError(f"来源文件已变化 {t.previous}")
    t.directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=t.directory) as staging:
        staged = Path(staging) / "attachment"
        if t.action == "copy":
            shutil.copy2(t.previous, staged)
        else:
            download(staged)
        size = staged.stat().st_size
        target = t.target or available_target(
            t.directory, t.filename, store, t.key, t.previous, staged, t.root
        )
        owner = store.attachments.path_owner(str(target))
        if target == t.previous and owner == t.key and not target.is_symlink():
            if _identity(target) != t.previous_identity:
                raise ValueError(f"目标文件已变化 {target}")
            staged.replace(target)
        elif owner or target.is_symlink():
            raise ValueError(f"目标归属已变化 {target}")
        else:
            try:
                os.link(staged, target)
            except FileExistsError as exc:
                if target.is_symlink() or not target.is_file() or digest(target) != digest(staged):
                    raise ValueError(f"目标内容已变化 {target}") from exc
    store.attachments.record_download(
        t.key,
        t.course_id,
        str(target),
        t.modified,
        size,
        now,
        layout_root=t.layout_root,
        rule_directory=t.rule,
        archive_root=str(t.root.absolute()),
        archive=t.archive,
        origin=t.origin,
    )
    if t.archive:
        try:
            finish_archive(store, t.key, t.root, target, *t.archive)
        except (OSError, ValueError) as exc:
            return CompletedTransfer(t.action, target, size, False, str(exc))
    return CompletedTransfer(t.action, target, size, bool(t.archive))
