"""重要公告关键词识别。"""

from __future__ import annotations

import re

_ANN_IMPORTANT = re.compile(
    r"(exam|midterm|final|quiz|make[\s_-]?up|补课|reschedul|改期|延期|座位|seat\s?map|"
    r"考试|期中|期末|deadline|due)",
    re.IGNORECASE,
)


def announcement_is_important(text: str) -> bool:
    return bool(text and _ANN_IMPORTANT.search(text))
