"""Online synchronization, course discovery and result persistence."""

from contextlib import closing

from .bbclient import BbClient
from .config import load_config, make_course_filter
from .course_layout import CourseLayouts
from .downloader import mirror
from .locking import lock
from .logging_setup import redact
from .notifier import MacNotifier, deliver_pending
from .outcome import RunResult, course_summary, render_run
from .scanner import ScanResult, scan
from .secrets import load_credentials
from .session import ensure_session, refresh_session
from .store import Store, now_utc
from .transport import CurlCffiTransport


def authenticated_client(paths, store, creds):
    transport = CurlCffiTransport()

    def relogin():
        refresh_session(transport, store, creds, paths.session_path, now_utc())

    identity = ensure_session(
        transport, store, creds, paths.session_path, now=now_utc(), verify=BbClient.verify_identity
    )
    return BbClient(transport, relogin=relogin, verified_identity=identity)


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


def _scan_report(
    client,
    store,
    notifier,
    *,
    now: str,
    course_filter=None,
    archive_weeks: int = 0,
    discovery=None,
    run_id=None,
) -> ScanResult:
    """登录后的扫描装配（client 已就绪，便于测试注入）。
    真实 client(含 clone) 并行抓取提速；测试用的 FakeClient 无 clone → 串行。"""
    discovery = discovery or Discovery(client)
    parallel = hasattr(client, "clone")
    result = scan(
        client,
        store,
        discovery.identity(),
        roster=discovery.roster,
        run_id=run_id,
        now=now,
        course_filter=course_filter,
        fetch_workers=6 if parallel else 1,
        client_factory=client.clone if parallel else None,
    )
    discovery.trees = result.trees
    result.archived = store.tasks.archive_overdue(now, archive_weeks) if archive_weeks else 0
    result.sent = deliver_pending(store, notifier, now)
    result.outstanding = len(store.tasks.outstanding_tasks())
    return result


def _record_course(store, course, result, outcome):
    code = course.course_id or course.id
    result.errors = [redact(message) for message in result.errors]
    outcome.courses[course.id] = result
    outcome.identities[course.id] = course.ref
    store.scans.register_courses([course])
    store.reports.record_mirror_status(
        outcome.run_id, course, result, course_summary(code, result), now_utc()
    )


def _sync_courses(client, store, cfg, outcome, discovery):
    layouts = CourseLayouts(cfg.download.dest)
    outcome.errors.extend(layouts.errors)
    if not layouts.entries:
        return
    for course in discovery.roster():
        if not course.is_active:
            continue
        code = course.course_id or course.id
        try:
            layout = layouts.lookup(code)
            if layout is None:
                continue
            result = mirror(
                client,
                store,
                course,
                cfg.download.dest,
                now=now_utc(),
                layout=layout,
                contents=discovery.trees.get(course.id),
            )
        except Exception as exc:
            from .files.result import MirrorResult

            result = MirrorResult(failed=1, errors=[str(exc)])
        _record_course(store, course, result, outcome)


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
        store.reports.interrupt_runs(now_utc())
        report = store.reports.begin_online(kind, now_utc())
        outcome = RunResult(run_id=report["run_id"])
        try:
            store.attachments.interrupt_transfers()
            client = authenticated_client(paths, store, load_credentials())
            discovery = Discovery(client)
            cfg = load_config(paths.config_path)
            if kind == "pull":
                course = pick_course([c for c in discovery.roster() if c.is_active], ref)
                code = course.course_id or course.id
                layouts = CourseLayouts(cfg.download.dest)
                layout = layouts.lookup(code)
                if layout is None and layouts.errors:
                    raise ValueError("\n".join(layouts.errors))
                from .placement import course_base

                base = course_base(course, dest or cfg.download.dest, layout, bool(dest))
                result = mirror(
                    client,
                    store,
                    course,
                    dest or cfg.download.dest,
                    now=now_utc(),
                    layout=layout,
                    explicit_dest=bool(dest),
                )
                outcome.destination = str(base)
                _record_course(store, course, result, outcome)
            else:
                try:
                    outcome.scan = _scan_report(
                        client,
                        store,
                        MacNotifier(),
                        discovery=discovery,
                        now=now_utc(),
                        run_id=outcome.run_id,
                        course_filter=make_course_filter(cfg),
                        archive_weeks=cfg.scan.archive_overdue_weeks,
                    )
                except Exception as exc:
                    outcome.errors.append(redact(f"扫描失败：{exc}"))
                if kind != "scan":
                    _sync_courses(client, store, cfg, outcome, discovery)
        except Exception as exc:
            outcome.errors.append(redact(str(exc)))
        finally:
            store.attachments.interrupt_transfers()
        report.update(state=outcome.state, message=render_run(outcome), finished_at=now_utc())
        store.reports.save_online(report)
        return outcome
