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


def fixture(root, short=False):
    os.environ["HOME"] = str(root)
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
    if short:
        plan["compatible"] = dict(pair=m.digest([old, new]), writesReviewed=True,
                                  bothProfilesRoundTrip=True, acceptedRecovery="2026-01-01")
    (work / "host").write_text("fixture")
    (work / "plan.json").write_bytes(m.encode(plan))
    (data / "settings.json").write_bytes(m.encode(dict(worktreeCleanup=dict(mode="off"),
        continueThreadsAfterServerUpdate=False, projectSettingsOverrides=dict(example=dict(defaultAutoPull=False)))))
    (desktop / "draft").write_text("sample")
    (app / "build").write_text("old")
    db = sqlite3.connect(data / m.DB)
    db.executescript("""
      CREATE TABLE effect_sql_migrations(migration_id INTEGER, name TEXT);
      CREATE TABLE workflow_runs(ended_at TEXT);
      CREATE TABLE orchestration_v2_projection_threads(thread_id TEXT PRIMARY KEY, deleted_at TEXT, payload_json TEXT);
      CREATE TABLE orchestration_v2_projection_messages(message_id TEXT PRIMARY KEY);
      INSERT INTO orchestration_v2_projection_threads VALUES('thread', NULL, '{}');
      INSERT INTO orchestration_v2_projection_messages VALUES('message');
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


real_quiet, real_run = m.quiet, sp.run
opened = []


def mock_desktop():
    def stage(work, plan):
        (work / m.APP).mkdir()
        (work / m.APP / "build").write_text("new")
        (work / m.APP).chmod(0)

    def verify(self, app, which):
        assert (app / "build").read_text() == which

    def run(command, *args, **kwargs):
        if command[0] == "open":
            opened.append((command[1] / "build").read_text())
            return
        return real_run(command, *args, **kwargs)

    m.check_image = m.quit_app = m.quiet = lambda *a: None
    m.stage, m.Move.verify_app, m.connect, m.sp.run = stage, verify, local_peer, run


def step(work, action, confirm=False):
    task = m.Move(work)
    task.run(action, task.state["plan"], confirm)
    return task.state


def refused(call, text=""):
    try:
        call()
    except (ValueError, OSError, sqlite3.Error) as error:
        assert text in str(error), error
        return str(error)
    raise AssertionError("unexpected success")


def database(work):
    return work.parent / ".txcode/userdata" / m.DB


def edit(work, sql):
    db = sqlite3.connect(database(work))
    db.executescript(sql)
    db.close()


def later(work):
    edit(work, "INSERT INTO orchestration_events VALUES(2, 'later')")
    (work.parent / "Library/Application Support/txcode-v2/draft").write_text("edited")


def accessible(work, build, draft):
    assert (work.parent / m.APP / "build").read_text() == build
    assert (work.parent / "Library/Application Support/txcode-v2/draft").read_text() == draft
    assert database(work).is_file()


def locked(work):
    for path in m.Move(work).live.values():
        assert not os.access(path, os.X_OK), path


def confirmed_return(work):
    state = step(work, "back")
    assert state["phase"] == "sealed"
    assert (work.parent / "vault" / state["later"][0] / "files/desktop/draft").read_text() == "edited"
    return m.digest(state)


def witness(root, case):
    work, _ = fixture(root)
    file = database(work)
    db = sqlite3.connect(file)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("INSERT INTO orchestration_events VALUES(2,'first')")
    db.commit()
    pair = {p: p.read_bytes() for p in (Path(str(file) + "-wal"), Path(str(file) + "-shm"))}
    previous = file.read_bytes()
    db.execute("INSERT INTO orchestration_events VALUES(3,'second')")
    db.commit()

    def quit_app(app):
        db.close()
        if case == "matched":
            for path, contents in pair.items():
                path.write_bytes(contents)
        if case == "absent":
            file.write_bytes(previous)

    opened.clear()
    with patch.object(m, "quit_app", quit_app):
        if case == "clean":
            s = step(work, "backup")
            assert s["phase"] == "saved" and s["proof"][:4] == [3, 3, 1, 1]
            proof = root / "vault" / s["receipt"][0] / "proof/data" / m.DB
            db = sqlite3.connect(proof.as_uri() + "?mode=ro", uri=True)
            assert db.execute("SELECT COUNT(*) FROM orchestration_events").fetchone()[0] == 3
            db.close()
        else:
            refused(lambda: step(work, "backup"))
            assert not list((root / "vault").glob("*/complete"))
            refused(lambda: step(work, "swap"))
            if case == "matched":
                assert opened == ["old"]


def missing(root, sql):
    work, _ = fixture(root)
    edit(work, ";".join(f"INSERT INTO orchestration_events VALUES({n},'{n}')" for n in range(2, 13)))
    step(work, "backup")
    step(work, "swap")
    edit(work, sql)
    refused(lambda: step(work, "verify", True))


def prepared(root):
    work, _ = fixture(root, True)
    s = step(work, "backup")
    assert s["phase"] == "prepared" and s["receipt"] is None
    assert not list((root / "vault").glob("*/complete"))


def interrupted(work, name, offset):
    if name != "original":
        step(work, "backup")
    if name in ("old", "newer"):
        step(work, "swap")
        step(work, "verify", True)
        later(work)
    approval = confirmed_return(work) if name == "old" else False
    action = {"new": "swap", "old": "back", "original": "backup", "newer": "back"}[name]
    exchange, mark = m.exchange, m.Move.mark
    count = 0

    class Stop(Exception):
        pass

    def cut(left, right):
        nonlocal count
        exchange(left, right)
        count += 1
        if count == offset:
            raise Stop()

    def after(self, phase, **fields):
        mark(self, phase, **fields)
        if offset == 4 and phase in ("possible migration", "returned"):
            raise Stop()

    with patch.object(m, "exchange", cut), patch.object(m.Move, "mark", after):
        try:
            step(work, action, approval)
            raise AssertionError("cut missed")
        except Stop:
            pass
    if offset == 4:
        accessible(work, name, "sample")
    state = step(work, action, approval)
    if name == "original":
        assert state["phase"] == "saved"
        step(work, "back")
    if name == "newer":
        assert state["phase"] == "sealed"
        step(work, "back", m.digest(state))
    accessible(work, "new" if name == "new" else "old", "sample")
    step(work, "verify", True)


def writer(root):
    work, _ = fixture(root)
    step(work, "backup")
    locked(work)
    exchange = m.exchange
    attempted = []

    def competing(left, right):
        exchange(left, right)
        for file in ("userdata", "desktop", "app"):
            path = {"userdata": database(work).parent, "desktop": root / "Library/Application Support/txcode-v2",
                    "app": root / m.APP}[file]
            result = real_run([sys.executable, "-IB", "-c",
                "import pathlib,sys; pathlib.Path(sys.argv[1]).write_text('trial')", path / "note"],
                capture_output=True, timeout=5)
            assert result.returncode and b"PermissionError" in result.stderr, (left, file, result)
            attempted.append(file)

    with patch.object(m, "exchange", competing):
        step(work, "swap")
        later(work)
        step(work, "back", confirmed_return(work))
    assert len(attempted) == 27
    accessible(work, "old", "sample")


def recovery(root, fault):
    work, _ = fixture(root)
    step(work, "backup")
    step(work, "swap")
    later(work)
    if fault == "migration":
        edit(work, "DELETE FROM effect_sql_migrations WHERE migration_id=133")
        refused(lambda: step(work, "verify", True))
    elif fault == "quit":
        with patch.object(m, "quit_app", side_effect=ValueError("quit failed")):
            refused(lambda: step(work, "back"), "quit failed")
        accessible(work, "new", "edited")
    elif fault == "network":
        with patch.object(m, "connect", side_effect=OSError("network")):
            refused(lambda: step(work, "back"), "network")
        locked(work)
    approval = confirmed_return(work)
    step(work, "back", approval)
    accessible(work, "old", "sample")
    assert (work / "newer/desktop/draft").read_text() == "edited"
    step(work, "verify", True)


def regressions(base, baseline):
    tests = {
        "matched": lambda root: witness(root, "matched"),
        "absent": lambda root: witness(root, "absent"),
        "short": prepared,
        "early": lambda root: missing(root, "DELETE FROM orchestration_events WHERE sequence=1"),
        "writer": writer,
        "thread": lambda root: missing(root, "UPDATE orchestration_v2_projection_threads SET thread_id='other'"),
        "message": lambda root: missing(root, "UPDATE orchestration_v2_projection_messages SET message_id='other'"),
    }
    for fault in ("migration", "network", "quit"):
        tests[fault] = lambda root, f=fault: recovery(root, f)
    for name in ("original", "new", "newer", "old"):
        for n in range(1, 5 if name in ("new", "old") else 2):
            tests[name + str(n)] = lambda root, a=name, i=n: interrupted(fixture(root)[0], a, i)
    bad = []
    for case, test in tests.items():
        try:
            test(base / case)
        except (ValueError, OSError, AssertionError, sqlite3.Error) as error:
            if not baseline:
                raise
            print("reproduced", case, type(error).__name__, str(error)[:100])
        else:
            if baseline:
                bad.append(case)
    assert not bad, bad
    print(len(tests), "regressions reproduced" if baseline else "regressions corrected")


def crash(work, action, confirm):
    # One crash per boundary. Re-enter exactly the same CLI operation with the same approval.
    os.environ["HOME"] = str(work.parent)
    mark, exchange = m.Move.mark, m.exchange
    phase = m.Move(work).state["phase"]

    def stop(label):
        log = work.parent / "cuts"
        lines = log.read_text().splitlines() if log.exists() else []
        if label not in lines:
            with log.open("a") as out:
                print(label, file=out)
            os.kill(os.getpid(), signal.SIGKILL)

    def after(self, name, **fields):
        nonlocal phase
        mark(self, name, **fields)
        phase = name
        stop("journal " + name)

    def cut(left, right):
        exchange(left, right)
        stop("exchange " + phase + " " + left.name)

    m.Move.mark, m.exchange = after, cut
    step(work, action, confirm)


def loop(root, short):
    work, _ = fixture(root, short)

    def repeat(action, confirm=False):
        for _ in range(20):
            job = real_run([sys.executable, "-IB", __file__, "crash", work, action, json.dumps(confirm)],
                           capture_output=True, text=True, timeout=90)
            if job.returncode == 0:
                return
            assert job.returncode == -signal.SIGKILL, (job.returncode, job.stderr[-1400:])
            state = m.Move(work).state
            if state["phase"] in ("possible migration", "returned"):
                assert os.access(root / m.APP, os.X_OK)
        raise AssertionError("did not resume")

    repeat("backup")
    locked(work)
    repeat("swap")
    accessible(work, "new", "sample")
    repeat("verify", True)
    later(work)
    repeat("back")
    if not short:
        state = m.Move(work).state
        assert state["phase"] == "sealed"
        repeat("back", m.digest(state))
    accessible(work, "old", "edited" if short else "sample")
    repeat("verify", True)
    labels = (root / "cuts").read_text().splitlines()
    journals = {"staging", "closing original", "holding original", "held original", "releasing new",
                "possible migration", "verified new", "closing newer", "holding newer", "held newer",
                "releasing old", "returned", "verified old"}
    journals.update(["prepared", "short return"] if short else [
        "sending original", "saved", "sending newer", "sealed", "recovery incomplete"])
    assert {x[8:] for x in labels if x.startswith("journal ")} == journals, labels
    assert len(labels) == len(journals) + 12, labels
    print("short" if short else "full", "recovered", len(labels), "SIGKILLs", labels)


def blockers(root):
    work, plan = fixture(root)
    denied = real_run([sys.executable, "-IB", m.__file__, "backup", work, "--approve", "wrong"],
                      env=dict(os.environ, HOME=str(root)), capture_output=True, text=True, timeout=15)
    assert denied.returncode and "approve the exact reviewed plan" in denied.stderr and not (work / "state.json").exists(), denied.stderr
    assert m.route(plan) == "full"
    refused(lambda: m.route(dict(plan, new=dict(plan["new"], tree="2"*40))), "wrong tree")
    plan["compatible"] = dict(pair=m.digest([plan["old"], plan["new"]]), writesReviewed=True,
                              bothProfilesRoundTrip=True, acceptedRecovery="2026-01-01")
    assert m.route(plan) == "short"
    plan["new"]["sources"] = "0"*64
    assert m.route(plan) == "full"
    with patch.object(m.shutil, "disk_usage", return_value=type("Volume", (), {"free": 100e9})):
        assert m.space(work, 18_600_000_000, plan) == 65e9
        assert m.space(work, 18_600_000_000, dict(plan, minimumFree=0)) == 52e9
        assert m.space(work, 18_600_000_000, dict(plan, minimumFree=0), True) == 44e9
    data = database(work).parent
    for name in ("state.sqlite-wal", ".v2-import-123", "server-owner.sqlite-journal", "link"):
        item = data / name
        if name == "link":
            item.symlink_to(data / m.DB)
        else:
            item.write_bytes(b"sample")
        refused(lambda: m.inventory({"data": data}))
        item.unlink()
    settings = data / "settings.json"
    initial = json.loads(settings.read_text())
    for unsafe in (dict(continueThreadsAfterServerUpdate=True), dict(worktreeCleanup=None)):
        settings.write_bytes(m.encode(dict(initial, projectSettingsOverrides={"example": unsafe})))
        refused(lambda: step(work, "check"))
    settings.write_bytes(m.encode(dict(initial, storageCleanup=dict(logsAfterDays=7))))
    refused(lambda: step(work, "check"), "retention")
    settings.write_text("{}")
    edit(work, """
      INSERT INTO scheduled_tasks VALUES(1);
      INSERT INTO workflow_runs VALUES(NULL);
      INSERT INTO orchestration_v2_projection_runs VALUES('waiting');
      INSERT INTO orchestration_v2_projection_subagents VALUES('app_owned','completed','claimed');
      INSERT INTO orchestration_v2_projection_subagents VALUES('app_owned','completed',NULL);
      UPDATE orchestration_v2_projection_threads SET payload_json='{"limitRecovery":{"autoResume":true}}';
    """)
    log = data / "log"
    log.write_text("open")
    model = data / "speech/models/voice"
    model.parent.mkdir(parents=True)
    for kind in ("hardlink_to", "symlink_to"):
        getattr(model, kind)(work / "host")
        with patch.object(m, "quiet", real_quiet):
            def commands(args, **kw):
                if args[0] == "launchctl":
                    return "net.coriou.txcode.service"
                return original(args, **kw)
            original = sp.check_output
            with patch.object(sp, "check_output", commands):
                # The updater's own descriptors are excluded. This reader is a separate process.
                child = sp.Popen([sys.executable, "-IB", "-c",
                    "import sys; f=open(sys.argv[1]); print('ready',flush=True); input()", log],
                    stdin=sp.PIPE, stdout=sp.PIPE)
                try:
                    assert child.stdout.readline().strip() == b"ready"
                    reasons = refused(lambda: step(work, "check"))
                finally:
                    child.communicate(b"\n", timeout=10)
        for word in ("speech", "cleanup", "runs", "children", "schedules", "workflows", "resumes",
                     "Spotlight", "service", "retries"):
            assert word in reasons, reasons
        model.unlink()
    assert not (work / "state.json").exists()
    print("collected preflight issues", reasons)


def transfer_faults(root):
    for fault in ("cut", "disk", "change", "changed later", "corrupt", "edited restore", "edited short return", "resume"):
        work, plan = fixture(root / fault, fault == "edited short return")
        if fault == "disk":
            plan["vault"] = os.environ["SMALL_VAULT"]
            (work / "plan.json").write_bytes(m.encode(plan))

        def interrupted(*args):
            if fault == "change":
                (work / "original/desktop/draft").write_text("edited")
            peer = local_peer(*args)
            if fault == "cut":
                writer = peer.stdin

                class Cut:
                    first = True
                    def write(self, data):
                        if self.first:
                            self.first = False
                            return writer.write(data)
                        writer.write(data[:2])
                        writer.close()
                        raise BrokenPipeError("transfer cut")

                    def close(self):
                        writer.close()
                peer.stdin = Cut()
            return peer

        if fault in ("cut", "disk", "change"):
            with patch.object(m, "connect", interrupted):
                refused(lambda: step(work, "backup"), {"cut": "transfer cut", "disk": "remote proof failed",
                                                      "change": "source changed"}[fault])
            locked(work)
            refused(lambda: step(work, "swap"))
            assert not list(Path(plan["vault"]).glob("*/complete"))
            if fault == "cut":
                ticket = m.Move(work).state["pending"]
                assert step(work, "backup")["receipt"][0] == ticket
                assert len(list(Path(plan["vault"]).iterdir())) == 1
            step(work, "back")
            accessible(work, "old", "edited" if fault == "change" else "sample")
            continue
        s = step(work, "backup")
        if fault == "changed later":
            (work / "original/desktop/draft").write_text("edited")
            refused(lambda: step(work, "swap"), "changed after backup")
            locked(work)
            continue
        step(work, "swap")
        later(work)
        if fault.startswith("edited"):
            def edit_held(self, path, which):
                if which == "old":
                    (work / self.state.get("destination", "newer") / "desktop/draft").write_text("edited")
            with patch.object(m.Move, "verify_app", edit_held):
                approval = confirmed_return(work) if fault == "edited restore" else False
                refused(lambda: step(work, "back", approval), "changed after backup")
            locked(work)
            continue
        approval = confirmed_return(work)
        if fault == "corrupt":
            file = Path(plan["vault"]) / s["receipt"][0] / "files/desktop/draft"
            file.write_text("broken")
            (work.parent / "cuts").write_text("journal recovery incomplete\n")
            job = real_run([sys.executable, "-IB", __file__, "crash", work, "back", json.dumps(approval)],
                           capture_output=True, timeout=30)
            assert job.returncode == -signal.SIGKILL, job.stderr
            assert m.Move(work).state["phase"] == "restore rejected"
            print("SIGKILL at rejected restore, requiring fresh approval")
            locked(work)
            refused(lambda: step(work, "back", approval), "fresh recovery approval")
            file.write_text("sample")
            approval = m.digest(m.Move(work).state)
        else:
            original = m.transfer

            def drop(layout, source, target, tick):
                if isinstance(target, Path):
                    original({"data": None, "data/settings.json": 9}, source, target, tick)
                    raise OSError("network")
                return original(layout, source, target, tick)
            with patch.object(m, "transfer", drop):
                refused(lambda: step(work, "back", approval), "network")
            locked(work)
        step(work, "back", approval)
        accessible(work, "old", "sample")
        step(work, "verify", True)
        print("restored after", fault)


def cases(root):
    witness(root / "clean", "clean")
    blockers(root / "preflight")
    for short in (False, True):
        loop(root / ("short-loop" if short else "full-loop"), short)
    transfer_faults(root)
    work, _ = fixture(root / "check")

    job = real_run([sys.executable, "-IB", __file__, "check", work], capture_output=True, timeout=15)
    assert job.returncode == -signal.SIGKILL and not (work / "state.json").exists()
    step(work, "check")


if __name__ == "__main__":
    os.umask(0o077)
    mock_desktop()
    if sys.argv[1:2] == ["crash"]:
        crash(Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4]))
    elif sys.argv[1:2] == ["check"]:
        m.check_image = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
        step(Path(sys.argv[2]), "check")
    elif sys.argv[1:2] == ["baseline"]:
        with tempfile.TemporaryDirectory(suffix=".noindex") as tmp:
            regressions(Path(tmp).resolve(), True)
    else:
        with tempfile.TemporaryDirectory(suffix=".noindex") as tmp:
            root = Path(tmp).resolve()
            regressions(root, False)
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
