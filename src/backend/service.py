"""Current-user service registration for the synchronization daemon."""

import hashlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path


def _run(*args, check=True):
    return subprocess.run(args, check=check).returncode


def _launchd(action, name, args):
    domain = f"gui/{os.getuid()}"
    path = Path.home() / "Library/LaunchAgents" / f"{name}.plist"
    target = f"{domain}/{name}"
    if action == "status":
        return _run("launchctl", "print", target, check=False)
    if action == "restart":
        return _run("launchctl", "kickstart", "-k", target, check=False)
    if _run("launchctl", "print", target, check=False) == 0:
        _run("launchctl", "bootout", target)
    if action == "uninstall":
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            plistlib.dumps(dict(Label=name, ProgramArguments=args, RunAtLoad=True, KeepAlive=True))
        )
        _run("launchctl", "bootstrap", domain, str(path))
    return 0


def _systemd(action, name, args):
    unit = f"{name}.service"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = config / "systemd/user" / unit
    ctl = ("systemctl", "--user")
    if action == "status":
        return _run(*ctl, "status", "--no-pager", unit, check=False)
    if action == "restart":
        return _run(*ctl, "restart", unit, check=False)
    if action == "uninstall":
        if path.exists():
            _run(*ctl, "disable", "--now", unit)
            path.unlink()
            _run(*ctl, "daemon-reload")
        return 0

    def quote(arg):
        return (
            '"'
            + (
                arg.replace("\\", "\\\\")
                .replace('"', '\\"')
                .replace("%", "%%")
                .replace("$", "$$")
                .replace("\n", "\\n")
                .replace("\r", "\\r")
            )
            + '"'
        )

    command = " ".join(map(quote, args))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"[Unit]\nDescription=bbsync\n[Service]\nExecStart={command}\n"
        "Restart=on-failure\nRestartSec=15\n[Install]\nWantedBy=default.target\n",
        encoding="utf-8",
    )
    _run(*ctl, "daemon-reload")
    _run(*ctl, "enable", unit)
    _run(*ctl, "restart", unit)
    return 0


def _windows(action, name, args):
    script = """
$ErrorActionPreference = 'Stop'
$name = $env:BBSYNC_TASK
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
"""
    if action == "status":
        script += "if (!$task) { exit 1 }; $task | Select-Object TaskName,State"
    elif action == "restart":
        script += """
if (!$task) { throw "Scheduled task not found: $name" }
if ($task.State -eq 'Running') { Stop-ScheduledTask -InputObject $task }
Start-ScheduledTask -InputObject $task
"""
    else:
        script += "if ($task) { Stop-ScheduledTask -InputObject $task }\n"
        if action == "uninstall":
            script += "if ($task) { Unregister-ScheduledTask -InputObject $task -Confirm:$false }"
        else:
            script += """
$a = New-ScheduledTaskAction -Execute $env:BBSYNC_EXE -Argument $env:BBSYNC_ARGS
$t = New-ScheduledTaskTrigger -AtLogOn -User $user
$s = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$p = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
Register-ScheduledTask -TaskName $name -Action $a -Trigger $t -Principal $p -Settings $s -Force
Start-ScheduledTask -TaskName $name
"""
    env = dict(
        os.environ,
        BBSYNC_TASK=name,
        BBSYNC_EXE=args[0],
        BBSYNC_ARGS=subprocess.list2cmdline(args[1:]),
    )
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], env=env
    ).returncode


def manage(action, paths):
    home = str(paths.root.resolve())
    name = "org.bbsync.daemon." + hashlib.sha256(os.fsencode(home)).hexdigest()[:16]
    args = [sys.executable, "-m", "bbsync.cli", "daemon", "--home", home]
    if sys.platform == "darwin":
        return _launchd(action, name, args)
    if sys.platform == "win32":
        return _windows(action, name, args)
    if sys.platform.startswith("linux"):
        return _systemd(action, name, args)
    raise ValueError(f"不支持的服务管理平台：{sys.platform}")
