from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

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
    needle: str | tuple[str, ...]
    directory: Path

    def match(self, filename: str):
        needles = (self.needle,) if isinstance(self.needle, str) else self.needle
        folded = filename.casefold()
        return self.directory if any(word in folded for word in needles) else None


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


def rule_files(directory):
    return sorted(Path(directory).glob("*/rules.toml"))


def read_rules(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"课程配置路径包含符号链接：{path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(data.get("course_id"), str) or not data["course_id"].strip():
        raise ValueError(f"{path}: course_id 必须是非空字符串")
    return data


class CourseLayouts:
    def __init__(self, directory):
        self.entries = {}
        self.errors = []
        for path in rule_files(directory):
            try:
                data = read_rules(path)
            except (ValueError, OSError) as exc:
                self.errors.append(str(exc))
                continue
            self.entries.setdefault(data["course_id"].casefold(), []).append((path, data))

    def lookup(self, course_id):
        for key in (course_id, course_id.partition(":")[0]):
            matches = self.entries.get(key.casefold(), [])
            if len(matches) > 1:
                paths = "、".join(str(path) for path, _ in matches)
                raise ValueError(f"课程配置重名：{paths}")
            if matches:
                return parse_layout(*matches[0])
        return None


def parse_layout(path, data):
    if "root" in data:
        raise ValueError(f"{path}: 请移除 root，课程根目录由文件位置决定")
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
        if key == "filename_contains" and isinstance(value, list):
            if not value or any(not isinstance(word, str) or not word.strip() for word in value):
                raise ValueError(f"{location}.{key} 必须是非空字符串列表")
        elif not isinstance(value, str) or not value.strip():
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
                compiled_rule = RegexRule(matcher, relative)
            else:
                words = value if isinstance(value, list) else [value]
                compiled_rule = ContainsRule(tuple(word.casefold() for word in words), relative)
        except (ValueError, re.error) as exc:
            raise ValueError(f"{location}: {exc}") from exc
        rules.append(compiled_rule)
    return CourseLayout(path.parent, rules)
