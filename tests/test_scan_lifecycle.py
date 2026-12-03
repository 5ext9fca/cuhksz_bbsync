import sqlite3

import pytest

from bbsync import scanner
from bbsync.models import Column, ColumnStatus, Course
from bbsync.store import Store

PREVIOUS = "2026-09-07T04:00:00.000Z"
STARTED = "2026-09-08T04:00:00.000Z"
FINISHED = "2026-09-08T04:03:00.000Z"
UID = "fictional_user"


def course(cid="fictional_course"):
    return Course(
        id=cid,
        code="DEMO101",
        name="示例课程",
        term_id="fictional_term",
        role="Student",
        availability="Yes",
        ultra_status="Classic",
    )


class FixtureClient:
    def __init__(self, *, courses=None, columns=None, failure=None):
        self.courses = [course()] if courses is None else courses
        self.columns = [] if columns is None else columns
        self.failure = failure

    def list_courses(self, uid):
        if self.failure == "listing":
            raise RuntimeError("fictional listing failure")
        return self.courses

    def list_columns(self, cid):
        if self.failure == "columns":
            raise RuntimeError("fictional columns failure")
        return self.columns

    def get_column_status(self, cid, colid, uid):
        return ColumnStatus("None")

    def list_announcements(self, cid):
        return []

    def walk_contents(self, cid):
        return iter(())


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path / "fictional.db")
    try:
        yield value
    finally:
        value.close()


def latest_run(store):
    return dict(store._conn.execute("SELECT * FROM scan_run ORDER BY id DESC LIMIT 1").fetchone())


@pytest.mark.parametrize("failure", ["listing", "clone", "write"])
def test_scan_failure_is_finalized_and_reraised(store, failure):
    client = FixtureClient(
        courses=[course(), course("fictional_other")],
        columns=[Column("fictional_column", "示例作业", FINISHED)],
        failure=failure,
    )
    options = {}
    error = RuntimeError
    if failure == "clone":

        def fail_clone():
            raise RuntimeError("fictional clone failure")

        options.update(fetch_workers=2, client_factory=fail_clone)
    elif failure == "write":
        store._conn.execute(
            "CREATE TRIGGER reject_fixture BEFORE INSERT ON seen_entity "
            "BEGIN SELECT RAISE(ABORT, 'fictional write failure'); END"
        )
        error = sqlite3.IntegrityError

    with pytest.raises(error, match=f"fictional {failure} failure"):
        scanner.scan(client, store, UID, now=STARTED, **options)

    row = latest_run(store)
    assert row["status"] == "failed"
    assert row["started_at"] == STARTED
    assert row["finished_at"] is not None
    assert store.scans.last_scan_time() is None


def test_scan_completion_clock_does_not_retime_events_or_snapshots(store):
    store.scans.establish_baseline("fictional_course", "columns", PREVIOUS)
    client = FixtureClient(columns=[Column("fictional_column", "示例作业", FINISHED)])

    result = scanner.scan(
        client,
        store,
        UID,
        now=STARTED,
        finished_at_fn=lambda: FINISHED,
    )

    row = latest_run(store)
    assert (row["started_at"], row["finished_at"], row["status"]) == (
        STARTED,
        FINISHED,
        "ok",
    )
    assert result.new_events == 1
    assert store.notifications.claim_pending_events(FINISHED)[0]["created_at"] == STARTED
    assert store._conn.execute("SELECT created_at FROM seen_entity").fetchone()[0] == STARTED
    assert (
        store._conn.execute(
            "SELECT established_at FROM course_baseline WHERE dimension='announcements'"
        ).fetchone()["established_at"]
        == STARTED
    )
    assert store.scans.last_scan_time() == FINISHED


def test_default_clock_is_read_after_scan_work(store, monkeypatch):
    clock_calls = []

    def completion_time():
        assert store.scans.baseline_established("fictional_course", "columns")
        clock_calls.append(True)
        return FINISHED

    monkeypatch.setattr(scanner, "now_utc", completion_time, raising=False)
    scanner.scan(FixtureClient(), store, UID, now=STARTED)

    assert latest_run(store)["finished_at"] == FINISHED
    assert clock_calls == [True]


def test_failure_records_its_completion_time(store):
    with pytest.raises(RuntimeError, match="fictional listing failure"):
        scanner.scan(
            FixtureClient(failure="listing"),
            store,
            UID,
            now=STARTED,
            finished_at_fn=lambda: FINISHED,
        )

    row = latest_run(store)
    assert (row["started_at"], row["finished_at"], row["status"]) == (
        STARTED,
        FINISHED,
        "failed",
    )


@pytest.mark.parametrize("courses", [[], [course()]])
def test_scan_without_changes_still_refreshes_completion_time(store, courses):
    previous_id = store.scans.start_scan(PREVIOUS)
    store.scans.finish_scan(previous_id, "ok", PREVIOUS)

    result = scanner.scan(
        FixtureClient(courses=courses),
        store,
        UID,
        now=STARTED,
        finished_at_fn=lambda: FINISHED,
    )

    assert result.new_events == 0
    assert result.courses_scanned == len(courses)
    assert latest_run(store)["status"] == "ok"
    assert store.scans.last_scan_time() == FINISHED


