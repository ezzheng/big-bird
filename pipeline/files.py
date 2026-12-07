"""Reading compressed inputs, and the record of what made a result.

The planner only reads its inputs (bigbird/inputs.py); the table builders and the experiments write them.
"""

import datetime
import gzip
import importlib.metadata
import io
import os
import platform
import subprocess
import sys
import zipfile

import numpy


def open_text_file(filename):
    """Opens a plain, gzip (.gz) or single-file zip (.zip) text file for reading.

    The file is decompressed as it is read, so a 46 GB download never has to fit on disk or in memory. The
    "__MACOSX/" entries macOS Finder adds to a zip are ignored.
    """
    if filename.endswith(".gz"):
        return gzip.open(filename, "rt", encoding="utf-8")
    if filename.endswith(".zip"):
        archive = zipfile.ZipFile(filename)
        names = []
        for name in archive.namelist():
            if not name.startswith("__MACOSX/") and not name.endswith("/"):
                names.append(name)
        if len(names) != 1:
            archive.close()
            raise ValueError("expected exactly one file inside {}, found {}".format(filename, names))
        # The opened member keeps the archive's file open until the member itself is closed,
        # so closing the archive here is safe.
        member = archive.open(names[0])
        archive.close()
        return io.TextIOWrapper(member, encoding="utf-8")
    return open(filename, encoding="utf-8")


def run_record():
    """Returns when and how a result was made: the command, the commit, uncommitted changes, and package versions."""
    try:
        matplotlib_version = importlib.metadata.version("matplotlib")  # read without importing it
    except importlib.metadata.PackageNotFoundError:
        matplotlib_version = "not installed"
    return {
        "run_on": datetime.datetime.now().isoformat(timespec="seconds"),
        "command": "python " + " ".join(sys.orig_argv[1:]),  # as typed, e.g. "python -m experiments.run ..."
        "code_commit": git_output(["rev-parse", "HEAD"]),
        "uncommitted_changes": has_code_changes(git_output(["status", "--porcelain"])),
        "python": platform.python_version(),
        "numpy": numpy.__version__,
        "matplotlib": matplotlib_version,
    }


# Changes in these folders are not code changes, so a clean checkout with data/ and .venv/ linked in counts as clean.
NOT_CODE_FOLDERS = ["data", ".venv"]


def has_code_changes(status_text):
    """Whether `git status --porcelain` output lists a change outside NOT_CODE_FOLDERS.

    Args:
        status_text: the output, one change per line, e.g. " M bigbird/planner.py" or "R  old -> new". "unknown"
            (no git) counts as no change.
    """
    if status_text in ["", "unknown"]:
        return False
    for line in status_text.split("\n"):
        for path in line[3:].split(" -> "):
            path = path.strip().strip('"')
            top_folder = path.split("/")[0]
            if top_folder not in NOT_CODE_FOLDERS:
                return True
    return False


def git_output(arguments):
    """The output of a git command run in the project folder, or "unknown" if git is not available."""
    try:
        folder = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return subprocess.run(
            ["git"] + arguments, cwd=folder, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
