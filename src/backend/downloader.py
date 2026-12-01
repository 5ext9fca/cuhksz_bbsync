"""课件增量镜像：遍历内容树，按 课程/文件夹/原文件名 落盘，按 att_key+modified 增量。

稳定性：本地路径写入 download 表并对同一 att_key 复用（重跑稳定）；不同附件同名时加 id 后缀
避免互相覆盖；下载用 transport 的 .part + os.replace 原子落盘（见 CurlCffiTransport）。
"""

from __future__ import annotations

import time
from pathlib import Path

from .archive import resume_archive
from .files.execute import AttachmentOrigin, execute, prepare_transfer
from .files.plan import AttachmentSource, RegisteredFile, plan
from .files.result import MirrorResult
from .placement import blackboard_folder, course_base


def mirror(
    client, store, course, dest, *, now, layout=None, explicit_dest=False, contents=None
) -> MirrorResult:
    res = MirrorResult()
    base = course_base(course, dest, layout, explicit_dest)
    if layout:
        for rule in layout.rules:
            relative = rule.directory
            if not (base / relative).resolve().is_relative_to(base.resolve()):
                raise ValueError(f"directory 超出课程目录: {relative}")
    root = base
    layout_root = "" if explicit_dest else str(root.absolute())
    blocked = set()
    if not explicit_dest:
        for entry in store.attachments.pending_archives(course.id):
            try:
                resume_archive(store, entry)
                res.archived += 1
            except (OSError, ValueError) as exc:
                blocked.add(entry["att_key"])
                res.failed += 1
                res.errors.append(f"归档 {entry['source']}：{exc}")
    if contents is None:
        try:
            contents = list(client.walk_contents(course.id))
        except Exception as exc:
            res.failed += 1
            res.errors.append(f"contents {course.course_id}: {type(exc).__name__}")
            return res
    for ancestors, content in contents:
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
            existing = store.attachments.get_download(att_key)
            previous = Path(existing["local_path"]) if existing else None
            try:
                fresh = not store.attachments.need_download(att_key, content.modified, None)
                placement = plan(
                    AttachmentSource(att_key, att.file_name, folder),
                    RegisteredFile.from_row(previous, existing, fresh),
                    base,
                    layout,
                    explicit_dest,
                )
                if placement.action == "skip":
                    if (existing["layout_root"], existing["rule_directory"]) != (
                        layout_root,
                        placement.rule,
                    ):
                        store.attachments.remember_layout(att_key, layout_root, placement.rule)
                    store.attachments.remember_origin(
                        att_key, course.course_id or course.id, att.file_name, ancestors
                    )
                    res.skipped += 1
                    continue
                if att_key in blocked:
                    continue
                transfer = prepare_transfer(
                    store,
                    placement,
                    key=att_key,
                    course_id=course.id,
                    filename=att.file_name,
                    modified=content.modified,
                    previous=previous,
                    root=root,
                    layout_root=layout_root,
                    origin=AttachmentOrigin(
                        course.course_id or course.id, att.file_name, ancestors
                    ),
                )
                copied = transfer.action == "copy"
                item = store.attachments.enqueue_download(
                    course.course_id or course.id, att.file_name
                )
                pending.append((item, att, transfer, copied))
            except Exception as exc:
                res.failed += 1
                res.errors.append(f"{att.file_name}: {exc}")
        for item, att, transfer, copied in pending:
            _transfer_one(
                client, store, course.id, content.id, att, item, transfer, copied, now, res
            )
    return res


def _transfer_one(client, store, course_id, content_id, att, item, transfer, copied, now, res):
    try:
        store.attachments.start_transfer(item, copied)
        last_update = float("-inf")

        def progress(written, total):
            nonlocal last_update
            tick = time.monotonic()
            if tick - last_update >= 1:
                store.attachments.update_transfer(item, written, total)
                last_update = tick

        def download(staged):
            client.download_attachment(
                course_id, content_id, att.id, str(staged), progress=progress
            )

        completed = execute(store, transfer, now, download)
        res.record(completed)
        store.attachments.complete_transfer(item, completed.size, copied)
    except Exception as e:  # noqa: BLE001
        store.attachments.fail_transfer(item, type(e).__name__)
        res.failed += 1
        res.errors.append(f"{att.file_name}: {type(e).__name__}")
    store.attachments.trim_transfers()
