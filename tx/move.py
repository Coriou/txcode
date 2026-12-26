"""Supervised Intel Tx Code updates. Use python3 -IB move.py STEP PRIVATE_DIRECTORY.
Review the pinned plan and read the recovery procedure before authorizing a step.
"""
import argparse
import ctypes
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import select
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess as sp
import sys
import time

APP = "Tx Code.app"
ROOTS = ("data", "desktop")
DB = "statev2.sqlite"
CHUNK = 256 * 1024
RATE = 20_000_000
FLOOR = 65_000_000_000


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
        if sys.platform == "darwin" and path.is_file():
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    finally:
        os.close(fd)


def store(path, value):
    tmp = path.with_suffix("." + secrets.token_hex(8))
    with tmp.open("xb") as f:
        f.write(encode(value))
    sync(tmp)
    tmp.replace(path)
    sync(path.parent)


def private(folder):
    s = folder.lstat()
    need(folder.resolve(strict=True) == folder and stat.S_ISDIR(s.st_mode)
         and s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == 0o700, "need private directory")


def inventory(roots, live=False):
    found = {}
    def visit(path, key):
        s = path.lstat()
        if live and stat.S_ISLNK(s.st_mode) and path.name.startswith("Singleton"):
            return
        need(s.st_dev == device and s.st_uid == os.getuid(), "foreign data")
        directory = stat.S_ISDIR(s.st_mode)
        need(directory or stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "link or special file")
        need(not path.name.startswith(".v2-import-"), "unfinished import")
        if not live:
            need(not path.name.endswith("-journal") or not s.st_size, "unexpected journal")
            if path.name.endswith(("-wal", "-shm")):
                need(path.with_name(path.name[:-4]).is_file(), "orphan sidecar")
        found[key] = [None if directory else s.st_size, s.st_ino, s.st_mtime_ns, s.st_ctime_ns]
        if directory:
            for child in path.iterdir():
                visit(child, key + "/" + child.name)
    for name, root in roots.items():
        need(root.resolve(strict=True) == root and root.is_dir(), "unexpected home")
        device = root.stat().st_dev
        visit(root, name)
    need(found["data/" + DB][0], "no V2 database")
    return found


def sizes(entries):
    return {k: v[0] for k, v in entries.items()}


def space(folder, entries, incoming=False):
    total = sum(v or 0 for v in entries.values())
    floor = max(FLOOR, (total + 500_000_000) * 31 // 10 + 2_000_000_000)
    floor += total if incoming else 0
    need(shutil.disk_usage(folder).free >= floor, f"need {floor} free bytes")
    return total, floor


def inspect(data, history, proof=False, live=False):
    for name in ("settings.json", "tx-alerts.json", "client-settings.json", "desktop-settings.json", "connection-catalog.json"):
        path = data / name
        if name == "settings.json":
            need(path.is_file(), "explicit cleanup policy required")
        if path.exists():
            obj = json.loads(path.read_bytes())
            need(isinstance(obj, dict), "invalid settings")
            if name == "settings.json":
                for overrides in [{}, *(obj.get("projectSettingsOverrides") or {}).values()]:
                    scope = obj | overrides
                    need((scope.get("worktreeCleanup") or {}).get("mode") == "off"
                         and scope.get("continueThreadsAfterServerUpdate") is False, "disable cleanup and retries")
    for path in (data / DB, data / "state.sqlite"):
        if path.name != DB and not path.exists():
            continue
        wal, shm = [path.with_name(path.name + s) for s in ("-wal", "-shm")]
        active = wal.exists() and wal.stat().st_size
        need(not active or proof or live and shm.exists(), "WAL requires full backup")
        if proof and active:
            with shm.open("rb") as index, wal.open("rb") as log:
                head, header = index.read(48), log.read(32)
            frames = int.from_bytes(head[16:20], "little")
            page = int.from_bytes(header[8:12], "big")
            need(frames and head[32:40] == header[16:24] and active == 32 + frames * (page + 24),
                 "stale or incomplete WAL")
            shm.unlink()  # only the disposable remote restore
        options = "mode=rw" if proof else "mode=ro" + ("" if active else "&immutable=1")
        db = sqlite3.connect(path.as_uri() + "?" + options, uri=True, timeout=1)
        try:
            if proof:
                if active:
                    need(db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone() == (0, frames, frames),
                         "unmatched WAL")
                need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                     and not db.execute("PRAGMA foreign_key_check").fetchone(), "database check failed")
            if path.name == DB:
                rows = db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id")
                need([list(r) for r in rows] == history, "unexpected migration history")
                for table, where in (
                    ("scheduled_tasks", "enabled != 0"),
                    ("orchestration_v2_projection_runs", "status IN ('queued','preparing','starting','running','waiting')"),
                    ("orchestration_v2_projection_subagents", """origin='app_owned' AND
                     (status NOT IN ('completed','failed','cancelled','interrupted') OR
                      coalesce(completion_delivery_state,'') NOT IN ('acknowledged','delivered','disposed'))"""),
                    ("orchestration_v2_effect_outbox", "status IN ('pending','running')")):
                    need(not db.execute(f"SELECT 1 FROM {table} WHERE {where} LIMIT 1").fetchone(), "pending work")
                recent = db.execute("SELECT event_id FROM orchestration_events ORDER BY sequence DESC LIMIT 10")
                evidence = digest(list(recent))
        finally:
            db.close()
    return evidence


