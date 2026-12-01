"""Preview and reapply course layouts using only tracked local attachments."""
import json
import os
import shutil
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from .archive import finish_archive, prepare_archive, rule_relocated
from .config import AppPaths, load_config, load_course_layout
from .daemon import lock
from .downloader import _safe, available_target, course_base
from .filenames import digest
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
        folder = root.joinpath(*map(_safe, json.loads(row["ancestors"])))
    index, rule = layout.match_rule(original) if layout else (None, None)
    directory = root / rule if rule is not None else folder
    if not directory.resolve().is_relative_to(root.resolve()) or directory.resolve() != directory.absolute():
        raise ValueError(f"目标目录包含链接或越界 {directory}")
    if any(p.exists() and not p.is_dir() for p in (directory, *directory.parents)):
        raise ValueError(f"目标目录被文件占用 {directory}")
    target = available_target(directory, original, store, key, source, source, reserved)
    relocate = rule_relocated(row, root, source, directory, folder, rule, False)
    reserved.add(target)
    archive = prepare_archive(root, source.relative_to(root), key, store, reserved) if relocate else None
    if relocate and not archive:
        raise ValueError("旧文件无法安全归档")
    if archive:
        reserved.add(Path(archive[1]))
    return source, target, index, str(rule) if rule is not None else None, archive


def apply_file(store, row, root, source, target, rule, archive):
    key = row["att_key"]
    if target == source:
        store.remember_layout(key, str(root.absolute()), rule)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.is_symlink() or store.path_owner(str(target)) or digest(target) != digest(source):
            raise ValueError(f"目标内容已变化 {target}")
    else:
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp) / "copy"
            shutil.copy2(source, staged)
            os.link(staged, target)
    store.record_download(key, row["course_id"], str(target), row["src_modified_utc"],
                          target.stat().st_size, now_utc(), layout_root=str(root.absolute()),
                          rule_directory=rule, archive=archive)
    if archive:
        finish_archive(store, key, root, target, *archive)


def run_layout(args):
    paths = AppPaths()
    execute = args.action == "apply"
    if not paths.db_path.exists():
        print("尚无本地附件记录")
        return int(bool(args.course))
    with lock(paths, "work"), closing(Store(paths.db_path)) as store:
        config = load_config(paths.config_path)
        reserved = set()
        planned = []
        counts = dict(复制=0, 归档=0, 已就位=0, 未处理=0)
        for course, rows in local_courses(store, args.course):
            try:
                layout = load_course_layout(paths.root / "courses", course.course_id)
            except (ValueError, OSError, TypeError) as exc:
                print(f"{course.course_id}：{exc}")
                counts["未处理"] += len(rows)
                continue
            if args.course is None and layout is None:
                continue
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
                        counts["归档"] += 1
                    source, target, index, rule, archive = placement(row, store, root, layout, reserved)
                    action = "已就位" if source == target else "复制"
                    match = f"规则 {index}" if index else "BB 目录"
                    print(f"{course.course_id} · {action} · {match}：{source} → {target}")
                    if archive:
                        print(f"  归档 → {archive[1]}")
                    planned.append((row, root, source, target, rule, archive, action))
                except (OSError, ValueError) as exc:
                    print(f"未处理 {row['local_path']}：{exc}")
                    counts["未处理"] += 1
        for row, root, source, target, rule, archive, action in planned:
            try:
                if execute:
                    apply_file(store, row, root, source, target, rule, archive)
                counts[action] += 1
                counts["归档"] += int(bool(archive))
            except (OSError, ValueError) as exc:
                print(f"未处理 {source}：{exc}")
                counts["未处理"] += 1
        print(("执行：" if execute else "预览：") + "，".join(f"{k} {v}" for k, v in counts.items()))
        return int(bool(counts["未处理"]))
