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
        port = load_config(paths.config_path).dashboard.port
    job = ScanJob(
        [sys.executable, "-m", "bbsync.cli", "scan"],
        now_fn=now_utc,
        env={**os.environ, "BBSYNC_HOME": str(paths.root), "PYTHONIOENCODING": "utf-8"},
    )
    state = DashboardState(lambda: Store(paths.db_path), now_fn=now_utc, scan_job=job, paths=paths)
    return serve(state, port=port)


def discover_or_start(paths, port=None):
    """Serialize local discovery and publication across CLI and daemon callers."""
    import http.client
    import json
    import time

    from ..locking import Busy, lock

    paths.ensure_dirs()
    deadline = time.monotonic() + 5
    while True:
        try:
            with lock(paths, "dashboard"):
                records = sorted(paths.root.glob("dashboard-*.json"))
                for record in records:
                    connection = None
                    try:
                        actual = int(record.stem.removeprefix("dashboard-"))
                        if port is not None and actual != port:
                            continue
                        expected = json.loads(record.read_text(encoding="utf-8"))
                        connection = http.client.HTTPConnection("127.0.0.1", actual, timeout=1)
                        connection.request("GET", "/api/instance")
                        response = connection.getresponse()
                        if response.status == 200 and json.loads(response.read(512)) == expected:
                            return None, actual
                    except (ValueError, OSError, OverflowError, http.client.HTTPException):
                        pass
                    finally:
                        if connection:
                            connection.close()
                    record.unlink(missing_ok=True)

                server, actual = open_dashboard(paths, port)
                record = paths.root / f"dashboard-{actual}.json"
                temp = record.with_suffix(".tmp")
                try:
                    temp.write_text(json.dumps(server.instance_id), encoding="utf-8")
                    temp.replace(record)
                except BaseException:
                    server.server_close()
                    raise

                def unpublish(record=record, server=server):
                    try:
                        with lock(paths, "dashboard"):
                            if (
                                record.exists()
                                and json.loads(record.read_text(encoding="utf-8"))
                                == server.instance_id
                            ):
                                record.unlink()
                    except (Busy, FileNotFoundError, ValueError):
                        pass  # Discovery validates and removes stale records on the next lookup.

                server.unpublish = unpublish
                return server, actual
        except Busy:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
