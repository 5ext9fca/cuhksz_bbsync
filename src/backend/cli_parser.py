from __future__ import annotations

import argparse
from pathlib import Path

from .cli_account import cmd_setup, cmd_whoami
from .cli_local import (
    cmd_config,
    cmd_daemon,
    cmd_dashboard,
    cmd_doctor,
    cmd_done,
    cmd_find,
    cmd_pending,
    cmd_tasks,
    cmd_undone,
    cmd_uninstall,
)
from .cli_online import cmd_courses, cmd_download, cmd_scan, cmd_sync
from .platform import default_download_dir

DEFAULT_DEST = default_download_dir()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bbsync")
    sub = p.add_subparsers(dest="cmd", required=True)
    from .filenames import repair

    names = sub.add_parser("repair-filenames", help="预览或修复下载文件名及本地映射")
    names.add_argument("--apply", action="store_true", help="备份并执行迁移")
    names.set_defaults(fn=repair)
    sub.add_parser("sync", help="扫描动态并同步已配置的课程").set_defaults(fn=cmd_sync)
    daemon = sub.add_parser("daemon", help="定时同步或管理后台服务")
    daemon.add_argument("action", nargs="?", choices=["install", "status", "restart", "uninstall"])
    daemon.add_argument("--home", help=argparse.SUPPRESS)
    daemon.set_defaults(fn=cmd_daemon)
    p_setup = sub.add_parser("setup", help="录入并保存学校账号密码到钥匙串")
    p_setup.add_argument("--stdin", action="store_true", help="从 stdin 读两行(账号/密码)，非交互")
    p_setup.set_defaults(fn=cmd_setup)
    sub.add_parser("whoami", help="登录并打印身份与课程数").set_defaults(fn=cmd_whoami)
    sub.add_parser("scan", help="扫描 BB，检测新作业/改期/公告/出分并通知").set_defaults(
        fn=cmd_scan
    )
    sub.add_parser("tasks", help="列出可跟踪作业(任务键 + ○/✓)").set_defaults(fn=cmd_tasks)
    sub.add_parser("pending", help="查看已提交但未出分的作业").set_defaults(fn=cmd_pending)
    p_done = sub.add_parser("done", help="按任务键标记为已完成")
    p_done.add_argument("key", help="bbsync tasks 显示的任务键")
    p_done.set_defaults(fn=cmd_done)
    p_undone = sub.add_parser("undone", help="按任务键改回未完成")
    p_undone.add_argument("key", help="bbsync tasks 显示的任务键")
    p_undone.set_defaults(fn=cmd_undone)
    p_dash = sub.add_parser("dashboard", help="启动本地任务清单网页(浏览器查看/勾选)")
    p_dash.add_argument("--port", type=int, help="端口(默认 8765)")
    p_dash.set_defaults(fn=cmd_dashboard)
    sub.add_parser("courses", help="列出在读课程(编号)").set_defaults(fn=cmd_courses)
    files = sub.add_parser("files", help="下载或整理课件").add_subparsers(
        dest="action", required=True
    )
    p_dl = files.add_parser("pull", help="增量镜像某课程的全部课件")
    p_dl.add_argument("ref", help="课程编号(见 bbsync courses)或课程代码子串")
    p_dl.add_argument("--dest", help=f"下载目录(默认 {DEFAULT_DEST})")
    p_dl.set_defaults(fn=cmd_download)
    p_find = sub.add_parser("find", help="在已下载课件中按关键词检索(本地, 不联网)")
    p_find.add_argument("kw", help="文件名/路径/课程 关键词")
    p_find.set_defaults(fn=cmd_find)
    from .snapshot import run_snapshot

    config = sub.add_parser("config", help="查看配置或管理配置快照")
    config.set_defaults(fn=cmd_config)
    actions = config.add_subparsers(dest="action")
    from .local_layout import run_layout

    for action, description in (("preview", "预览课件整理"), ("apply", "离线整理本地课件")):
        command = files.add_parser(action, help=description)
        command.add_argument("course", nargs="?", help="本地课程代码")
        command.set_defaults(fn=run_layout)
    for action, help_text in (("export", "导出配置快照"), ("import", "合并导入配置快照")):
        command = actions.add_parser(action, help=help_text)
        command.add_argument("snapshot", type=Path, metavar="ZIP")
        command.add_argument("--yes", action="store_true", help="同意覆盖已有文件")
        command.set_defaults(fn=run_snapshot)
    sub.add_parser("doctor", help="健康自检(凭据/会话/数据库/端口)").set_defaults(fn=cmd_doctor)
    p_un = sub.add_parser("uninstall", help="清除凭据/会话(可选数据库)")
    p_un.add_argument("--purge-db", action="store_true", help="同时删除本地数据库")
    p_un.add_argument("--yes", action="store_true", help="跳过确认")
    p_un.set_defaults(fn=cmd_uninstall)
    return p
