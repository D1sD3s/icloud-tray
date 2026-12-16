import os
import subprocess

import pytest

os.environ["PYSTRAY_BACKEND"] = "dummy"  # the real backends need a display

from icloud_tray import tray  # noqa: E402
from icloud_tray.drive_mount import DeleteSide  # noqa: E402


@pytest.mark.parametrize("returncode, expected", [(0, True), (1, False), (5, None), (-15, None)])
def test_answer_from_exit_code(mocker, returncode, expected):
    run = mocker.patch.object(tray.subprocess, "run",
                              return_value=subprocess.CompletedProcess([], returncode))
    paths = [f"<b>{i}" for i in range(20)]
    assert tray._confirm_deletions(DeleteSide.ICLOUD, paths, 30) is expected
    args = run.call_args.args[0]
    assert {"--question", "--no-markup", "--default-cancel", "--cancel-label=Keep in iCloud"} <= set(args)
    assert "20 of 30" in args[2] and "and 12 more" in args[2]


def test_missing_zenity_means_no_answer(mocker):
    mocker.patch.object(tray.subprocess, "run", side_effect=FileNotFoundError)
    assert tray._confirm_deletions(DeleteSide.LOCAL, ["a", "b"], 2) is None


def test_source_id_hides_username_and_depends_on_folder():
    whole, docs = tray._source_id("Me@example.com", None), tray._source_id("me@example.com", "Docs")
    assert whole != docs and "example" not in whole
    assert whole == tray._source_id("me@example.com", None)
