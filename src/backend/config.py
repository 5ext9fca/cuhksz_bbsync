from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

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


_GROUP_SLOT = re.compile(r"\{([A-Za-z_]\w*)\}")


def _relative_directory(folder: str) -> Path:
    relative = Path(folder)
    windows = PureWindowsPath(folder)
    if relative.anchor or windows.anchor or ".." in relative.parts or ".." in windows.parts:
        raise ValueError("directory 必须位于课程目录内")
    return relative


def _expand_directory(directory: Path, match: re.Match[str]) -> Path:
    def capture(slot: re.Match[str]) -> str:
        value = match.group(slot[1])
        if not value or value.endswith((".", " ")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', value):
            raise ValueError(f"directory 捕获组 {slot[1]} 不能用作目录名")
        return value

    return _relative_directory(_GROUP_SLOT.sub(capture, str(directory)))


@dataclass
class ContainsRule:
    needle: str
    directory: Path

    def match(self, filename: str):
        return self.directory if self.needle in filename.casefold() else None


@dataclass
class RegexRule:
    pattern: re.Pattern[str]
    directory: Path

    def match(self, filename: str):
        match = self.pattern.search(filename)
        return _expand_directory(self.directory, match) if match else None


@dataclass(frozen=True)
class LayoutMatch:
    index: int
    directory: Path


@dataclass
class CourseLayout:
    root: Path | None
    rules: list[ContainsRule | RegexRule]

    def match_directory(self, filename: str) -> Path | None:
        match = self.match_rule(filename)
        return match.directory if match else None

    def match_rule(self, filename: str) -> LayoutMatch | None:
        for index, rule in enumerate(self.rules, 1):
            directory = rule.match(filename)
            if directory is not None:
                return LayoutMatch(index, directory)
        return None


def load_course_layout(directory: Path, course_id: str) -> CourseLayout | None:
    if not directory.exists():
        return None
    files = list(directory.glob("*.toml"))
    for key in (course_id, course_id.partition(":")[0]):
        matches = [p for p in files if p.stem.casefold() == key.casefold()]
        if matches:
            break
    else:
        return None
    if len(matches) != 1:
        raise ValueError(f"课程配置重名: {matches}")
    path = matches[0]
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ValueError(f"{path}: {e}") from e
    root = None
    if "root" in data:
        value = data["root"]
        if not isinstance(value, str) or not Path(value).expanduser().is_absolute():
            raise ValueError(f"{path}: root 必须是绝对路径或 ~/ 路径")
        root = Path(value).expanduser()
    rules = []
    if not isinstance(data.get("rules", []), list):
        raise TypeError(f"{path}: rules 必须是规则列表")
    for i, rule in enumerate(data.get("rules", []), 1):
        if not isinstance(rule, dict):
            raise TypeError(f"{path}: rules[{i}] 必须是规则表")
        location = f"{path}: rules[{i}]"
        keys = [key for key in ("filename_contains", "filename_regex") if key in rule]
        if len(keys) != 1:
            raise ValueError(f"{location} 必须指定 filename_contains 或 filename_regex 其中一项")
        key = keys[0]
        value = rule[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{location}.{key} 不能为空")
        folder = rule.get("directory")
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError(f"{location}.directory 不能为空")
        try:
            relative = _relative_directory(folder)
            if key == "filename_regex":
                matcher = re.compile(value, re.IGNORECASE)
                literal = _GROUP_SLOT.sub("", folder)
                if "{" in literal or "}" in literal:
                    raise ValueError("directory 占位符必须使用 {组名}")
                for name in _GROUP_SLOT.findall(folder):
                    if name not in matcher.groupindex:
                        raise ValueError(f"directory 引用了未知捕获组 {name}")
            else:
                matcher = value.casefold()
        except (ValueError, re.error) as exc:
            raise ValueError(f"{location}: {exc}") from exc
        rules.append(
            ContainsRule(matcher, relative)
            if isinstance(matcher, str)
            else RegexRule(matcher, relative)
        )
    return CourseLayout(root, rules)
