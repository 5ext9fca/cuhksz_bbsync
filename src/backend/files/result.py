from dataclasses import dataclass, field


@dataclass
class MirrorResult:
    archived: int = 0
    copied: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0
    files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
