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
