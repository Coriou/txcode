"""Break the publication boundary even under python -O."""
import hashlib
import os
from pathlib import Path
import resource
import signal
import sqlite3
import sys
import tempfile
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offline as tool


def check(ok):
    if not ok:
        raise RuntimeError("offline test failed")


def digest(root):
    def record(path):
        st = path.lstat()
        if path.is_symlink():
            content = os.readlink(path)
        elif path.is_file():
            content = hashlib.sha256(path.read_bytes()).digest()
        else:
            content = None
        return st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns, content
    return {p: record(p) for p in (root, *root.rglob("*"))}


def write(state, files, stage, target):
    (stage / "partial").write_bytes(b"x" * 8192)


def refuse(src, dst, why, build=write):
    before = digest(src)
    try:
        tool.export(src, dst, build)
    except tool.Refused as error:
        check(why in str(error))
    else:
        raise RuntimeError("unexpected publication")
    check(before == digest(src))


def crash(state, files, stage, target):
    write(state, files, stage, target)
    os.kill(os.getpid(), signal.SIGKILL)


def breaks(root):
    src, dst = root / "source", root / "candidate"
    state = src / "userdata"
    state.mkdir(parents=True)
    owner = state / "server-owner.sqlite"
    owner.touch()
    (state / tool.DB).touch()
    for target in (src, src / "nested", dst):
        if target == dst:
            target.symlink_to(src)
        refuse(src, target, "sibling")
    dst.unlink()
    for suffix in ("-journal", "-wal", "-shm"):
        file = state / (tool.DB + suffix)
        file.write_bytes(b"unsaved")
        refuse(src, dst, "sidecar")
        file.unlink()
    link = src / "bin"
    link.symlink_to(root)
    refuse(src, dst, "Linked")
    link.unlink()
    link.hardlink_to(state / tool.DB)
    refuse(src, dst, "Linked")
    link.unlink()
    alias = root / "alias"
    alias.symlink_to(root)
    refuse(alias / "source", alias / "new", "sibling")

    # POSIX locks are per-process. Use an actual exclusive SQLite transaction.
    with closing(sqlite3.connect(owner)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        pid = os.fork()
        if not pid:
            refuse(src, dst, "running")
            os._exit(0)
        check(os.waitpid(pid, 0)[1] == 0)
    before = digest(src)
    for kill in (True, False):
        pid = os.fork()
        if not pid:
            if kill:
                tool.export(src, dst, crash)
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (1, 1))
            try:
                tool.export(src, dst, write)
            except OSError:
                os._exit(0)
            os._exit(1)
        check(os.waitpid(pid, 0)[1] == (signal.SIGKILL if kill else 0))
        check(before == digest(src) and not dst.exists())
    tool.export(src, dst, write)
    refuse(src, dst, "sibling")
    check(before == digest(src))
    print("path, journal, ownership lock, write failure, kill and retry checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        breaks(Path(folder).resolve())
    if len(sys.argv) > 1:
        import errno

        def fill(state, files, stage, target):
            (stage / "building").write_bytes(b"x" * 2**21)

        with tempfile.TemporaryDirectory(dir=sys.argv[1]) as folder:
            root = Path(folder)
            src, dst = root / "source", root / "target"
            (src / "userdata").mkdir(parents=True)
            (src / "userdata/server-owner.sqlite").touch()
            before = digest(src)
            try:
                tool.export(src, dst, fill)
            except OSError as error:
                check(error.errno == errno.ENOSPC)
            else:
                raise RuntimeError("expected full filesystem")
            check(before == digest(src) and not dst.exists())
            print("full filesystem refused")
