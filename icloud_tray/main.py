import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from icloud_tray.restore_manager import RestoreManager


def parse_arguments():
    parser = argparse.ArgumentParser(description="iCloud Drive sync (system tray app)")
    parser.add_argument("-m", "--mount-point", dest="mount_point", required=True,
                        help="Local directory to sync into")
    parser.add_argument("-u", "--username", dest="username", default=None,
                        help="iCloud username (asked in a dialog and remembered if omitted)")
    parser.add_argument("-f", "--folder", dest="folder", default=None,
                        help="iCloud Drive subfolder to sync (default: drive root)")
    parser.add_argument("--interval", dest="interval", type=int, default=300,
                        help="Polling interval in seconds (default: 300)")
    parser.add_argument("-v", "--verbose", dest="verbose", action="store_true",
                        help="Debug output on the console and in the log file")
    parser.add_argument("--restore-points", dest="restore_points", action="store_true",
                        help="Enable local restore points in ~/.icloud-tray")
    parser.add_argument("--list-restore-points", dest="list_restore_points", action="store_true",
                        help="List available restore points and exit")
    parser.add_argument("--restore", dest="restore", metavar="TIMESTAMP",
                        help="Restore from a restore point and exit")
    parser.add_argument("--accept-terms", dest="accept_terms", action="store_true",
                        help="Accept updated iCloud terms of service if Apple requires it")
    return parser.parse_args()


LOG_FILE = Path.home() / ".icloud-tray" / "icloud_tray.log"


def _setup_logging(verbose: bool):
    fmt = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    console = logging.StreamHandler()
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(fmt)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    file_h = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3)
    file_h.setLevel(logging.DEBUG if verbose else logging.INFO)
    file_h.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file_h)


def _autostart_command(args) -> list[str]:
    """The command an autostart entry should run to reproduce this launch."""
    cmd = [sys.executable, "-m", "icloud_tray",
           "-m", str(Path(args.mount_point).expanduser().resolve())]
    if args.folder:
        cmd += ["-f", args.folder]
    if args.interval != 300:
        cmd += ["--interval", str(args.interval)]
    if args.restore_points:
        cmd.append("--restore-points")
    return cmd


def main():
    args = parse_arguments()
    _setup_logging(args.verbose)

    mount_point = Path(args.mount_point)

    if args.list_restore_points or args.restore:
        rm = RestoreManager(mount_point)
        if args.list_restore_points:
            points = rm.list()
            print('\n'.join(p.name for p in points) if points else "No restore points found.")
        if args.restore:
            rm.restore(args.restore)
        return

    # pystray reads this once at import time, so it must be set first.
    # An explicit PYSTRAY_BACKEND from the user wins.
    if "PYSTRAY_BACKEND" not in os.environ:
        from icloud_tray import tray_backend
        os.environ["PYSTRAY_BACKEND"] = tray_backend.detect()
    from icloud_tray.tray import TrayApp

    TrayApp(
        mount_point=mount_point,
        interval=args.interval,
        restore_points=args.restore_points,
        accept_terms=args.accept_terms,
        username=args.username,
        folder=args.folder,
        autostart_command=_autostart_command(args),
        log_file=LOG_FILE,
    ).run()


if __name__ == "__main__":
    main()
