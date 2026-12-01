"""One online attempt using the caller's locked profile."""
from contextlib import closing

from .auth import login as adfs_login
from .bbclient import API, BB, BbClient
from .config import load_config, load_course_layout, make_course_filter
from .downloader import mirror
from .errors import TransportError
from .logging_setup import redact
from .notifier import MacNotifier, deliver_pending
from .scanner import scan
from .secrets import load_credentials
from .session import ensure_session, save_session
from .store import Store, now_utc
from .transport import CurlCffiTransport


def authenticated_client(paths, store, creds):
    transport = CurlCffiTransport()

    def relogin():
        adfs_login(transport, creds)
        save_session(transport, paths.session_path)

    def verify(t):
        # get_me() 的 401 与网络错误同属 TransportError，此处先按响应状态区分。
        response = t.request("GET", f"{BB}{API}/users/me", headers={"Accept": "application/json"})
        if response.status == 401:
            return False
        if response.status != 200:
            raise TransportError(f"Blackboard 会话验证失败：HTTP {response.status}")
        identity = response.json()
        if not isinstance(identity, dict) or not identity.get("id"):
            raise TransportError("Blackboard 会话验证返回了无效的用户信息，请稍后重试")
        return True

    ensure_session(transport, store, creds, paths.session_path, now=now_utc(), verify=verify)
    return BbClient(transport, relogin=relogin)


def _scan_report(client, store, notifier, *, now: str, course_filter=None, archive_weeks: int = 0) -> tuple[str, bool]:
    """登录后的扫描装配（client 已就绪，便于测试注入）。
    真实 client(含 clone) 并行抓取提速；测试用的 FakeClient 无 clone → 串行。"""
    me = client.get_me()
    parallel = hasattr(client, "clone")
    result = scan(
        client, store, me.id, now=now, course_filter=course_filter,
        fetch_workers=6 if parallel else 1,
        client_factory=client.clone if parallel else None,
    )
    archived = store.archive_overdue(now, archive_weeks) if archive_weeks else 0
    sent = deliver_pending(store, notifier, now)
    outstanding = store.outstanding_tasks()
    lines = [
        f"扫描完成：{result.courses_scanned} 门在读课，新事件 {result.new_events}，已推送 {sent}。"
    ]
    if result.failures:
        lines.append(f"⚠ 部分维度失败 {len(result.failures)} 处：{'; '.join(result.failures[:5])}")
    if archived:
        lines.append(f"已归档 {archived} 个逾期旧作业")
    lines.append(f"未完成作业：{len(outstanding)} 项（bbsync tasks 查看）")
    return "\n".join(lines), bool(result.failures)


def _sync_courses(client, store, paths, cfg, summary, failed, scan_error):
    any_mirror_success = False
    lines = [summary]
    directory = paths.root / "courses"
    if any(directory.glob("*.toml")):
        try:
            courses = client.list_courses(client.get_me().id)
        except Exception as exc:
            if scan_error:
                raise
            return f"{summary}\n附件整理失败：无法读取课程列表（{exc}）", True
        for course in courses:
            if not course.is_active:
                continue
            try:
                layout = load_course_layout(directory, course.course_id or course.id)
                if layout is None:
                    continue
                result = mirror(client, store, course, cfg.download_dest, now=now_utc(), layout=layout)
                failed |= bool(result.failed)
                lines.append(f"{course.course_id}：下载 {result.downloaded}，复制 {result.copied}，归档 {result.archived}，"
                             f"跳过 {result.skipped}，失败 {result.failed}")
                store.record_mirror_status(course, lines[-1], bool(result.failed), now_utc())
                any_mirror_success |= not result.failed or bool(result.downloaded + result.copied + result.skipped)
                lines.extend(result.errors[:5])
            except Exception as exc:
                store.record_mirror_status(course, type(exc).__name__, True, now_utc())
                lines.append(f"{course.course_id}：{exc}")
                failed = True
    if scan_error and not any_mirror_success:
        raise RuntimeError("\n".join(lines)) from scan_error
    return "\n".join(lines), failed


def run_online(paths, kind):
    """Run and record one attempt while the caller holds the profile work lock."""
    if kind not in {"scan", "sync", "daemon"}:
        raise ValueError(f"Unknown online run kind: {kind}")
    paths.ensure_dirs()
    with closing(Store(paths.db_path)) as store:
        report = store.begin_online(kind, now_utc())
        try:
            client = authenticated_client(paths, store, load_credentials())
            cfg = load_config(paths.config_path)
            scan_error = None
            try:
                summary, partial = _scan_report(
                    client, store, MacNotifier(), now=now_utc(),
                    course_filter=make_course_filter(cfg), archive_weeks=cfg.archive_overdue_weeks,
                )
            except Exception as exc:
                if kind == "scan":
                    raise
                scan_error = exc
                summary, partial = f"扫描失败：{exc}", True
            if kind != "scan":
                summary, partial = _sync_courses(client, store, paths, cfg, summary, partial, scan_error)
        except Exception as exc:
            report.update(state="failed", message=redact(str(exc)), finished_at=now_utc())
            store.save_online(report)
            raise
        report.update(state="partial" if partial else "ok", message=redact(summary), finished_at=now_utc())
        store.save_online(report)
        return summary, partial
