import sys

import pytest

from icloud_tray import tray_backend


@pytest.mark.parametrize("sni, lib, expected", [
    (True, True, "appindicator"),   # GNOME, KDE, waybar
    (True, False, "gtk"),           # SNI tray but bindings missing
    (False, True, "gtk"),           # i3bar, xfce: XEmbed only
    (False, False, "gtk"),
])
def test_choose(sni, lib, expected):
    assert tray_backend.choose(sni, lib) == expected


def test_no_gi_means_no_sni(monkeypatch):
    # Setting a module to None in sys.modules makes importing it raise ImportError,
    # whether or not gi is installed (CI has no system GTK bindings).
    monkeypatch.setitem(sys.modules, "gi.repository", None)
    assert tray_backend.sni_watcher_present(wait=0) is False


def test_no_gi_means_no_appindicator(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", None)
    assert tray_backend.appindicator_available() is False
