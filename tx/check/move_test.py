"""Intel runner fixture. Real file exchanges, transport process, SQLite and crash boundaries."""
import hashlib
import io
import errno
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess as sp
import sys
import tempfile
from unittest.mock import patch

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import move as m


def local_peer(plan, ticket, operation):
    code = "import runpy,sys,pathlib; runpy.run_path(sys.argv[1])['peer'](pathlib.Path(sys.argv[2]),*sys.argv[3:])"
    return sp.Popen([sys.executable, "-IB", "-c", code, m.__file__, plan["vault"], ticket, operation],
                    stdin=sp.PIPE, stdout=sp.PIPE)


def fixture(root):
    root.mkdir(exist_ok=True)
    data = root / ".txcode/userdata"
    desktop = root / "Library/Application Support/txcode-v2"
    work = root / "move"
    vault = root / "vault"
    app = root / m.APP
    for folder in [work, data, desktop, vault, app]:
        folder.mkdir(parents=True, mode=0o700)
    history = [[i, "sample"] for i in range(1, 134)]
    old = dict(commit="0"*40, tree="1"*40, history=history, dmg="3"*64, sources="2"*64, version="1.5954")
    new = dict(old, commit="1"*40, version="1.6805")
    for build in (old, new):
        raw = f"tree {build['tree']}\n\n{build['version']}\n"
        build.update(object=raw, commit=hashlib.sha1(f"commit {len(raw)}\0{raw}".encode()).hexdigest())
    plan = dict(app=str(app), old=old, new=new, vault=str(vault), knownHosts=str(work / "host"), host="fixture.invalid", readerReviewed=True,
                encryptedVault=True, maintenanceApproved=True)
    (work / "host").write_text("fixture")
    (work / "plan.json").write_bytes(m.encode(plan))
    (data / "settings.json").write_bytes(m.encode(dict(worktreeCleanup=dict(mode="off"),
        continueThreadsAfterServerUpdate=False, projectSettingsOverrides=dict(example=dict(defaultAutoPull=False)))))
    (desktop / "draft").write_text("sample")
    (app / "build").write_text("old")
    db = sqlite3.connect(data / m.DB)
    db.executescript("""
      CREATE TABLE effect_sql_migrations(migration_id INTEGER, name TEXT);
      CREATE TABLE scheduled_tasks(enabled INTEGER);
      CREATE TABLE orchestration_v2_projection_runs(status TEXT);
      CREATE TABLE orchestration_v2_projection_subagents(origin TEXT,status TEXT,completion_delivery_state TEXT);
      CREATE TABLE orchestration_v2_effect_outbox(status TEXT);
      CREATE TABLE orchestration_events(sequence INTEGER, event_id TEXT);
      INSERT INTO orchestration_events VALUES(1,'sample');
    """)
    db.executemany("INSERT INTO effect_sql_migrations VALUES(?,?)", history)
    db.commit()
    db.close()
    return work, plan


