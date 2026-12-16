"""Pick the pystray backend the running tray can actually display.

There are two tray protocols on Linux:

- StatusNotifierItem (SNI, "AppIndicator"): D-Bus based. GNOME (with the
  AppIndicator extension), KDE, waybar. pystray backend: "appindicator".
- XEmbed: the legacy X11 protocol. i3bar, xfce4-panel, ... pystray backend: "gtk".

An SNI tray announces itself by owning org.kde.StatusNotifierWatcher on the
session bus. Qt and Chromium decide the same way; pystray doesn't, it only
looks at which libraries are installed.
"""
import logging
import time

logger = logging.getLogger(__name__)

_SNI_WATCHER = "org.kde.StatusNotifierWatcher"


def sni_watcher_present(wait: float = 2.0, poll: float = 0.25) -> bool:
    """True if an SNI tray host is on the session bus.

    Waits up to `wait` seconds because at login the tray may register after us.
    """
    try:
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except Exception:
        logger.debug("No session D-Bus available", exc_info=True)
        return False

    deadline = time.monotonic() + wait
    while True:
        try:
            reply = bus.call_sync(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "NameHasOwner", _variant_name(), None, Gio.DBusCallFlags.NONE, 1000, None,
            )
            if reply.unpack()[0]:
                return True
        except Exception:
            logger.debug("NameHasOwner call failed", exc_info=True)
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


def _variant_name():
    from gi.repository import GLib
    return GLib.Variant("(s)", (_SNI_WATCHER,))


def appindicator_available() -> bool:
    """True if the AppIndicator GObject bindings pystray needs are installed."""
    try:
        import gi
    except ImportError:
        return False
    for name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            return True
        except ValueError:
            continue
    return False


def choose(sni_present: bool, has_appindicator: bool) -> str:
    if sni_present and has_appindicator:
        return "appindicator"
    return "gtk"


def detect() -> str:
    sni = sni_watcher_present()
    lib = appindicator_available()
    if sni and not lib:
        logger.warning("The tray uses AppIndicator but its bindings are missing, the icon may "
                       "not show. sudo apt install gir1.2-ayatanaappindicator3-0.1")
    backend = choose(sni, lib)
    logger.info(f"Tray backend: {backend} (SNI tray {'found' if sni else 'not found'})")
    return backend
