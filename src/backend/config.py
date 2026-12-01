from __future__ import annotations

import os
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .platform import default_download_dir, is_windows, user_data_dir


def default_root() -> Path:
    return Path(os.environ.get("BBSYNC_HOME", str(user_data_dir()))).expanduser()


@dataclass
class AppPaths:
    root: Path = field(default_factory=default_root)

    def __post_init__(self) -> None:
        self.root = Path(self.root).expanduser()

    @property
    def db_path(self) -> Path:
        return self.root / "state-v2.db"

    @property
    def session_path(self) -> Path:
        return self.root / "session"

    @property
    def config_path(self) -> Path:
        return self.root / "config.toml"

    @property
    def log_path(self) -> Path:
        return self.root / "bbsync.log"

    def ensure_dirs(self) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not is_windows():
            os.chmod(self.root, 0o700)


@dataclass
class ScanConfig:
    include: list[str]
    exclude: list[str]
    archive_overdue_weeks: int


@dataclass
class DownloadConfig:
    dest: str


@dataclass
class DaemonConfig:
    interval_minutes: int


@dataclass
class DashboardConfig:
    port: int


@dataclass
class Config:
    scan: ScanConfig
    download: DownloadConfig
    daemon: DaemonConfig
    dashboard: DashboardConfig


def load_config(path) -> Config:
    data: dict = {}
    p = Path(path).expanduser()
    if p.exists():
        with open(p, "rb") as f:
            data = tomllib.load(f)
    for section in ("scan", "download", "daemon", "dashboard"):
        if not isinstance(data.get(section, {}), dict):
            raise ValueError(f"{section} 必须是配置表")

    def integer(section, name, default, minimum, maximum=None):
        value = data.get(section, {}).get(name, default)
        if type(value) is not int or value < minimum or maximum is not None and value > maximum:
            raise ValueError(f"{section}.{name} 数值无效")
        return value

    scan = data.get("scan", {})
    for name in ("include", "exclude"):
        value = scan.get(name, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"scan.{name} 必须是字符串列表")
    destination = data.get("download", {}).get("dest", str(default_download_dir()))
    if not isinstance(destination, str) or not destination.strip():
        raise ValueError("download.dest 必须是非空路径")
    return Config(
        ScanConfig(
            scan.get("include", []),
            scan.get("exclude", []),
            integer("scan", "archive_overdue_weeks", 4, 0),
        ),
        DownloadConfig(str(Path(destination).expanduser())),
        DaemonConfig(integer("daemon", "interval_minutes", 120, 1)),
        DashboardConfig(integer("dashboard", "port", 8765, 0, 65535)),
    )


def make_course_filter(config: Config) -> Callable:
    inc = [s.lower() for s in config.scan.include]
    exc = [s.lower() for s in config.scan.exclude]

    def _filter(course) -> bool:
        cid = (course.course_id or "").lower()
        if inc and not any(s in cid for s in inc):
            return False
        return not any(s in cid for s in exc)

    return _filter


DEFAULT_CONFIG_TOML = """# bbsync 配置

[scan]
# 只扫这些课程代码子串(白名单)，留空 = 全部在读
include = []
# 排除这些课程代码子串(黑名单)，如体育课
exclude = ["PED"]
# 逾期超过多少周的未完成作业自动归档隐藏
archive_overdue_weeks = 4

[download]
# 课件下载目录
dest = "~/Downloads/bbsync"

[daemon]
interval_minutes = 120

[dashboard]
port = 8765
"""