def transfer(layout, source, target, tick=None):
    """A closed list of files. No extract, path from a shell, or second source reader."""
    hashes = {}
    def regular(path, flags):
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
            os.close(fd)
            raise ValueError("unsafe input")
        return fd
    for key, size in sorted(layout.items()):
        root, *parts = key.split("/")
        need(root in ROOTS and all(p not in ("", ".", "..") for p in parts), "unsafe member")
        if size is None:
            if isinstance(target, Path):
                (target / key).mkdir()
            continue
        need(parts and isinstance(size, int) and size >= 0, "invalid length")
        h = hashlib.sha256()
        reader = open(source / key, "rb", buffering=0, opener=regular) if isinstance(source, Path) else source
        writer = (target / key).open("xb") if isinstance(target, Path) else target
        try:
            while size:
                n = min(CHUNK, size)
                if tick:
                    tick()
                    time.sleep(n / RATE)
                block = reader.read(n)
                need(len(block) == n, "short input")
                h.update(block)
                if writer:
                    need(writer.write(block) == n, "short output")
                size -= n
            if reader is not source:
                need(not reader.read(1), "source grew")
        finally:
            if reader is not source:
                reader.close()
            if writer is not target:
                writer.close()
                sync(target / key)
        hashes[key] = h.hexdigest()
    if isinstance(target, Path):
        for key in reversed(sorted(layout)):
            if layout[key] is None:
                sync(target / key)
        sync(target)
    return digest([layout, hashes])


def peer(vault, ticket, operation):
    os.umask(0o077)
    private(vault)
    need(re.fullmatch("[0-9a-f]{32}", ticket), "invalid backup name")
    origin, out = sys.stdin.buffer, sys.stdout.buffer
    path = vault / ticket
    archive = path / "files"
    if operation == "put":
        path.mkdir()
        archive.mkdir()
        layout, history = json.loads(origin.readline(64 << 20))
        need(shutil.disk_usage(path).free > 2.2 * sum(n or 0 for n in layout.values()) + 2e9, "vault full")
        signature = transfer(layout, origin, archive)
        out.write(encode(signature))
        out.flush()
        need(origin.readline(10) == b"prove\n", "unconfirmed stream")
        scratch = path / "proof"
        scratch.mkdir()
        need(signature == transfer(layout, archive, scratch) == transfer(layout, scratch, None), "restore mismatch")
        events = inspect(scratch / "data", history, proof=True)
        out.write(encode(events))
        out.flush()
        need(origin.readline(100) == encode(signature), "backup rejected")
        store(path / "complete", [layout, signature, events])
        sync(vault)
    else:
        layout, signature, events = json.loads((path / "complete").read_bytes())
        out.write(encode([layout, signature, events]))
        need(transfer(layout, archive, out) == signature, "archive changed")


