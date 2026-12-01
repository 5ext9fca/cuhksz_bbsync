import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bbsync import cli_account as cli
from bbsync.config import AppPaths
from bbsync.dashboard import discover_or_start


@pytest.mark.parametrize(
    "answer,verified,sync_code,opens",
    [
        ("", True, 0, True),
        ("n", True, 0, False),
        ("y", True, 1, False),
        ("", False, 0, False),
    ],
)
def test_interactive_setup(monkeypatch, answer, verified, sync_code, opens):
    for key in ("BBSYNC_USERNAME", "BBSYNC_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", Mock(side_effect=["student", answer]))
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: "pw")
    for name in ("store_credentials", "reset_local_auth"):
        monkeypatch.setattr(cli, name, Mock())
    monkeypatch.setattr(cli, "cmd_whoami", Mock(side_effect=None if verified else ValueError()))
    sync = Mock(return_value=sync_code)
    dashboard = Mock(return_value=0)
    monkeypatch.setattr("bbsync.cli.main", sync)
    monkeypatch.setattr(cli, "cmd_dashboard", dashboard)
    if verified:
        assert cli.cmd_setup(SimpleNamespace(stdin=False)) == sync_code
    else:
        with pytest.raises(RuntimeError, match="验证失败"):
            cli.cmd_setup(SimpleNamespace(stdin=False))
    assert sync.called == (verified and answer != "n")
    assert dashboard.called == opens


def test_dashboard_discovery(tmp_path):
    paths = AppPaths(tmp_path)
    (tmp_path / "dashboard-00000.json").write_text('"stale"')
    server, port = discover_or_start(paths, 0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        with ThreadPoolExecutor(2) as pool:
            assert (
                list(pool.map(lambda _: discover_or_start(paths), range(2))) == [(None, port)] * 2
            )
        assert discover_or_start(paths, port) == (None, port)
        other, other_port = discover_or_start(AppPaths(tmp_path / "other"), port)
        other.server_close()
        assert other_port != port
        assert not (tmp_path / "dashboard-00000.json").exists()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_dashboard_close_preserves_replacement_record(tmp_path):
    paths = AppPaths(tmp_path)
    server, port = discover_or_start(paths, 0)
    record = paths.root / f"dashboard-{port}.json"
    try:
        record.write_text('"replacement"')
    finally:
        server.server_close()
    assert record.read_text() == '"replacement"'
