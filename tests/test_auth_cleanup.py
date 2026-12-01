from unittest.mock import Mock

import pytest

from bbsync import cli_account as cli
from bbsync import session
from bbsync.config import AppPaths
from bbsync.errors import CredentialError, TransportError
from bbsync.secrets import Credentials
from bbsync.transport import FakeTransport, Response

ME_URL = "https://bb.cuhk.edu.cn/learn/api/public/v1/users/me"
COOKIE = [{"name": "JSESSIONID", "value": "test-session", "domain": "bb.cuhk.edu.cn"}]


def test_missing_credentials_do_not_open_store(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path / "data"))
    store_type = Mock()
    monkeypatch.setattr("bbsync.cli_local.Store", store_type)
    monkeypatch.setattr(cli, "load_credentials", Mock(side_effect=CredentialError("未找到凭据")))
    with pytest.raises(CredentialError):
        with cli._authed():
            pytest.fail("authentication unexpectedly succeeded")
    store_type.assert_not_called()


def test_auth_failure_closes_open_store(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path / "data"))
    store = Mock()
    monkeypatch.setattr("bbsync.cli_local.Store", Mock(return_value=store))
    monkeypatch.setattr(cli, "load_credentials", Mock())
    monkeypatch.setattr(cli.sync, "CurlCffiTransport", Mock())
    monkeypatch.setattr(cli.sync, "ensure_session", Mock(side_effect=RuntimeError("offline")))
    with pytest.raises(RuntimeError, match="offline"):
        with cli._authed():
            pytest.fail("authentication unexpectedly succeeded")
    store.close.assert_called_once_with()


@pytest.fixture
def cached_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path / "data"))
    paths = AppPaths()
    paths.ensure_dirs()
    transport = FakeTransport()
    transport.import_cookies(COOKIE)
    session.save_session(transport, paths.session_path)
    monkeypatch.setattr(cli, "load_credentials", lambda: Credentials("test-user", "test-password"))
    monkeypatch.setattr(cli.sync, "CurlCffiTransport", lambda: transport)
    login = Mock()
    monkeypatch.setattr(session, "adfs_login", login)
    return transport, paths, login


def test_authed_connection_failure_does_not_attempt_adfs_login(cached_auth, monkeypatch):
    transport, paths, login = cached_auth
    cached = paths.session_path.read_bytes()
    request = Mock(side_effect=TransportError("connection unavailable"))
    monkeypatch.setattr(transport, "request", request)

    with pytest.raises(TransportError, match="connection unavailable"):
        with cli._authed():
            pytest.fail("authentication unexpectedly succeeded")

    assert request.call_count == 1
    login.assert_not_called()
    assert paths.session_path.read_bytes() == cached
    assert transport.export_cookies() == COOKIE


@pytest.mark.parametrize(
    "status,content_type,body",
    [
        (503, "text/html", "Service unavailable"),
        (403, "text/html", "Access denied"),
        (200, "text/html", "Unexpected maintenance page"),
        (200, "application/json", '{"error":"unavailable"}'),
        (200, "application/json", "null"),
    ],
)
def test_authed_unusable_identity_response_does_not_relogin(
    cached_auth, status, content_type, body
):
    transport, _, login = cached_auth
    transport.routes[("GET", ME_URL)] = Response(
        status, {"Content-Type": content_type}, body, ME_URL
    )

    with pytest.raises(TransportError):
        with cli._authed():
            pytest.fail("authentication unexpectedly succeeded")

    assert transport.calls == [("GET", ME_URL)]
    login.assert_not_called()


def test_authed_explicit_401_refreshes_cached_session(cached_auth):
    transport, _, login = cached_auth
    transport.routes[("GET", ME_URL)] = Response(401, {}, "", ME_URL)

    with cli._authed():
        assert transport.calls == [("GET", ME_URL)]
        login.assert_called_once()


def test_authed_valid_identity_keeps_cached_session(cached_auth):
    transport, _, login = cached_auth
    transport.routes[("GET", ME_URL)] = Response(
        200,
        {"Content-Type": "application/json"},
        '{"id":"_100_1","userName":"test"}',
        ME_URL,
    )

    with cli._authed():
        assert transport.calls == [("GET", ME_URL)]
        login.assert_not_called()


@pytest.mark.parametrize(
    "command, failure",
    [
        (["tasks"], None),
        (["find", "slides"], "query"),
        (["files", "pull", "missing"], "selection"),
        (["files", "pull", "1"], "download"),
    ],
)
def test_command_closes_store(tmp_path, monkeypatch, command, failure):
    from types import SimpleNamespace

    store = Mock()
    store.tasks.actionable_tasks.return_value = []
    store.attachments.search_downloads.side_effect = RuntimeError("query")
    client = Mock()
    client.list_courses.return_value = [SimpleNamespace(course_id="CS", is_active=True)]
    monkeypatch.setenv("BBSYNC_HOME", str(tmp_path))
    monkeypatch.setattr("bbsync.cli_local.Store", lambda _: store)
    monkeypatch.setattr(cli, "load_credentials", Mock())
    monkeypatch.setattr(cli.sync, "authenticated_client", lambda *_: client)
    monkeypatch.setattr(cli.sync, "Store", lambda _: store)
    monkeypatch.setattr(cli.sync, "load_credentials", Mock())
    monkeypatch.setattr(cli.sync, "mirror", Mock(side_effect=RuntimeError("download")))
    from bbsync.cli import main

    assert main(command) == int(failure is not None)
    store.close.assert_called_once_with()


def test_mid_request_refresh_obeys_circuit(cached_auth):
    from bbsync.errors import AuthCircuitOpenError

    transport, _, login = cached_auth
    transport.routes[("GET", ME_URL)] = Response(
        200, {"Content-Type": "application/json"}, '{"id":"user"}', ME_URL
    )
    with cli._authed() as (client, store, _):
        client.get_me()
        transport.routes[("GET", ME_URL)] = Response(401, {}, "", ME_URL)
        login.side_effect = CredentialError("invalid")
        for _ in range(2):
            with pytest.raises(CredentialError):
                client.get_me()
        with pytest.raises(AuthCircuitOpenError):
            client.get_me()
        with pytest.raises(AuthCircuitOpenError):
            client.get_me()
        assert login.call_count == 3
