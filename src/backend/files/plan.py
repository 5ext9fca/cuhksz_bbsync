"""Attachment placement decisions for downloaded and local content."""

from dataclasses import dataclass
from pathlib import Path

from ..archive import rule_relocated
from ..placement import is_rules_path, target_directory


@dataclass(frozen=True)
class AttachmentSource:
    key: str
    filename: str
    folder: Path


@dataclass(frozen=True)
class RegisteredFile:
    path: Path | None
    layout_root: str | None
    rule_directory: str | None = None
    fresh: bool = True
    discovered_for: str | None = None

    @classmethod
    def from_row(cls, path, row, fresh=True):
        return cls(
            path,
            row["layout_root"] if row else None,
            row["rule_directory"] if row else None,
            fresh,
            row["discovered_for"] if row else None,
        )


@dataclass(frozen=True)
class Placement:
    directory: Path
    rule: str | None
    index: int | None
    relocate: bool
    action: str


def plan(source, registered, root, layout, explicit_dest=False):
    target = target_directory(root, source.folder, source.filename, layout)
    match, directory = target.match, target.path
    rule = str(match.directory) if match else None
    previous = registered.path
    if previous and is_rules_path(root, previous):
        raise ValueError(f"附件记录占用课程配置路径：{previous}")
    relocate = rule_relocated(
        registered, root, registered.path, directory, source.folder, rule, explicit_dest
    )
    usable = previous and registered.fresh and previous.is_file() and not previous.is_symlink()
    action = "download"
    if usable:
        action = "skip" if previous.parent == directory else "copy"
    return Placement(directory, rule, match.index if match else None, relocate, action)
