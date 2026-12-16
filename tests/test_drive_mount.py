import io
import os
from pathlib import Path

import pytest
from conftest import DEFAULT_FILE_TIME

from icloud_tray.drive_mount import ICloudDriveMount
from icloud_tray.sync_state import SyncState

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _pre_populate_state(mount_point: Path, relative: Path, mtime: float = None):
    if mtime is None:
        mtime = DEFAULT_FILE_TIME.timestamp()
    state = SyncState(mount_point)
    state.update(relative, mtime)
    state.save()


def _write_local(path: Path, content: bytes, mtime: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))


def _make_file_mock(mocker, name: str, mtime=None, content: bytes = b"mock content"):
    if mtime is None:
        mtime = DEFAULT_FILE_TIME
    mock = mocker.MagicMock(type='file')
    mock.name = name
    mock.date_modified = mtime
    mock.size = len(content)
    mock.open.return_value.__enter__.return_value = mocker.MagicMock(raw=io.BytesIO(content))
    mock.open.return_value.__exit__.return_value = False
    mock.upload.return_value = True
    return mock


# ---------------------------------------------------------------------------
# _update_file: file missing locally
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_new_remote_file_is_downloaded(icloud_drive_mount, mock_file_drive_node):
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    assert not target.exists()

    icloud_drive_mount.sync()

    assert target.read_bytes() == b"mock content"


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_locally_deleted_file_removed_from_icloud(icloud_drive_mount, mock_file_drive_node):
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "regular_file.txt")

    icloud_drive_mount.sync()

    mock_file_drive_node.move_to_trash.assert_called_once()
    mock_file_drive_node.delete.assert_not_called()  # permanent, bypasses the trash


# ---------------------------------------------------------------------------
# _update_file: file exists locally, no prior state
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_unchanged_file_not_downloaded_no_state(icloud_drive_mount, mock_file_drive_node):
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"mock content", DEFAULT_FILE_TIME.timestamp())

    icloud_drive_mount.sync()

    mock_file_drive_node.open.assert_not_called()
    assert target.read_bytes() == b"mock content"


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_remote_newer_file_downloaded_no_state(icloud_drive_mount, mock_file_drive_node):
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"old content", DEFAULT_FILE_TIME.timestamp() - 1)

    icloud_drive_mount.sync()

    mock_file_drive_node.open.assert_called_once()
    assert target.read_bytes() == b"mock content"


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_local_newer_file_no_state_kept_as_conflict_copy(icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"new content", DEFAULT_FILE_TIME.timestamp() + 1)

    icloud_drive_mount.sync()

    assert target.read_bytes() == b"mock content"
    mock_file_drive_node.move_to_trash.assert_not_called()
    conflicts = list(target.parent.glob("*.conflict.*"))
    assert [c.read_bytes() for c in conflicts] == [b"new content"]


# ---------------------------------------------------------------------------
# _update_file: file exists locally, prior state present
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_only_remote_changed_downloads_without_conflict(icloud_drive_mount, mock_file_drive_node):
    # state baseline = T-1; local unchanged at T-1; remote at T → only remote changed
    _pre_populate_state(icloud_drive_mount.mount_point,
                        Path("sub_dir") / "regular_file.txt",
                        DEFAULT_FILE_TIME.timestamp() - 1)
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"old content", DEFAULT_FILE_TIME.timestamp() - 1)

    icloud_drive_mount.sync()

    assert target.read_bytes() == b"mock content"
    assert list((icloud_drive_mount.mount_point / "sub_dir").glob("*.conflict.*")) == []


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_only_local_changed_uploads_without_conflict(
        icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    # state baseline = T (same as remote); local at T+1 → only local changed
    _pre_populate_state(icloud_drive_mount.mount_point,
                        Path("sub_dir") / "regular_file.txt",
                        DEFAULT_FILE_TIME.timestamp())
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"local edits", DEFAULT_FILE_TIME.timestamp() + 1)

    icloud_drive_mount.sync()

    mock_sub_folder_drive_node.upload.assert_called_once()
    assert list((icloud_drive_mount.mount_point / "sub_dir").glob("*.conflict.*")) == []


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_both_sides_changed_creates_conflict_copy(icloud_drive_mount, mock_file_drive_node):
    # state baseline = T-2; local at T-1; remote at T → both changed
    _pre_populate_state(icloud_drive_mount.mount_point,
                        Path("sub_dir") / "regular_file.txt",
                        DEFAULT_FILE_TIME.timestamp() - 2)
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    _write_local(target, b"local edits", DEFAULT_FILE_TIME.timestamp() - 1)

    icloud_drive_mount.sync()

    assert target.read_bytes() == b"mock content"
    conflicts = list((icloud_drive_mount.mount_point / "sub_dir").glob("*.conflict.*"))
    assert len(conflicts) == 1
    assert conflicts[0].read_bytes() == b"local edits"


