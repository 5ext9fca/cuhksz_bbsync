"""Recoverable archival of a tracked attachment after a course rule moves it."""

import errno
import os
import shutil
import tempfile
from pathlib import Path
from typing import NamedTuple

from .filenames import candidates, digest
from .placement import is_rules_path


class ArchiveAction(NamedTuple):
    source: str
    destination: str
    identity: str


def _identity(path):
    stat = path.stat()
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"


def _inside(root, path):
    return path.is_relative_to(root) and path.resolve() == root.resolve() / path.relative_to(root)


def _vacant(path, store, reserved=()):
    return next(
        p
        for p in candidates(path)
        if p not in reserved
        and not p.exists()
        and not p.is_symlink()
        and not store.attachments.path_owner(str(p))
        and not store.attachments.is_pending_archive_path(str(p))
    )


def rule_relocated(existing, root, previous, directory, bb_folder, rule, explicit_dest):
    if previous is None or previous.parent == directory or not previous.is_relative_to(root):
        return False
    if existing.discovered_for and (
        existing.layout_root == str(root.absolute())
        or existing.discovered_for == str(directory.absolute())
    ):
        return True
    if explicit_dest:
        return False
    # Older rows have no saved root. The original BB folder provides a known baseline.
    if existing.layout_root is None:
        return previous.parent == bb_folder and rule is not None
    return existing.layout_root == str(root.absolute()) and (
        existing.rule_directory is not None or rule is not None
    )


def prepare_archive(root, previous, key, store, reserved=()):
    source = root / previous
    if (
        not _inside(root, source)
        or not source.is_file()
        or store.attachments.path_owner(str(source)) != key
    ):
        return None
    identity = _identity(source)
    checksum = digest(source)
    if _identity(source) != identity:
        raise ValueError(f"旧文件已变化：{source}")
    destination = _vacant(root / "archive" / previous, store, reserved)
    return ArchiveAction(str(source), str(destination), f"{identity}:{checksum}")


def finish_archive(store, key, root, current, source, destination, identity):
    source, destination = Path(source), Path(destination)
    expected, checksum = identity.rsplit(":", 1)
    if not (
        not is_rules_path(root, source)
        and _inside(root, source)
        and _inside(root, current)
        and current.is_file()
        and _inside(root, destination.parent)
        and destination.is_relative_to(root / "archive")
    ):
        raise ValueError(f"归档路径已变化：{source} → {destination}")
    if not source.exists():
        if destination.is_symlink() or not destination.is_file() or digest(destination) != checksum:
            raise ValueError(f"找不到待归档文件：{source}")
        store.attachments.finish_archive(key)
        return
    if (
        store.attachments.path_owner(str(source))
        or _identity(source) != expected
        or digest(source) != checksum
        or source.samefile(current)
    ):
        raise ValueError(f"旧文件身份或归属已变化：{source}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    while True:
        if (
            not destination.is_symlink()
            and destination.is_file()
            and not store.attachments.path_owner(str(destination))
            and not destination.samefile(current)
            and digest(destination) == checksum
        ):
            break  # The journaled destination was published before an interruption.
        if (
            destination.is_symlink()
            or destination.exists()
            or store.attachments.path_owner(str(destination))
        ):
            destination = _vacant(root / "archive" / source.relative_to(root), store)
            store.attachments.set_archive_destination(key, str(destination))
        try:
            os.link(source, destination)
        except FileExistsError:
            continue
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            # Stage a complete copy on the archive filesystem before publishing it.
            with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
                staged = Path(temp) / "copy"
                shutil.copy2(source, staged)
                if digest(staged) != checksum:
                    raise ValueError(f"归档时旧文件已变化：{source}") from exc
                try:
                    os.link(staged, destination)
                except FileExistsError:
                    continue
        break
    if not _inside(root, source) or _identity(source) != expected:
        raise ValueError(f"归档时旧文件已变化：{source}")
    source.unlink()
    store.attachments.finish_archive(key)


def resume_archive(store, entry):
    finish_archive(
        store,
        entry["att_key"],
        Path(entry["root"]),
        Path(entry["current_path"]),
        entry["source"],
        entry["destination"],
        entry["identity"],
    )
