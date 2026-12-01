"""Recover interrupted online work when a reader can acquire the profile work lock."""

from .locking import Busy, lock
from .store import now_utc
from .store.attachments import ACTIVE_TRANSFERS


def download_queue(store, paths):
    items = store.download_queue()
    if paths and any(row["state"] in ACTIVE_TRANSFERS for row in items):
        try:
            with lock(paths, "work"):
                store.interrupt_transfers()
                items = store.download_queue()
        except Busy:
            pass
    return items


def online_report(store, paths):
    report = store.online_record()
    if paths and report and report["state"] == "running":
        try:
            with lock(paths, "work"):
                report = store.online_record()
                if report and report["state"] == "running":
                    store.interrupt_runs(now_utc())
                    store.interrupt_transfers()
        except Busy:
            pass
    return store.online_report()
