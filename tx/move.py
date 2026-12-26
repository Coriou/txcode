"""Supervised Intel Tx Code updates. Use python3 -IB move.py STEP PRIVATE_DIRECTORY.
Review the pinned plan and read the recovery procedure before authorizing a step.
"""
import argparse
from contextlib import closing, ExitStack, contextmanager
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

def inventory(roots, issues=None, raw=False):
    found = {}
    def visit(path, key):
        s = path.lstat()
        directory = stat.S_ISDIR(s.st_mode)
        if not (directory or stat.S_ISREG(s.st_mode) and s.st_nlink == 1):
            if issues is not None:
                if key.startswith("data/") and key.count("/") == 1:
                    need(not path.name.startswith("state") and path.suffix != ".json", "Disconnect linked settings and databases.")
                if not (path.name.startswith("Singleton") and stat.S_ISLNK(s.st_mode)):
                    issues.add("Detach linked speech models in Settings. Disconnect other links and special files.")
                return
            raise ValueError("link or special file")
        need(s.st_dev == device and s.st_uid == os.getuid(), "foreign data")
        if not raw:
            need(not path.name.startswith(".v2-import-"), "Finish the interrupted import.")
            if issues is None or path.name in (DB + "-journal", "state.sqlite-journal"):
                need(not path.name.endswith("-journal") or not s.st_size, "Resolve the unfinished journal.")
            if path.name.endswith(("-wal", "-shm")):
                need(path.with_name(path.name[:-4]).is_file(), "Resolve the orphan sidecar.")
        # Moving and locking the two top directories changes their ctime.
        found[key] = [None if directory else s.st_size, s.st_ino, s.st_mtime_ns, s.st_ctime_ns if "/" in key else 0]
        if directory:
            for child in path.iterdir():
                visit(child, key + "/" + child.name)
    for name, root in roots.items():
        need(root.resolve(strict=True) == root and root.is_dir(), "unexpected home")
        device = root.stat().st_dev
        visit(root, name)
    return found

def sizes(entries):
    return {k: v[0] for k, v in entries.items()}

def available(folder):
    return shutil.disk_usage(folder).free + sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())

