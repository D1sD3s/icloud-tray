import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from icloud_tray.drive_mount import ICloudDriveMount

DEFAULT_FILE_TIME = datetime(2000, 1, 1, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def mock_file_drive_node(mocker, request):
    file_name = Path(request.param).name
    mock_node = mocker.MagicMock(type='file')
    mock_node.name = file_name
    mock_node.date_modified = DEFAULT_FILE_TIME
    mock_node.size = len(b"mock content")
    mock_open_response = mocker.MagicMock(raw=io.BytesIO(b"mock content"))
    mock_node.open.return_value.__enter__.return_value = mock_open_response
    mock_node.open.return_value.__exit__.return_value = False
    mock_node.upload.return_value = True
    return mock_node


@pytest.fixture
def mock_sub_folder_drive_node(mocker, mock_file_drive_node):
    mock_node = mocker.MagicMock(type='folder')
    mock_node.name = "sub_dir"
    mock_node.get_children.return_value = [mock_file_drive_node]
    mock_node.dir.return_value = [mock_file_drive_node.name]
    mock_node.__getitem__.return_value = mock_file_drive_node
    return mock_node


@pytest.fixture
def mock_folder_drive_node(mocker, mock_sub_folder_drive_node):
    mock_node = mocker.MagicMock(type='folder')
    mock_node.name = "root"
    mock_node.get_children.return_value = [mock_sub_folder_drive_node]
    mock_node.dir.return_value = [mock_sub_folder_drive_node.name]
    mock_node.__getitem__.return_value = mock_sub_folder_drive_node
    return mock_node


@pytest.fixture
def icloud_drive_mount(tmp_path, mock_folder_drive_node):
    mount_point = tmp_path / "mount"
    return ICloudDriveMount(mount_point=mount_point, icloud_drive_node=mock_folder_drive_node)
