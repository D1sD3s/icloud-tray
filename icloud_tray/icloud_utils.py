import logging
import os
from datetime import timezone
from pathlib import Path

from pyicloud.exceptions import PyiCloudAPIResponseException
from pyicloud.services.drive import DriveNode

from icloud_tray.progress import SyncProgress, Transfer

logger = logging.getLogger(__name__)

TEMP_SUFFIX = ".icloud-tray-tmp"
_CHUNK_SIZE = 64 * 1024


class ICloudRefusedError(Exception):
    """iCloud answered HTTP 200 but did not apply the change."""


def remote_mtime(icloud_file: DriveNode) -> int:
    modified = icloud_file.date_modified
    if modified.tzinfo is None:  # pyicloud returns UTC without saying so
        modified = modified.replace(tzinfo=timezone.utc)
    return int(modified.timestamp())


def _checked(result: dict, action: str) -> dict:
    """Raise if an item failed. iCloud reports e.g. ETAG_CONFLICT per item, with HTTP 200."""
    if isinstance(result, dict):
        for item in result.get("items", []):
            if item.get("status", "OK") != "OK":
                raise ICloudRefusedError(f"{action}: {item['status']}")
    return result


def move_to_trash(icloud_file: DriveNode) -> None:
    _checked(icloud_file.move_to_trash(), f"Moving {icloud_file.name} to trash")


def _rename(icloud_file: DriveNode, name: str) -> None:
    result = _checked(icloud_file.rename(name), f"Renaming {icloud_file.name}")
    if isinstance(result, dict) and result.get("items"):
        # Renaming changes the etag, and the next change needs the current one
        icloud_file.data["etag"] = result["items"][0]["etag"]


def _write_content(icloud_file: DriveNode, path: Path, transfer: Transfer) -> None:
    with open(path, 'wb') as file_out:
        if icloud_file.size is None:
            # Listed as empty. DriveNode.open() fails on these with error 500, and
            # iCloud itself answers 400 because there is nothing to download.
            try:
                response = icloud_file.connection.get_file(
                    icloud_file.data["docwsid"], zone=icloud_file.data["zone"],
                    owner_record_name=icloud_file.owner_record_name, stream=True)
            except PyiCloudAPIResponseException as e:
                if e.code != 400:
                    raise
                return
        else:
            response = icloud_file.open(stream=True)
        with response as r:
            while chunk := r.raw.read(_CHUNK_SIZE):
                file_out.write(chunk)
                transfer.advance(len(chunk))


def _download_file(icloud_file: DriveNode, target_file: Path, progress: SyncProgress):
    """Download to a temporary file first, so a failed download never truncates the target."""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    temp_file = target_file.with_name(f".{target_file.name}{TEMP_SUFFIX}")
    try:
        with progress.download(target_file.name, icloud_file.size or 0) as transfer:
            _write_content(icloud_file, temp_file, transfer)
        mtime = remote_mtime(icloud_file)
        os.utime(temp_file, (mtime, mtime))
        os.replace(temp_file, target_file)
    except Exception:
        logger.exception(f"Failed to download {target_file}")
        temp_file.unlink(missing_ok=True)
        raise


def _upload_file(icloud_directory_node: DriveNode, local_file: Path, progress: SyncProgress) -> int:
    """Upload a file, replacing an existing one. Returns the mtime that was uploaded.

    The local mtime is sent along. Without it iCloud records the upload time, and
    the next sync would mistake the file for a remote change.
    """
    mtime = int(local_file.stat().st_mtime)
    try:
        existing_icloud_file = _get_icloud_file(icloud_directory_node, local_file.name)
    except FileNotFoundError:
        logger.debug(f"New file {local_file.name} — uploading to iCloud")
        _send(icloud_directory_node, local_file, mtime, progress)
        return mtime

    original_name = existing_icloud_file.name
    _rename(existing_icloud_file, f".{original_name}_backup")
    try:
        _send(icloud_directory_node, local_file, mtime, progress)
    except Exception:
        logger.exception(f"Upload failed for {local_file.name} — rolling back to backup")
        _rename(existing_icloud_file, original_name)
        raise
    try:
        move_to_trash(existing_icloud_file)
    except Exception:
        # The new version is uploaded, so don't roll back to the old one
        logger.exception(f"Could not remove the old version of {original_name} from iCloud")
    return mtime


def _send(icloud_directory_node: DriveNode, local_file: Path, mtime: int, progress: SyncProgress) -> None:
    with progress.upload(local_file.name, local_file.stat().st_size), open(local_file, "rb") as _f:
        icloud_directory_node.upload(_f, mtime=mtime)


def _get_icloud_file(icloud_directory_node: DriveNode, filename: str) -> DriveNode:
    for file in icloud_directory_node.get_children():
        if file.name == filename:
            return file
    raise FileNotFoundError
