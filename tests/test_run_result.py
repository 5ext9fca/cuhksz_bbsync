from bbsync.downloader import MirrorResult
from bbsync.outcome import RunResult
from bbsync.scanner import ScanResult


def test_outcome_combines_completed_work_and_failures():
    assert RunResult().exit_code == 0
    assert RunResult(errors=["auth"]).exit_code == 1
    assert RunResult(scan=ScanResult(failures=["columns"])).exit_code == 3
    assert RunResult(errors=["scan"], courses={"a": MirrorResult()}).exit_code == 3
    assert RunResult(courses={"a": MirrorResult(failed=1)}).exit_code == 1
    assert RunResult(courses={"a": MirrorResult(copied=1, failed=1)}).exit_code == 3


def test_discovery_retries_failed_roster_without_repeating_identity():
    from types import SimpleNamespace
    from unittest.mock import Mock
    import pytest
    from bbsync.sync import Discovery

    client = Mock()
    client.get_me.return_value = SimpleNamespace(id="u")
    client.list_courses.side_effect = [OSError(), []]
    discovery = Discovery(client)
    with pytest.raises(OSError):
        discovery.roster()
    assert discovery.roster() == discovery.roster() == []
    client.get_me.assert_called_once()
    assert client.list_courses.call_count == 2
