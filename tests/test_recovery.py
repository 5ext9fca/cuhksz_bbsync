from contextlib import contextmanager
from unittest.mock import Mock

from bbsync import recovery


def test_report_completed_before_reader_acquires_lock(monkeypatch):
    completed = {"state": "ok", "id": "new"}
    store = Mock()
    store.online_record.return_value = {"state": "running", "id": "old"}

    @contextmanager
    def acquire(paths, name):
        store.online_record.return_value = completed
        store.online_report.return_value = completed
        yield

    monkeypatch.setattr(recovery, "lock", acquire)
    assert recovery.online_report(store, object()) == completed
    store.save_online.assert_not_called()
