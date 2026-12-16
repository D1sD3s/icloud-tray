import functools
import hashlib
import logging
import subprocess
import threading
import time
from enum import Enum
from pathlib import Path

import pystray
from PIL import Image
from pyicloud.exceptions import PyiCloudAPIResponseException, PyiCloudFailedLoginException

from icloud_tray import autostart
from icloud_tray.authentication import (
    AuthCancelled,
    create_session,
    load_username,
    save_username,
    try_cached_session,
)
from icloud_tray.drive_mount import DeleteSide, ICloudDriveMount, SourceMismatchError
from icloud_tray.progress import SyncProgress, UploadProgressAdapter
from icloud_tray.restore_manager import RestoreManager

logger = logging.getLogger(__name__)


class _State(Enum):
    AUTHENTICATED = "authenticated"
    SYNCING       = "syncing"
    NEEDS_REAUTH  = "needs reauth"
    ERROR         = "error"


# One PNG per state, named after the enum member (e.g. needs_reauth.png).
# Sources and generator live in assets/icons/.
_ICON_DIR = Path(__file__).with_name("icons")


@functools.cache
def _load_icon(state: _State) -> Image.Image:
    with Image.open(_ICON_DIR / f"{state.name.lower()}.png") as img:
        return img.convert("RGBA")


def _zenity(mode: str, text: str, *flags: str, **kwargs) -> subprocess.CompletedProcess:
    args = ['zenity', f'--{mode}', f'--text={text}', *(f'--{flag}' for flag in flags)]
    for k, v in kwargs.items():
        args.append(f'--{k}={v}')
    return subprocess.run(args, capture_output=True, text=True)


def _zenity_prompt(text: str, password: bool = False) -> str | None:
    mode = 'password' if password else 'entry'
    result = _zenity(mode, text, title='iCloud Tray')
    return result.stdout.strip() if result.returncode == 0 else None


def _zenity_2fa_prompt() -> str | None:
    result = _zenity('entry', 'Enter the code from your Apple device:', title='iCloud 2FA')
    return result.stdout.strip() if result.returncode == 0 else None


def _confirm_deletions(side: DeleteSide, paths: list[str], total: int) -> bool | None:
    """Ask before a mass deletion. Closing the dialog counts as keeping the files."""
    shown = "\n".join(f"  {p}" for p in paths[:8])
    if len(paths) > 8:
        shown += f"\n  and {len(paths) - 8} more"
    if side is DeleteSide.ICLOUD:
        text = (f"{len(paths)} of {total} synced files are missing from your local folder:\n\n{shown}\n\n"
                "Delete them from iCloud too? They go to Recently Deleted.\n"
                "If you keep them, they are downloaded again.")
        delete_label, keep_label = "Delete from iCloud", "Keep in iCloud"
    else:
        text = (f"{len(paths)} of {total} synced files are missing in iCloud:\n\n{shown}\n\n"
                "Delete your local copies too? This cannot be undone.\n"
                "If you keep them, they are uploaded again.")
        delete_label, keep_label = "Delete local copies", "Keep local copies"
    try:
        result = _zenity('question', text, 'no-markup', 'default-cancel', title='iCloud Tray',
                         **{'ok-label': delete_label, 'cancel-label': keep_label})
    except FileNotFoundError:
        logger.error("zenity not found — sudo apt install zenity")
        return None
    # 0: delete button, 1: keep button or window closed, anything else: zenity failed
    return {0: True, 1: False}.get(result.returncode)


def _source_id(username: str, folder: str | None) -> str:
    """Identify account + iCloud folder without writing the Apple ID into the synced folder."""
    return hashlib.sha256(f"{username.lower()}\n{folder or ''}".encode()).hexdigest()[:16]


