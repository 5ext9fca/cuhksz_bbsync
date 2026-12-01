"""Shared attachment placement for online and local files."""

import re
from dataclasses import dataclass
from pathlib import Path

from .course_layout import LayoutMatch
from .filenames import candidates, digest
from .platform import is_windows

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _safe(name: str) -> str:
    value = _ILLEGAL.sub("_", name).strip().rstrip(".") or "_"
    if is_windows() and value.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        value = f"_{value}"
    return value


def course_base(course, dest, layout=None, explicit_dest=False):
    if layout and layout.root and not explicit_dest:
        return layout.root
    return Path(dest).expanduser() / _safe(course.course_id or course.id)


def available_target(folder, filename, store, key, previous, source, reserved=()):
    if (
        previous
        and previous.parent == folder
        and store.attachments.path_owner(str(previous)) == key
        and not previous.is_symlink()
        and (previous.is_file() or not previous.exists())
    ):
        return previous
    original = folder / _safe(filename)
    for target in candidates(original):
        if (
            target in reserved
            or target.is_symlink()
            or store.attachments.path_owner(str(target))
            or store.attachments.is_pending_archive_path(str(target))
        ):
            continue
        if not target.exists() or target.is_file() and digest(target) == digest(source):
            return target


def blackboard_folder(root, ancestors):
    return root.joinpath(*map(_safe, ancestors))


@dataclass(frozen=True)
class TargetDirectory:
    match: LayoutMatch | None
    path: Path


def target_directory(root, folder, filename, layout):
    match = layout.match_rule(filename) if layout else None
    rule = match.directory if match else None
    directory = root / rule if rule is not None else folder
    if not directory.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"目录超出课程目录: {directory}")
    return TargetDirectory(match, directory)
