from bbsync.cli_online import exit_code
from bbsync.downloader import MirrorResult
from bbsync.models import CourseRef
from bbsync.outcome import RunResult
from bbsync.scanner import DimensionResult, ScanResult


def test_outcome_combines_completed_work_and_failures():
    assert exit_code(RunResult()) == 0
    assert exit_code(RunResult(errors=["auth"])) == 1
    failure = DimensionResult(CourseRef("a", "A", "Example"), "columns", "failed", "offline")
    assert exit_code(RunResult(scan=ScanResult(dimensions=[failure]))) == 3
    assert exit_code(RunResult(errors=["scan"], courses={"a": MirrorResult()})) == 3
    assert exit_code(RunResult(courses={"a": MirrorResult(failed=1)})) == 1
    assert exit_code(RunResult(courses={"a": MirrorResult(copied=1, failed=1)})) == 3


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
