"""Publish one attachment and journal its optional archive before moving the source."""
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ..archive import finish_archive, prepare_archive
from ..filenames import digest
from ..placement import available_target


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
    archive: tuple | None
    origin: tuple | None = None
    target: Path | None = None


def prepare_transfer(store, decision, *, key, course_id, filename, modified, previous,
                     root, layout_root, origin=None, target=None, reserved=()):
    archive = None
    if decision.relocate:
        archive = prepare_archive(root, previous.relative_to(root), key, store, reserved)
    return Transfer(key, course_id, filename, modified, previous, decision.directory, root,
                    layout_root, decision.rule, archive, origin, target)


def execute(store, transfer, now, result, download=None):
    t = transfer
    t.directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=t.directory) as staging:
        staged = Path(staging) / "attachment"
        if download is None:
            shutil.copy2(t.previous, staged)
        else:
            download(staged)
        size = staged.stat().st_size
        target = t.target or available_target(t.directory, t.filename, store, t.key, t.previous, staged)
        owner = store.path_owner(str(target))
        if target == t.previous and owner == t.key and not target.is_symlink():
            staged.replace(target)
        elif owner or target.is_symlink():
            raise ValueError(f"目标归属已变化 {target}")
        else:
            try:
                os.link(staged, target)
            except FileExistsError:
                if target.is_symlink() or not target.is_file() or digest(target) != digest(staged):
                    raise ValueError(f"目标内容已变化 {target}")
    store.record_download(t.key, t.course_id, str(target), t.modified, size, now,
                          layout_root=t.layout_root, rule_directory=t.rule,
                          archive=t.archive, origin=t.origin)
    if download is None:
        result.copied += 1
    else:
        result.downloaded += 1
    result.files.append(str(target))
    if t.archive:
        finish_archive(store, t.key, t.root, target, *t.archive)
        result.archived += 1
    return size