# ---------------------------------------------------------------------------
# deletion pass
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_remotely_deleted_unmodified_file_removed_locally(icloud_drive_mount, mock_file_drive_node):
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "deleted_remote_file.txt")
    local_file = icloud_drive_mount.mount_point / "sub_dir/deleted_remote_file.txt"
    _write_local(local_file, b"old content", DEFAULT_FILE_TIME.timestamp())

    icloud_drive_mount.sync()

    assert not local_file.exists()


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_remotely_deleted_but_locally_modified_file_kept(icloud_drive_mount, mock_file_drive_node):
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "deleted_remote_file.txt")
    local_file = icloud_drive_mount.mount_point / "sub_dir/deleted_remote_file.txt"
    _write_local(local_file, b"local edits", DEFAULT_FILE_TIME.timestamp() + 1)

    icloud_drive_mount.sync()

    assert local_file.exists()
    assert local_file.read_bytes() == b"local edits"


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_state_cleaned_when_file_already_absent_during_remote_deletion(icloud_drive_mount, mock_file_drive_node):
    # file in state, absent both locally and remotely → no crash, removed from state
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "already_gone.txt")

    icloud_drive_mount.sync()

    loaded = SyncState(icloud_drive_mount.mount_point)
    assert not loaded.was_synced(Path("sub_dir") / "already_gone.txt")


# ---------------------------------------------------------------------------
# upload pass
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_new_local_file_uploaded(icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    local_only = icloud_drive_mount.mount_point / "sub_dir/only_local_existing_file.txt"
    _write_local(local_only, b"local file", DEFAULT_FILE_TIME.timestamp())

    icloud_drive_mount.sync()

    mock_sub_folder_drive_node.upload.assert_called_once()


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_remotely_deleted_unmodified_file_not_reuploaded(
        icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    # file in state, exists locally unmodified, not in remote → deleted (not re-uploaded)
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "deleted_remote_file.txt")
    local_file = icloud_drive_mount.mount_point / "sub_dir/deleted_remote_file.txt"
    _write_local(local_file, b"content", DEFAULT_FILE_TIME.timestamp())

    icloud_drive_mount.sync()

    assert not local_file.exists()
    mock_sub_folder_drive_node.upload.assert_not_called()


# ---------------------------------------------------------------------------
# state persistence
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_state_saved_with_correct_mtime_after_download(icloud_drive_mount, mock_file_drive_node):
    icloud_drive_mount.sync()

    loaded = SyncState(icloud_drive_mount.mount_point)
    assert loaded.was_synced(Path("sub_dir") / "regular_file.txt")
    assert loaded.get_mtime(Path("sub_dir") / "regular_file.txt") == int(DEFAULT_FILE_TIME.timestamp())


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_state_saved_with_correct_mtime_after_upload(
        icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    target = icloud_drive_mount.mount_point / "sub_dir/regular_file.txt"
    local_mtime = DEFAULT_FILE_TIME.timestamp() + 1
    _pre_populate_state(icloud_drive_mount.mount_point, Path("sub_dir") / "regular_file.txt")
    _write_local(target, b"new content", local_mtime)

    icloud_drive_mount.sync()

    loaded = SyncState(icloud_drive_mount.mount_point)
    assert loaded.get_mtime(Path("sub_dir") / "regular_file.txt") == int(local_mtime)


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_second_sync_uses_state_and_skips_unchanged_file(icloud_drive_mount, mock_file_drive_node):
    icloud_drive_mount.sync()
    mock_file_drive_node.open.reset_mock()

    icloud_drive_mount.sync()

    mock_file_drive_node.open.assert_not_called()


@pytest.mark.parametrize('mock_file_drive_node', ['root/sub_dir/regular_file.txt'], indirect=True)
def test_sync_state_file_not_uploaded(icloud_drive_mount, mock_file_drive_node, mock_sub_folder_drive_node):
    icloud_drive_mount.sync()
    assert (icloud_drive_mount.mount_point / ".icloud_tray_state").exists()
    mock_sub_folder_drive_node.upload.reset_mock()

    icloud_drive_mount.sync()

    mock_sub_folder_drive_node.upload.assert_not_called()


# ---------------------------------------------------------------------------
# structural: root-level files, multiple files, empty remote
# ---------------------------------------------------------------------------

def test_root_level_file_is_downloaded(tmp_path, mocker):
    mock_file = _make_file_mock(mocker, "root_file.txt", content=b"root content")
    mock_root = mocker.MagicMock(type='folder')
    mock_root.name = "root"
    mock_root.get_children.return_value = [mock_file]

    fs = ICloudDriveMount(mount_point=tmp_path / "mount", icloud_drive_node=mock_root)
    fs.sync()

    assert (fs.mount_point / "root_file.txt").read_bytes() == b"root content"


def test_multiple_files_in_same_directory_all_synced(tmp_path, mocker):
    file_a = _make_file_mock(mocker, "a.txt", content=b"aaa")
    file_b = _make_file_mock(mocker, "b.txt", content=b"bbb")

    mock_sub = mocker.MagicMock(type='folder')
    mock_sub.name = "docs"
    mock_sub.get_children.return_value = [file_a, file_b]

    mock_root = mocker.MagicMock(type='folder')
    mock_root.get_children.return_value = [mock_sub]

    fs = ICloudDriveMount(mount_point=tmp_path / "mount", icloud_drive_node=mock_root)
    fs.sync()

    assert (fs.mount_point / "docs/a.txt").read_bytes() == b"aaa"
    assert (fs.mount_point / "docs/b.txt").read_bytes() == b"bbb"


def test_empty_remote_does_not_affect_local_new_files(tmp_path, mocker):
    mock_root = mocker.MagicMock(type='folder')
    mock_root.get_children.return_value = []
    mock_root.dir.return_value = []
    mock_root.__getitem__ = mocker.Mock(return_value=mock_root)

    fs = ICloudDriveMount(mount_point=tmp_path / "mount", icloud_drive_node=mock_root)
    local = fs.mount_point / "new_file.txt"
    _write_local(local, b"hello", DEFAULT_FILE_TIME.timestamp())

    fs.sync()

    mock_root.upload.assert_called_once()
