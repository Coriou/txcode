"""Offline export from a closed schema-133 home into a fresh sibling."""
from contextlib import closing, contextmanager
import ctypes
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile

DB = "statev2.sqlite"
P = "orchestration_v2_projection_"


class Refused(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def snapshot(root):
    # Include other directories too. In particular never follow a linked bin,
    # attachment, worktree or browser profile, even if it would be skipped.
    pending = [root]
    files = {}
    while pending:
        path = pending.pop()
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "Linked or special file in source")
        files[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return files


@contextmanager
def offline(home):
    # 5954 holds BEGIN EXCLUSIVE on this separate file for the server lifetime.
    # A POSIX read lock over the whole file conflicts with it even for an empty
    # file. Never open a second descriptor on this inode while holding the lock.
    state = home / "userdata"
    files = snapshot(home)
    with (state / "server-owner.sqlite").open("rb") as owner:
        try:
            fcntl.lockf(owner, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("Server still running. Quit it first.") from None
        for name in (DB, "server-owner.sqlite"):
            for suffix in ("-wal", "-shm", "-journal"):
                require(state / (name + suffix) not in files,
                        "SQLite sidecar found. Close the app cleanly. Never delete journals.")
        yield state, files
        require(files == snapshot(home), "Source changed during export")


def publish(folder, target):
    # Plain rename can replace a directory created after the preflight.
    libc = ctypes.CDLL(None, use_errno=True)
    paths = os.fsencode(folder), os.fsencode(target)
    if sys.platform == "darwin":
        result = libc.renamex_np(*paths, 4)  # RENAME_EXCL
    elif sys.platform == "linux":
        result = libc.renameat2(-100, paths[0], -100, paths[1], 1)  # RENAME_NOREPLACE
    else:
        raise Refused("Unsupported system")
    require(result == 0, "Cannot publish into a fresh destination")


def export(home, target, build):
    require(home.is_absolute() and home.resolve(strict=True) == home and
            target.parent == home.parent and not os.path.lexists(target),
            "Use an absolute physical path and a new sibling destination")
    with tempfile.TemporaryDirectory(prefix=".offline-", dir=target.parent) as temp:
        stage = Path(temp)
        with offline(home) as (state, files):
            build(state, files, stage, target)
        publish(stage, target)
