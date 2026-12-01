"""Per-profile process locks."""

import os
from contextlib import contextmanager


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
