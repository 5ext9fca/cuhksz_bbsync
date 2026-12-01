"""Attachment placement decisions for downloaded and local content."""
from dataclasses import dataclass
from pathlib import Path

from ..archive import rule_relocated
from ..placement import target_directory


@dataclass(frozen=True)
class AttachmentSource:
    key: str
    filename: str
    folder: Path


@dataclass(frozen=True)
class RegisteredFile:
    path: Path | None
    record: object
    fresh: bool = True


@dataclass(frozen=True)
class Placement:
    directory: Path
    rule: str | None
    index: int | None
    relocate: bool
    action: str


def plan(source, registered, root, layout, explicit_dest=False):
    index, rule, directory = target_directory(root, source.folder, source.filename, layout)
    relocate = rule_relocated(registered.record, root, registered.path, directory,
                              source.folder, rule, explicit_dest)
    previous = registered.path
    usable = previous and registered.fresh and previous.is_file() and not previous.is_symlink()
    action = "download"
    if usable:
        action = "skip" if previous.parent == directory else "copy"
    return Placement(directory, rule, index, relocate, action)
