import hashlib
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_KEEP_LAST = 10
_MIN_INTERVAL_SECONDS = 3600
_TIMESTAMP_FMT = "%Y-%m-%d_%H-%M-%S"


class RestoreManager:
    def __init__(self, mount_point: Path):
        mount_resolved = mount_point.resolve()
        slug = f"{mount_resolved.name}-{hashlib.md5(str(mount_resolved).encode()).hexdigest()[:6]}"
        self._base = Path.home() / ".icloud-tray" / slug / "restore-points"
        self._base.mkdir(parents=True, exist_ok=True)
        self._mount = mount_point
        (self._base.parent / "mount_path").write_text(str(mount_resolved))

    def create(self) -> Path | None:
        latest = self._latest()
        if latest:
            age = (datetime.now() - datetime.strptime(latest.name, _TIMESTAMP_FMT)).total_seconds()
            if age < _MIN_INTERVAL_SECONDS:
                logger.debug(f"Skipping restore point — last one was {int(age)}s ago")
                return None

        timestamp = datetime.now().strftime(_TIMESTAMP_FMT)
        dest = self._base / timestamp
        dest.mkdir()

        for src in self._mount.rglob('*'):
            if not src.is_file() or src.name == '.icloud_tray_state':
                continue
            rel = src.relative_to(self._mount)
            dst = dest / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            prev_file = (latest / rel) if latest else None
            if prev_file and prev_file.exists() and int(prev_file.stat().st_mtime) == int(src.stat().st_mtime):
                os.link(prev_file, dst)
            else:
                shutil.copy2(src, dst)

        logger.info(f"Restore point created: {timestamp}")
        self._purge()
        return dest

    def list(self) -> list[Path]:
        if not self._base.exists():
            return []
        return sorted(p for p in self._base.iterdir() if p.is_dir())

    def restore(self, timestamp: str):
        src = self._base / timestamp
        if not src.exists():
            raise FileNotFoundError(f"No restore point '{timestamp}'")
        for f in src.rglob('*'):
            if not f.is_file():
                continue
            rel = f.relative_to(src)
            dst = self._mount / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
        logger.info(f"Restored from {timestamp}")

    def _latest(self) -> Path | None:
        points = self.list()
        return points[-1] if points else None

    def _purge(self):
        for old in self.list()[:-_KEEP_LAST]:
            shutil.rmtree(old)
            logger.debug(f"Purged old restore point: {old.name}")
