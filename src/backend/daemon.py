"""Periodic synchronization and per-profile process locks."""

import threading
import time
from contextlib import ExitStack

from .config import load_config
from .dashboard import discover_or_start
from .locking import Busy, lock
from .logging_setup import setup_logging
from .outcome import render_run


def run_daemon(paths, sync=None):
    from .sync import run_online

    with lock(paths, "daemon"), ExitStack() as stack:
        log = setup_logging(paths.log_path)
        dashboard_started = False
        interval = 120
        while True:
            try:
                config = load_config(paths.config_path)
                interval = config.daemon.interval_minutes
                if not dashboard_started:
                    server = None
                    try:
                        server, port = discover_or_start(paths)
                    except (Busy, OSError, OverflowError) as exc:
                        log.error(f"任务看板启动失败，下轮重试：{exc}")
                    else:
                        if server is None:
                            log.info(f"复用任务看板：http://127.0.0.1:{port}/")
                    if server is not None:
                        stack.callback(server.server_close)
                        thread = threading.Thread(target=server.serve_forever, name="dashboard")
                        thread.start()
                        stack.callback(thread.join)
                        stack.callback(server.shutdown)
                        dashboard_started = True
                        url = f"任务看板：http://127.0.0.1:{port}/"
                        log.info(url)
                        print(url, flush=True)
                if sync is None:
                    result = run_online(paths, "daemon")
                    summary, failed = render_run(result), result.state != "ok"
                else:
                    with lock(paths, "work"):
                        summary, failed = sync()
                (log.error if failed else log.info)(summary)
            except Busy as exc:
                log.info(str(exc))
            except Exception as exc:
                log.error(f"同步失败：{exc}")
            deadline = time.time() + interval * 60
            while (remaining := deadline - time.time()) > 0:
                time.sleep(min(remaining, 30))
