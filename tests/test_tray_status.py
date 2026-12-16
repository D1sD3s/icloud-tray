import os

import pytest

os.environ["PYSTRAY_BACKEND"] = "dummy"  # the real backends need a display

from icloud_tray import tray  # noqa: E402


@pytest.fixture
def app(tmp_path):
    return tray.TrayApp(tmp_path, 300, False, username="me@example.com")


def test_status_text_per_state(app):
    assert app._status_text() == "Login needed"
    app._state = tray._State.AUTHENTICATED
    assert app._status_text() == "Logged in"
    app._last_sync = "10:30"
    assert app._status_text() == "Last sync: 10:30"
    app._state = tray._State.ERROR
    assert "see the log" in app._status_text()


def test_status_text_while_syncing(app):
    app._state = tray._State.SYNCING
    assert app._status_text() == "Checking for changes..."
    with app._progress.download("a.jpg", 100) as transfer:
        transfer.advance(42)
        assert app._status_text() == "Downloading a.jpg: 42%"


def test_status_text_while_asking(app, mocker):
    app._state = tray._State.SYNCING
    seen = []
    mocker.patch.object(tray, "_confirm_deletions",
                        side_effect=lambda *a: seen.append(app._status_text()))
    app._ask_deletions(None, [], 0)
    assert seen == ["Waiting for your answer"]
    assert app._status_text() == "Checking for changes..."
