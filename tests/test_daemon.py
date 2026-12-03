import json
import plistlib
import subprocess
import sys
import urllib.request

import pytest

from bbsync import cli, daemon, service, sync
from bbsync.config import AppPaths
from bbsync.outcome import render_run


def test_lock_released_after_process_exit(tmp_path):
    paths = AppPaths(tmp_path)
    code = (
        "from bbsync.locking import lock; from bbsync.config import AppPaths; "
        "with_lock = lock(AppPaths(), 'work'); with_lock.__enter__()"
    )
    import os

    env = dict(os.environ, BBSYNC_HOME=str(tmp_path))
    with daemon.lock(paths, "work"):
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env)
        assert b"Busy" in result.stderr
    subprocess.run([sys.executable, "-c", code], check=True, env=env)
    with daemon.lock(paths, "work"):
        pass


def test_periodic_sync_after_suspend(tmp_path, monkeypatch):
    paths = AppPaths(tmp_path)
    paths.config_path.write_text("[daemon]\ninterval_minutes=1")
    clock = [0]
    calls = []
    monkeypatch.setattr(daemon.time, "time", lambda: clock[0])
    monkeypatch.setattr(daemon.time, "sleep", lambda _: clock.__setitem__(0, 3600))

    def sync():
        calls.append(clock[0])
        if len(calls) == 2:
            raise KeyboardInterrupt
        return "ok", False

    with pytest.raises(KeyboardInterrupt):
        daemon.run_daemon(paths, sync)
    assert calls == [0, 3600]


def test_dashboard_available_during_sync_and_wait(tmp_path, monkeypatch, capsys):
    paths = AppPaths(tmp_path)
    paths.config_path.write_text("[dashboard]\nport=0")
    url = ""
    payloads = []

    def sync():
        nonlocal url
        url = capsys.readouterr().out.strip().removeprefix("任务看板：")
        with urllib.request.urlopen(url + "api/tasks", timeout=2) as response:
            payloads.append(json.load(response)["tasks"])
        return "ok", False

    def wait(_seconds):
        with urllib.request.urlopen(url, timeout=2) as response:
            assert response.status == 200
        raise KeyboardInterrupt

    monkeypatch.setattr(daemon.time, "sleep", wait)
    with pytest.raises(KeyboardInterrupt):
        daemon.run_daemon(paths, sync)
    assert payloads == [[]]
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(url, timeout=2)


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_service_lifecycle(tmp_path, monkeypatch, platform):
    from pathlib import Path
    from types import SimpleNamespace

    paths = AppPaths(tmp_path / "profile with spaces")
    monkeypatch.setattr(service.sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(service.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(service.subprocess, "run", run)
    for action in ("install", "install", "status"):
        assert service.manage(action, paths) == 0
    if platform == "darwin":
        data = plistlib.loads(next(tmp_path.rglob("*.plist")).read_bytes())
        assert data["ProgramArguments"][-1] == str(paths.root.resolve())
    elif platform == "linux":
        assert f'"{paths.root.resolve()}"' in next(tmp_path.rglob("*.service")).read_text()
    else:
        assert calls[0][1]["env"]["BBSYNC_ARGS"].endswith(f'"{paths.root.resolve()}"')
    calls.clear()
    monkeypatch.setenv("BBSYNC_HOME", str(paths.root))
    assert cli.main(["daemon", "restart"]) == 0
    [(command, options)] = calls
    if platform == "darwin":
        assert command == ("launchctl", "kickstart", "-k", f"gui/1000/{data['Label']}")
    elif platform == "linux":
        assert command == ("systemctl", "--user", "restart", next(tmp_path.rglob("*.service")).name)
    else:
        script = command[-1]
        assert options["env"]["BBSYNC_TASK"].startswith("org.bbsync.daemon.")
        assert script.index("Stop-ScheduledTask") < script.index("Start-ScheduledTask")
        assert "Register-ScheduledTask" not in script
    for _ in range(2):
        assert service.manage("uninstall", paths) == 0
    assert not list(tmp_path.rglob("*.plist")) and not list(tmp_path.rglob("*.service"))


def test_sync_continues_after_invalid_course(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from bbsync.models import Course

    paths = AppPaths(tmp_path)
    courses = [
        Course(str(i), code, code, None, "Student", "Yes", "Classic")
        for i, code in enumerate(("BAD", "GOOD", "OTHER"))
    ]
    client = SimpleNamespace(get_me=lambda: SimpleNamespace(id="u"), list_courses=lambda _: courses)
    monkeypatch.setattr(sync, "load_credentials", lambda: None)
    monkeypatch.setattr(sync, "authenticated_client", lambda *_: client)
    monkeypatch.setattr(sync, "_scan_report", lambda *a, **kw: sync.ScanResult())
    seen = []

    def mirror(client, store, course, dest, **kwargs):
        seen.append(course.course_id)
        return SimpleNamespace(downloaded=1, skipped=0, copied=0, archived=0, failed=0, errors=[])

    monkeypatch.setattr(sync, "mirror", mirror)
    assert sync.run_online(paths, "sync").state == "ok"
    folder = tmp_path / "courses"
    paths.config_path.write_text(f"[download]\ndest='{folder.as_posix()}'")
    for code in ("BAD", "GOOD"):
        (folder / code).mkdir(parents=True)
    (folder / "BAD/rules.toml").write_text("course_id='BAD'\nroot=false")
    (folder / "GOOD/rules.toml").write_text("course_id='GOOD'")
    result = sync.run_online(paths, "sync")
    assert result.state == "partial" and "rules.toml" in render_run(result)
    assert seen == ["GOOD"]

    def scan_failure(*args, **kwargs):
        raise RuntimeError("scan failed")

    monkeypatch.setattr(sync, "_scan_report", scan_failure)
    result = sync.run_online(paths, "daemon")
    assert result.state == "partial" and "scan failed" in render_run(result)
    from contextlib import closing

    from bbsync.store import Store

    with closing(Store(paths.db_path)) as store:
        report = store.reports.online_report()
        assert (report["kind"], report["state"]) == ("daemon", "partial")
        (folder / "GOOD/rules.toml").write_text("course_id='GOOD'\nroot=false")
        assert sync.run_online(paths, "sync").state == "failed"
        assert store.reports.online_report()["state"] == "failed"
