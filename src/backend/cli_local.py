from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import timedelta

from .config import DEFAULT_CONFIG_TOML, AppPaths, load_config
from .store import Store, now_utc, parse_utc


@contextmanager
def _local_store(paths):
    paths.ensure_dirs()
    with closing(Store(paths.db_path)) as store:
        yield store


def format_tasks(tasks: list[dict], now: str) -> str:
    """带稳定任务键和完成标记的作业清单。"""
    if not tasks:
        return "没有需要跟踪的作业 🎉"
    now_dt = parse_utc(now)
    lines = []
    for t in tasks:
        mark = "✓" if t.get("done") else "○"
        due = parse_utc(t["due_utc"])
        local = due + timedelta(hours=8)
        if t.get("done"):
            tag = ""
        else:
            delta_h = (due - now_dt).total_seconds() / 3600
            tag = "[逾期] " if delta_h < 0 else ("[紧急] " if delta_h <= 24 else "")
        course = t.get("course") or t["course_id"]
        lines.append(
            f"[{t['entity_key']}] {mark} {tag}{local.strftime('%m-%d %H:%M')}  {t['name']}  ({course})"
        )
    return "\n".join(lines)


def run_mark_done(store, key: str, done: bool, now: str) -> str:
    t = next((task for task in store.tasks.actionable_tasks() if task["entity_key"] == key), None)
    if t is None:
        raise ValueError(f"找不到可操作任务 {key}，请运行 bbsync tasks 查看")
    store.tasks.mark_manual_done(t["entity_key"], done, now)
    state = "已完成 ✓" if done else "未完成 ○"
    return f"已将 [{key}] {t['name']}（{t['course_id']}）标记为{state}"


def format_pending(items: list[dict]) -> str:
    if not items:
        return "没有已提交待批改的作业 ✓"
    lines = ["已提交待批改（等待出分）："]
    for i, t in enumerate(items, 1):
        wd = t.get("waited_days")
        tag = ""
        if wd is not None:
            tag = f"  · 已等 {wd} 天" + ("，可催老师" if wd >= 14 else "")
        course = t.get("course") or t["course_id"]
        lines.append(f"[{i}] {t['name']}  ({course}){tag}")
    return "\n".join(lines)


def cmd_config(_args) -> int:
    paths = AppPaths()
    paths.ensure_dirs()
    if not paths.config_path.exists():
        paths.config_path.write_text(DEFAULT_CONFIG_TOML, encoding="utf-8")
        print(f"已生成默认配置：{paths.config_path}")
    cfg = load_config(paths.config_path)
    print(f"配置文件：{paths.config_path}")
    print(f"  include(白名单)={cfg.scan.include}  exclude(黑名单)={cfg.scan.exclude}")
    print(
        f"  归档逾期周数={cfg.scan.archive_overdue_weeks}  下载目录={cfg.download.dest}  端口={cfg.dashboard.port}"
    )
    return 0


def cmd_find(args) -> int:
    with _local_store(AppPaths()) as store:
        hits = store.attachments.search_downloads(args.kw)
    if not hits:
        print(f"未找到匹配 '{args.kw}' 的已下载文件（先用 bbsync files pull <课程> 下载课件）")
    else:
        print("\n".join(hits))
    return 0


def cmd_doctor(_args) -> int:
    from .ops import run_doctor

    paths = AppPaths()
    paths.ensure_dirs()
    print(run_doctor(paths))
    return 0


def cmd_uninstall(args) -> int:
    from .ops import run_uninstall

    paths = AppPaths()
    if not args.yes:
        extra = "、本地数据库" if args.purge_db else ""
        ans = input(f"将清除钥匙串凭据与会话缓存{extra}。确定? [y/N] ").strip().lower()
        if ans != "y":
            print("已取消")
            return 0
    print(run_uninstall(paths, purge_db=args.purge_db))
    return 0


def cmd_dashboard(args) -> int:
    import contextlib
    import webbrowser

    from .dashboard import discover_or_start

    httpd, port = discover_or_start(AppPaths(), args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"任务清单：{url}" + ("（Ctrl-C 退出）" if httpd else ""), flush=True)
    with contextlib.suppress(Exception):
        webbrowser.open(url)
    if httpd is None:
        return 0
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        httpd.server_close()
    return 0


def cmd_tasks(_args) -> int:
    with _local_store(AppPaths()) as store:
        print(format_tasks(store.tasks.actionable_tasks(), now_utc()))
    return 0


def cmd_pending(_args) -> int:
    with _local_store(AppPaths()) as store:
        print(format_pending(store.tasks.submitted_ungraded()))
    return 0


def cmd_done(args) -> int:
    with _local_store(AppPaths()) as store:
        print(run_mark_done(store, args.key, done=True, now=now_utc()))
    return 0


def cmd_undone(args) -> int:
    with _local_store(AppPaths()) as store:
        print(run_mark_done(store, args.key, done=False, now=now_utc()))
    return 0


def cmd_daemon(args):
    import signal

    from .daemon import run_daemon
    from .service import manage

    if args.action:
        return manage(args.action, AppPaths())

    def terminate(_signal, _frame):
        raise SystemExit(0)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        return run_daemon(AppPaths())
    finally:
        signal.signal(signal.SIGTERM, previous)
