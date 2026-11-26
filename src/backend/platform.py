"""Small platform-specific helpers shared by the CLI and daemon."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_windows() -> bool:
    return os.name == "nt"


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def user_data_dir() -> Path:
    return Path.home() / ".bbsync"


def default_download_dir() -> Path:
    return Path.home() / "Downloads" / "bbsync"
