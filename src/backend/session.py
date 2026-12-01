"""会话缓存 + 熔断（附录 C.3）。cookie 等价登录态：0600 原子写；复用前验证；
失效则(查熔断后)重登并缓存；连续凭据失败熔断，防学校账号锁定。"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from .auth import login as adfs_login
from .errors import AuthCircuitOpenError, CredentialError
from .models import Me
from .secrets import Credentials


def save_session(transport, path) -> None:
    data = json.dumps(transport.export_cookies())
    tmp = tempfile.NamedTemporaryFile(dir=Path(path).parent, delete=False)
    try:
        with tmp:
            tmp.write(data.encode("utf-8"))
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def invalidate_session(path):
    Path(path).unlink(missing_ok=True)


def load_session(transport, path) -> bool:
    p = Path(path)
    if not p.exists():
        return False
    try:
        transport.import_cookies(json.loads(p.read_text(encoding="utf-8")))
        return True
    except Exception:  # noqa: BLE001  损坏的缓存视为无
        return False


def ensure_session(
    transport,
    store,
    creds: Credentials,
    session_path,
    *,
    now: str,
    verify: Callable[[object], Me | None],
) -> Me | None:
    """确保 transport 持有有效 BB 会话。优先复用缓存；失效则查熔断后重登并缓存。"""
    # 只有明确的未认证响应才需要重登；断网或服务异常不能证明缓存失效。
    if load_session(transport, session_path):
        identity = verify(transport)
        if identity:
            return identity
    refresh_session(transport, store, creds, session_path, now)


def refresh_session(transport, store, creds, session_path, now):
    if store.auth.auth_circuit_open(now):
        raise AuthCircuitOpenError("认证连续失败已熔断，请稍后重试或重新 bbsync setup")
    try:
        adfs_login(transport, creds)
    except CredentialError:
        if store.auth.record_auth_failure(now):
            raise AuthCircuitOpenError(
                "认证连续失败已熔断（疑似密码已变），请 bbsync setup 重新录入"
            ) from None
        raise
    store.auth.reset_auth_failures()
    save_session(transport, session_path)
