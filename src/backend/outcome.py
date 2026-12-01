"""Machine-readable results shared by synchronization entry points."""
from dataclasses import dataclass, field

from .downloader import MirrorResult
from .logging_setup import redact
from .scanner import ScanResult


@dataclass
class RunResult:
    scan: ScanResult | None = None
    scan_message: str = ""
    courses: dict[str, MirrorResult] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def state(self):
        failed = self.errors or any(course.failed for course in self.courses.values())
        if failed:
            usable = self.scan is not None or any(
                not c.failed or c.downloaded or c.copied or c.archived or c.skipped
                for c in self.courses.values()
            )
            return "partial" if usable else "failed"
        return "partial" if self.scan and self.scan.failures else "ok"

    @property
    def exit_code(self):
        return {"ok": 0, "partial": 3, "failed": 1}[self.state]

    def render(self):
        lines = [self.scan_message, *self.errors]
        for code, course in self.courses.items():
            lines.append(course_summary(code, course))
            lines.extend(course.errors[:5])
        return redact("\n".join(filter(None, lines)))


def course_summary(code, result):
    return (f"{code}：下载 {result.downloaded}，复制 {result.copied}，归档 {result.archived}，"
            f"跳过 {result.skipped}，失败 {result.failed}")
