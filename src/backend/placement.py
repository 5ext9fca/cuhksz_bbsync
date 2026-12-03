"""Shared attachment placement for online and local files."""

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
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


class CourseFiles:
    def __init__(self, root):
        self.root = root

    @cached_property
    def by_name(self):
        paths = defaultdict(list)
        for folder, directories, filenames in os.walk(self.root):
            folder = Path(folder)
            directories[:] = sorted(
                name for name in directories if folder / name != self.root / "archive"
            )
            for name in filenames:
                if not is_rules_path(self.root, folder / name):
                    paths[name].append(folder / name)
        return paths

    def find(self, filename, directory, store):
        name = _safe(filename)
        paths = self.by_name.get(name, ())
        for path in sorted(paths, key=lambda p: p.parent != directory):
            if (
                path.resolve() == self.root.resolve() / path.relative_to(self.root)
                and path.is_file()
                and not store.attachments.path_owner(str(path))
                and not store.attachments.is_pending_archive_path(str(path))
            ):
                return path
        return None


def is_rules_path(root, path):
    return path.parent == root and path.name.casefold() == "rules.toml"


def available_target(folder, filename, store, key, previous, source, root, reserved=()):
    if (
        previous
        and not is_rules_path(root, previous)
        and previous.parent == folder
        and store.attachments.path_owner(str(previous)) == key
        and not previous.is_symlink()
        and (previous.is_file() or not previous.exists())
    ):
        return previous
    original = folder / _safe(filename)
    for target in candidates(original):
        if (
            is_rules_path(root, target)
            or target in reserved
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