def destination(plan):
    need(re.fullmatch(r"[a-zA-Z0-9_][\w.@-]*", plan["host"]) and Path(plan["vault"]).is_absolute(),
         "bad destination")
    hosts = Path(plan["knownHosts"])
    need(hosts.resolve(strict=True) == hosts and hosts.is_file() and hosts.stat().st_size
         and not (hosts.stat().st_mode & 0o022), "private host pin required")


def connect(plan, ticket, operation):
    destination(plan)
    code = "__name__ = 'peer'\n" + Path(__file__).read_text() + "\npeer(Path(sys.argv[1]), *sys.argv[2:])"
    remote = shlex.join(["python3", "-IB", "-c", code, plan["vault"], ticket, operation])
    return sp.Popen(["/usr/bin/ssh", "-T", "-F", "/dev/null", "-oBatchMode=yes", "-oForwardAgent=no",
                     "-oStrictHostKeyChecking=yes", "-oUserKnownHostsFile=" + plan["knownHosts"],
                     "-oGlobalKnownHostsFile=/dev/null", plan["host"], remote], stdin=sp.PIPE, stdout=sp.PIPE)


def exchange(left, right):
    # RENAME_SWAP is one same-volume operation, even for nonempty directories.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(left), os.fsencode(right), 2):
        raise OSError(ctypes.get_errno(), "exchange failed")
    for folder in (left.parent, right.parent):
        sync(folder)


def quiet(paths):
    need("net.coriou.txcode.service" not in sp.check_output(["launchctl", "list"], text=True, timeout=10),
         "unload service first")
    for path in paths:
        job = sp.run(["/usr/sbin/lsof", "-nP", "-p", f"^{os.getpid()}", "+D", path], capture_output=True, timeout=30)
        need(job.returncode == 1 and not (job.stdout or job.stderr), "open handles or uncertain scan")


def quit_app(app):
    script = """ObjC.import('AppKit')
    function run(argv) {
      const running = () => {
        const all = $.NSRunningApplication.runningApplicationsWithBundleIdentifier('net.coriou.txcode')
        return Array.from({length: Number(all.count)}, (_, i) => all.objectAtIndex(i)).filter(a => Number(a.activationPolicy) === 0)
      }
      const apps = running()
      if (!apps.length) return
      if (apps.length !== 1) throw Error('More than one desktop')
      if (ObjC.unwrap(apps[0].bundleURL.path) !== argv[0]) throw Error('Wrong running application')
      apps[0].terminate
      for (let i=0; i<60 && running().length; ++i) delay(1)
      if (running().length) throw Error('Still running')
    }"""
    sp.run(["osascript", "-l", "JavaScript", "-", app], input=script, text=True, check=True, timeout=70)


def identity(app, record, fingerprint, staged=False):
    import sign
    need(app.name == APP and app.resolve(strict=True) == app, "unexpected bundle path")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    version, commit = record["version"], record["commit"]
    need(info["CFBundleExecutable"] == "Tx Code" and info["CFBundleShortVersionString"] == version
         and sp.check_output(["lipo", "-archs", app / "Contents/MacOS/Tx Code"], text=True).strip() == "x86_64",
         "wrong Intel version")
    package = sign.packaged_manifest(app)
    need(package["version"] == version and package["name"] == "t3code" and "productName" not in package,
         "unexpected package")
    for path in app.rglob("*"):
        need(not path.name.endswith("app-update.yml") and
             (not path.is_symlink() or path.resolve(strict=True).is_relative_to(app)), "feed or external link")
    sign.check_build(app, fingerprint, commit)
    if not staged:
        if record.get("legacyCDHash") and version == "0.1.16-nightly.20261209.5954":
            sp.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
            result = sp.run(["codesign", "-dvvv", app], capture_output=True, check=True, text=True)
            need(re.search(r"^CDHash=(\w+)$", result.stderr, re.M)[1] == record["legacyCDHash"], "wrong original")
        else:
            sign.verify(app, fingerprint, commit)