class TrayApp:
    def __init__(self, mount_point: Path, interval: int, restore_points: bool,
                 accept_terms: bool = False, username: str | None = None,
                 folder: str | None = None, autostart_command: list[str] | None = None,
                 log_file: Path | None = None):
        self._mount_point = mount_point
        self._accept_terms = accept_terms
        self._folder = folder
        self._autostart_command = autostart_command
        self._log_file = log_file
        self._progress = SyncProgress(on_change=self._refresh_menu)
        self._refresh_pending = False
        self._waiting_for_answer = False
        self._last_sync: str | None = None
        self._interval = interval
        self._restore_points = restore_points
        self._state = _State.NEEDS_REAUTH
        self._lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._mismatch_shown = False
        self._reauth_event = threading.Event()
        self._stop_event = threading.Event()
        self._fs: ICloudDriveMount | None = None
        self._icon: pystray.Icon | None = None
        self._username: str | None = username or load_username()

    def run(self):
        self._icon = pystray.Icon(
            "icloud-tray",
            _load_icon(self._state),
            "icloud-tray — needs reauth",
            menu=pystray.Menu(
                pystray.MenuItem(lambda _: self._status_text(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Sync Now",
                    self._on_sync_now,
                    enabled=lambda _: self._state in (_State.AUTHENTICATED, _State.ERROR),
                ),
                pystray.MenuItem(
                    "Re-authenticate",
                    self._on_reauth,
                    enabled=lambda _: self._state == _State.NEEDS_REAUTH or self._fs is None,
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    lambda _: ("Disable on startup" if autostart.is_enabled()
                               else "Enable on startup"),
                    self._on_toggle_autostart,
                    enabled=lambda _: (autostart.is_enabled()
                                       or self._autostart_command is not None),
                ),
                pystray.MenuItem(
                    "Open log",
                    self._on_open_log,
                    enabled=lambda _: self._log_file is not None,
                ),
                pystray.MenuItem("Quit", self._on_quit),
            ),
        )
        threading.Thread(target=self._sync_loop, daemon=True).start()
        try:
            self._icon.run()
        except Exception:
            # On quit, pystray fails if no notification service is running
            if not self._stop_event.is_set():
                raise
            logger.debug("Error while closing the tray icon", exc_info=True)

    def _set_state(self, state: _State):
        with self._lock:
            self._state = state
        if self._icon:
            self._icon.icon = _load_icon(state)
            self._icon.title = f"icloud-tray — {state.value}"
        self._refresh_menu()

    def _status_text(self) -> str:
        if self._waiting_for_answer:
            return "Waiting for your answer"
        if self._state is _State.SYNCING:
            return self._progress.text() or "Checking for changes..."
        if self._state is _State.NEEDS_REAUTH:
            return "Login needed"
        if self._state is _State.ERROR:
            return "Last sync failed, see the log"
        return f"Last sync: {self._last_sync}" if self._last_sync else "Logged in"

    def _refresh_menu(self):
        """Show the current labels, at most four times a second. Called from any thread."""
        with self._lock:
            if self._icon is None or self._refresh_pending:
                return
            self._refresh_pending = True
        try:
            from gi.repository import GLib
        except ImportError:  # no GTK backend
            self._refresh_pending = False
            self._icon.update_menu()
            return
        GLib.timeout_add(250, self._apply_menu_refresh)

    def _apply_menu_refresh(self) -> bool:
        self._refresh_pending = False
        # Change the existing menu in place: update_menu() builds a new one, which
        # would leave an open menu showing the old progress.
        menu = getattr(self._icon, "_menu_handle", None)
        widgets = menu.get_children() if menu else []
        items = list(self._icon.menu)
        if len(widgets) != len(items):
            self._icon.update_menu()
            return False
        for widget, item in zip(widgets, items):
            if item is not pystray.Menu.SEPARATOR:
                if widget.get_label() != item.text:
                    widget.set_label(item.text)
                widget.set_sensitive(item.enabled)
        return False  # run once

    def _on_sync_now(self, icon, item):
        threading.Thread(target=self._do_sync, daemon=True).start()

    def _on_reauth(self, icon, item):
        threading.Thread(target=self._do_reauth, daemon=True).start()

    def _on_toggle_autostart(self, icon, item):
        try:
            if autostart.is_enabled():
                autostart.disable()
                logger.info("Start on login disabled")
            elif self._autostart_command:
                autostart.enable(self._autostart_command)
                logger.info("Start on login enabled")
        except OSError:
            logger.exception("Could not change start-on-login setting")
            _zenity('error', 'Could not change the start-on-login setting', title='iCloud Tray')
        icon.update_menu()

    def _on_open_log(self, icon, item):
        try:
            from gi.repository import Gio
            Gio.AppInfo.launch_default_for_uri(self._log_file.as_uri(), None)
        except Exception:
            logger.exception("Could not open the log file")
            threading.Thread(target=_zenity, args=('error', f"Could not open {self._log_file}", 'no-markup'),
                             daemon=True).start()

    def _ask_deletions(self, side: DeleteSide, paths: list[str], total: int) -> bool | None:
        self._waiting_for_answer = True
        self._refresh_menu()
        try:
            return _confirm_deletions(side, paths, total)
        finally:
            self._waiting_for_answer = False
            self._refresh_menu()

    def _on_quit(self, icon, item):
        self._stop_event.set()
        icon.stop()

    def _login(self, interactive: bool):
        """Return an authenticated api, or None if cancelled/failed.

        Always tries the cached session first. Only shows dialogs if interactive.
        """
        if self._username:
            try:
                api = try_cached_session(self._username, self._accept_terms)
            except Exception:
                logger.exception("Cached session login failed")
                api = None
            if api:
                return api

        if not interactive:
            return None

        if not self._username:
            self._username = _zenity_prompt('iCloud username (email):')
            if not self._username:
                return None

        password = _zenity_prompt(f'iCloud password for {self._username}:', password=True)
        if not password:
            return None

        try:
            return create_session(self._username, password, _zenity_2fa_prompt,
                                  accept_terms=self._accept_terms)
        except AuthCancelled:
            logger.info("2FA cancelled")
        except ValueError as e:
            _zenity('error', str(e), title='iCloud 2FA')
        except PyiCloudFailedLoginException:
            logger.exception("Login failed")
            _zenity('error', 'Login failed — check your credentials', title='iCloud Tray')
            self._username = None
        except FileNotFoundError:
            raise
        except Exception:
            logger.exception("Authentication failed")
            _zenity('error', 'Login failed — see the log for details', title='iCloud Tray')
        return None

    def _do_reauth(self, interactive: bool = True):
        try:
            api = self._login(interactive)
        except FileNotFoundError:
            logger.error("zenity not found — sudo apt install zenity")
            self._set_state(_State.ERROR)
            return
        if api is None:
            # Stay (or fall back) to the amber lock; the user can click Re-authenticate.
            self._set_state(_State.NEEDS_REAUTH)
            if not interactive:
                logger.info("No valid cached session — waiting for Re-authenticate")
            return
        save_username(self._username)

        try:
            restore_manager = RestoreManager(self._mount_point) if self._restore_points else None
            root = api.drive[self._folder] if self._folder else api.drive
            fs = ICloudDriveMount(self._mount_point, root, restore_manager,
                                  source=_source_id(self._username, self._folder),
                                  confirm_deletions=self._ask_deletions,
                                  progress=self._progress)
            api.session.mount("https://", UploadProgressAdapter())
        except Exception:
            logger.exception("Could not open iCloud Drive")
            self._set_state(_State.ERROR)
            return
        with self._lock:
            self._fs = fs
        self._set_state(_State.AUTHENTICATED)
        self._reauth_event.set()
        logger.info("Authentication successful")

    def _do_sync(self):
        with self._lock:
            fs = self._fs
        # A sync can wait a long time for an answer; never start a second one meanwhile.
        if not fs or not self._sync_lock.acquire(blocking=False):
            return
        try:
            self._run_sync(fs)
        finally:
            self._sync_lock.release()

    def _run_sync(self, fs: ICloudDriveMount):
        self._set_state(_State.SYNCING)
        try:
            fs.sync()
            self._last_sync = time.strftime("%H:%M")
            self._set_state(_State.AUTHENTICATED)
        except (PyiCloudAPIResponseException, PyiCloudFailedLoginException) as e:
            logger.warning(f"Auth error during sync: {e}")
            self._set_state(_State.NEEDS_REAUTH)
        except SourceMismatchError as e:
            logger.error(f"Not syncing: {e}")
            self._set_state(_State.ERROR)
            if not self._mismatch_shown:
                self._mismatch_shown = True
                _zenity('error', f"{e}.\n\nNothing was changed. Start the app with a different "
                        "local folder (-m), or with the same account and -f as before.",
                        'no-markup', title='iCloud Tray')
        except Exception:
            logger.exception("Sync failed")
            self._set_state(_State.ERROR)

    def _sync_loop(self):
        # Silent on startup: never pop dialogs at login, just show the icon state.
        self._do_reauth(interactive=False)
        while not self._stop_event.is_set():
            with self._lock:
                state = self._state
            if state == _State.NEEDS_REAUTH:
                self._reauth_event.wait(timeout=60)
                self._reauth_event.clear()
                continue
            self._do_sync()
            self._stop_event.wait(timeout=self._interval)
