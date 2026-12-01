"""Local download name reconciliation."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from .config import AppPaths


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def candidates(original):
    yield original
    index = 2
    while True:
        yield original.with_name(f"{original.stem} ({index}){original.suffix}")
        index += 1


def clean_name(path, key):
    attachment = key.rsplit(":", 1)[-1].strip("_")
    match = re.fullmatch(r"(.+)_" + re.escape(attachment) + r"(?:_[2-9]\d*|_1\d+)?", path.stem)
    return path.with_name(match[1] + path.suffix) if match else None


def archive_reservations(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_archive'").fetchone():
        return set(), set()
    keys, paths = set(), set()
    for key, current, source, destination in db.execute(
        "SELECT att_key,current_path,source,destination FROM pending_archive"
    ):
        keys.add(key)
        paths.update(map(Path, (current, source, destination)))
    return keys, paths


def plan(db):
    rows = db.execute("SELECT att_key, local_path FROM download ORDER BY att_key").fetchall()
    reserved = {Path(path) for _, path in rows}
    pending, archive_paths = archive_reservations(db)
    reserved.update(archive_paths)
    changes = []
    skipped = []

    def add(key, source, original, checksum):
        for target in candidates(original):
            if target in reserved or target.is_symlink():
                continue
            if not target.exists() or target.is_file() and digest(target) == checksum:
                break
        reserved.add(target)
        changes.append(dict(key=key, old=str(source), new=str(target), sha256=checksum,
                            action="merge" if target.exists() else "rename"))

    for key, name in rows:
        source = Path(name)
        original = clean_name(source, key)
        if original is None:
            continue
        if key in pending or source in archive_paths:
            skipped.append(f"{name}（待办归档）")
            continue
        if source.is_symlink() or not source.is_file() or source.resolve() != source:
            skipped.append(name)
            continue
        checksum = digest(source)
        add(key, source, original, checksum)
    return changes, skipped


def apply_entry(db, entry):
    old, new = Path(entry["old"]), Path(entry["new"])
    checksum, key = entry["sha256"], entry["key"]
    pending, paths = archive_reservations(db)
    if key in pending or old in paths or new in paths:
        raise ValueError(f"路径涉及待办归档：{old} → {new}")
    for path in (old, new):
        if path.resolve() != path or path.exists() and (not path.is_file() or digest(path) != checksum):
            raise ValueError(f"文件已变化：{path}")
    if db.execute("SELECT 1 FROM download WHERE local_path IN (?, ?) AND att_key IS NOT ?",
                  (str(old), str(new), key)).fetchone():
        raise ValueError(f"映射已变化：{old}")
    if key:
        row = db.execute("SELECT local_path FROM download WHERE att_key=?", (key,)).fetchone()
        if not row or row[0] not in (str(old), str(new)):
            raise ValueError(f"映射已变化：{old}")
    if not new.exists():
        os.link(old, new)
    if key:
        with db:
            db.execute("UPDATE download SET local_path=? WHERE att_key=?", (str(new), key))
    old.unlink(missing_ok=True)


def repair(args):
    paths = AppPaths()
    if not paths.db_path.exists():
        print("没有下载数据库。")
        return 0
    with sqlite3.connect(paths.db_path) as db:
        journal = paths.root / "filename-repair.json"
        if journal.exists():
            run = Path(json.loads(journal.read_text()))
            changes, skipped = json.loads((run / "mapping.json").read_text())
        else:
            changes, skipped = plan(db)
            if changes and args.apply:
                run = Path(tempfile.mkdtemp(prefix="filename-backup-", dir=paths.root))
                with sqlite3.connect(run / "state.db") as backup:
                    db.backup(backup)
                (run / "mapping.json").write_text(json.dumps([changes, skipped], ensure_ascii=False, indent=2))
                temp = journal.with_suffix(".tmp")
                temp.write_text(json.dumps(str(run)))
                temp.replace(journal)
        for entry in changes:
            print(f"{entry['action']} {entry['old']} -> {entry['new']}")
            if args.apply:
                apply_entry(db, entry)
        if changes and args.apply:
            journal.unlink()
            print(f"备份与映射清单：{run}")
        for path in skipped:
            print(f"跳过：{path}")
        print(f"映射 {sum(bool(e['key']) for e in changes)}，旧版副本 {sum(not e['key'] for e in changes)}，跳过 {len(skipped)}")
    return 0
