"""Periodic synchronization and per-profile process locks."""
import os
import threading
import time
from contextlib import ExitStack, contextmanager

from .config import load_config
from .dashboard import discover_or_start
from .logging_setup import setup_logging


class Busy(RuntimeError):
    pass


@contextmanager
def lock(paths, name):
    paths.ensure_dirs()
    with (paths.root / f"{name}.lock").open("a+b") as file:
        file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy(f"已有任务运行中 ({name})") from exc
        except PermissionError as exc:
            if os.name != "nt":
                raise
            raise Busy(f"已有任务运行中 ({name})") from exc
        yield


def run_daemon(paths, sync=None):
    from .sync import run_online

    with lock(paths, "daemon"), ExitStack() as stack:
        log = setup_logging(paths.log_path)
        dashboard_started = False
        interval = 120
        while True:
            try:
                config = load_config(paths.config_path)
                interval = config.interval_minutes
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
                with lock(paths, "work"):
                    summary, failed = run_online(paths, "daemon") if sync is None else sync()
                (log.error if failed else log.info)(summary)
            except Busy as exc:
                log.info(str(exc))
            except Exception as exc:
                log.error(f"同步失败：{exc}")
            deadline = time.time() + interval * 60
            while (remaining := deadline - time.time()) > 0:
                time.sleep(min(remaining, 30))
