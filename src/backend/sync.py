"""One online attempt using the caller's locked profile."""
from contextlib import closing

from .auth import login as adfs_login
from .bbclient import API, BB, BbClient
from .config import load_config, load_course_layout, make_course_filter
from .downloader import mirror
from .errors import TransportError
from .locking import lock
from .logging_setup import redact
from .notifier import MacNotifier, deliver_pending
from .outcome import RunResult, course_summary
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


class Discovery:
    def __init__(self, client):
        self.client = client
        self.uid = None
        self.courses = None
        self.trees = {}

    def roster(self):
        if self.uid is None:
            self.uid = self.client.get_me().id
        if self.courses is None:
            self.courses = list(self.client.list_courses(self.uid))
        return self.courses


def _scan_report(client, store, notifier, *, now: str, course_filter=None, archive_weeks: int = 0, discovery=None):
    """登录后的扫描装配（client 已就绪，便于测试注入）。
    真实 client(含 clone) 并行抓取提速；测试用的 FakeClient 无 clone → 串行。"""
    discovery = discovery or Discovery(client)
    courses = discovery.roster()
    parallel = hasattr(client, "clone")
    result = scan(
        client, store, discovery.uid, courses=courses, trees=discovery.trees, now=now, course_filter=course_filter,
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
    return "\n".join(lines), result


def _sync_courses(client, store, paths, cfg, outcome, discovery):
    directory = paths.root / "courses"
    if not any(directory.glob("*.toml")):
        return
    for course in discovery.roster():
        if not course.is_active:
            continue
        code = course.course_id or course.id
        try:
            layout = load_course_layout(directory, code)
            if layout is None:
                continue
            result = mirror(client, store, course, cfg.download_dest, now=now_utc(), layout=layout,
                            contents=discovery.trees.get(course.id))
        except Exception as exc:
            from .downloader import MirrorResult
            result = MirrorResult(failed=1, errors=[str(exc)])
        result.errors = [redact(message) for message in result.errors]
        outcome.courses[code] = result
        store.record_mirror_status(course, course_summary(code, result), bool(result.failed), now_utc())


def run_online(paths, kind):
    """Run and record one attempt while the caller holds the profile work lock."""
    if kind not in {"scan", "sync", "daemon"}:
        raise ValueError(f"Unknown online run kind: {kind}")
    paths.ensure_dirs()
    with lock(paths, "work"), closing(Store(paths.db_path)) as store:
        report = store.begin_online(kind, now_utc())
        outcome = RunResult()
        try:
            store.interrupt_transfers()
            client = authenticated_client(paths, store, load_credentials())
            discovery = Discovery(client)
            cfg = load_config(paths.config_path)
            try:
                outcome.scan_message, outcome.scan = _scan_report(
                    client, store, MacNotifier(), discovery=discovery, now=now_utc(),
                    course_filter=make_course_filter(cfg), archive_weeks=cfg.archive_overdue_weeks,
                )
            except Exception as exc:
                outcome.errors.append(redact(f"扫描失败：{exc}"))
            if kind != "scan":
                _sync_courses(client, store, paths, cfg, outcome, discovery)
        except Exception as exc:
            outcome.errors.append(redact(str(exc)))
        finally:
            store.interrupt_transfers()
        report.update(state=outcome.state, message=outcome.render(), finished_at=now_utc())
        store.save_online(report)
        return outcome
