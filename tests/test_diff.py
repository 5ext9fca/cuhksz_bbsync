"""M2 核心：无漏/无重 不变量（附录 C）。"""

import pytest

from bbsync.diff import diff_announcements, diff_columns
from bbsync.models import Announcement, Column, ColumnStatus
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"
DUE1 = "2026-06-30T15:59:00.000Z"
DUE2 = "2026-07-03T15:59:00.000Z"
DUE3 = "2026-07-10T15:59:00.000Z"
CID = "_c1"


def _apply(store, changes):
    return sum(store.scans.apply_change(c, NOW, CID, 1) for c in changes)


def _cols(store, cols, statuses, scan_id, suppress):
    known = store.scans.known_entities(CID, "column")
    return diff_columns(known, cols, statuses, cid=CID, suppress=suppress)


def test_D1_new_then_idempotent():
    s = Store(":memory:")
    cols = [Column("_h1", "HW1", DUE1)]
    st = {"_h1": ColumnStatus("None")}
    assert _apply(s, _cols(s, cols, st, 1, suppress=False)) == 1
    assert len(s.notifications.claim_pending_events(NOW)) == 1
    # 再扫同状态 → 0 新事件（known 命中 + dedup 双保险）
    assert _apply(s, _cols(s, cols, st, 2, suppress=False)) == 0


def test_D2_cold_start_silent_then_baseline():
    s = Store(":memory:")
    cols = [Column("_h1", "HW1", DUE1)]
    st = {"_h1": ColumnStatus("None")}
    # 无基线 → suppress → 0 通知，但写 seen
    assert _apply(s, _cols(s, cols, st, 1, suppress=True)) == 0
    assert len(s.notifications.claim_pending_events(NOW)) == 0
    assert "col:_c1:_h1" in s.scans.known_entities(CID, "column")
    s.scans.establish_baseline(CID, "columns", NOW)
    # 基线后新列 → 通知
    cols2 = [Column("_h1", "HW1", DUE1), Column("_h2", "HW2", DUE1)]
    st2 = {"_h1": ColumnStatus("None"), "_h2": ColumnStatus("None")}
    assert _apply(s, _cols(s, cols2, st2, 2, suppress=False)) == 1


def test_D3_deadline_change():
    s = Store(":memory:")
    st = {"_h1": ColumnStatus("None")}
    _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], st, 1, suppress=True))  # seed, no event
    # 改期 → 1
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE2)], st, 2, suppress=False)) == 1
    ev = s.notifications.claim_pending_events(NOW)[0]
    assert ev["event_type"] == "deadline_changed"
    # 同 due 再扫 → 0
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE2)], st, 3, suppress=False)) == 0
    # 再改新 due → 1（variant 不同）
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE3)], st, 4, suppress=False)) == 1


def test_new_undated_assignment_after_baseline():
    s = Store(":memory:")
    try:
        cols = [Column("_h1", "HW1", DUE1)]
        st = {"_h1": ColumnStatus("None")}
        assert _apply(s, _cols(s, cols, st, 1, suppress=True)) == 0
        s.scans.establish_baseline(CID, "columns", NOW)

        cols.append(Column("_lab", "Undated lab", None, content_id="_content"))
        st["_lab"] = ColumnStatus("NeedsGrading")
        assert _apply(s, _cols(s, cols, st, 2, suppress=False)) == 1
        events = s.notifications.claim_pending_events(NOW)
        assert len(events) == 1
        assert events[0]["event_type"] == "new_assignment"
        assert events[0]["detail"] == "未设置截止日期"
        pending = s.tasks.submitted_ungraded()
        assert [task["name"] for task in pending] == ["Undated lab"]
        assert pending[0]["due_utc"] is None
        assert _apply(s, _cols(s, cols, st, 3, suppress=False)) == 0
    finally:
        s.close()


def test_assignment_deadline_removed_after_baseline():
    s = Store(":memory:")
    try:
        st = {"_lab": ColumnStatus("NeedsGrading")}
        cols = [Column("_lab", "Lab", DUE1, content_id="_content")]
        assert _apply(s, _cols(s, cols, st, 1, suppress=True)) == 0
        s.scans.establish_baseline(CID, "columns", NOW)

        cols = [Column("_lab", "Lab", None, content_id="_content")]
        assert _apply(s, _cols(s, cols, st, 2, suppress=False)) == 1
        events = s.notifications.claim_pending_events(NOW)
        assert len(events) == 1
        assert events[0]["event_type"] == "deadline_changed"
        assert events[0]["detail"] == "未设置截止日期"
        pending = s.tasks.submitted_ungraded()
        assert [task["name"] for task in pending] == ["Lab"]
        assert pending[0]["due_utc"] is None
        assert _apply(s, _cols(s, cols, st, 3, suppress=False)) == 0
    finally:
        s.close()


def test_D4_graded_once():
    s = Store(":memory:")
    _apply(
        s, _cols(s, [Column("_h1", "HW1", DUE1)], {"_h1": ColumnStatus("None")}, 1, suppress=True)
    )
    graded = {"_h1": ColumnStatus("Graded", 100.0)}
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], graded, 2, suppress=False)) == 1
    assert s.notifications.claim_pending_events(NOW)[0]["event_type"] == "graded"
    # 重复 → 0
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], graded, 3, suppress=False)) == 0


def test_D5_archived_reappear_not_new():
    s = Store(":memory:")
    st = {"_h1": ColumnStatus("None")}
    _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], st, 1, suppress=True))
    s.scans.mark_archived("col:_c1:_h1")
    # 再次出现 → known(含 archived) 命中 → 不报新作业
    assert _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], st, 2, suppress=False)) == 0


def test_D6_rename_not_new_and_payload_updated():
    s = Store(":memory:")
    st = {"_h1": ColumnStatus("None")}
    _apply(s, _cols(s, [Column("_h1", "HW1", DUE1)], st, 1, suppress=True))
    assert _apply(s, _cols(s, [Column("_h1", "HW1 (final)", DUE1)], st, 2, suppress=False)) == 0
    row = s.scans.known_entities(CID, "column")["col:_c1:_h1"]
    assert row.column.name == "HW1 (final)"


def test_D7_atomic_seen_and_event_rollback():
    s = Store(":memory:")
    import sqlite3

    s._conn.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON event
                       BEGIN SELECT RAISE(ABORT, 'event rejected'); END""")
    changes = _cols(s, [Column("_x", "X", DUE1)], {}, 1, suppress=False)
    with pytest.raises(sqlite3.IntegrityError, match="event rejected"):
        _apply(s, changes)
    assert "col:_c1:_x" not in s.scans.known_entities(CID, "column")  # seen 也回滚


def test_announcements_new_and_idempotent():
    s = Store(":memory:")
    anns = [Announcement("_a1", "Reminder", "2026-06-23T10:35:02.000Z", "body")]
    known = s.scans.known_entities(CID, "announcement")
    ch = diff_announcements(known, anns, cid=CID, suppress=False)
    assert _apply(s, ch) == 1
    known2 = s.scans.known_entities(CID, "announcement")
    ch2 = diff_announcements(known2, anns, cid=CID, suppress=False)
    assert _apply(s, ch2) == 0
