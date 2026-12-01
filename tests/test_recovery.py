from contextlib import contextmanager
from unittest.mock import Mock

from bbsync import recovery


def test_report_completed_before_reader_acquires_lock(monkeypatch):
    completed = {"state": "ok", "id": "new"}
    store = Mock()
    store.reports.online_record.return_value = {"state": "running", "id": "old"}

    @contextmanager
    def acquire(paths, name):
        store.reports.online_record.return_value = completed
        store.reports.online_report.return_value = completed
        yield

    monkeypatch.setattr(recovery, "lock", acquire)
    assert recovery.online_report(store, object()) == completed
    store.reports.save_online.assert_not_called()
