"""课件增量镜像：遍历内容树，按 课程/文件夹/原文件名 落盘，按 att_key+modified 增量。

稳定性：本地路径写入 download 表并对同一 att_key 复用（重跑稳定）；不同附件同名时加 id 后缀
避免互相覆盖；下载用 transport 的 .part + os.replace 原子落盘（见 CurlCffiTransport）。
"""
from __future__ import annotations

import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .archive import finish_archive, prepare_archive, rule_relocated
from .filenames import candidates, digest
from .platform import is_windows

_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _safe(name: str) -> str:
    value = _ILLEGAL.sub("_", name).strip().rstrip(".") or "_"
    if is_windows() and value.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        value = f"_{value}"
    return value


@dataclass
class MirrorResult:
    archived: int = 0
    copied: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def course_base(course, dest, layout=None, explicit_dest=False):
    if layout and layout.root and not explicit_dest:
        return layout.root
    return Path(dest).expanduser() / _safe(course.course_id or course.id)


def available_target(folder, filename, store, key, previous, source, reserved=()):
    if (previous and previous.parent == folder and store.path_owner(str(previous)) == key and not previous.is_symlink()
            and (previous.is_file() or not previous.exists())):
        return previous
    original = folder / _safe(filename)
    for target in candidates(original):
        if target in reserved or target.is_symlink() or store.path_owner(str(target)) or store.is_pending_archive_path(str(target)):
            continue
        if not target.exists() or target.is_file() and digest(target) == digest(source):
            return target


def mirror(client, store, course, dest, *, now, layout=None, explicit_dest=False) -> MirrorResult:
    store.interrupt_transfers()
    try:
        return _mirror(client, store, course, dest, now, layout, explicit_dest)
    finally:
        store.interrupt_transfers()


def _mirror(client, store, course, dest, now, layout, explicit_dest):
    res = MirrorResult()
    base = course_base(course, dest, layout, explicit_dest)
    if layout:
        for _, relative in layout.rules:
            if not (base / relative).resolve().is_relative_to(base.resolve()):
                raise ValueError(f"directory 超出课程目录: {relative}")
    root = base
    layout_root = "" if explicit_dest else str(root.absolute())
    blocked = set()
    if not explicit_dest:
        for entry in store.pending_archives(course.id, layout_root):
            try:
                finish_archive(store, entry["att_key"], root, Path(entry["current_path"]),
                               entry["source"], entry["destination"], entry["identity"])
                res.archived += 1
            except (OSError, ValueError) as exc:
                blocked.add(entry["att_key"])
                res.failed += 1
                res.errors.append(f"归档 {entry['source']}：{exc}")
    for ancestors, content in client.walk_contents(course.id):
        if content.handler == "resource/x-bb-folder":
            continue  # 文件夹本身无附件，跳过(也省一次请求)
        try:
            atts = client.list_attachments(course.id, content.id)
        except Exception as e:  # noqa: BLE001
            res.failed += 1
            res.errors.append(f"attachments {content.title}: {type(e).__name__}")
            continue
        if not atts:
            continue
        folder = base.joinpath(*[_safe(a) for a in ancestors])
        pending = []
        for att in atts:
            att_key = f"att:{course.id}:{content.id}:{att.id}"
            existing = store.get_download(att_key)
            previous = Path(existing["local_path"]) if existing else None
            relative = layout.match_directory(att.file_name) if layout else None
            rule = str(relative) if relative is not None else None
            if layout:
                directory = base / relative if relative is not None else folder
                if not directory.resolve().is_relative_to(base.resolve()):
                    raise ValueError(f"目录超出课程目录: {directory}")
            else:
                directory = folder
            fresh = not store.need_download(att_key, content.modified, None)
            if (fresh and previous and previous.parent == directory
                    and previous.is_file() and not previous.is_symlink()):
                if (existing["layout_root"], existing["rule_directory"]) != (layout_root, rule):
                    store.remember_layout(att_key, layout_root, rule)
                store.remember_origin(att_key, course.course_id or course.id, att.file_name, ancestors)
                res.skipped += 1
                continue
            if att_key in blocked and previous.parent != directory:
                continue
            relocate = rule_relocated(existing, root, previous, directory, folder, rule, explicit_dest)
            item = store.enqueue_download(course.course_id or course.id, att.file_name)
            pending.append((item, att, att_key, directory, previous, fresh, rule, relocate))
        for item, att, att_key, directory, previous, fresh, rule, relocate in pending:
            try:
                archive = prepare_archive(root, previous.relative_to(base), att_key, store) if relocate else None
                directory.mkdir(parents=True, exist_ok=True)
                copied = (fresh and previous and previous.is_file() and not previous.is_symlink()
                          and (not relocate or archive is not None))
                store.set_transfer_state(item, "copying" if copied else "downloading")
                last_update = float("-inf")

                def progress(written, total, queue_item=item):
                    nonlocal last_update
                    tick = time.monotonic()
                    if tick - last_update >= 1:
                        store.update_transfer(queue_item, written, total)
                        last_update = tick

                with tempfile.TemporaryDirectory(dir=directory) as staging:
                    staged = Path(staging) / _safe(att.file_name)
                    if copied:
                        shutil.copy2(previous, staged)
                        size = staged.stat().st_size
                    else:
                        size = client.download_attachment(
                            course.id, content.id, att.id, str(staged), progress=progress
                        )
                    target = available_target(directory, att.file_name, store, att_key, previous, staged)
                    if target == previous or not target.exists():
                        staged.replace(target)
                store.record_download(
                    att_key, course.id, str(target), content.modified, size, now,
                    layout_root=layout_root, rule_directory=rule, archive=archive,
                    origin=(course.course_id or course.id, att.file_name, ancestors),
                )
                if copied:
                    res.copied += 1
                else:
                    res.downloaded += 1
                res.files.append(str(target))
                if archive:
                    try:
                        finish_archive(store, att_key, root, target, *archive)
                    except (ValueError, OSError) as exc:
                        res.errors.append(f"归档 {previous}：{exc}")
                        raise
                    res.archived += 1
                store.update_transfer(item, size, size)
                store.set_transfer_state(item, "copied" if copied else "done")
            except Exception as e:  # noqa: BLE001
                store.set_transfer_state(item, "failed", type(e).__name__)
                res.failed += 1
                res.errors.append(f"{att.file_name}: {type(e).__name__}")
            store.trim_transfers()
    return res
