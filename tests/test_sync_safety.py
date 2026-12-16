"""Sync tests against pyicloud's real DriveNode, on top of an in-memory iCloud.

DriveNode caches listings. MagicMock nodes don't, so they can't catch stale data.
The fake copies behaviour observed on the real service: changes need the current
etag and are refused with HTTP 200, and empty files can't be downloaded.
"""
import io
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pyicloud.exceptions import PyiCloudAPIResponseException
from pyicloud.services.drive import DriveNode
from requests import Response

from icloud_tray.drive_mount import (
    DeleteSide,
    ICloudDriveMount,
    SourceMismatchError,
    is_mass_deletion,
)
from icloud_tray.sync_state import STATE_FILE_NAME

T0 = 1_600_000_000


class FakeICloud:
    """Implements the DriveService calls DriveNode makes."""

    def __init__(self):
        self.items = {"root": {"drivewsid": "root", "docwsid": "root", "zone": "z", "type": "FOLDER"}}
        self.parent: dict[str, str] = {}
        self.content: dict[str, bytes] = {}
        self.trash: list[str] = []
        self.hide_next_listings = 0
        self.fail_downloads = False
        self.downloads = 0
        self.fail_uploads = False
        self._id = 0

    def root(self):
        return DriveNode(self, dict(self.items["root"]))

    def add(self, name, content=None, parent="root", mtime=T0):
        self._id += 1
        key = f"id{self._id}"
        item = {"drivewsid": key, "docwsid": key, "zone": "z", "etag": "1", "name": name}
        if content is None:
            item["type"] = "FOLDER"
        else:
            modified = datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            item.update(type="FILE", size=len(content), dateModified=modified)
            self.content[key] = content
        self.items[key] = item
        self.parent[key] = parent
        return key

    def remove(self, key):
        del self.parent[key]

    def files(self, parent="root", prefix=""):
        found = {}
        for key in (k for k, p in self.parent.items() if p == parent):
            name = prefix + self.items[key]["name"]
            if key in self.content:
                found[name] = self.content[key]
            else:
                found.update(self.files(key, name + "/"))
        return found

    # DriveService API
    def get_node_data(self, node_id, share_id=None):
        if node_id in self.content:
            raise PyiCloudAPIResponseException("Internal Server Error", 500)
        children = [dict(self.items[k]) for k, p in self.parent.items() if p == node_id]
        if self.hide_next_listings:
            self.hide_next_listings -= 1
            children = []
        return {**self.items[node_id], "items": children}

    def get_file(self, key, zone=None, **kwargs):
        if self.fail_downloads:
            raise OSError("connection lost")
        if not self.content[key]:
            raise PyiCloudAPIResponseException("Bad Request", 400)
        self.downloads += 1
        response = Response()
        response.status_code = 200
        response.raw = io.BytesIO(self.content[key])
        return response

    def send_file(self, folder, fh, zone=None, mtime=None, **kwargs):
        if self.fail_uploads:
            raise OSError("connection lost")
        self.add(Path(fh.name).name, fh.read(), folder, mtime)

    def create_folders(self, parent, name):
        self.add(name, parent=parent)

    def _change(self, key, etag, apply):
        item = self.items[key]
        if etag != item["etag"]:
            return {"items": [{**item, "status": "ETAG_CONFLICT"}]}
        apply()
        item["etag"] = str(int(etag) + 1)
        return {"items": [{**item, "status": "OK"}]}

    def rename_items(self, key, etag, name):
        return self._change(key, etag, lambda: self.items[key].update(name=name))

    def move_items_to_trash(self, key, etag):
        def apply():
            self.remove(key)
            self.trash.append(key)
        return self._change(key, etag, apply)

    def delete_items(self, key, etag):
        raise AssertionError("permanent delete must not be used")


class Confirm:
    def __init__(self, answer, during=lambda: None):
        self.answer, self.during, self.calls = answer, during, []

    def __call__(self, side, paths, total):
        self.calls.append((side, paths, total))
        self.during()
        return self.answer


@pytest.fixture(autouse=True, params=["UTC", "Asia/Kolkata", "America/New_York"])
def local_timezone(request, monkeypatch):
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def cloud():
    return FakeICloud()


