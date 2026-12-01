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

    def record(self, completed):
        self.files.append(str(completed.path))
        self.copied += int(completed.action == "copy")
        self.downloaded += int(completed.action == "download")
        self.archived += int(completed.archived)
        if completed.archive_error:
            self.failed += 1
            self.errors.append(completed.archive_error)
