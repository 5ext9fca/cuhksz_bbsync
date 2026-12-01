from __future__ import annotations

import argparse
import getpass
import sys
from contextlib import contextmanager

from . import sync
from .auth import login as adfs_login
from .bbclient import BbClient
from .cli_local import _local_store, cmd_dashboard
from .config import AppPaths
from .secrets import Credentials, load_credentials, store_credentials
from .session import invalidate_session
from .store import Store
from .transport import Transport


def _identity_summary(client: BbClient) -> str:
    me = client.get_me()
    courses = client.list_courses(me.id)
    active = [c for c in courses if c.is_active]
    name = me.given_name or me.user_name
    return f"已登录：{name}（uid={me.id}）\n课程：共 {len(courses)} 门，在读 {len(active)} 门"


@contextmanager
def _authed():
    creds = load_credentials()
    paths = AppPaths()
    with _local_store(paths) as store:
        yield sync.authenticated_client(paths, store, creds), store, paths


def run_whoami(transport: Transport, creds: Credentials, login_fn=adfs_login) -> str:
    login_fn(transport, creds)
    return _identity_summary(BbClient(transport))


def resolve_setup_credentials(env: dict, stdin_text: str | None = None):
    """非交互获取凭据：优先环境变量 BBSYNC_USERNAME/PASSWORD，其次 stdin 两行。
    都没有则返回 (None, None)，由调用方回退到交互式。"""
    u = env.get("BBSYNC_USERNAME")
    p = env.get("BBSYNC_PASSWORD")
    if u and p:
        return u, p
    if stdin_text:
        lines = [ln.strip() for ln in stdin_text.splitlines() if ln.strip()]
        if len(lines) >= 2:
            return lines[0], lines[1]
    return None, None


def reset_local_auth(paths: AppPaths) -> None:
    """保存新凭据后清除旧会话与认证失败记录，保留课程和任务数据。"""
    paths.ensure_dirs()
    store = Store(paths.db_path)
    try:
        # 先使旧账号的 cookie 失效；无法清除时保留熔断状态。
        invalidate_session(paths.session_path)
        store.auth.reset_auth_failures()
    finally:
        store.close()


def cmd_setup(args) -> int:
    import os

    from .cli import main

    stdin_text = sys.stdin.read() if getattr(args, "stdin", False) else None
    username, password = resolve_setup_credentials(os.environ, stdin_text)
    interactive = not (username and password) and sys.stdin.isatty() and not args.stdin
    if not (username and password):
        username = input("学校账号(形如 学号@link.cuhk.edu.cn): ").strip()
        password = getpass.getpass("密码（输入不回显）: ")
    store_credentials(username, password)
    try:
        reset_local_auth(AppPaths())
    except Exception as exc:
        raise RuntimeError(
            f"凭据已保存，但旧登录状态重置失败：{exc}；请检查本机数据目录后重新运行 bbsync setup。"
        ) from exc
    if interactive:
        print("凭据已保存，正在验证登录。")
        try:
            cmd_whoami(args)
        except Exception as exc:
            raise RuntimeError(
                f"验证失败：{exc}。可用 bbsync whoami 重试或 bbsync setup 更换账号。"
            ) from exc
        if input("立即同步并打开看板？[Y/n] ").strip().lower() in ("", "y", "yes"):
            result = main(["sync"])
            if result not in (0, 3):
                print("可用 bbsync sync 重试，或用 bbsync dashboard 查看已有结果。")
                return result
            return cmd_dashboard(argparse.Namespace(port=None)) or result
        print("稍后可运行 bbsync sync 和 bbsync dashboard。")
        return 0
    print("已存入系统凭据存储，并重置旧登录状态。请运行 bbsync whoami 验证账号密码。")
    return 0


def cmd_whoami(_args) -> int:
    with _authed() as (client, _, _paths):
        print(_identity_summary(client))
    return 0