@pytest.fixture
def mount(tmp_path, cloud):
    return ICloudDriveMount(tmp_path / "mount", cloud.root(), source="account")


def local_files(mount):
    return {str(p.relative_to(mount.mount_point)): p.read_bytes()
            for p in mount.mount_point.rglob("*") if p.is_file() and p.name != STATE_FILE_NAME}


def write(mount, name, content, mtime=T0):
    path = mount.mount_point / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (mtime, mtime))


# -- several syncs with the same node ---------------------------------------

def test_new_local_file_survives_next_sync(mount, cloud):
    cloud.add("a", b"a")
    mount.sync()
    write(mount, "mine", b"mine")
    mount.sync()
    mount.sync()
    assert local_files(mount) == cloud.files() == {"a": b"a", "mine": b"mine"}


def test_remote_changes_seen_after_first_sync(mount, cloud):
    mount.sync()
    cloud.add("later", b"x", parent=cloud.add("dir"))
    mount.sync()
    assert local_files(mount) == {"dir/later": b"x"}


def test_new_nested_folders_created_once(mount, cloud):
    mount.sync()
    write(mount, "one/two/f1", b"1")
    write(mount, "one/two/f2", b"2")
    mount.sync()
    assert cloud.files() == {"one/two/f1": b"1", "one/two/f2": b"2"}
    assert sum(i["type"] == "FOLDER" for i in cloud.items.values()) == 3  # root, one, two


def test_edit_is_uploaded_and_old_version_trashed(mount, cloud):
    key = cloud.add("a", b"old")
    mount.sync()
    write(mount, "a", b"new", T0 + 60)
    mount.sync()
    assert cloud.files() == {"a": b"new"}
    assert cloud.trash == [key]
    cloud.downloads = 0
    mount.sync()
    assert local_files(mount) == {"a": b"new"}
    assert cloud.downloads == 0  # the mtime was sent along, so nothing changed


def test_failed_upload_restores_old_version(mount, cloud):
    cloud.add("a", b"old")
    mount.sync()
    write(mount, "a", b"new", T0 + 60)
    cloud.fail_uploads = True
    mount.sync()
    assert cloud.files() == {"a": b"old"}
    cloud.fail_uploads = False
    mount.sync()
    assert cloud.files() == local_files(mount) == {"a": b"new"}


def test_downloaded_file_gets_real_mtime(mount, cloud):
    cloud.add("a", b"a", mtime=T0)
    mount.sync()
    assert (mount.mount_point / "a").stat().st_mtime == T0


def test_empty_files_sync_both_ways(mount, cloud):
    cloud.add("from-cloud", b"")
    mount.sync()
    write(mount, "from-here", b"")
    mount.sync()
    mount.sync()
    assert local_files(mount) == cloud.files() == {"from-cloud": b"", "from-here": b""}


def test_refused_delete_is_retried(mount, cloud, monkeypatch):
    key = cloud.add("a", b"a")
    mount.sync()
    (mount.mount_point / "a").unlink()
    with monkeypatch.context() as m:
        m.setattr(cloud, "move_items_to_trash",
                  lambda *a: {"items": [{"status": "ETAG_CONFLICT"}]})
        mount.sync()
    assert local_files(mount) == {}
    mount.sync()
    assert cloud.trash == [key] and local_files(mount) == {}


# -- mass deletion ----------------------------------------------------------

@pytest.mark.parametrize("count, total, expected", [
    (0, 0, False), (1, 1, False), (1, 100, False), (2, 2, True), (2, 5, False),
    (3, 6, True), (9, 100, False), (10, 1000, True),
])
def test_is_mass_deletion(count, total, expected):
    assert is_mass_deletion(count, total) is expected


@pytest.fixture
def synced(mount, cloud):
    for i in range(4):
        cloud.add(f"f{i}", b"x")
    mount.sync()
    return mount


def empty_local(mount):
    for i in range(4):
        (mount.mount_point / f"f{i}").unlink()


def test_emptied_local_folder_delete_confirmed(synced, cloud):
    empty_local(synced)
    synced._confirm_deletions = confirm = Confirm(True)
    synced.sync()
    assert confirm.calls == [(DeleteSide.ICLOUD, ["f0", "f1", "f2", "f3"], 4)]
    assert cloud.files() == {} and len(cloud.trash) == 4


