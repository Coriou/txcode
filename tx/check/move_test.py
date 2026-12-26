"""Intel runner fixture. Real file exchanges, transport process, SQLite and crash boundaries."""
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
    plan = dict(app=str(app), old=old, new=new, vault=str(vault), knownHosts=str(work / "host"), host="fixture.invalid", readerReviewed=True,
                encryptedVault=True, maintenanceApproved=True)
    (work / "host").write_text("fixture")
    (work / "plan.json").write_bytes(m.encode(plan))
    (data / "settings.json").write_text('{"worktreeCleanup":{"mode":"off"}}')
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
        def cut(*args):
            peer = local_peer(*args)
            peer.stdin.close()
            return peer
        m.connect = cut
    if fault == "change":
        def changed(*args):
            (work / "original/desktop/draft").write_text("edited")
            return local_peer(*args)
        m.connect = changed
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
    step("back")
    s = m.Move(work).state
    approval = m.digest([s["plan"], s["later"], s["receipt"]])
    if fault == "corrupt":
        (root / "vault" / s["receipt"][0] / "files/desktop/draft").write_text("broken")
    step("back", approval)
    assert (root / m.APP / "build").read_text() == "old"


def cases(root):
    work, plan = fixture(root / "checks")
    assert m.route(plan) == "full"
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
        ("undo", "hold undone"), ("normal", "returned"),
    ]:
        target = root / fault
        job = sp.run([sys.executable, "-IB", __file__, target, fault], capture_output=True, text=True, timeout=90)
        journal = target / "move/state.json"
        actual = json.loads(journal.read_text())["phase"] if journal.exists() else None
        print("trial", fault, "exit", job.returncode, "state", actual, flush=True)
        try:
            assert actual == phase, job.stderr
            if fault in ("normal", "undo"):
                assert job.returncode == 0, job.stderr
            elif fault in ("cut", "change", "disk", "changed later", "corrupt"):
                expected = {"cut": "closed file", "change": "source changed", "disk": "vault full",
                            "changed later": "changed after backup", "corrupt": "restore interrupted"}[fault]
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
            finally:
                sp.run(["hdiutil", "detach", mount], check=True)
