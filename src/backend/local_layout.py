"""Preview and reapply course layouts using only tracked local attachments."""

import json
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from .archive import resume_archive
from .config import AppPaths, load_config
from .course_layout import CourseLayouts
from .files.execute import execute as execute_transfer
from .files.execute import prepare_transfer
from .files.plan import AttachmentSource, RegisteredFile, plan
from .files.result import MirrorResult
from .locking import lock
from .logging_setup import redact
from .models import CourseRef
from .outcome import RunResult
from .placement import available_target, blackboard_folder, course_base
from .store import Store, now_utc


def local_courses(store, ref):
    directory = store.scans.course_directory()
    groups = defaultdict(list)
    for row in store.attachments.local_attachments():
        cid = row["course_id"]
        groups[cid].append(row)
        if cid not in directory:
            directory[cid] = CourseRef(cid, row["course_code"] or cid, cid)
    courses = [(directory[cid], rows) for cid, rows in groups.items()]
    if ref is None:
        return courses
    exact = [
        item
        for item in courses
        if ref.casefold() in (item[0].id.casefold(), item[0].course_id.casefold())
    ]
    matches = exact or [item for item in courses if ref.casefold() in item[0].course_id.casefold()]
    if len(matches) != 1:
        raise ValueError(
            "本地课程匹配结果：" + ("、".join(c.course_id for c, _ in matches) or "无")
        )
    return matches


def placement(row, store, root, layout, reserved):
    key = row["att_key"]
    source = Path(row["local_path"])
    if (
        source.resolve() != source.absolute()
        or not source.is_file()
        or store.attachments.path_owner(str(source)) != key
    ):
        raise ValueError(f"本地源文件缺失或路径归属不明 {source}")
    if not row["filename"]:
        # Without rules, an existing BB-relative placement inside a recorded root is exact.
        if (
            layout
            and layout.rules
            or row["layout_root"] != str(root)
            or row["rule_directory"] is not None
            or not source.is_relative_to(row["layout_root"])
        ):
            raise ValueError("缺少原始附件信息，请在下次在线下载或同步后重试")
        original = source.name
        folder = root / source.parent.relative_to(row["layout_root"])
    else:
        original = row["filename"]
        folder = blackboard_folder(root, json.loads(row["ancestors"]))
    decision = plan(
        AttachmentSource(key, original, folder), RegisteredFile.from_row(source, row), root, layout
    )
    directory = decision.directory
    if directory.resolve() != directory.absolute():
        raise ValueError(f"目标目录包含链接或越界 {directory}")
    if any(p.exists() and not p.is_dir() for p in (directory, *directory.parents)):
        raise ValueError(f"目标目录被文件占用 {directory}")
    target = available_target(directory, original, store, key, source, source, root, reserved)
    reserved.add(target)
    transfer = prepare_transfer(
        store,
        decision,
        key=key,
        course_id=row["course_id"],
        filename=original,
        modified=row["src_modified_utc"],
        previous=source,
        root=root,
        layout_root=str(root.absolute()),
        target=target,
        reserved=reserved,
    )
    if decision.relocate and not transfer.archive:
        raise ValueError("旧文件无法安全归档")
    if transfer.archive:
        reserved.add(Path(transfer.archive.destination))
    return transfer, decision


def run_layout(args):
    paths = AppPaths()
    with lock(paths, "work"):
        if not paths.db_path.exists():
            print("尚无本地附件记录")
            return int(bool(args.course))
        open_store = Store.preview if args.action == "preview" else Store
        with closing(open_store(paths.db_path)) as store:
            return _layout(paths, store, args)


def _layout(paths, store, args):
    execute = args.action == "apply"
    config = load_config(paths.config_path)
    reserved = set()
    planned = []
    outcome = RunResult()
    layouts = CourseLayouts(config.download.dest)
    outcome.errors.extend(layouts.errors)
    for error in layouts.errors:
        print(redact(error))
    for course, rows in local_courses(store, args.course):
        result = MirrorResult()
        try:
            layout = layouts.lookup(course.course_id)
        except (ValueError, OSError, TypeError) as exc:
            outcome.courses[course.id] = result
            print(redact(f"{course.course_id}：{exc}"))
            result.failed += len(rows)
            continue
        if layout is None and (args.course is None or layouts.errors):
            continue
        outcome.courses[course.id] = result
        root = course_base(course, config.download.dest, layout).absolute()
        pending = {
            entry["att_key"]: entry for entry in store.attachments.pending_archives(course.id)
        }
        for entry in pending.values():
            reserved.update((Path(entry["source"]), Path(entry["destination"])))
        for row in rows:
            try:
                entry = pending.get(row["att_key"])
                if entry:
                    print(f"续办归档 {entry['source']} → {entry['destination']}")
                    if execute:
                        resume_archive(store, entry)
                    result.archived += 1
                transfer, decision = placement(row, store, root, layout, reserved)
                action = "已就位" if decision.action == "skip" else "复制"
                match = f"规则 {decision.index}" if decision.index else "BB 目录"
                print(
                    f"{course.course_id} · {action} · {match}：{transfer.previous} → {transfer.target}"
                )
                if transfer.archive:
                    print(f"  归档 → {transfer.archive.destination}")
                planned.append((transfer, result))
            except (OSError, ValueError) as exc:
                print(redact(f"未处理 {row['local_path']}：{exc}"))
                result.failed += 1
    for transfer, result in planned:
        try:
            if transfer.previous == transfer.target:
                if execute:
                    store.attachments.remember_layout(
                        transfer.key, transfer.layout_root, transfer.rule
                    )
                result.skipped += 1
            elif execute:
                result.record(execute_transfer(store, transfer, now_utc()))
            else:
                result.copied += 1
                result.archived += int(bool(transfer.archive))
        except Exception as exc:
            print(redact(f"未处理 {transfer.previous}：{exc}"))
            result.failed += 1
    totals = [
        sum(getattr(r, name) for r in outcome.courses.values())
        for name in ("copied", "archived", "skipped", "failed")
    ]
    print(
        ("执行：" if execute else "预览：")
        + "复制 {}，归档 {}，已就位 {}，未处理 {}".format(*totals)
    )
    from .cli_online import exit_code

    return exit_code(outcome)
