from __future__ import annotations

import sys

from .cli_parser import build_parser
from .config import AppPaths
from .logging_setup import redact
from .platform import is_windows


def _configure_console() -> None:
    if not is_windows():
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv=None) -> int:
    _configure_console()
    p = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["download"]:
        p.error("请使用 bbsync files pull")
    if argv[:2] in (["config", "preview"], ["config", "apply"]):
        p.error(f"请使用 bbsync files {argv[1]}")
    args = p.parse_args(argv)
    try:
        if getattr(args, "home", None):
            import os

            os.environ["BBSYNC_HOME"] = args.home
        if args.cmd == "repair-filenames":
            from .locking import lock

            with lock(AppPaths(), "work"):
                return args.fn(args)
        return args.fn(args)
    except Exception as e:  # noqa: BLE001
        print(redact(f"错误：{e}"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