def check_image(plan):
    with Path(plan["image"]).open("rb") as f:
        need(hashlib.file_digest(f, "sha256").hexdigest() == plan["new"]["dmg"], "wrong image")


def stage(work, plan):
    import sign
    mount, app = work / "mount", work / APP
    need(not os.path.lexists(app) and not os.path.lexists(mount), "stage occupied")
    try:
        sp.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, plan["image"]],
               check=True, timeout=120)
        try:
            sp.run(["ditto", mount / APP, app], check=True, timeout=180)
        finally:
            sp.run(["hdiutil", "detach", mount], check=True, timeout=60)
        check_image(plan)
        identity(app, plan["new"], plan["certificate"], staged=True)
        sign.sign(app, plan["certificate"], plan["new"]["commit"], plan["keychain"])
        app.chmod(0)
    finally:
        sp.run(["security", "lock-keychain", plan["keychain"]], check=True, timeout=15)


def route(plan):
    old, new = plan["old"], plan["new"]
    for row in (old, new):
        for key in ("tree", "commit", "dmg", "sources"):
            need(re.fullmatch("[0-9a-f]{40}" if key in ("tree", "commit") else "[0-9a-f]{64}", row[key]),
                 "missing build evidence")
        raw = row["object"].encode()
        need(raw.startswith(f"tree {row['tree']}\n".encode()) and
             hashlib.sha1(f"commit {len(raw)}\0".encode() + raw).hexdigest() == row["commit"], "wrong tree or commit")
        for i, (number, name) in enumerate(row["history"], 1):
            need(number == i and name, "incomplete manifest")
    n = len(old["history"])
    need(int(new["version"].split(".")[-1]) >= int(old["version"].split(".")[-1]), "downgrade")
    need(n >= 133 and new["history"][:n] == old["history"] and old["commit"] != new["commit"]
         and "legacyCDHash" not in new, "unsupported builds")
    review = plan.get("compatible")
    if review and new["history"] == old["history"] and new["sources"] == old["sources"]:
        if (review["pair"] == digest([old, new]) and review["writesReviewed"] is True
                and review["bothProfilesRoundTrip"] is True
                and datetime.date.fromisoformat(review["acceptedRecovery"]) <= datetime.date.today()):
            return "short"
    return "full"


