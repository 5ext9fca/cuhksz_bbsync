"""Machine-readable results shared by synchronization entry points."""

from dataclasses import dataclass, field

from .files.result import MirrorResult
from .logging_setup import redact
from .models import CourseRef
from .scanner import ScanResult


@dataclass
class RunResult:
    run_id: int | None = None
    scan: ScanResult | None = None
    destination: str | None = None
    courses: dict[str, MirrorResult] = field(default_factory=dict)
    identities: dict[str, CourseRef] = field(default_factory=dict)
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


def render_run(result):
    lines = [render_scan(result.scan) if result.scan else "", *result.errors]
    if result.destination:
        lines.append(f"下载目录：{result.destination}")
    for cid, course in result.courses.items():
        ref = result.identities.get(cid)
        label = (ref.name or ref.code) if ref else cid
        lines.append(course_summary(label, course))
        lines.extend(course.errors[:5])
    return redact("\n".join(filter(None, lines)))


def course_summary(code, result):
    return (
        f"{code}：下载 {result.downloaded}，复制 {result.copied}，归档 {result.archived}，"
        f"跳过 {result.skipped}，失败 {result.failed}"
    )


def render_scan(result):
    lines = [
        f"扫描完成：{result.courses_scanned} 门在读课，新事件 {result.new_events}，已推送 {result.sent}。"
    ]
    if result.failures:
        lines.append(f"⚠ 部分维度失败 {len(result.failures)} 处：{'; '.join(result.failures[:5])}")
    if result.archived:
        lines.append(f"已归档 {result.archived} 个逾期旧作业")
    lines.append(f"未完成作业：{result.outstanding} 项（bbsync tasks 查看）")
    return "\n".join(lines)