def test_partial_scan_keeps_successful_dimensions_and_refreshes_time(store):
    result = scanner.scan(
        FixtureClient(failure="columns"),
        store,
        UID,
        now=STARTED,
        finished_at_fn=lambda: FINISHED,
    )

    assert result.failures == ["DEMO101/columns: RuntimeError"]
    assert latest_run(store)["status"] == "partial"
    assert not store.scans.baseline_established("fictional_course", "columns")
    assert store.scans.baseline_established("fictional_course", "announcements")
    assert store.scans.last_scan_time() == FINISHED


@pytest.mark.parametrize("status", ["ok", "partial", "success"])
def test_last_scan_ignores_newer_failed_and_running_attempts(store, status):
    completed_id = store.scans.start_scan(PREVIOUS)
    store.scans.finish_scan(completed_id, status, PREVIOUS)
    failed_id = store.scans.start_scan(STARTED)
    store.scans.finish_scan(failed_id, "failed", FINISHED)
    store.scans.start_scan(FINISHED)

    assert store.scans.last_scan_time() == PREVIOUS


def test_last_scan_is_absent_when_only_failed_or_running_attempts_exist(store):
    failed_id = store.scans.start_scan(STARTED)
    store.scans.finish_scan(failed_id, "failed", FINISHED)
    store.scans.start_scan(FINISHED)

    assert store.scans.last_scan_time() is None


def test_report_distinguishes_empty_success_and_stale_failure(store):
    first = store.reports.begin_online("scan", PREVIOUS)
    scanner.scan(
        FixtureClient(),
        store,
        UID,
        now=PREVIOUS,
        run_id=first["run_id"],
        finished_at_fn=lambda: PREVIOUS,
    )
    report = store.reports.begin_online("sync", STARTED)
    scanner.scan(
        FixtureClient(failure="columns"),
        store,
        UID,
        now=STARTED,
        run_id=report["run_id"],
        finished_at_fn=lambda: FINISHED,
    )
    store.reports.save_online(dict(report, state="partial", finished_at=FINISHED))
    dimensions = {r["dimension"]: r for r in store.reports.online_report()["dimensions"]}
    assert dimensions["columns"]["updated"] == PREVIOUS
    assert dimensions["columns"]["error"]
    assert dimensions["announcements"]["updated"] == FINISHED
    assert "error" not in dimensions["announcements"]


def test_first_baseline_failure_rolls_back_dimension(store):
    client = FixtureClient(columns=[Column("column", "示例作业", FINISHED)])
    store._conn.execute("""
        CREATE TRIGGER reject_baseline BEFORE INSERT ON course_baseline
        BEGIN SELECT RAISE(ABORT, 'baseline failure'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="baseline failure"):
        scanner.scan(client, store, UID, now=STARTED)
    for table in ("seen_entity", "event", "browse_generation", "course_baseline"):
        assert store._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    store._conn.execute("DROP TRIGGER reject_baseline")
    assert scanner.scan(client, store, UID, now=FINISHED).new_events == 0
    assert store.scans.known_entities("fictional_course", "column")
    assert store.scans.baseline_established("fictional_course", "columns")


@pytest.mark.parametrize(("kind", "expected"), [("scan", 3), ("sync", 3)])
def test_partial_dimension_cli_exit_code(tmp_path, monkeypatch, kind, expected):
    from types import SimpleNamespace

    from bbsync import cli, sync

    client = FixtureClient(failure="columns")
    client.get_me = lambda: SimpleNamespace(id=UID)
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    assert cli.main([kind]) == expected
    with sqlite3.connect(tmp_path / "state-v2.db") as db:
        db.row_factory = sqlite3.Row
        report = db.execute("SELECT * FROM online_run").fetchone()
        assert (report["kind"], report["state"]) == (kind, "partial")


def test_configured_course_excluded_from_scan_is_mirrored(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from bbsync import sync
    from bbsync.config import AppPaths

    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    paths.config_path.write_text(
        f'[scan]\nexclude=["DEMO"]\n[download]\ndest="{tmp_path.as_posix()}"'
    )
    courses = paths.root / "courses"
    courses.mkdir(exist_ok=True)
    (courses / "rules.toml").write_text("course_id='DEMO101'")
    client = FixtureClient()
    client.get_me = lambda: SimpleNamespace(id=UID)
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    assert sync.run_online(paths, "sync").state == "ok"
    from contextlib import closing

    with closing(Store(paths.db_path)) as store:
        assert store.browse.browse_roster()["items"] == []
        assert [row["course_code"] for row in store.reports.online_report()["downloads"]] == [
            "DEMO101"
        ]


@pytest.mark.parametrize("interrupted", [False, True])
def test_sync_reuses_only_complete_trees(tmp_path, monkeypatch, interrupted):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from bbsync import sync
    from bbsync.config import AppPaths
    from bbsync.models import Content

    paths = AppPaths(tmp_path)
    directory = tmp_path / "courses"
    directory.mkdir()
    paths.config_path.write_text(f"[download]\ndest='{tmp_path.as_posix()}'")
    (directory / "rules.toml").write_text("course_id='DEMO101'")
    client = FixtureClient()
    client.get_me = Mock(return_value=SimpleNamespace(id=UID))
    client.list_courses = Mock(wraps=client.list_courses)

    def first():
        if interrupted:
            yield [], Content("doc", "Document", "document")
            raise OSError("incomplete")

    client.walk_contents = Mock(side_effect=[first(), iter(())])
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    result = sync.run_online(paths, "sync")
    assert result.state == ("partial" if interrupted else "ok")
    assert client.walk_contents.call_count == (2 if interrupted else 1)
    client.get_me.assert_called_once()
    client.list_courses.assert_called_once()