def run_case(root, fault):
    work, plan = fixture(root)
    os.environ["HOME"] = str(root)
    m.FLOOR = 0
    m.connect = local_peer
    m.quit_app = lambda path: None
    m.quiet = lambda paths: None
    m.check_image = lambda plan: None
    m.Move.verify_app = lambda self, path, which: None
    def stage(work, plan):
        (work / m.APP).mkdir()
        (work / m.APP / "build").write_text("new")
    m.stage = stage
    def step(name, arg=None):
        m.Move(work).run(name, m.digest(plan), arg)
    if fault == "check":
        m.check_image = lambda p: os.kill(os.getpid(), signal.SIGKILL)
        step("check")
    if fault == "cut":
        class Interrupted:
            def __init__(self, stream):
                self.stream = stream
                self.sent = 0

            def write(self, data):
                self.sent += 1
                if self.sent == 2:
                    self.stream.write(data[:max(1, len(data)//2)])
                    self.stream.close()
                    raise BrokenPipeError("transfer cut")
                return self.stream.write(data)

            def close(self):
                self.stream.close()

        def cut(*args):
            peer = local_peer(*args)
            peer.stdin = Interrupted(peer.stdin)
            return peer
        m.connect = cut
    if fault == "change":
        def changed(*args):
            (work / "original/desktop/draft").write_text("edited")
            return local_peer(*args)
        m.connect = changed
    if fault == "edited short return":
        plan["compatible"] = dict(pair=m.digest([plan["old"], plan["new"]]), writesReviewed=True,
                                  bothProfilesRoundTrip=True, acceptedRecovery="2026-01-01")
        (work / "plan.json").write_bytes(m.encode(plan))
    if fault == "disk":
        plan["vault"] = os.environ["SMALL_VAULT"]
        (work / "plan.json").write_bytes(m.encode(plan))
    def mark(self, phase, **fields):
        saved(self, phase, **fields)
        if phase == fault:
            os.kill(os.getpid(), signal.SIGKILL)
    saved, m.Move.mark = m.Move.mark, mark
    if fault == "half":
        real = m.exchange
        def half(a, b):
            real(a, b)
            os.kill(os.getpid(), signal.SIGKILL)
        m.exchange = half
    step("backup")
    if fault == "changed later":
        (work / "original/desktop/draft").write_text("edited")
    if fault == "undo":
        step("back")
        assert (root / m.APP / "build").read_text() == "old"
        return
    with patch.object(m.sp, "run") as opened:
        step("swap")
        assert opened.call_count == 1
    step("verify", True)
    if fault in ("edited short return", "edited restore"):
        def edit(self, path, which):
            if which == "old":
                entry = work / self.state.get("destination", "newer") / "desktop/draft"
                entry.write_text("edited")
        m.Move.verify_app = edit
    step("back")
    s = m.Move(work).state
    approval = m.digest(s)
    if fault == "corrupt":
        (root / "vault" / s["receipt"][0] / "files/desktop/draft").write_text("broken")
    try:
        step("back", approval)
    except ValueError:
        if fault == "corrupt":
            try:
                step("back", approval)
                raise AssertionError("replayed restore approval")
            except ValueError as denied:
                assert str(denied) == "fresh recovery approval required", denied
        raise
    assert (root / m.APP / "build").read_text() == "old"


def cases(root):
    work, plan = fixture(root / "checks")
    denied = sp.run([sys.executable, "-IB", m.__file__, "backup", work, "--approve", "wrong"],
                    env=dict(os.environ, HOME=str(work.parent)), capture_output=True, text=True, timeout=15)
    assert denied.returncode and "approve the exact reviewed plan" in denied.stderr and not (work / "state.json").exists(), denied.stderr
    assert m.route(plan) == "full"
    try:
        m.route(dict(plan, new=dict(plan["new"], tree="2"*40)))
        raise AssertionError("wrong tree")
    except ValueError as e:
        assert str(e) == "wrong tree or commit"
    plan["compatible"] = dict(pair=m.digest([plan["old"], plan["new"]]), writesReviewed=True,
                              bothProfilesRoundTrip=True, acceptedRecovery="2026-01-01")
    assert m.route(plan) == "short"
    plan["new"]["sources"] = "0"*64
    assert m.route(plan) == "full"
    data = work.parent / ".txcode/userdata"
    for path in ["state.sqlite-wal", ".v2-import-123", "server-owner.sqlite-journal", "link"]:
        item = data / path
        if path == "link":
            item.symlink_to(data / m.DB)
        else:
            item.write_bytes(b"sample")
        try:
            m.inventory({"data": data})
            raise AssertionError(path)
        except ValueError:
            print("rejected", path)
        item.unlink()
    assert m.inspect(data, plan["old"]["history"])
    settings_file = data / "settings.json"
    initial = json.loads(settings_file.read_text())
    for unsafe in (dict(continueThreadsAfterServerUpdate=True), dict(worktreeCleanup=None)):
        settings_file.write_bytes(m.encode(dict(initial, projectSettingsOverrides={"example": unsafe})))
        try:
            m.inspect(data, plan["old"]["history"])
            raise AssertionError("unsafe override")
        except ValueError as e:
            assert "disable cleanup" in str(e)
    settings_file.write_bytes(m.encode(initial))
    db = sqlite3.connect(data / m.DB)
    db.execute("INSERT INTO scheduled_tasks VALUES(1)")
    db.commit()
    db.close()
    try:
        m.inspect(data, plan["old"]["history"])
        raise AssertionError("pending schedule")
    except ValueError as e:
        assert str(e) == "pending work"
    for corrupt in [False, True]:
        wal_home, row = fixture(root / ("stale" if corrupt else "matching"))
        target = wal_home.parent / ".txcode/userdata"
        sp.run([sys.executable, "-IB", "-c", """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA journal_mode=WAL")
db.execute("INSERT INTO orchestration_events VALUES(2, 'from-wal')")
db.commit()
os._exit(0)
""", target / m.DB], check=True)
        if corrupt:
            with (target / (m.DB + "-wal")).open("r+b") as f:
                f.seek(16)
                f.write(b"bad-salt")
        try:
            events = m.inspect(target, row["old"]["history"], proof=True)
            assert not corrupt and events == m.digest([["from-wal"], ["sample"]])
        except ValueError as e:
            assert corrupt and "stale" in str(e), e
        print("WAL proof", "stale refused" if corrupt else "recent event recovered")
    failures = []
    for fault, phase in [
        ("check", None), ("staging", "staging"), ("half", "blocking original"),
        ("cut", "sending original"), ("change", "sending original"), ("disk", "sending original"),
        ("changed later", "saved"), ("releasing new", "releasing new"),
        ("possible migration", "possible migration"), ("verified new", "verified new"),
        ("recovery incomplete", "recovery incomplete"), ("corrupt", "recovery incomplete"),
        ("edited short return", "short return"), ("edited restore", "recovery incomplete"),
        ("undo", "hold undone"), ("normal", "returned"),
    ]:
        target = root / fault
        job = sp.run([sys.executable, "-IB", __file__, target, fault], capture_output=True, text=True, timeout=90)
        journal = target / "move/state.json"
        actual = json.loads(journal.read_text())["phase"] if journal.exists() else None
        print("trial", fault, "exit", job.returncode, "state", actual, flush=True)
        try:
            assert actual == phase, job.stderr
            if fault in ("cut", "change"):
                assert not list((target / "vault").glob("*/complete"))
            if fault in ("corrupt", "recovery incomplete", "changed later", "change", "disk", "cut",
                         "edited short return", "edited restore"):
                for entry in ("Tx Code.app", ".txcode/userdata", "Library/Application Support/txcode-v2"):
                    assert not os.access(target / entry, os.X_OK)
            if fault in ("normal", "undo"):
                assert job.returncode == 0, job.stderr
            elif fault in ("cut", "change", "disk", "changed later", "corrupt", "edited short return", "edited restore"):
                expected = {"cut": "transfer cut", "change": "source changed", "disk": "vault full",
                            "changed later": "changed after backup", "corrupt": "restore interrupted",
                            "edited short return": "changed after backup", "edited restore": "changed after backup"}[fault]
                assert job.returncode and expected in job.stderr, job.stderr
            else:
                assert job.returncode == -signal.SIGKILL, job.stderr
        except AssertionError as error:
            print(fault, error)
            failures.append(fault)
    assert not failures, failures


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_case(Path(sys.argv[1]), sys.argv[2])
    else:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            mount, disk = root / "small", root / "test.dmg"
            sp.run(["hdiutil", "create", "-size", "48m", "-fs", "HFS+", "-volname", "sample", disk], check=True)
            sp.run(["hdiutil", "attach", "-nobrowse", "-owners", "on", "-mountpoint", mount, disk], check=True)
            try:
                vault = mount / "vault"
                vault.mkdir(mode=0o700)
                os.environ["SMALL_VAULT"] = str(vault)
                cases(root)
                # Exercise a mid-write ENOSPC separately from the free-space preflight.
                with (vault / "fill").open("wb") as stream:
                    for _ in range(50):
                        if m.shutil.disk_usage(vault).free < 2_000_000:
                            break
                        stream.write(b"x" * 1_000_000)
                try:
                    m.transfer({"data": None, "data/payload": 4_000_000}, io.BytesIO(b"x" * 4_000_000), vault)
                    raise AssertionError("test volume did not fill")
                except OSError as e:
                    assert e.errno == errno.ENOSPC, e
                    print("out of space during transfer, no completion")
            finally:
                sp.run(["hdiutil", "detach", mount], check=True)
