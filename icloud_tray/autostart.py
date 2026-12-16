"""Start-on-login via an XDG autostart entry (~/.config/autostart/icloud-tray.desktop).

Picked up by GNOME, KDE, XFCE, and by i3 when it runs `dex --autostart`.
"""
import os
from pathlib import Path

_FILE_NAME = "icloud-tray.desktop"


def _autostart_file() -> Path:
    config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config_home) / "autostart" / _FILE_NAME


def _quote(arg: str) -> str:
    # Desktop Entry spec: quote args containing reserved chars, escaping " ` $ \
    if arg and not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    escaped = "".join("\\" + c if c in '"`$\\' else c for c in arg)
    return f'"{escaped}"'


def is_enabled() -> bool:
    return _autostart_file().is_file()


def enable(command: list[str]):
    path = _autostart_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    exec_line = " ".join(_quote(a) for a in command).replace("%", "%%")
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=iCloud Tray\n"
        "Comment=Sync a local directory with iCloud Drive\n"
        f"Exec={exec_line}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def disable():
    _autostart_file().unlink(missing_ok=True)
