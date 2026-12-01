from bbsync.diff import diff_columns
from bbsync.models import Column, ColumnStatus
from bbsync.store import Store
from bbsync.summary import build_session_summary

NOW = "2026-06-28T00:00:00.000Z"


def _seed(s, colid, due):
    s.scans.establish_baseline("_c", "columns", NOW)
    for ch in diff_columns(
        s.scans.known_entities("_c", "column"),
        [Column(colid, colid, due)],
        {colid: ColumnStatus("None")},
        cid="_c",
        suppress=False,
    ):
        s.scans.apply_change(ch, NOW, "_c", 1)


def test_summary_empty():
    assert "没有未完成作业" in build_session_summary(Store(":memory:"), NOW)


def test_summary_lists_tasks_and_stale_warning():
    s = Store(":memory:")
    _seed(s, "_h1", "2026-06-29T15:59:00.000Z")  # 约 40h 后，属临近
    sid = s.scans.start_scan("2026-06-25T00:00:00.000Z")
    s.scans.finish_scan(sid, "ok", "2026-06-25T00:00:00.000Z")  # 3 天前扫过 → stale
    out = build_session_summary(s, NOW, stale_hours=12)
    assert "1 项未完成" in out
    assert "_h1" in out
    assert "距上次扫描" in out  # stale + 临近 → 提醒刷新


def test_dashboard_reads_tasks_and_last_scan_once():
    from unittest.mock import Mock

    from bbsync.dashboard.server import DashboardState

    store = Store()
    _seed(store, "first", "2026-06-29T15:59:00.000Z")
    expected = build_session_summary(store, NOW)
    observed = Mock(wraps=store)
    payload = DashboardState(lambda: observed, lambda: NOW).tasks_payload()
    assert payload["summary"] == expected
    observed.tasks.actionable_tasks.assert_called_once_with()
    observed.scans.last_scan_time.assert_called_once_with()
    observed.tasks.outstanding_tasks.assert_not_called()
