# icloud-tray

[![CI](https://github.com/D1sD3s/icloud-tray/actions/workflows/tests.yml/badge.svg)](https://github.com/D1sD3s/icloud-tray/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

An unofficial iCloud Drive client for Linux. It runs in the system tray and keeps
a local folder in sync with iCloud Drive.

> [!WARNING]
> **Early stage development.** This app deletes and overwrites files on both
> sides, and it still has rough edges. Keep a backup of anything you can't afford
> to lose.
>
> Issues and pull requests are welcome.

<p align="center">
  <img src="assets/readme/tray-i3.png" width="49%" alt="iCloud Drive sync on Linux: icloud-tray in i3bar with the tray menu open">
  <img src="assets/readme/tray-gnome.png" width="49%" alt="iCloud Drive on Ubuntu: icloud-tray in the GNOME top bar, waiting for login">
</p>
<p align="center"><sub>Mockups: i3bar during a sync (left), GNOME top bar when a login is needed (right).</sub></p>

Apple does not ship an iCloud Drive client for Linux. icloud-tray fills the gap
with a plain folder that is polled and synced in both directions every few
minutes. It sits in the system tray, shows whether it is in sync, and asks for
your Apple ID only when iCloud requires a new login.

It is built on [pyicloud](https://github.com/timlaing/pyicloud) and is
not affiliated with or endorsed by Apple.

## Features

- Two-way sync between a local folder and iCloud Drive, or one subfolder of it
- Tray icon for GNOME (AppIndicator) and i3bar or other XEmbed trays
- Login with two-factor authentication through small GTK dialogs
- Reuses the trusted iCloud session across restarts, so 2FA is rarely needed
- Never stores your password
- Conflict copies instead of silent overwrites, also on the first sync
- Asks before deleting many files; files deleted in iCloud go to Recently Deleted
- Optional hourly restore points using hardlinks
- Start-on-login toggle in the tray menu

## Requirements

- Linux with a system tray (tested on Ubuntu 24.04 with i3; GNOME support is untested)
- Python 3.10 or newer
- An Apple ID with iCloud Drive enabled

System packages on Ubuntu:

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 zenity

# GNOME only: tray icon support (already enabled on stock Ubuntu)
sudo apt install gir1.2-ayatanaappindicator3-0.1 gnome-shell-extension-appindicator
```

## Installation

```bash
git clone https://github.com/D1sD3s/icloud-tray.git
cd icloud-tray
python3 -m venv --system-site-packages .venv
.venv/bin/pip install .
```

`--system-site-packages` is required so the app can use the GTK bindings
installed by apt.

## Quick start

```bash
.venv/bin/icloud-tray -m ~/iCloud
```

1. A cloud icon with an amber lock appears in the tray.
2. Click it and choose **Re-authenticate**.
3. Enter your Apple ID, password and the 2FA code sent to your Apple device.
4. The lock disappears and the first sync starts.
5. Optional: choose **Enable on startup** so the app starts with your desktop session.

## Usage

```
icloud-tray -m MOUNT_POINT [options]
```

| Option | Description |
|---|---|
| `-m, --mount-point` | Local folder to sync into (required) |
| `-u, --username` | Apple ID; asked in a dialog and remembered if omitted |
| `-f, --folder` | Sync only this iCloud Drive subfolder (default: the whole drive) |
| `--interval` | Seconds between syncs (default: 300) |
| `--restore-points` | Keep hourly local snapshots, see [Restore points](#restore-points) |
| `--list-restore-points` | Print available restore points and exit |
| `--restore TIMESTAMP` | Restore the folder from a restore point and exit |
| `--accept-terms` | Accept updated iCloud terms of service if Apple asks for it |
| `-v, --verbose` | Debug output on the console and in the log file |

### Tray icon

The cloud is always grey. A badge is added only when something is going on.

| Icon | State | Menu |
|---|---|---|
| <img src="icloud_tray/icons/authenticated.png" width="24" alt=""> | Logged in, folder is in sync | **Sync Now** |
| <img src="icloud_tray/icons/syncing.png" width="24" alt=""> | Sync in progress | |
| <img src="icloud_tray/icons/needs_reauth.png" width="24" alt=""> | No valid session, login needed | **Re-authenticate** |
| <img src="icloud_tray/icons/error.png" width="24" alt=""> | Last sync failed, see the log | **Sync Now** to retry |

On startup the app tries the saved session without showing any dialog. If
there is none, or it has expired, you get the amber lock and nothing else
until you click **Re-authenticate**.

The first line of the menu shows what the app is doing, for example
`Downloading holiday.mov: 42% (+3 more)`. Up to four files are transferred at
once; the line follows the one that started first. **Open log** opens the log
file in your default text editor.

### Start on login

**Enable on startup** in the tray menu writes
`~/.config/autostart/icloud-tray.desktop`. The entry starts the app with the
same mount point, folder, interval and restore point setting it is currently
running with. The menu item then reads **Disable on startup**, which removes
the entry again.

GNOME runs autostart entries by itself. On i3 they are run by `dex`, which the
default Ubuntu i3 config already starts:

```
exec --no-startup-id dex --autostart --environment i3
```

i3bar also needs a tray output in `~/.config/i3/config`:

```
bar {
    tray_output primary
}
```

### Restore points

With `--restore-points`, a snapshot of the folder is taken before a sync, at
most once per hour. The last 10 are kept in
`~/.icloud-tray/<folder>-<hash>/restore-points/`. Unchanged files are
hardlinked, so only changed files take extra space.

```bash
icloud-tray -m ~/iCloud --list-restore-points
icloud-tray -m ~/iCloud --restore 2026-12-16_10-30-00
```

## How syncing works

Each run compares the local folder, iCloud Drive and the state from the last
sync:

| Situation | Result |
|---|---|
| Changed in iCloud | Downloaded |
| Changed locally | Uploaded |
| Changed on both sides, or different on the first sync | Local file kept as `<name>.conflict.<timestamp>.<ext>`, iCloud version downloaded |
| New local file | Uploaded |
| Deleted locally | Moved to Recently Deleted in iCloud |
| Deleted in iCloud, unchanged locally | Deleted locally |
| Deleted in iCloud, changed locally | Kept and uploaded again |

If a sync would delete 10 or more files, or at least half of all synced files
(two or more), a dialog asks first. Choosing to keep the files, or closing the
dialog, copies them back to the side they are missing from. Syncing waits until
you answer.

A local folder belongs to the account and `-f` folder it was first synced with.
The app refuses to sync it with anything else. Use a separate local folder
for each.

## Files

| Path | Content |
|---|---|
| `~/.icloud-tray/session/` | iCloud session token and cookies (mode 700) |
| `~/.icloud-tray/username` | Last Apple ID used |
| `~/.icloud-tray/icloud_tray.log` | Log file, 5 MB rotating, 3 backups |
| `~/.config/autostart/icloud-tray.desktop` | Present while start on login is enabled |

To log out, delete `~/.icloud-tray/session/`. The session token gives access
to your iCloud account until Apple expires it, so treat that folder like a
password.

## Limitations

- This is not a filesystem mount. Changes are picked up on the next sync, not instantly.
- Syncing runs only while you are logged in to a desktop session.
- Only files are synced. Empty folders are not copied, and a folder stays behind
  after its files were deleted on the other side.
- iCloud access goes through pyicloud, which uses Apple's private web API. Apple
  can change it at any time.
- iCloud sessions expire every few weeks or months. You then need to log in again
  through the tray.

## Troubleshooting

**No icon in i3bar.** Make sure the `bar` block has `tray_output primary`.

The app checks the session bus for a StatusNotifierItem tray
(`org.kde.StatusNotifierWatcher`). If one is running, as on GNOME or KDE, it
uses an AppIndicator icon; otherwise, as on i3bar, an XEmbed icon. The log
shows which one was picked. To override, set `PYSTRAY_BACKEND=appindicator` or
`PYSTRAY_BACKEND=gtk`.

**No icon on GNOME.** Check that the AppIndicator extension is enabled
(`gnome-extensions list --enabled`) and that `gir1.2-ayatanaappindicator3-0.1`
is installed.

**"Apple Account is locked".** Too many failed logins. Unlock the account at
[iforgot.apple.com](https://iforgot.apple.com), then wait a while before trying
again.

**"You must accept the updated terms of service".** Start once with
`--accept-terms`.

For anything else, run with `-v` and check `~/.icloud-tray/icloud_tray.log`.

## Development

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e . -r requirements-dev.txt
.venv/bin/pytest
.venv/bin/ruff check icloud_tray tests
```

The tray icons are generated from `assets/icons/generate.py` (needs
`rsvg-convert` from `librsvg2-bin`). The README mockups are generated from the
icons with `python assets/readme/generate_mockups.py`.

## License

[MIT](LICENSE). The dependency pystray is licensed under the LGPLv3.
