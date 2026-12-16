import pytest

from icloud_tray import autostart


@pytest.fixture(autouse=True)
def xdg_config(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return tmp_path


def test_enable_disable_roundtrip(xdg_config):
    assert not autostart.is_enabled()
    autostart.enable(["/usr/bin/python3", "-m", "icloud_tray", "-m", "/home/me/icloud"])
    assert autostart.is_enabled()
    content = (xdg_config / "autostart" / "icloud-tray.desktop").read_text()
    assert "Exec=/usr/bin/python3 -m icloud_tray -m /home/me/icloud\n" in content
    autostart.disable()
    assert not autostart.is_enabled()


def test_disable_when_not_enabled_is_noop():
    autostart.disable()
    assert not autostart.is_enabled()


def test_exec_quotes_special_chars(xdg_config):
    autostart.enable(["/opt/my python/bin/python", "-m", "icloud_tray", "-m", "/home/me/i$cloud 100%"])
    content = (xdg_config / "autostart" / "icloud-tray.desktop").read_text()
    assert 'Exec="/opt/my python/bin/python" -m icloud_tray -m "/home/me/i\\$cloud 100%%"\n' in content
