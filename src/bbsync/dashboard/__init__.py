import os
import sys

from ..config import load_config
from ..store import Store, now_utc
from .scan_job import ScanJob
from .server import DashboardState, find_port, serve

__all__ = ["DashboardState", "find_port", "open_dashboard", "serve"]


def open_dashboard(paths, port=None):
    paths.ensure_dirs()
    if port is None:
        port = load_config(paths.config_path).dashboard_port
    job = ScanJob(
        [sys.executable, "-m", "bbsync.cli", "scan"], now_fn=now_utc,
        env={**os.environ, "BBSYNC_HOME": str(paths.root), "PYTHONIOENCODING": "utf-8"},
    )
    state = DashboardState(lambda: Store(paths.db_path), now_fn=now_utc, scan_job=job, paths=paths)
    return serve(state, port=port)
