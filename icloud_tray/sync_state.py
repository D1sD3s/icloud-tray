import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_FILE_NAME = ".icloud_tray_state"


class SyncState:
    """Modification time of every file at its last successful sync.

    `source` identifies the account and iCloud folder the state belongs to. It is
    None for new states and for files written before it was recorded.
    """

    def __init__(self, mount_point: Path):
        self._path = mount_point / STATE_FILE_NAME
        self.source: str | None = None
        self._state: dict[str, float] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text())
        except (ValueError, OSError):
            logger.warning(f"Corrupt or unreadable sync state at {self._path} — starting fresh")
            return
        if isinstance(data.get("files"), dict):
            self.source = data.get("source")
            self._state = data["files"]
        else:
            self._state = data  # old format: only the path -> mtime mapping

    def get_mtime(self, relative: Path) -> float | None:
        return self._state.get(str(relative))

    def was_synced(self, relative: Path) -> bool:
        return str(relative) in self._state

    def synced_paths(self) -> set[str]:
        return set(self._state.keys())

    def update(self, relative: Path, mtime: float) -> None:
        self._state[str(relative)] = mtime

    def remove(self, relative: Path) -> None:
        self._state.pop(str(relative), None)

    def save(self) -> None:
        try:
            self._path.write_text(json.dumps({"source": self.source, "files": self._state}, indent=2))
        except OSError:
            logger.exception(f"Failed to save sync state to {self._path}")
