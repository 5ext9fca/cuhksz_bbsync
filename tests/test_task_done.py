import pytest

from bbsync.cli_local import format_tasks, run_mark_done
from bbsync.diff import diff_columns
from bbsync.models import Column, ColumnStatus
from bbsync.store import Store

NOW = "2026-06-28T00:00:00.000Z"
DUE = "2026-07-10T15:59:00.000Z"
CID = "_c1"


def _seed(store, colid, name, status="None", score=None):
    store.scans.establish_baseline(CID, "columns", NOW)
    known = store.scans.known_entities(CID, "column")
    ch = diff_columns(
        known,
        [Column(colid, name, DUE)],
        {colid: ColumnStatus(status, score)},
        cid=CID,
        suppress=False,
    )
    for c in ch:
        store.scans.apply_change(c, NOW, CID, 1)


def test_actionable_includes_undone_excludes_graded():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")
    _seed(s, "_h2", "HW2", "Graded", 100.0)  # 系统已知完成 → 不在可操作列表
    acts = s.tasks.actionable_tasks()
    assert [t["name"] for t in acts] == ["HW1"]
    assert acts[0]["done"] is False


def test_mark_done_then_undone_roundtrip():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")

    msg = run_mark_done(s, "col:_c1:_h1", done=True, now=NOW)
    assert "已完成" in msg
    acts = s.tasks.actionable_tasks()
    assert acts[0]["done"] is True
    assert s.tasks.outstanding_tasks() == []  # 不再计入未完成
    assert "✓" in format_tasks(acts, NOW)  # 仍显示(可被撤销)

    msg2 = run_mark_done(s, "col:_c1:_h1", done=False, now=NOW)
    assert "未完成" in msg2
    assert s.tasks.actionable_tasks()[0]["done"] is False
    assert len(s.tasks.outstanding_tasks()) == 1  # 撤销后重新计入


def test_hide_and_restore():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "None")
    ek = s.tasks.actionable_tasks()[0]["entity_key"]
    s.tasks.set_hidden(ek, True, NOW)
    assert s.tasks.actionable_tasks() == []  # 删除后从清单消失
    h = s.tasks.hidden_tasks()
    assert len(h) == 1 and h[0]["entity_key"] == ek and h[0]["name"] == "HW1"
    s.tasks.set_hidden(ek, False, NOW)  # 从回收站恢复
    assert len(s.tasks.actionable_tasks()) == 1
    assert s.tasks.hidden_tasks() == []


def test_hidden_excludes_from_pending():
    s = Store(":memory:")
    _seed(s, "_h1", "HW1", "NeedsGrading")  # 已交待批改
    ek = s.tasks.submitted_ungraded()[0]["entity_key"]
    s.tasks.set_hidden(ek, True, NOW)
    assert s.tasks.submitted_ungraded() == []  # 删除的也不在待批改


def test_mark_done_out_of_range_raises():
    s = Store(":memory:")
    with pytest.raises(ValueError):
        run_mark_done(s, "col:_c1:_h1", done=True, now=NOW)  # 列表为空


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
        store.tasks.set_hidden("col:_c1:hidden", True, NOW)
        store._conn.execute("UPDATE seen_entity SET due_utc=NULL WHERE bb_id='waiting'")
        for query, expected in [
            (store.tasks.actionable_tasks, names),
            (store.tasks.submitted_ungraded, ["waiting"]),
        ]:
            statements = []
            store._conn.set_trace_callback(statements.append)
            rows = query()
            store._conn.set_trace_callback(None)
            assert len(statements) == 1 and statements[0].startswith("SELECT")
            assert [row["name"] for row in rows] == expected
        assert rows[0]["waited_days"] is None
        assert [r["name"] for r in store.tasks.grading_backlog("2027-01-01T00:00:00.000Z")] == [
            "hidden"
        ]


def test_overdue_archive_is_atomic_and_retryable():
    import sqlite3
    from contextlib import closing

    now = "2026-07-17T15:59:00.000Z"  # Exactly one week after DUE
    with closing(Store()) as store:
        for name in ("old", "hidden", "equal", "later", "manual", "graded", "waiting", "scored"):
            _seed(store, name, name)
        db = store._conn
        db.execute(
            "UPDATE seen_entity SET due_utc=?, grade_status=NULL WHERE bb_id!='equal'", (NOW,)
        )
        db.execute("UPDATE seen_entity SET due_utc=? WHERE bb_id='later'", (now,))
        store.tasks.set_hidden("col:_c1:hidden", True, NOW)
        db.execute(
            """UPDATE seen_entity SET payload_json='{"score_possible":0}' WHERE bb_id='hidden'"""
        )
        store.tasks.mark_manual_done("col:_c1:manual", True, NOW)
        db.execute("UPDATE seen_entity SET grade_status='Graded' WHERE bb_id='graded'")
        db.execute("UPDATE seen_entity SET grade_status='NeedsGrading' WHERE bb_id='waiting'")
        db.execute("UPDATE seen_entity SET grade_score=0 WHERE bb_id='scored'")
        db.execute("""
            CREATE TRIGGER reject_second BEFORE UPDATE OF archived ON seen_entity
            WHEN EXISTS (SELECT 1 FROM seen_entity WHERE archived=1)
            BEGIN SELECT RAISE(ABORT, 'archive failure'); END
        """)
        with pytest.raises(sqlite3.IntegrityError, match="archive failure"):
            store.tasks.archive_overdue(now, 1)
        assert db.execute("SELECT SUM(archived) FROM seen_entity").fetchone()[0] == 0
        db.execute("DROP TRIGGER reject_second")
        assert store.tasks.archive_overdue(now, 0) == 0
        statements = []
        db.set_trace_callback(statements.append)
        assert store.tasks.archive_overdue(now, 1) == 2
        db.set_trace_callback(None)
        assert len(statements) == 1 and statements[0].strip().startswith("UPDATE")
        assert store.tasks.archive_overdue(now, 1) == 0
        known = store.scans.known_entities(CID, "column")
        assert len(known) == 8
        assert {r[0] for r in db.execute("SELECT bb_id FROM seen_entity WHERE archived=1")} == {
            "old",
            "hidden",
        }
