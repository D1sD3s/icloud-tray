import filecmp
import logging
import shutil
import threading
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from enum import Enum
from pathlib import Path

from pyicloud.services.drive import DriveNode

from icloud_tray.icloud_utils import (
    TEMP_SUFFIX,
    _download_file,
    _upload_file,
    move_to_trash,
    remote_mtime,
)
from icloud_tray.progress import SyncProgress
from icloud_tray.restore_manager import RestoreManager
from icloud_tray.sync_state import STATE_FILE_NAME, SyncState

RemoteFile = tuple[DriveNode, Path, DriveNode]

# Ask before deleting this many files in one sync, or half of all synced files.
_MASS_DELETE_COUNT = 10


class DeleteSide(Enum):
    ICLOUD = "iCloud"
    LOCAL = "local folder"


# Called with the side files would be deleted from, their paths and the number of
# synced files. Returns True to delete, False to keep them (they are copied back to
# the other side), or None for no answer (nothing happens, asked again next sync).
ConfirmDeletions = Callable[[DeleteSide, list[str], int], bool | None]


class SourceMismatchError(Exception):
    """The local folder was last synced with another account or iCloud folder."""


def is_mass_deletion(count: int, total: int) -> bool:
    return count >= _MASS_DELETE_COUNT or (count > 1 and count * 2 >= total)


