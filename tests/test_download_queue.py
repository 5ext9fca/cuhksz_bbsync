import json
import subprocess
import sys
import urllib.request

import pytest

from bbsync.config import AppPaths
from bbsync.dashboard import open_dashboard
from bbsync.store import Store


@pytest.mark.parametrize("finish", [True, False])
def test_live_queue_across_processes(tmp_path, finish):
    import threading

    paths = AppPaths(tmp_path)
    server, port = open_dashboard(paths, 0)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    code = """
import sys
from pathlib import Path
from types import SimpleNamespace
from bbsync.config import AppPaths
from bbsync.locking import lock
from bbsync.downloader import mirror
from bbsync.store import Store, now_utc
from bbsync.models import Attachment, Content

class Client:
    def walk_contents(self, cid):
        yield [], Content('d', 'doc', 'document', modified='m1')

    def list_attachments(self, cid, content):
        return [Attachment(str(i), 'slides.pdf') for i in range(2)]

    def download_attachment(self, cid, content, attachment, path, *, progress):
        progress(4, 8)
        if attachment == '0':
            print('ready', flush=True)
            input()
        else:
            raise OSError('failure')
        Path(path).write_bytes(b'12345678')
        return 8

paths = AppPaths(Path(sys.argv[1]))
with lock(paths, 'work'):
    mirror(Client(), Store(paths.db_path), SimpleNamespace(id='c', course_id='course'),
           paths.root, now=now_utc())
"""
    child = subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )

    def snapshot():
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/downloads", timeout=3) as r:
            return json.load(r)["items"]

    try:
        assert child.stdout.readline().strip() == "ready"
        active, waiting = snapshot()
        assert (active["state"], active["written"], active["total"]) == ("downloading", 4, 8)
        assert waiting["state"] == "waiting"
        if finish:
            child.communicate("\n", timeout=5)
            assert child.returncode == 0
            failed, done = snapshot()
            assert (done["state"], done["written"]) == ("done", 8)
            assert (failed["state"], failed["error"]) == ("failed", "OSError")
        else:
            child.kill()
            child.wait(timeout=5)
            assert [r["state"] for r in snapshot()] == ["interrupted", "interrupted"]
    finally:
        child.kill()
        child.communicate()
        server.shutdown()
        thread.join()
        server.server_close()


def test_terminal_history_limit_and_profile_isolation(tmp_path):
    store = Store(tmp_path / "one.db")
    for i in range(25):
        item = store.attachments.enqueue_download("course", str(i))
        store.attachments.start_transfer(item, False)
        store.attachments.complete_transfer(item, 1, False)
    store.attachments.trim_transfers()
    assert [r["filename"] for r in store.attachments.download_queue()] == [
        str(i) for i in range(24, 4, -1)
    ]
    store.close()
    other = Store(tmp_path / "two.db")
    assert other.attachments.download_queue() == []
    other.close()


def test_upgrade_keeps_download_index(tmp_path):
    import sqlite3

    db = tmp_path / "profile.db"
    store = Store(db)
    store.attachments.record_download("att:1", "course", "slides.pdf", "m1", 10, "now")
    store.close()
    with sqlite3.connect(db) as connection:
        connection.execute("DROP TABLE download_queue")
        connection.execute("UPDATE meta SET value='4' WHERE key='schema_version'")
    store = Store(db)
    assert store.schema_version() == 9
    assert store.attachments.download_queue() == []
    assert not store.attachments.need_download("att:1", "m1", 10)
    store.close()


def test_late_progress_cannot_reopen_completed_transfer():
    store = Store()
    try:
        item = store.attachments.enqueue_download("CS", "notes")
        store.attachments.start_transfer(item, False)
        store.attachments.complete_transfer(item, 12, False)
        store.attachments.update_transfer(item, 2, 20)
        store.attachments.fail_transfer(item, "late")
        store.attachments.interrupt_transfers()
        (row,) = store.attachments.download_queue()
        assert (row["state"], row["written"], row["total"]) == ("done", 12, 12)
    finally:
        store.close()
