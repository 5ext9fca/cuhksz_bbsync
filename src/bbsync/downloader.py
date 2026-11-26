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

from .extract import is_exam_file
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
    copied: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    exams: int = 0
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def course_base(course, dest, layout=None, explicit_dest=False):
    if layout and layout.root and not explicit_dest:
        return layout.root
    return Path(dest).expanduser() / _safe(course.course_id or course.id)


def _available_target(folder, att, store, key, previous):
    if (previous and previous.parent == folder and not previous.is_symlink()
            and (previous.is_file() or not previous.exists())):
        return previous
    original = folder / _safe(att.file_name)
    target = original
    index = 0
    while True:
        owner = store.path_owner(str(target))
        if not target.is_symlink() and owner in (None, key) and not target.exists():
            return target
        index += 1
        suffix = _safe(att.id.strip("_"))
        if index > 1:
            suffix += f"_{index}"
        target = original.with_name(f"{original.stem}_{suffix}{original.suffix}")


def _copy_atomic(source, target):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        shutil.copy2(source, tmp)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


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
            if layout:
                directory = next((base / rel for kw, rel in layout.rules
                                  if kw in att.file_name.casefold()), folder)
                if not directory.resolve().is_relative_to(base.resolve()):
                    raise ValueError(f"目录超出课程目录: {directory}")
            else:
                directory = folder
            fresh = not store.need_download(att_key, content.modified, None)
            if fresh and (not layout or (previous and previous.parent == directory
                                         and previous.is_file() and not previous.is_symlink())):
                res.skipped += 1
                continue
            item = store.enqueue_download(course.course_id or course.id, att.file_name)
            pending.append((item, att, att_key, directory, previous, fresh))
        for item, att, att_key, directory, previous, fresh in pending:
            if layout:
                target = _available_target(directory, att, store, att_key, previous)
            elif previous:
                target = previous
            else:
                target = folder / _safe(att.file_name)
                owner = store.path_owner(str(target))
                if owner and owner != att_key:  # 不同附件同名 → 加 id 后缀避免覆盖
                    target = target.with_name(
                        f"{target.stem}_{att.id.strip('_')}{target.suffix}"
                    )
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                copied = layout and fresh and previous and previous.is_file() and previous != target
                store.set_transfer_state(item, "copying" if copied else "downloading")
                last_update = float("-inf")

                def progress(written, total):
                    nonlocal last_update
                    tick = time.monotonic()
                    if tick - last_update >= 1:
                        store.update_transfer(item, written, total)
                        last_update = tick

                if copied:
                    _copy_atomic(previous, target)
                    size = target.stat().st_size
                elif layout:
                    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
                        staged = Path(staging) / target.name
                        size = client.download_attachment(
                            course.id, content.id, att.id, str(staged), progress=progress
                        )
                        staged.replace(target)
                else:
                    size = client.download_attachment(
                        course.id, content.id, att.id, str(target), progress=progress
                    )
                store.record_download(
                    att_key, course.id, str(target), content.modified, size, now
                )
                if copied:
                    res.copied += 1
                else:
                    res.downloaded += 1
                res.files.append(str(target))
                # 往年卷归集：文件名或所在文件夹像考试/真题 → 复制一份到 _exams/
                if is_exam_file(att.file_name) or any(is_exam_file(a) for a in ancestors):
                    exams_dir = base / "_exams"
                    if layout and not exams_dir.resolve().is_relative_to(base.resolve()):
                        raise ValueError("考试目录超出课程目录")
                    exams_dir.mkdir(parents=True, exist_ok=True)
                    dst = exams_dir / target.name
                    if not dst.exists() and not dst.is_symlink():
                        shutil.copy2(target, dst)
                        res.exams += 1
                store.update_transfer(item, size, size)
                store.set_transfer_state(item, "copied" if copied else "done")
            except Exception as e:  # noqa: BLE001
                store.set_transfer_state(item, "failed", type(e).__name__)
                res.failed += 1
                res.errors.append(f"{att.file_name}: {type(e).__name__}")
            store.trim_transfers()
    return res
