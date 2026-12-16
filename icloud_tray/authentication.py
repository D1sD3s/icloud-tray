import logging
from collections.abc import Callable
from pathlib import Path

from pyicloud import PyiCloudService
from pyicloud.exceptions import PyiCloudFailedLoginException

logger = logging.getLogger(__name__)

# Session token + cookies (never the password). Kept out of /tmp so a trusted
# session survives reboots and 2FA isn't needed every time.
SESSION_DIR = Path.home() / ".icloud-tray" / "session"
_USERNAME_FILE = Path.home() / ".icloud-tray" / "username"


def _session_dir() -> str:
    SESSION_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    SESSION_DIR.chmod(0o700)
    return str(SESSION_DIR)


def load_username() -> str | None:
    try:
        return _USERNAME_FILE.read_text().strip() or None
    except FileNotFoundError:
        return None


def save_username(username: str):
    _USERNAME_FILE.parent.mkdir(parents=True, exist_ok=True)
    _USERNAME_FILE.write_text(username + "\n")


def try_cached_session(username: str, accept_terms: bool = False) -> PyiCloudService | None:
    """Log in with the cached session token only. Returns None if a password is needed."""
    try:
        api = PyiCloudService(username, None, cookie_directory=_session_dir(),
                              accept_terms=accept_terms)
    except PyiCloudFailedLoginException as e:
        logger.debug(f"No usable cached session: {e}")
        return None
    if api.requires_2fa or api.requires_2sa:
        return None
    logger.info("Logged in with cached session")
    return api


class AuthCancelled(Exception):
    pass


def create_session(username: str, password: str,
                   prompt_2fa: Callable[[], str | None],
                   accept_terms: bool = False) -> PyiCloudService:
    """Create an authenticated pyicloud session.

    prompt_2fa: returns the 2FA code string, or None to cancel.
    accept_terms: accept updated iCloud terms of service if Apple requires it.
    """
    api = PyiCloudService(username, password, cookie_directory=_session_dir(),
                          accept_terms=accept_terms)

    if api.requires_2fa:
        code = prompt_2fa()
        if code is None:
            raise AuthCancelled()
        if not api.validate_2fa_code(code):
            raise ValueError("Invalid 2FA code")
        if not api.is_trusted_session:
            api.trust_session()
    elif api.requires_2sa:
        _perform_2sa(api, prompt_2fa)

    return api


def _perform_2sa(api: PyiCloudService, prompt_2fa: Callable[[], str | None]):
    # Legacy two-step verification (pre-2FA accounts). Uses the first trusted device.
    logger.info("Two-step authentication required")
    devices = api.trusted_devices
    if not devices:
        raise ValueError("No trusted devices available for two-step verification")
    device = devices[0]
    name = device.get('deviceName', "SMS to %s" % device.get('phoneNumber'))
    logger.info(f"Sending verification code to {name}")
    if not api.send_verification_code(device):
        raise ValueError("Failed to send verification code")
    code = prompt_2fa()
    if code is None:
        raise AuthCancelled()
    if not api.validate_verification_code(device, code):
        raise ValueError("Invalid verification code")
