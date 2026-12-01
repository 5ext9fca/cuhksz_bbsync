import pytest

from bbsync.cli import format_tasks, run_mark_done
from bbsync.diff import diff_columns
from bbsync.models import Column, ColumnStatus
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"
DUE = "2026-07-10T15:59:00.000Z"
CID = "_c1"


def _seed(store, colid, name, status="None", score=None):
    store.establish_baseline(CID, "columns", NOW)
    known = store.known_entities(CID, "column")
    ch = diff_columns(
        known, [Column(colid, name, DUE)], {colid: ColumnStatus(status, score)},
        cid=CID, scan_id=1, suppress=False,
    )
    for c in ch:
        store.apply_change(c, NOW)


def test_actionable_includes_undone_excludes_graded():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")
    _seed(s, "_h2", "HW2", "Graded", 100.0)  # 系统已知完成 → 不在可操作列表
    acts = s.actionable_tasks()
    assert [t["name"] for t in acts] == ["HW1"]
    assert acts[0]["done"] is False


def test_mark_done_then_undone_roundtrip():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")

    msg = run_mark_done(s, 1, done=True, now=NOW)
    assert "已完成" in msg
    acts = s.actionable_tasks()
    assert acts[0]["done"] is True
    assert s.outstanding_tasks() == []          # 不再计入未完成
    assert "✓" in format_tasks(acts, NOW)        # 仍显示(可被撤销)

    msg2 = run_mark_done(s, 1, done=False, now=NOW)
    assert "未完成" in msg2
    assert s.actionable_tasks()[0]["done"] is False
    assert len(s.outstanding_tasks()) == 1       # 撤销后重新计入


def test_hide_and_restore():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")
    ek = s.actionable_tasks()[0]["entity_key"]
    s.set_hidden(ek, True, NOW)
    assert s.actionable_tasks() == []          # 删除后从清单消失
    h = s.hidden_tasks()
    assert len(h) == 1 and h[0]["entity_key"] == ek and h[0]["name"] == "HW1"
    s.set_hidden(ek, False, NOW)               # 从回收站恢复
    assert len(s.actionable_tasks()) == 1
    assert s.hidden_tasks() == []


def test_hidden_excludes_from_pending():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "NeedsGrading")     # 已交待批改
    ek = s.submitted_ungraded()[0]["entity_key"]
    s.set_hidden(ek, True, NOW)
    assert s.submitted_ungraded() == []        # 删除的也不在待批改


def test_mark_done_out_of_range_raises():
    s = Store(":memory:")
    with pytest.raises(ValueError):
        run_mark_done(s, 1, done=True, now=NOW)  # 列表为空


@pytest.mark.parametrize("count", [1, 100])
def test_task_queries_read_once_with_stable_numbering(count):
    from contextlib import closing
    with closing(Store()) as store:
        # Reverse lexical order to distinguish insertion order at equal deadlines.
        names = [f"HW{i}" for i in reversed(range(count))]
        for name in names:
            _seed(store, name, name)
        _seed(store, "waiting", "waiting", "NeedsGrading")
        _seed(store, "hidden", "hidden", "NeedsGrading")
        _seed(store, "zero", "zero", "NeedsGrading", 0)
        store.set_hidden("col:_c1:hidden", True, NOW)
        store._conn.execute("UPDATE seen_entity SET due_utc=NULL WHERE bb_id='waiting'")
        for query, expected in [(store.actionable_tasks, names), (store.submitted_ungraded, ["waiting"])]:
            statements = []
            store._conn.set_trace_callback(statements.append)
            rows = query()
            store._conn.set_trace_callback(None)
            assert len(statements) == 1 and statements[0].startswith("SELECT")
            assert [row["name"] for row in rows] == expected
        assert rows[0]["waited_days"] is None
        assert [r["name"] for r in store.grading_backlog("2027-01-01T00:00:00.000Z")] == ["hidden"]
