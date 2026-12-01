"""Online synchronization, course discovery and result persistence."""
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
from .scanner import ScanResult, scan
from .secrets import load_credentials
from .session import ensure_session, save_session
from .store import Store, now_utc
from .transport import CurlCffiTransport


def authenticated_client(paths, store, creds):
    transport = CurlCffiTransport()
    verified_identity = None

    def relogin():
        adfs_login(transport, creds)
        save_session(transport, paths.session_path)

    def verify(t):
        nonlocal verified_identity
        # get_me() 的 401 与网络错误同属 TransportError，此处先按响应状态区分。
        response = t.request("GET", f"{BB}{API}/users/me", headers={"Accept": "application/json"})
        if response.status == 401:
            return False
        if response.status != 200:
            raise TransportError(f"Blackboard 会话验证失败：HTTP {response.status}")
        identity = response.json()
        if not isinstance(identity, dict) or not identity.get("id"):
            raise TransportError("Blackboard 会话验证返回了无效的用户信息，请稍后重试")
        verified_identity = identity
        return True

    ensure_session(transport, store, creds, paths.session_path, now=now_utc(), verify=verify)
    return BbClient(transport, relogin=relogin, verified_identity=verified_identity)


class Discovery:
    def __init__(self, client):
        self.client = client
        self.uid = None
        self.courses = None
        self.trees = {}

    def identity(self):
        if self.uid is None:
            self.uid = self.client.get_me().id
        return self.uid

    def roster(self):
        if self.courses is None:
            self.courses = list(self.client.list_courses(self.identity()))
        return self.courses


def _scan_report(client, store, notifier, *, now: str, course_filter=None, archive_weeks: int = 0, discovery=None) -> ScanResult:
    """登录后的扫描装配（client 已就绪，便于测试注入）。
    真实 client(含 clone) 并行抓取提速；测试用的 FakeClient 无 clone → 串行。"""
    discovery = discovery or Discovery(client)
    parallel = hasattr(client, "clone")
    result = scan(
        client, store, discovery.identity(), roster=discovery.roster, trees=discovery.trees,
        now=now, course_filter=course_filter,
        fetch_workers=6 if parallel else 1,
        client_factory=client.clone if parallel else None,
    )
    result.archived = store.archive_overdue(now, archive_weeks) if archive_weeks else 0
    result.sent = deliver_pending(store, notifier, now)
    result.outstanding = len(store.outstanding_tasks())
    return result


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


def pick_course(courses: list, ref: str):
    """按编号(1 起)或课程代码子串选课。"""
    if ref.isdigit():
        i = int(ref)
        if 1 <= i <= len(courses):
            return courses[i - 1]
        raise ValueError(f"课程编号 {i} 超出范围（共 {len(courses)} 门）")
    matches = [c for c in courses if ref.lower() in (c.course_id or "").lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"未找到匹配课程: {ref}（用 bbsync courses 查看）")
    raise ValueError("匹配到多门：" + ", ".join(m.course_id for m in matches) + "，请用编号")


def run_online(paths, kind, *, ref=None, dest=None):
    """Run and record one attempt under the profile work lock."""
    if kind not in {"scan", "sync", "daemon", "pull"}:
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
            if kind == "pull":
                course = pick_course([c for c in discovery.roster() if c.is_active], ref)
                code = course.course_id or course.id
                layout = load_course_layout(paths.root / "courses", code)
                from .placement import course_base
                base = course_base(course, dest or cfg.download_dest, layout, bool(dest))
                result = mirror(client, store, course, dest or cfg.download_dest, now=now_utc(),
                                layout=layout, explicit_dest=bool(dest))
                result.errors = [redact(message) for message in result.errors]
                outcome.courses[code] = result
                outcome.destination = str(base)
                store.record_mirror_status(course, course_summary(code, result), bool(result.failed), now_utc())
            else:
                try:
                    outcome.scan = _scan_report(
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
