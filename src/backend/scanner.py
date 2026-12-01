"""扫描编排：两段式——并行抓取(网络) + 串行 diff/写库(保证无漏/无重)。

抓取阶段每个线程用独立 client(clone)，互不共享 curl 会话；store 只在串行阶段触碰。
维度(columns/announcements/contents)独立 try/except：失败记 failure 并跳过该维度的
diff/基线/通知(不污染)；某维度完整成功且基线未建 → 只写快照并建立基线(冷启动静默)。
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from .diff import diff_announcements, diff_columns, diff_contents
from .models import Course, CourseRef
from .store import now_utc


@dataclass
class DimensionResult:
    course: CourseRef
    dimension: str
    state: str
    error: str | None = None


@dataclass
class ScanResult:
    trees: dict[str, list] = field(default_factory=dict)
    sent: int = 0
    archived: int = 0
    outstanding: int = 0
    new_events: int = 0
    courses_scanned: int = 0
    dimensions: list[DimensionResult] = field(default_factory=list)

    @property
    def failures(self) -> list[str]:
        return [item.error for item in self.dimensions if item.error is not None]


@dataclass
class _Failed:
    message: str


@dataclass
class _Bundle:
    course: Course
    columns: tuple[list, dict] | _Failed
    announcements: list | _Failed
    contents: list | _Failed | None  # None means content scanning was disabled.


def _fetch_course(client, course: Course, uid: str, include_contents: bool) -> _Bundle:
    try:
        cols = client.list_columns(course.id)
        columns = cols, {c.id: client.get_column_status(course.id, c.id, uid) for c in cols}
    except Exception as exc:
        columns = _Failed(f"{course.course_id}/columns: {type(exc).__name__}")
    try:
        announcements = client.list_announcements(course.id)
    except Exception as exc:
        announcements = _Failed(f"{course.course_id}/announcements: {type(exc).__name__}")
    contents = None
    if include_contents:
        try:
            contents = list(client.walk_contents(course.id))
        except Exception as exc:
            contents = _Failed(f"{course.course_id}/contents: {type(exc).__name__}")
    return _Bundle(course, columns, announcements, contents)


def scan(
    client,
    store,
    uid: str,
    *,
    now: str,
    roster=None,
    run_id=None,
    current_terms: set[str] | None = None,
    course_filter: Callable[[Course], bool] | None = None,
    include_contents: bool = True,
    fetch_workers: int = 1,
    client_factory: Callable[[], object] | None = None,
    finished_at_fn: Callable[[], str] | None = None,
) -> ScanResult:
    completion_time = finished_at_fn or now_utc
    scan_id = store.scans.start_scan(now, run_id)
    res = ScanResult()

    try:
        courses = [c for c in (roster() if roster else client.list_courses(uid)) if c.is_active]
        store.scans.register_courses(courses)
        if current_terms is not None:
            courses = [c for c in courses if c.term_id in current_terms]
        if course_filter is not None:
            courses = [c for c in courses if course_filter(c)]
        res.courses_scanned = len(courses)

        # ---- 阶段一：抓取(可并行；每线程独立 client) ----
        def _fetch(course: Course) -> _Bundle:
            c = client_factory() if (client_factory and fetch_workers > 1) else client
            return _fetch_course(c, course, uid, include_contents)

        if fetch_workers > 1 and client_factory and len(courses) > 1:
            with ThreadPoolExecutor(max_workers=fetch_workers) as ex:
                bundles = list(ex.map(_fetch, courses))
        else:
            bundles = [_fetch(c) for c in courses]

        # ---- 阶段二：串行 diff + 写库(保证不变量) ----
        store.scans.save_roster(courses, scan_id)
        for b in bundles:
            for dimension, data in (
                ("columns", b.columns),
                ("announcements", b.announcements),
                ("contents", b.contents),
            ):
                if isinstance(data, _Failed):
                    store.scans.record_issue(scan_id, b.course.id, dimension, data.message)
                    result = DimensionResult(b.course.ref, dimension, "failed", data.message)
                elif data is not None:
                    if dimension == "contents":
                        res.trees[b.course.id] = data
                    res.new_events += _apply(store, b.course, dimension, data, scan_id, now)
                    result = DimensionResult(b.course.ref, dimension, "success")
                else:
                    result = DimensionResult(b.course.ref, dimension, "disabled")
                res.dimensions.append(result)

        store.scans.finish_scan(scan_id, "partial" if res.failures else "ok", completion_time())
    except BaseException:
        store.scans.finish_scan(scan_id, "failed", completion_time())
        raise
    return res


def _apply(store, course, dimension, data, scan_id, now):
    cid = course.id
    kind = {"columns": "column", "announcements": "announcement", "contents": "content"}[dimension]
    known = store.scans.known_entities(cid, kind)
    options = dict(cid=cid, suppress=not store.scans.baseline_established(cid, dimension))
    if dimension == "columns":
        columns, statuses = data
        changes = diff_columns(known, columns, statuses, course_code=course.course_id, **options)
    elif dimension == "announcements":
        changes = diff_announcements(known, data, **options)
    else:
        changes = diff_contents(known, [content for _, content in data], **options)
    return store.scans.apply_dimension(changes, now, cid, dimension, scan_id)
