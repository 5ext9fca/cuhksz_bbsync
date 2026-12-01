from __future__ import annotations

from . import sync
from .cli_account import _authed
from .config import AppPaths
from .outcome import render_run


def run_scan(client, store, notifier, **kwargs) -> str:
    from .outcome import render_scan

    return render_scan(sync._scan_report(client, store, notifier, **kwargs))


def format_courses(courses: list) -> str:
    if not courses:
        return "没有在读课程"
    return "\n".join(f"[{i}] {c.course_id}" for i, c in enumerate(courses, 1))


def exit_code(result):
    return {"ok": 0, "partial": 3, "failed": 1}[result.state]


def cmd_scan(_args) -> int:
    result = sync.run_online(AppPaths(), "scan")
    print(render_run(result))
    return exit_code(result)


def cmd_courses(_args) -> int:
    with _authed() as (client, _store, _paths):
        me = client.get_me()
        active = [c for c in client.list_courses(me.id) if c.is_active]
        print(format_courses(active))
    return 0


def cmd_download(args) -> int:
    result = sync.run_online(AppPaths(), "pull", ref=args.ref, dest=args.dest)
    print(render_run(result))
    return exit_code(result)


def cmd_sync(_args):
    result = sync.run_online(AppPaths(), "sync")
    print(render_run(result))
    return exit_code(result)
