import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from icloud_tray.progress import SyncProgress, UploadProgressAdapter, shorten


@pytest.mark.parametrize("name, expected", [
    ("a.jpg", "a.jpg"),
    ("x" * 30, "x" * 30),
    ("x" * 31, "x" * 27 + "..."),
    ("A long file name that goes on.pdf", "A long file name that goes..."),
])
def test_shorten(name, expected):
    assert shorten(name) == expected


def test_text_follows_first_transfer():
    progress = SyncProgress()
    assert progress.text() is None
    with progress.download("a", 200) as a:
        a.advance(99)
        assert progress.text() == "Downloading a: 49%"
        with progress.upload("b", 10):
            assert progress.text() == "Downloading a: 49% (+1 more)"
    assert progress.text() is None


def test_transfer_removed_after_failure():
    progress = SyncProgress()
    with pytest.raises(OSError), progress.upload("a", 10):
        raise OSError
    assert progress.text() is None


def test_empty_file_and_wrong_size():
    progress = SyncProgress()
    with progress.download("a", 0) as a:
        assert a.percent == 100
    with progress.download("a", 10) as a:
        a.advance(50)
        assert a.percent == 100


def test_only_changed_percentages_are_reported():
    changes = []
    with SyncProgress(lambda: changes.append(1)).download("a", 1000) as a:
        for _ in range(1000):
            a.advance(1)
    assert len(changes) == 102  # start, 100 steps, end


def test_upload_is_sent_unchanged_and_counted():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            assert "Transfer-Encoding" not in self.headers
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    content = bytes(range(256)) * 4000
    seen = []
    progress = SyncProgress(lambda: seen.append(progress.text()))
    session = requests.Session()
    session.trust_env = False
    session.mount("http://", UploadProgressAdapter())
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        with progress.upload("big.bin", len(content)) as transfer:
            session.post(url, json={"not": "the file"})
            assert transfer.percent == 0
            session.post(url, files={"big.bin": content})
            assert transfer.percent == 100
    finally:
        server.shutdown()
        server.server_close()
    assert content in received[1]
    percentages = [int(text.split()[-1].rstrip("%")) for text in seen if text]
    assert percentages == sorted(percentages) and len(set(percentages)) > 20
