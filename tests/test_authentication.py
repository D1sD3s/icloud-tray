import pytest
from pyicloud.exceptions import PyiCloudFailedLoginException

from icloud_tray import authentication


@pytest.fixture(autouse=True)
def tmp_home(tmp_path, monkeypatch):
    monkeypatch.setattr(authentication, "SESSION_DIR", tmp_path / "session")
    monkeypatch.setattr(authentication, "_USERNAME_FILE", tmp_path / "username")


def test_cached_session_used_without_password(mocker):
    service = mocker.patch.object(authentication, "PyiCloudService")
    service.return_value.requires_2fa = False
    service.return_value.requires_2sa = False

    api = authentication.try_cached_session("me@example.com")

    assert api is service.return_value
    assert service.call_args.args == ("me@example.com", None)


def test_no_cached_session_returns_none(mocker):
    mocker.patch.object(authentication, "PyiCloudService",
                        side_effect=PyiCloudFailedLoginException("No password set"))
    assert authentication.try_cached_session("me@example.com") is None


def test_untrusted_cached_session_returns_none(mocker):
    service = mocker.patch.object(authentication, "PyiCloudService")
    service.return_value.requires_2fa = True
    assert authentication.try_cached_session("me@example.com") is None


def test_username_roundtrip():
    assert authentication.load_username() is None
    authentication.save_username("me@example.com")
    assert authentication.load_username() == "me@example.com"
