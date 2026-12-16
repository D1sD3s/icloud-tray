from pathlib import Path

import pytest
from PIL import Image

ICON_DIR = Path(__file__).resolve().parents[1] / "icloud_tray" / "icons"

# Lower-cased member names of icloud_tray.tray._State. Not imported from tray.py
# because importing pystray needs a display.
STATES = ["authenticated", "syncing", "needs_reauth", "error"]


@pytest.mark.parametrize("state", STATES)
def test_tray_icon_present_and_valid(state):
    with Image.open(ICON_DIR / f"{state}.png") as img:
        assert img.size == (64, 64)
        assert img.mode == "RGBA"


def _pixels(state):
    with Image.open(ICON_DIR / f"{state}.png") as img:
        return img.convert("RGBA").tobytes()


def test_tray_icons_are_distinct():
    assert len({_pixels(s) for s in STATES}) == len(STATES)