class Move:
    def __init__(self, work):
        private(work)
        need(sys.platform == "darwin" and os.uname().machine == "x86_64" and os.getuid(), "Intel Mac user required")
        need(not any(os.environ.get(k) for k in ("T3CODE_HOME", "T3CODE_THREAD_ID")), "use independent Terminal")
        self.work = work
        self.plan = p = json.loads((work / "plan.json").read_bytes())
        self.route = route(p)
        self.file = work / "state.json"
        self.state = json.loads(self.file.read_bytes()) if self.file.exists() else {"phase": "initial", "plan": digest(p)}
        need(self.state["plan"] == digest(p), "changed plan")
        home = Path.home().resolve(strict=True)
        self.live = {APP: Path(p["app"]), "data": home / ".txcode/userdata",
                     "desktop": home / "Library/Application Support/txcode-v2"}
        need(self.live[APP].name == APP and not (self.live[APP].parent / "Tx Code (Nightly).app").exists(),
             "ambiguous installation")
        for path in self.live.values():
            need(path.resolve(strict=True) == path and path.is_dir() and path.stat().st_uid == os.getuid()
                 and path.stat().st_dev == work.stat().st_dev
                 and not (work.is_relative_to(path) or path.is_relative_to(work)), "unsafe path or volume")

    def mark(self, phase, **fields):
        self.state.update(phase=phase, **fields)
        store(self.file, self.state)
        print(phase, flush=True)

    def verify_app(self, app, which):
        identity(app, self.plan[which], self.plan["certificate"])

    def check(self):
        print(self.route, self.state["phase"], "plan", self.state["plan"])
        if self.state["phase"] != "initial":
            print("journal", self.file, "state digest", digest(self.state))
            return
        roots = {k: self.live[k] for k in ROOTS}
        print("profile bytes, minimum free", space(self.work, sizes(inventory(roots, live=True))))
        if self.route == "full":
            destination(self.plan)
        self.verify_app(self.live[APP], "old")
        check_image(self.plan)
        need(self.plan["maintenanceApproved"] is True and self.plan["encryptedVault"] is True
             and self.plan["readerReviewed"] is True, "missing clearance")

    def hold(self, name):
        slot = self.work / name
        slot.mkdir()
        for key in self.live:
            (slot / key).mkdir(mode=0o200)  # allow the parent change, deny traversal
        self.mark("closing " + name)
        quit_app(self.live[APP])
        quiet(self.live.values())
        time.sleep(1)
        quiet(self.live.values())
        self.verify_app(self.live[APP], "old" if name == "original" else "new")
        self.mark("blocking " + name, guards={k: (slot / k).stat().st_ino for k in self.live},
                  originals={k: p.stat().st_ino for k, p in self.live.items()})
        self.live[APP].chmod(0o200)
        for key, path in self.live.items():
            exchange(path, slot / key)
        return slot

    def blocked(self):
        for key, path in self.live.items():
            need(path.stat().st_ino == self.state["guards"][key] and stat.S_IMODE(path.stat().st_mode) == 0o200,
                 "maintenance lock changed")

    def snapshot(self, slot):
        self.blocked()
        roots = {k: slot / k for k in ROOTS}
        quiet(roots.values())
        entries = inventory(roots)
        space(slot, sizes(entries))
        return entries

    def send(self, slot, history):
        entries = self.snapshot(slot)
        layout = sizes(entries)
        if self.route == "short":
            return digest(entries), None, inspect(slot / "data", history)
        ticket = secrets.token_hex(16)
        self.mark("sending " + slot.name, pending=ticket)
        last = time.monotonic()
        def tick():
            nonlocal last
            signal.alarm(60)
            if time.monotonic() - last >= 5:
                need(self.snapshot(slot) == entries, "source changed")
                last = time.monotonic()
        job = connect(self.plan, ticket, "put")
        try:
            tick()
            job.stdin.write(encode([layout, history]))
            signature = transfer(layout, slot, job.stdin, tick)
            job.stdin.flush()
            need(job.stdout.readline(100) == encode(signature), "remote hash mismatch")
            deadline = time.monotonic() + 3600
            job.stdin.write(b"prove\n")
            job.stdin.flush()
            while not select.select([job.stdout], [], [], 5)[0]:
                tick()
                need(time.monotonic() < deadline, "remote check timed out")
            events = json.loads(job.stdout.readline(100))
            signal.alarm(120)
            need(self.snapshot(slot) == entries, "source changed")
            job.stdin.write(encode(signature))
            job.stdin.close()
            need(job.wait(timeout=60) == 0, "missing completion")
            return digest(entries), [ticket, signature], events
        finally:
            signal.alarm(0)
            job.stdin.close()
            job.stdout.close()

    def receive(self, receipt):
        ticket, signature = receipt
        slot = self.work / secrets.token_hex(16)
        self.mark("recovery incomplete", destination=slot.name)
        slot.mkdir()
        job = connect(self.plan, ticket, "get")
        try:
            def tick():
                signal.alarm(60)
                self.blocked()
            tick()
            layout, check, events = json.loads(job.stdout.readline(64 << 20))
            need(check == signature and events == self.state["events"], "wrong archive")
            space(slot, layout, incoming=True)
            need(transfer(layout, job.stdout, slot, tick) == signature and job.wait(timeout=60) == 0,
                 "restore interrupted")
            before = self.snapshot(slot)
            need(sizes(before) == layout, "unexpected restored entry")
            need(transfer(layout, slot, None, tick) == signature, "restore readback failed")
            return slot, digest(before)
        finally:
            signal.alarm(0)
            job.stdin.close()
            job.stdout.close()

    def release(self, data, app, which, expected):
        self.blocked()
        need(app.resolve(strict=True) == app and app.is_dir(), "unexpected parked app")
        app.chmod(0o755)
        try:
            self.verify_app(app, which)
        finally:
            app.chmod(0o200)
        need(digest(self.snapshot(data)) == expected, "changed after backup")
        if which == "old" and self.route == "full":
            need(digest(self.snapshot(self.work / "newer")) == self.state["newer"], "later work changed")
            for db in (DB, "state.sqlite"):
                (data / "data" / (db + "-shm")).unlink(missing_ok=True)
        self.mark("releasing " + which, data=data.name, bundle=str(app))
        for key in ROOTS:
            exchange(self.live[key], data / key)
        exchange(self.live[APP], app)
        self.mark("possible migration" if which == "new" else "returned")
        self.live[APP].chmod(0o755)
        self.verify_app(self.live[APP], which)
        if which == "new":
            sp.run(["open", self.live[APP]], check=True, timeout=30)

    def run(self, step, approval, validated):
        state, p = self.state, self.plan
        phase = state["phase"]
        if step == "check":
            return self.check()
        need(approval == state["plan"], "approve the exact reviewed plan")
        if step == "backup":
            need(phase == "initial", "already started")
            self.check()
            self.mark("staging")
            stage(self.work, p)
            slot = self.hold("original")
            before, receipt, events = self.send(slot, p["old"]["history"])
            self.mark("saved", before=before, receipt=receipt, events=events)
        elif step == "swap":
            need(phase == "saved", "no verified backup")
            self.release(self.work / "original", self.work / APP, "new", state["before"])
        elif step == "verify":
            need(phase in ("possible migration", "returned"), "no completed swap")
            which = "new" if phase == "possible migration" else "old"
            self.verify_app(self.live[APP], which)
            recent = inspect(self.live["data"], p[which]["history"], live=True)
            need(recent == state["events"] and validated, "validate recent history and desktop first")
            self.mark("verified " + which)
        elif step == "back":
            self.back(validated)

    def back(self, restore):
        s, original = self.state, self.work / "original"
        phase = s["phase"]
        if phase in ("blocking original", "sending original", "saved", "undoing hold"):
            self.mark("undoing hold")
            for key, path in reversed(self.live.items()):
                if path.stat().st_ino == s["guards"][key]:
                    need((original / key).stat().st_ino == s["originals"][key], "unexpected original")
                    exchange(path, original / key)
                need(path.stat().st_ino == s["originals"][key], "check original")
            self.live[APP].chmod(0o755)
            self.verify_app(self.live[APP], "old")
            self.mark("hold undone")
            return
        if phase in ("verified new", "possible migration"):
            self.verify_app(self.live[APP], "new")
            slot = self.hold("newer")
            newer, receipt, events = self.send(slot, self.plan["new"]["history"])
            if self.route == "short":
                self.mark("short return", events=events)
                self.release(slot, original / APP, "old", newer)
                return
            self.mark("sealed", newer=newer, later=receipt)
            print("recovery approval", digest(s))
            return
        need(phase in ("sealed", "recovery incomplete") and restore == digest(s),
             "fresh recovery approval required")
        slot, restored = self.receive(s["receipt"])
        self.release(slot, original / APP, "old", restored)


if __name__ == "__main__":
    os.umask(0o077)
    os.environ["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("check", "backup", "swap", "verify", "back"))
    parser.add_argument("work", type=Path)
    parser.add_argument("--approve")
    parser.add_argument("--validated", action="store_true")
    parser.add_argument("--restore")
    args = parser.parse_args()
    lock = os.open(Path.home(), os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    Move(args.work).run(args.step, args.approve, args.restore if args.step == "back" else args.validated)
