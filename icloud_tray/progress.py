"""Progress of the running transfers, for the status line in the tray menu."""
import threading
from collections.abc import Callable
from contextlib import contextmanager

from requests.adapters import HTTPAdapter

_MAX_NAME_LENGTH = 30
_upload = threading.local()  # .transfer: the upload running in this thread


def shorten(name: str) -> str:
    if len(name) <= _MAX_NAME_LENGTH:
        return name
    return name[:_MAX_NAME_LENGTH - 3].rstrip() + "..."


class Transfer:
    def __init__(self, action: str, name: str, total: int, on_change: Callable[[], None]):
        self.action = action
        self.name = name
        self.total = total
        self.done = 0
        self._on_change = on_change

    @property
    def percent(self) -> int:
        return min(100, self.done * 100 // self.total) if self.total else 100

    def advance(self, count: int):
        before = self.percent
        self.done += count
        if self.percent != before:
            self._on_change()


class SyncProgress:
    """Thread-safe list of running transfers. on_change is called from any thread."""

    def __init__(self, on_change: Callable[[], None] = lambda: None):
        self._on_change = on_change
        self._lock = threading.Lock()
        self._transfers: list[Transfer] = []

    @contextmanager
    def download(self, name: str, total: int):
        with self._track(Transfer("Downloading", name, total, self._on_change)) as transfer:
            yield transfer

    @contextmanager
    def upload(self, name: str, total: int):
        """Progress is reported by UploadProgressAdapter, from inside the request."""
        with self._track(Transfer("Uploading", name, total, self._on_change)) as transfer:
            _upload.transfer = transfer
            try:
                yield transfer
            finally:
                _upload.transfer = None

    @contextmanager
    def _track(self, transfer: Transfer):
        with self._lock:
            self._transfers.append(transfer)
        self._on_change()
        try:
            yield transfer
        finally:
            with self._lock:
                self._transfers.remove(transfer)
            self._on_change()

    def text(self) -> str | None:
        """The longest running transfer, e.g. "Downloading a.jpg: 42% (+3 more)"."""
        with self._lock:
            if not self._transfers:
                return None
            first, others = self._transfers[0], len(self._transfers) - 1
        more = f" (+{others} more)" if others else ""
        return f"{first.action} {shorten(first.name)}: {first.percent}%{more}"


class _CountingBody:
    """Request body that is read in pieces and reports how much was sent."""

    def __init__(self, body: bytes, transfer: Transfer):
        self._body = memoryview(body)
        self._position = 0
        self._transfer = transfer

    def __len__(self) -> int:
        return len(self._body)

    def read(self, size: int = -1) -> bytes:
        end = len(self._body) if size is None or size < 0 else self._position + size
        chunk = bytes(self._body[self._position:end])
        self._position += len(chunk)
        self._transfer.advance(len(chunk))
        return chunk


class UploadProgressAdapter(HTTPAdapter):
    """Reports upload progress.

    pyicloud passes the whole file to requests, which sends it in one go. Wrapping
    the finished request body is the only place where the bytes can be counted.
    """

    def send(self, request, *args, **kwargs):
        transfer = getattr(_upload, "transfer", None)
        body = request.body
        is_file = request.headers.get("Content-Type", "").startswith("multipart/form-data")
        if transfer is None or not is_file or not isinstance(body, bytes):
            return super().send(request, *args, **kwargs)
        transfer.total, transfer.done = len(body), 0
        request.body = _CountingBody(body, transfer)
        try:
            return super().send(request, *args, **kwargs)
        finally:
            request.body = body
