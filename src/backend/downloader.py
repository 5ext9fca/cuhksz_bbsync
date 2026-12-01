"""课件增量镜像：遍历内容树，按 课程/文件夹/原文件名 落盘，按 att_key+modified 增量。

稳定性：本地路径写入 download 表并对同一 att_key 复用（重跑稳定）；不同附件同名时加 id 后缀
避免互相覆盖；下载用 transport 的 .part + os.replace 原子落盘（见 CurlCffiTransport）。
"""
from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .files.plan import AttachmentSource, RegisteredFile, plan
from .archive import finish_archive, prepare_archive, rule_relocated
from .placement import _safe, available_target, blackboard_folder, course_base, target_directory


@dataclass
class MirrorResult:
    archived: int = 0
    copied: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def mirror(client, store, course, dest, *, now, layout=None, explicit_dest=False, contents=None) -> MirrorResult:
    store.interrupt_transfers()
    try:
        return _mirror(client, store, course, dest, now, layout, explicit_dest, contents)
    finally:
        store.interrupt_transfers()


def _mirror(client, store, course, dest, now, layout, explicit_dest, contents):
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
    for ancestors, content in (client.walk_contents(course.id) if contents is None else contents):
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
        folder = blackboard_folder(base, ancestors)
        pending = []
        for att in atts:
            att_key = f"att:{course.id}:{content.id}:{att.id}"
            existing = store.get_download(att_key)
            previous = Path(existing["local_path"]) if existing else None
            placement = plan(AttachmentSource(att_key, att.file_name, folder),
                             RegisteredFile(previous, existing), base, layout, explicit_dest)
            rule, directory = placement.rule, placement.directory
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
            relocate = placement.relocate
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
