import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from icloud_tray.restore_manager import _TIMESTAMP_FMT, RestoreManager


def _write(path: Path, content: bytes, mtime: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))


def _make_old(rm: RestoreManager, hours_ago: int, files: dict[str, tuple[bytes, float]]):
    """Create a fake restore point directory as if it was created `hours_ago` hours ago."""
    ts = (datetime.now() - timedelta(hours=hours_ago)).strftime(_TIMESTAMP_FMT)
    d = rm._base / ts
    d.mkdir(parents=True, exist_ok=True)
    for rel, (content, mtime) in files.items():
        f = d / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(content)
        os.utime(f, (mtime, mtime))
    return d


@pytest.fixture
def setup(tmp_path, mocker):
    mount = tmp_path / "mount"
    mount.mkdir()
    mocker.patch.object(Path, "home", return_value=tmp_path / "home")
    rm = RestoreManager(mount)
    return mount, rm


def test_first_restore_point_copies_files(setup):
    mount, rm = setup
    _write(mount / "sub/a.txt", b"hello", 1000.0)

    point = rm.create()

    assert point is not None
    assert (point / "sub/a.txt").read_bytes() == b"hello"


def test_sync_state_excluded_from_restore_point(setup):
    mount, rm = setup
    _write(mount / ".icloud_tray_state", b"{}", 1000.0)
    _write(mount / "a.txt", b"data", 1000.0)

    point = rm.create()

    assert not (point / ".icloud_tray_state").exists()
    assert (point / "a.txt").exists()


def test_rate_limit_skips_within_one_hour(setup):
    mount, rm = setup
    _write(mount / "a.txt", b"hello", 1000.0)
    rm.create()

    result = rm.create()

    assert result is None


def test_unchanged_file_uses_hardlink(setup):
    mount, rm = setup
    _write(mount / "a.txt", b"hello", 1000.0)
    p1 = _make_old(rm, hours_ago=2, files={"a.txt": (b"hello", 1000.0)})

    p2 = rm.create()

    assert p2 is not None
    assert (p2 / "a.txt").stat().st_ino == (p1 / "a.txt").stat().st_ino


def test_changed_file_is_copied_not_linked(setup):
    mount, rm = setup
    _write(mount / "a.txt", b"new content", 2000.0)
    p1 = _make_old(rm, hours_ago=2, files={"a.txt": (b"old content", 1000.0)})

    p2 = rm.create()

    assert p2 is not None
    assert (p2 / "a.txt").stat().st_ino != (p1 / "a.txt").stat().st_ino
    assert (p2 / "a.txt").read_bytes() == b"new content"


def test_new_file_in_second_point_is_copied(setup):
    mount, rm = setup
    _make_old(rm, hours_ago=2, files={"a.txt": (b"old", 1000.0)})
    _write(mount / "a.txt", b"old", 1000.0)
    _write(mount / "b.txt", b"new", 2000.0)

    p2 = rm.create()

    assert (p2 / "b.txt").read_bytes() == b"new"


def test_purge_keeps_last_10(setup):
    mount, rm = setup
    _write(mount / "a.txt", b"x", 1000.0)
    for i in range(11):
        _make_old(rm, hours_ago=12 - i, files={"a.txt": (b"x", 1000.0)})

    rm.create()

    assert len(rm.list()) == 10


def test_restore_copies_files_back_into_mount(setup):
    mount, rm = setup
    _write(mount / "sub/a.txt", b"original", 1000.0)
    point = rm.create()

    (mount / "sub/a.txt").write_bytes(b"modified")
    rm.restore(point.name)

    assert (mount / "sub/a.txt").read_bytes() == b"original"


def test_restore_raises_for_unknown_timestamp(setup):
    _, rm = setup

    with pytest.raises(FileNotFoundError):
        rm.restore("9999-01-01_00-00-00")


def test_list_returns_sorted_points(setup):
    mount, rm = setup
    _write(mount / "a.txt", b"x", 1000.0)
    p1 = _make_old(rm, hours_ago=4, files={"a.txt": (b"x", 1000.0)})
    p2 = _make_old(rm, hours_ago=2, files={"a.txt": (b"x", 1000.0)})

    points = rm.list()

    assert points[0].name == p1.name
    assert points[1].name == p2.name