class ICloudDriveMount:
    def __init__(self, mount_point: Path, icloud_drive_node: DriveNode,
                 restore_manager: RestoreManager | None = None,
                 source: str | None = None,
                 confirm_deletions: ConfirmDeletions | None = None,
                 progress: SyncProgress | None = None):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.mount_point: Path = mount_point
        self.mount_point.mkdir(parents=True, exist_ok=True)
        self.icloud_drive_node: DriveNode = icloud_drive_node
        self.processed_files: set[Path] = set()
        self._state_lock = threading.Lock()
        self._restore_manager = restore_manager
        self._source = source
        self._confirm_deletions = confirm_deletions
        self._progress = progress or SyncProgress()

    def sync(self):
        self._state = SyncState(self.mount_point)
        self._check_source()
        if self._restore_manager:
            self._restore_manager.create()
        self.logger.info("Starting synchronization...")
        self.processed_files = set()

        remote_files, delete_in_icloud, delete_locally = self._plan()

        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                executor.submit(
                    self._update_file, icloud_file, parent_node, self.mount_point / path, path,
                    str(path) in delete_in_icloud,
                ): path
                for icloud_file, path, parent_node in remote_files
            }
            for future in as_completed(futures):
                path = futures[future]
                try:
                    future.result()
                except Exception:
                    self.logger.exception(f"Error processing {path} — skipping")

        for _, path, _ in remote_files:
            self.processed_files.add(self.mount_point / path)

        self._apply_remote_deletions(remote_files, delete_locally)
        self._upload_newly_created_files()
        self._state.save()
        self.logger.info("Synchronization completed.")

    def _check_source(self):
        if self._source is None:
            return
        if self._state.source is None:
            self._state.source = self._source
        elif self._state.source != self._source:
            raise SourceMismatchError(
                f"{self.mount_point} was last synced with another account or iCloud folder")

    # -- deletions ----------------------------------------------------------

    def _plan(self) -> tuple[list[RemoteFile], set[str], set[str]]:
        """List iCloud and decide which files may be deleted on which side."""
        remote_files = self._list_remote_files()
        planned = self._find_deletions(remote_files)
        if self._is_mass(planned[DeleteSide.LOCAL]):
            # An incomplete listing looks like a mass deletion, so look twice.
            self.logger.warning("Many files are missing in iCloud — listing it again")
            remote_files = self._list_remote_files()
            planned = self._find_deletions(remote_files)

        answers: dict[DeleteSide, tuple[set[str], bool | None]] = {}
        for side, paths in planned.items():
            if self._is_mass(paths):
                self.logger.warning(f"{len(paths)} files would be deleted ({side.value}) — asking first")
                answer = None
                if self._confirm_deletions:
                    answer = self._confirm_deletions(
                        side, sorted(paths), len(self._state.synced_paths()))
                self.logger.info(f"Deletion answer ({side.value}): {answer}")
                answers[side] = (paths, answer)

        if answers:
            # The question may have been open for hours. Look again, and apply each
            # answer only to the files it was about.
            remote_files = self._list_remote_files()
            planned = self._find_deletions(remote_files)
            for side, paths in planned.items():
                if side not in answers:
                    if self._is_mass(paths):
                        planned[side] = set()
                    continue
                asked, answer = answers[side]
                if answer is False:
                    for path in paths & asked:
                        self._state.remove(Path(path))  # now a new file: copied back
                planned[side] = paths & asked if answer else set()

        return remote_files, planned[DeleteSide.ICLOUD], planned[DeleteSide.LOCAL]

    def _is_mass(self, paths: set[str]) -> bool:
        return is_mass_deletion(len(paths), len(self._state.synced_paths()))

    def _find_deletions(self, remote_files: list[RemoteFile]) -> dict[DeleteSide, set[str]]:
        remote_paths = {str(path) for _, path, _ in remote_files}
        synced = self._state.synced_paths()
        return {
            DeleteSide.ICLOUD: {p for p in synced & remote_paths
                                if not (self.mount_point / p).exists()},
            DeleteSide.LOCAL: {p for p in synced - remote_paths
                               if (self.mount_point / p).exists()
                               and not self._locally_modified(Path(p))},
        }

    def _locally_modified(self, relative_path: Path) -> bool:
        local_mtime = int((self.mount_point / relative_path).stat().st_mtime)
        return local_mtime != int(self._state.get_mtime(relative_path))

    def _apply_remote_deletions(self, remote_files: list[RemoteFile], delete_locally: set[str]):
        remote_paths = {str(path) for _, path, _ in remote_files}
        for path_str in self._state.synced_paths() - remote_paths:
            relative = Path(path_str)
            local_file = self.mount_point / relative
            if local_file.exists():
                if self._locally_modified(relative):
                    self.logger.warning(f"File {local_file} deleted remotely but modified locally — keeping.")
                elif path_str in delete_locally:
                    self.logger.info(f"File {local_file} deleted remotely — removing local copy.")
                    local_file.unlink()
                else:
                    continue  # not confirmed: decide again next sync
            self._state.remove(relative)

    # -- listing ------------------------------------------------------------

    def _list_remote_files(self) -> list[RemoteFile]:
        return list(self._iterate_remote_files(self.icloud_drive_node))

    def _iterate_remote_files(self, directory: DriveNode, path: Path = Path("")) \
            -> Generator[RemoteFile, None, None]:
        # pyicloud caches children, so without force every sync would see the first listing
        for iCloud_item in directory.get_children(force=True):
            unix_like_file_path = path / iCloud_item.name
            if iCloud_item.type == "file":
                self.logger.debug(f"Discovered remote file: {unix_like_file_path}")
                yield iCloud_item, unix_like_file_path, directory
            else:
                self.logger.debug(f"Discovered remote directory: {unix_like_file_path}")
                yield from self._iterate_remote_files(iCloud_item, unix_like_file_path)

    def _iterate_local_files(self) -> Generator[Path, None, None]:
        for file_path in self.mount_point.rglob('*'):
            if file_path.name == STATE_FILE_NAME or file_path.name.endswith(TEMP_SUFFIX):
                continue
            if file_path.is_file():
                self.logger.debug(f"Discovered local file: {file_path}")
                yield file_path

    # -- transfers ----------------------------------------------------------

    def _upload_newly_created_files(self):
        for local_file in self._iterate_local_files():
            if local_file not in self.processed_files:
                relative_path = local_file.relative_to(self.mount_point)
                if not self._state.was_synced(relative_path):
                    try:
                        target_drive_node = self._get_target_drive_node(relative_path.parent)
                        self._state.update(relative_path, _upload_file(target_drive_node, local_file, self._progress))
                    except Exception:
                        self.logger.exception(f"Failed to upload new local file {relative_path} — skipping")

    def _update_file(self, icloud_file: DriveNode, parent_directory_node: DriveNode,
                     target_file: Path, relative_path: Path, may_delete: bool):
        cloud_mtime = remote_mtime(icloud_file)
        with self._state_lock:
            state_mtime = self._state.get_mtime(relative_path)

        if not target_file.exists():
            if state_mtime is None:
                self.logger.info(f"New file {target_file} — downloading.")
                _download_file(icloud_file, target_file, self._progress)
                self._set_synced(relative_path, cloud_mtime)
            elif may_delete:
                self.logger.info(f"File {target_file} deleted locally — moving to iCloud trash.")
                move_to_trash(icloud_file)
                with self._state_lock:
                    self._state.remove(relative_path)
            # else: not confirmed, or deleted while this sync was running: next sync
            return

        local_mtime = int(target_file.stat().st_mtime)
        if cloud_mtime == local_mtime:
            self.logger.debug(f"File {target_file} unchanged.")
            self._set_synced(relative_path, cloud_mtime)
            return

        # Without a previous sync there is no telling which side is right.
        remote_changed = state_mtime is None or cloud_mtime != int(state_mtime)
        local_changed = state_mtime is None or local_mtime != int(state_mtime)
        if remote_changed and local_changed:
            self._handle_conflict(icloud_file, target_file, relative_path, cloud_mtime)
        elif remote_changed:
            self.logger.info(f"File {target_file} changed remotely — downloading.")
            _download_file(icloud_file, target_file, self._progress)
            self._set_synced(relative_path, cloud_mtime)
        else:
            self.logger.info(f"File {target_file} changed locally — uploading.")
            self._set_synced(relative_path, _upload_file(parent_directory_node, target_file, self._progress))

    def _set_synced(self, relative_path: Path, mtime: int):
        with self._state_lock:
            self._state.update(relative_path, mtime)

    def _handle_conflict(self, icloud_file: DriveNode, target_file: Path, relative_path: Path, cloud_mtime: int):
        conflict_name = f"{target_file.stem}.conflict.{int(datetime.now().timestamp())}{target_file.suffix}"
        conflict_path = target_file.parent / conflict_name
        shutil.copy2(target_file, conflict_path)
        try:
            _download_file(icloud_file, target_file, self._progress)
        except Exception:
            conflict_path.unlink()  # target is untouched, don't leave a copy per attempt
            raise
        if filecmp.cmp(conflict_path, target_file, shallow=False):
            conflict_path.unlink()  # same content, only the timestamps differed
        else:
            self.logger.warning(f"Conflict on {target_file.name} — local copy saved as {conflict_name}, "
                                "iCloud version downloaded.")
        self._set_synced(relative_path, cloud_mtime)

    def _get_target_drive_node(self, relative_directory: Path) -> DriveNode:
        """Return the iCloud folder for a relative path, creating missing folders."""
        node = self.icloud_drive_node
        for name in relative_directory.parts:
            if name not in node.dir():
                self.logger.info(f"Create Directory node {name}")
                node.mkdir(name)
                node.get_children(force=True)
                if name not in node.dir():
                    raise FileNotFoundError(f"Folder {name} did not appear in iCloud after creating it")
            node = node[name]
        return node
