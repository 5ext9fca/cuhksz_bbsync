"""Periodic synchronization and per-profile process locks."""
import os
import time
from contextlib import contextmanager

from .config import load_config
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


def run_daemon(paths, sync):
    with lock(paths, "daemon"):
        log = setup_logging(paths.log_path)
        interval = 120
        while True:
            try:
                interval = load_config(paths.config_path).interval_minutes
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
