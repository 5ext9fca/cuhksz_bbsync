"""Preview and reapply course layouts using only tracked local attachments."""
import json
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from .downloader import MirrorResult
from .files.execute import Transfer, execute as execute_transfer
from .files.plan import AttachmentSource, RegisteredFile, plan
from .archive import finish_archive, prepare_archive
from .config import AppPaths, load_config, load_course_layout
from .locking import lock
from .placement import available_target, blackboard_folder, course_base
from .logging_setup import redact
from .outcome import RunResult
from .store import Store, now_utc


def local_courses(store, ref):
    codes = {r["id"]: r["code"] for r in store.browse_roster()["items"]}
    groups = defaultdict(list)
    for row in store.local_attachments():
        cid = row["course_id"]
        groups[cid].append(row)
        if row["course_code"]:
            codes[cid] = row["course_code"]
    courses = [(SimpleNamespace(id=cid, course_id=codes.get(cid) or cid), rows)
               for cid, rows in groups.items()]
    if ref is None:
        return courses
    exact = [item for item in courses if ref.casefold() in
             (item[0].id.casefold(), item[0].course_id.casefold())]
    matches = exact or [item for item in courses if ref.casefold() in item[0].course_id.casefold()]
    if len(matches) != 1:
        raise ValueError("本地课程匹配结果：" + ("、".join(c.course_id for c, _ in matches) or "无"))
    return matches


def placement(row, store, root, layout, reserved):
    key = row["att_key"]
    source = Path(row["local_path"])
    if source.resolve() != source.absolute() or not source.is_file() or store.path_owner(str(source)) != key:
        raise ValueError(f"本地源文件缺失或路径归属不明 {source}")
    if not row["filename"]:
        # Without rules, an existing BB-relative placement inside a recorded root is exact.
        if (layout and layout.rules or row["layout_root"] != str(root) or row["rule_directory"] is not None
                or not source.is_relative_to(row["layout_root"])):
            raise ValueError("缺少原始附件信息，请在下次在线下载或同步后重试")
        original = source.name
        folder = root / source.parent.relative_to(row["layout_root"])
    else:
        original = row["filename"]
        folder = blackboard_folder(root, json.loads(row["ancestors"]))
    decision = plan(AttachmentSource(key, original, folder), RegisteredFile(source, row), root, layout)
    rule, directory = decision.rule, decision.directory
    if directory.resolve() != directory.absolute():
        raise ValueError(f"目标目录包含链接或越界 {directory}")
    if any(p.exists() and not p.is_dir() for p in (directory, *directory.parents)):
        raise ValueError(f"目标目录被文件占用 {directory}")
    target = available_target(directory, original, store, key, source, source, reserved)
    relocate = decision.relocate
    reserved.add(target)
    archive = prepare_archive(root, source.relative_to(root), key, store, reserved) if relocate else None
    if relocate and not archive:
        raise ValueError("旧文件无法安全归档")
    if archive:
        reserved.add(Path(archive[1]))
    transfer = Transfer(key, row["course_id"], original, row["src_modified_utc"], source,
                        directory, root, str(root.absolute()), rule, archive, target=target)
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
    for course, rows in local_courses(store, args.course):
        result = MirrorResult()
        try:
            layout = load_course_layout(paths.root / "courses", course.course_id)
        except (ValueError, OSError, TypeError) as exc:
            outcome.courses[course.id] = result
            print(redact(f"{course.course_id}：{exc}"))
            result.failed += len(rows)
            continue
        if args.course is None and layout is None:
            continue
        outcome.courses[course.id] = result
        root = course_base(course, config.download_dest, layout).absolute()
        pending = {entry["att_key"]: entry for entry in store.pending_archives(course.id)}
        for entry in pending.values():
            reserved.update((Path(entry["source"]), Path(entry["destination"])))
        for row in rows:
            try:
                entry = pending.get(row["att_key"])
                if entry:
                    print(f"续办归档 {entry['source']} → {entry['destination']}")
                    if execute:
                        finish_archive(store, row["att_key"], Path(entry["root"]),
                                       Path(entry["current_path"]), entry["source"],
                                       entry["destination"], entry["identity"])
                    result.archived += 1
                transfer, decision = placement(row, store, root, layout, reserved)
                action = "已就位" if decision.action == "skip" else "复制"
                match = f"规则 {decision.index}" if decision.index else "BB 目录"
                print(f"{course.course_id} · {action} · {match}：{transfer.previous} → {transfer.target}")
                if transfer.archive:
                    print(f"  归档 → {transfer.archive[1]}")
                planned.append((transfer, result))
            except (OSError, ValueError) as exc:
                print(redact(f"未处理 {row['local_path']}：{exc}"))
                result.failed += 1
    for transfer, result in planned:
        try:
            if transfer.previous == transfer.target:
                if execute:
                    store.remember_layout(transfer.key, transfer.layout_root, transfer.rule)
                result.skipped += 1
            elif execute:
                execute_transfer(store, transfer, now_utc(), result)
            else:
                result.copied += 1
                result.archived += int(bool(transfer.archive))
        except Exception as exc:
            print(redact(f"未处理 {transfer.previous}：{exc}"))
            result.failed += 1
    totals = [sum(getattr(r, name) for r in outcome.courses.values())
              for name in ("copied", "archived", "skipped", "failed")]
    print(("执行：" if execute else "预览：") + "复制 {}，归档 {}，已就位 {}，未处理 {}".format(*totals))
    return outcome.exit_code