def space(folder, total, plan, returning=False, resume=False):
    # 25 GB reserve, one restore, and on the way out 2 GB staging plus twice the measured migration peak.
    minimum = total + (25_000_000_000 if returning else 32_480_000_000)
    floor = max(plan.get("minimumFree", FLOOR), -(-minimum // 10**9) * 10**9)
    print("profile bytes, minimum free", total, floor)
    free = available(folder) if resume else shutil.disk_usage(folder).free
    need(free >= floor, f"Free space until {floor} bytes are available.")
    return floor

def inspect(data, history, issues=None, live=False, proof=False):
    errors = set() if issues is None else issues
    settings = data / "settings.json"
    obj = json.loads(settings.read_bytes()) if settings.is_file() else {}
    for overrides in [{}, *(obj.get("projectSettingsOverrides") or {}).values()]:
        scope = obj | overrides
        if (scope.get("worktreeCleanup") or {}).get("mode") != "off" or any(
                v for k, v in (scope.get("storageCleanup") or {}).items() if k != "worktreeKeepWhen"):
            errors.add("Turn off worktree cleanup and storage retention, including project overrides.")
        if scope.get("continueThreadsAfterServerUpdate") is not False or scope.get("autoResumeLimitedThreads"):
            errors.add("Turn off update retries and usage-limit resumes, including project overrides.")
    for name in ("tx-alerts.json", "client-settings.json", "desktop-settings.json", "connection-catalog.json"):
        if (data / name).exists():
            need(isinstance(json.loads((data / name).read_bytes()), dict), "Check " + name)
    for path in (data / DB, data / "state.sqlite"):
        if not path.exists() and path.name != DB:
            continue
        wal = path.with_name(path.name + "-wal")
        if wal.exists():
            need(live and path.with_name(path.name + "-shm").is_file(), "Unclosed database. Reopen Tx Code and quit cleanly.")
        uri = path.as_uri() + ("?mode=ro" if live and wal.exists() else "?mode=ro&immutable=1")
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            db.execute("BEGIN")
            if proof:
                need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                     and not db.execute("PRAGMA foreign_key_check").fetchone(), "database check failed")
            if path.name != DB:
                continue
            rows = db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id")
            need([list(r) for r in rows] == history, "unexpected migration history")
            for table, where, action in (
                ("scheduled_tasks", "enabled != 0", "Pause schedules"),
                ("workflow_runs", "ended_at IS NULL", "Finish workflows"),
                ("orchestration_v2_projection_threads", "deleted_at IS NULL AND json_extract(payload_json,'$.limitRecovery.autoResume')=1", "Cancel automatic resumes"),
                ("orchestration_v2_projection_runs", "status IN ('queued','preparing','starting','running','waiting')", "Finish runs or recover stale ones"),
                ("orchestration_v2_projection_subagents", """origin='app_owned' AND
                 (status NOT IN ('completed','failed','cancelled','interrupted') OR
                  coalesce(completion_delivery_state,'') NOT IN ('acknowledged','delivered','disposed'))""", "Finish children and collect results"),
                ("orchestration_v2_effect_outbox", "status IN ('pending','running')", "Finish pending deliveries")):
                pending = db.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]
                if pending:
                    errors.add(f"{action} ({pending}).")
            h = hashlib.sha256()
            counts = [db.execute("SELECT max(sequence) FROM orchestration_events").fetchone()[0]]
            for table, key in (("orchestration_events", "event_id"), ("orchestration_v2_projection_threads", "thread_id"),
                               ("orchestration_v2_projection_messages", "message_id")):
                count = 0
                for count, row in enumerate(db.execute(f"SELECT {key},rowid FROM {table} ORDER BY {key}"), 1):
                    h.update(encode(row))
                counts.append(count)
                h.update(encode(count))
    if issues is None:
        need(not errors, "\n".join(sorted(errors)))
    return counts + [h.hexdigest()]

def transfer(layout, source, target, tick=None):
    """A closed list of files. No extract, path from a shell, or second source reader."""
    hashes = {}
    def regular(path, flags):
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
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
                folder = target / key
                folder.mkdir(exist_ok=True)
                need(folder.resolve(strict=True) == folder, "unexpected link")
            continue
        need(parts and isinstance(size, int) and size >= 0, "invalid length")
        h = hashlib.sha256()
        with ExitStack() as stack:
            def stream(root, mode):
                return stack.enter_context(open(root / key, mode, opener=regular)) if isinstance(root, Path) else root
            reader, writer = stream(source, "rb"), stream(target, "a+b")
            if writer is not target:
                writer.seek(0)
            while size:
                n = min(CHUNK, size)
                if tick:
                    tick()
                    time.sleep(n / RATE)
                block = reader.read(n)
                need(len(block) == n, "short input")
                h.update(block)
                if writer:
                    prefix = writer.read(n) if writer is not target else b""
                    need(block.startswith(prefix), "partial restore differs")
                    if len(prefix) < n:
                        need(writer.write(block[len(prefix):]) == n - len(prefix), "short output")
                size -= n
            need(reader is source or not reader.read(1), "source grew")
        if writer is not target:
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
        scratch = path / "proof"
        for folder in (path, archive, scratch):
            folder.mkdir(exist_ok=True)
            private(folder)
        layout, witness = json.loads(origin.readline(64 << 20))
        need(available(path) > 2.2 * sum(n or 0 for n in layout.values()) + 2e9, "vault full")
        signature = transfer(layout, origin, archive)
        need(origin.readline(100) == encode(signature), "unconfirmed stream")
        need(signature == transfer(layout, archive, scratch) == transfer(layout, scratch, None), "restore mismatch")
        if witness:
            history, before = witness
            need(inspect(scratch / "data", history, proof=True) == before, "history changed before backup")
        out.write(encode(signature))
        out.flush()
        need(origin.readline(10) == b"commit\n", "backup rejected")
        store(path / "complete", [layout, signature])
        sync(vault)
    else:
        layout, signature = json.loads((path / "complete").read_bytes())
        out.write(encode([layout, signature]))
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