def test_emptied_local_folder_keep_downloads_again(synced, cloud):
    empty_local(synced)
    synced._confirm_deletions = confirm = Confirm(False)
    synced.sync()
    synced.sync()
    assert len(confirm.calls) == 1
    assert len(cloud.files()) == len(local_files(synced)) == 4


@pytest.mark.parametrize("confirm", [None, Confirm(None)])
def test_no_answer_changes_nothing_and_asks_again(synced, cloud, confirm):
    empty_local(synced)
    synced._confirm_deletions = confirm
    synced.sync()
    assert len(cloud.files()) == 4 and local_files(synced) == {}
    synced._confirm_deletions = again = Confirm(None)
    synced.sync()
    assert len(again.calls) == 1


def test_few_deletions_do_not_ask(synced, cloud):
    (synced.mount_point / "f0").unlink()
    synced._confirm_deletions = confirm = Confirm(None)
    synced.sync()
    assert not confirm.calls and set(cloud.files()) == {"f1", "f2", "f3"}


def test_answer_only_covers_files_asked_about(synced, cloud):
    for i in range(3):
        (synced.mount_point / f"f{i}").unlink()
    synced._confirm_deletions = Confirm(True, during=(synced.mount_point / "f3").unlink)
    synced.sync()
    assert set(cloud.files()) == {"f3"}


def test_file_restored_while_asking_is_not_deleted(synced, cloud):
    empty_local(synced)
    synced._confirm_deletions = Confirm(True, during=lambda: write(synced, "f0", b"x"))
    synced.sync()
    assert set(cloud.files()) == {"f0"}


def test_one_empty_listing_is_retried(synced, cloud):
    cloud.hide_next_listings = 1
    synced._confirm_deletions = confirm = Confirm(None)
    synced.sync()
    assert not confirm.calls and len(local_files(synced)) == 4


@pytest.mark.parametrize("answer, local, remote", [(True, 0, 0), (False, 4, 4), (None, 4, 0)])
def test_emptied_icloud_asks_before_deleting_locally(synced, cloud, answer, local, remote):
    for key in list(cloud.parent):
        cloud.remove(key)
    synced._confirm_deletions = confirm = Confirm(answer)
    synced.sync()
    assert [c[0] for c in confirm.calls] == [DeleteSide.LOCAL]
    assert (len(local_files(synced)), len(cloud.files())) == (local, remote)


# -- different account or folder --------------------------------------------

def test_other_source_is_refused_without_changes(synced, cloud):
    other = ICloudDriveMount(synced.mount_point, cloud.root(), source="other")
    cloud.add("new", b"n")
    with pytest.raises(SourceMismatchError):
        other.sync()
    assert "new" not in local_files(synced) and len(cloud.files()) == 5


def test_old_state_format_is_adopted(synced):
    state_file = synced.mount_point / STATE_FILE_NAME
    state_file.write_text(json.dumps(json.loads(state_file.read_text())["files"]))
    synced.sync()
    data = json.loads(state_file.read_text())
    assert data["source"] == "account" and len(data["files"]) == 4


# -- first sync and failed downloads ----------------------------------------

@pytest.mark.parametrize("offset", [-60, 60])
def test_first_sync_keeps_differing_local_file(mount, cloud, offset):
    cloud.add("a.txt", b"cloud")
    write(mount, "a.txt", b"local", T0 + offset)
    mount.sync()
    files = local_files(mount)
    assert files.pop("a.txt") == b"cloud"
    assert list(files.values()) == [b"local"]


def test_first_sync_identical_content_makes_no_copy(mount, cloud):
    cloud.add("a.txt", b"same")
    write(mount, "a.txt", b"same", T0 + 60)
    mount.sync()
    assert local_files(mount) == {"a.txt": b"same"}


def test_failed_download_leaves_local_files_alone(mount, cloud):
    cloud.add("a.txt", b"cloud")
    cloud.add("b.txt", b"cloud")
    write(mount, "a.txt", b"local", T0 + 60)
    cloud.fail_downloads = True
    mount.sync()
    assert local_files(mount) == {"a.txt": b"local"}