@contextmanager
def session(*args):
    try:
        with connect(*args) as job:
            signal.alarm(60)
            yield job
    finally:
        signal.alarm(0)

def exchange(left, right):
    # RENAME_SWAP is one same-volume operation, even for nonempty directories.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(left), os.fsencode(right), 2):
        raise OSError(ctypes.get_errno(), "exchange failed")
    for folder in (left.parent, right.parent):
        sync(folder)

def quiet(paths, issues=None):
    errors = set() if issues is None else issues
    if "net.coriou.txcode.service" in sp.check_output(["launchctl", "list"], text=True, timeout=10):
        errors.add("Unload the Tx Code service.")
    for path in paths:
        job = sp.run(["/usr/sbin/lsof", "-nP", "+c", "0", "-Fc", "-p", f"^{os.getpid()}", "+D", path],
                     capture_output=True, text=True, timeout=30)
        names = [x[1:] for x in job.stdout.splitlines() if x.startswith("c")]
        if issues is not None and names and all(x.startswith(("Tx Code", "t3-resource-mon")) for x in names) and not job.stderr:
            continue
        if job.returncode != 1 or job.stdout or job.stderr:
            errors.add("Close other programs and shells using these files. Wait for Spotlight to finish.")
    if issues is None:
        need(not errors, "\n".join(errors))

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
    if not staged and "legacyCDHash" not in record:
        return sign.verify(app, fingerprint, commit)
    sign.check_build(app, fingerprint, commit)
    if not staged:
        need(version == "0.1.16-nightly.20261209.5954", "wrong original version")
        sp.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        result = sp.run(["codesign", "-dvvv", app], capture_output=True, check=True, text=True)
        need(re.search(r"^CDHash=(\w+)$", result.stderr, re.M)[1] == record["legacyCDHash"], "wrong original")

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
        print(self.route, self.state["phase"], "plan", self.state["plan"], "state", digest(self.state))
        if self.state["phase"] not in ("initial", "staging", "closing original"):
            return
        issues = set()
        roots = {k: self.live[k] for k in ROOTS}
        entries = inventory(roots, issues)
        try:
            space(self.work, sum(n or 0 for n in sizes(entries).values()), self.plan)
        except ValueError as error:
            issues.add(str(error))
        quiet(self.live.values(), issues)
        evidence = inspect(roots["data"], self.plan["old"]["history"], issues, live=True)
        need(not issues, "\n".join(sorted(issues)))
        if self.route == "full":
            destination(self.plan)
        self.verify_app(self.live[APP], "old")
        check_image(self.plan)
        need(all(self.plan[k] is True for k in ("maintenanceApproved", "encryptedVault", "readerReviewed")), "missing clearance")
        return evidence

    def snapshot(self, slot):
        for key, path in self.live.items():
            need(path.stat().st_ino == self.state["guards"][key] and stat.S_IMODE(path.stat().st_mode) == 0o200,
                 "maintenance lock changed")
        roots = {k: slot / k for k in ROOTS}
        quiet(roots.values())
        return inventory(roots, raw=slot.name == "newer")

    def exchange(self, phase, data, app, stamp):
        peers = {APP: app, **{k: data / k for k in ROOTS}}
        pairs = {k: [str(p), self.live[k].stat().st_ino, p.stat().st_ino] for k, p in peers.items()}
        sync(data)
        self.mark(phase, pairs=pairs, stamp=stamp)
        self.finish()

    def finish(self):
        s = self.state
        mode, name = s["phase"].split()
        pending = []
        for k, (other, before, after) in s["pairs"].items():
            a, b = self.live[k], Path(other)
            actual = a.lstat().st_ino, b.lstat().st_ino
            need(actual in ((before, after), (after, before)), "unexpected exchange partner")
            if actual == (before, after):
                pending.append((a, b))
            for path in (a, b):
                path.chmod(0o200)  # allow rename across parents, deny traversal
        for a, b in pending:
            exchange(a, b)
        roots = {k: self.work / name / k if mode == "holding" else self.live[k] for k in ROOTS}
        for path in roots.values():
            path.chmod(0o700)
        if mode == "holding":
            return self.mark("held " + name, guards={k: v[2] for k, v in s["pairs"].items()})
        quiet(roots.values())
        need(digest(inventory(roots)) == s["stamp"], "changed during exchange")
        app = self.live[APP]
        app.chmod(0o755)
        self.verify_app(app, name)
        self.mark("possible migration" if name == "new" else "returned")

    def hold(self, name):
        app, slot = self.live[APP], self.work / name
        quit_app(app)
        quiet(self.live.values())
        time.sleep(1)
        quiet(self.live.values())
        raw = name == "newer"
        self.verify_app(app, "new" if raw else "old")
        if not raw and any((self.live["data"] / (db + "-wal")).exists() for db in (DB, "state.sqlite")):
            sp.run(["open", app], check=True, timeout=30)
            raise ValueError("WAL left after quit. Reopened the original app. Check history before retrying.")
        entries = inventory({k: self.live[k] for k in ROOTS}, raw=raw)
        total = sum(n or 0 for n in sizes(entries).values())
        space(self.work, total, self.plan, raw)
        slot.mkdir(mode=0o700, exist_ok=True)
        private(slot)
        for key in self.live:
            (slot / key).mkdir(mode=0o200, exist_ok=True)
            need(stat.S_IMODE((slot / key).lstat().st_mode) == 0o200, "occupied guard")
        self.exchange("holding " + name, slot, slot / APP, digest(entries))

    def send(self, slot, witness):
        entries = self.snapshot(slot)
        if slot.name == "newer" and digest(entries) != self.state["stamp"]:
            self.mark("held newer", stamp=digest(entries))
            raise ValueError("Later work changed. Repeat back to seal it.")
        need(digest(entries) == self.state["stamp"], "source changed")
        phase = "sending " + slot.name
        if self.state["phase"] != phase:
            self.mark(phase, pending=secrets.token_hex(16))
        ticket = self.state["pending"]
        last = time.monotonic()
        def tick():
            nonlocal last
            signal.alarm(60)
            if time.monotonic() - last >= 5:
                need(self.snapshot(slot) == entries, "source changed")
                last = time.monotonic()
        with session(self.plan, ticket, "put") as job:
            layout = sizes(entries)
            job.stdin.write(encode([layout, witness]))
            signature = transfer(layout, slot, job.stdin, tick)
            job.stdin.write(encode(signature))
            job.stdin.flush()
            deadline = time.monotonic() + 3600
            while not select.select([job.stdout], [], [], 5)[0]:
                tick()
                need(time.monotonic() < deadline, "remote check timed out")
            need(job.stdout.readline(100) == encode(signature), "remote proof failed")
            need(self.snapshot(slot) == entries, "source changed")
            job.stdin.write(b"commit\n")
            job.stdin.close()
            need(job.wait(timeout=60) == 0, "missing completion")
            return [ticket, signature]

    def receive(self):
        s, (ticket, signature) = self.state, self.state["receipt"]
        if s["phase"] != "recovery incomplete":
            self.mark("recovery incomplete", destination=secrets.token_hex(16), approval=digest(s))
        slot = self.work / s["destination"]
        slot.mkdir(mode=0o700, exist_ok=True)
        private(slot)
        with session(self.plan, ticket, "get") as job:
            tick = lambda: signal.alarm(60)
            layout, check = json.loads(job.stdout.readline(64 << 20))
            need(check == signature, "wrong archive")
            space(slot, sum(n or 0 for n in layout.values()), self.plan, returning=True, resume=True)
            need(transfer(layout, job.stdout, slot, tick) == signature and job.wait(timeout=60) == 0,
                 "restore interrupted")
            before = self.snapshot(slot)
            need(sizes(before) == layout, "unexpected restored entry")
            need(transfer(layout, slot, None, tick) == signature, "restore readback failed")
            need(inspect(slot / "data", self.plan["old"]["history"]) == s["proof"], "wrong restored history")
            return slot, digest(before)

    def release(self, data, app, which, expected):
        app.chmod(0o755)
        try:
            self.verify_app(app, which)
        finally:
            app.chmod(0o200)
        need(digest(self.snapshot(data)) == expected, "changed after backup")
        if data.name == self.state.get("destination"):
            need(digest(self.snapshot(self.work / "newer")) == self.state["stamp"], "later work changed")
        self.exchange("releasing " + which, data, app, expected)

    def run(self, step, approval, validated):
        s, p = self.state, self.plan
        original, newer = self.work / "original", self.work / "newer"
        phase = s["phase"]
        if step == "check":
            return self.check()
        need(approval == s["plan"], "approve the exact reviewed plan")
        if step == "backup":
            if phase in ("initial", "staging"):
                self.check()
                folder = self.work / secrets.token_hex(16)
                self.mark("staging", stage=str(folder))
                folder.mkdir()
                stage(folder, p)
                self.mark("closing original", proof=inspect(self.live["data"], p["old"]["history"], live=True))
            if s["phase"] == "closing original":
                if phase == "closing original":
                    need(self.check() == s["proof"], "changed since pre-quit proof")
                self.hold("original")
            if s["phase"] == "holding original":
                self.finish()
            if s["phase"] in ("held original", "sending original"):
                history = p["old"]["history"]
                if self.route == "short":
                    need(inspect(original / "data", history) == s["proof"], "changed since pre-quit proof")
                    self.mark("prepared", receipt=None)
                else:
                    self.mark("saved", receipt=self.send(original, [history, s["proof"]]))
            need(s["phase"] in ("saved", "prepared"), "already started")
        elif step == "swap":
            if phase in ("saved", "prepared"):
                self.release(original, Path(s["stage"]) / APP, "new", s["stamp"])
            if phase == "releasing new":
                self.finish()
            need(s["phase"] == "possible migration", "no verified hold")
            sp.run(["open", self.live[APP]], check=True, timeout=30)
        elif step == "verify":
            if phase in ("verified new", "verified old"):
                return
            need(phase in ("possible migration", "returned"), "no completed swap")
            which = "new" if phase == "possible migration" else "old"
            self.verify_app(self.live[APP], which)
            evidence = inspect(self.live["data"], p[which]["history"], live=True)
            need(evidence == s["proof"] and validated, "validate history and desktop first")
            self.mark("verified " + which)
        else:
            if phase in ("initial", "staging", "closing original", "returned", "verified old"):
                return
            if phase in ("holding original", "holding newer", "releasing new", "releasing old"):
                self.finish()
            if s["phase"] in ("held original", "sending original", "saved", "prepared"):
                return self.release(original, original / APP, "old", digest(self.snapshot(original)))
            if s["phase"] in ("possible migration", "verified new"):
                self.mark("closing newer")
            if s["phase"] == "closing newer":
                self.hold("newer")
            if s["phase"] in ("held newer", "sending newer"):
                if self.route == "short":
                    self.mark("short return", proof=inspect(newer / "data", p["old"]["history"]))
                else:
                    self.mark("sealed", later=self.send(newer, None))
                    return print("recovery approval", digest(s))
            if s["phase"] == "short return":
                return self.release(newer, original / APP, "old", s["stamp"])
            if s["phase"] == "sealed" and not validated:
                return print("recovery approval", digest(s))
            if s["phase"] != "returned":
                resume = s["phase"] == "recovery incomplete" and validated == s["approval"]
                need(resume or s["phase"] in ("sealed", "recovery incomplete", "restore rejected") and validated == digest(s),
                     "fresh recovery approval required")
                try:
                    slot, stamp = self.receive()
                    self.release(slot, original / APP, "old", stamp)
                except ValueError as error:
                    if s["phase"] == "recovery incomplete" and "short input" not in str(error):
                        self.mark("restore rejected")
                    raise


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
