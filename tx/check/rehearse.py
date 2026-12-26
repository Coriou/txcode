"""Disposable Intel runner only. Reuse the package fixture and signing key setup."""
from pathlib import Path
import gc
import os
import sys
import subprocess
from unittest.mock import patch

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode" and os.environ.get("RUNNER_DEBUG") != "1"
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
import move as m
from move_test import local_peer
from record import record

sys.argv[1:] = ["unused", "unused", "right"]
exec((here / "package.py").read_text().split("old, new = install")[0])
old = app = install(old_dmg, "installed.noindex").resolve()
temp = work.parent
vault = work / "vault.noindex"
vault.mkdir(mode=0o700)
m.connect = local_peer
real_quiet = m.quiet


def diagnostic(paths, *a):
    try:
        real_quiet(paths, *a)
        if a and a[0]:
            for path in paths:
                scan = run("/usr/sbin/lsof", "-nP", "+c", "0", "-Fc", "+D", path)
                print("trial readers", path.name, set(s for s in scan.stdout.splitlines() if s.startswith("c")))
    except ValueError:
        for folder in paths:
            scan = run("/usr/sbin/lsof", "-nP", "+D", folder)
            print("handle check", folder.name, scan.returncode, scan.stdout[:400], scan.stderr[:400])
        raise


m.quiet = diagnostic
v = "0.1.18-nightly.20261226.6805"
a_image, b_image = [next((temp / label).glob("*.dmg")) for label in ("a", "b")]
old_sha = "8715a6cf24bb16b0591fb441408149e5384db8fb"
legacy = record(old_sha, "7002000a01b2969ae1356d0e2b46920ce4bfc0bc", OLD, OLD_SHA, old_sha)
legacy["object"] = subprocess.check_output(["git", "cat-file", "commit", old_sha]).decode()


def pinned(image, checksum):
    data = image.with_suffix(".json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == checksum
    row = json.loads(data)
    assert row["version"] == v
    say("pinned record", row["commit"], row["sources"])
    return row


a = pinned(a_image, "b7afdb6516df40c731c87695f885f77aadda1c374cb023bc0cbc4184705140a6")
b = pinned(b_image, "8e0bc4fafbe5462b48b4ca25c7010b928ff69b5f05d08403c645c4517b922cfe")


def cdhash(path):
    return re.search(r"^CDHash=(\w+)", run("codesign", "-dvvv", path).stderr, re.M)[1]


def io():
    return [int(x) for x in must(temp / "io").split()]


def execute(folder, action, confirm=False):
    gc.collect()
    t = time.monotonic()
    for attempt in range(2):
        task = m.Move(folder)
        try:
            task.run(action, task.state["plan"], confirm)
        except ValueError as error:
            if attempt or str(error) != "Close other programs and shells using these files. Wait for Spotlight to finish.":
                raise
            say(folder.name, action, "reader stopped the rehearsal, repeat the same command after 10 s")
            time.sleep(10)
        else:
            say(folder.name, action, "seconds", round(time.monotonic() - t, 3))
            return task.state


def send(self, slot, history):
    r, w = io()
    t = time.monotonic()
    count = sum(x or 0 for x in m.sizes(m.inventory({k: slot / k for k in m.ROOTS})).values())
    settings = json.loads((slot / "data/settings.json").read_bytes())
    print("policy", settings.get("worktreeCleanup"), settings.get("continueThreadsAfterServerUpdate"),
          "overrides", len(settings.get("projectSettingsOverrides", {})))
    answer = original_send(self, slot, history)
    read, written = io()
    elapsed = time.monotonic() - t
    say("transfer", self.route, count, "seconds", elapsed, "process disk read/written", read - r, written - w)
    if self.route == "full":
        assert count / elapsed <= 20e6 and written - w < 1e6
    return answer


def allow(path):
    keys.add(cdhash(path))
    private("security", "set-generic-password-partition-list", "-s", "t3code Safe Storage", "-a", "t3code Key",
            "-S", ",".join(["apple-tool:", "apple:", "unsigned:", *("cdhash:" + h for h in keys)]),
            "-k", password, login)


def launch(cmd, **kwargs):
    if cmd == ["open", app]:
        allow(app)
        cmd = [*cmd, "--args", f"--remote-debugging-port={PORT}"]
    return original_run(cmd, **kwargs)


def view(expected, alerts):
    assert wait(lambda: page("!!window.desktopBridge && document.querySelectorAll('li[data-thread-item]').length"), 90)
    assert wait(lambda: threads()[0] == expected, 30)
    assert threads()[1:] == history
    assert page("localStorage.getItem('trial')") == "kept"
    assert json.loads(page("window.desktopBridge.getConnectionCatalog()"))["targets"] == CATALOG["targets"]
    if expected == 185:
        assert page("window.txAlerts.get()") == alerts
    else:
        settings = page("window.desktopBridge.getClientSettings()")
        assert all(settings.get(k) == val for k, val in alerts.items())
    say("read", expected, "threads, messages, draft, connection and alert choices")


def close():
    m.quit_app(app)
    assert wait(lambda: not processes(), 40)
    gc.collect()


def plan(name, before, after, image):
    folder = work / (name + ".noindex")
    folder.mkdir(mode=0o700)
    row = dict(app=str(app), image=str(image), vault=str(vault), knownHosts=str(folder / "host"), host="fixture.invalid", old=before, new=after, certificate=fingerprint,
               keychain=str(chain), encryptedVault=True, readerReviewed=True, maintenanceApproved=True)
    if before == a:
        row["compatible"] = dict(pair=m.digest([before, after]), writesReviewed=True,
                                 bothProfilesRoundTrip=True, acceptedRecovery="2026-01-01")
    (folder / "host").write_text("fixture")
    (folder / "plan.json").write_bytes(m.encode(row))
    return folder


def exercise():
    global login, password, keys, history, chain, fingerprint
    with signer("sample") as (chain, fingerprint, unlock), temporary_chain("session-fixture") as (login, password):
        keys = {cdhash(app)}
        legacy["legacyCDHash"] = cdhash(app)
        private("security", "add-generic-password", "-A", "-s", "t3code Safe Storage", "-a", "t3code Key",
                "-w", secrets.token_urlsafe(16), login)
        allow(app)
        sample(user / "statev2.sqlite")
        (user / "settings.json").write_text('{"worktreeCleanup":{"mode":"off"},"continueThreadsAfterServerUpdate":false}')
        start(app)
        assert page(f"""(async () => {{
          const bridge = window.desktopBridge;
          await bridge.setClientSettings({{ ...(await bridge.getClientSettings() ?? {{}}), ...{json.dumps(ALERTS)} }});
          localStorage.setItem("trial", "kept");
          return bridge.setConnectionCatalog({json.dumps(json.dumps(CATALOG))});
        }})()""")
        time.sleep(2)
        close()
        history = threads()[1:]
        (user / "attachments/sample").write_bytes(b"x" * 64_000_000)
        shutil.copyfile(user / "statev2.sqlite", user / "state.sqlite")
        first = plan("first", legacy, a, a_image)
        second = plan("second", a, b, b_image)
        start(app)
        live = user / m.DB
        db = sqlite3.connect(live)
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        # Keep a reader at the prior commit so a background checkpoint cannot erase this test condition.
        snapshot = sqlite3.connect(live.as_uri() + "?mode=ro", uri=True)
        snapshot.execute("BEGIN")
        last = "SELECT event_id FROM orchestration_events ORDER BY sequence DESC LIMIT 1"
        assert snapshot.execute(last).fetchone()[0] != "latest-in-wal"
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("UPDATE orchestration_events SET event_id='latest-in-wal' WHERE sequence=(SELECT max(sequence) FROM orchestration_events)")
        db.commit()
        quit_app = m.quit_app

        def prove_recent(target):
            assert db.execute(last).fetchone()[0] == "latest-in-wal"
            assert snapshot.execute(last).fetchone()[0] != "latest-in-wal"
            subprocess.run([sys.executable, "-IB", "-c", """
from pathlib import Path
import sys
db = Path(sys.argv[1])
assert b'latest-in-wal' in Path(str(db) + '-wal').read_bytes()
assert b'latest-in-wal' not in db.read_bytes()
""", live], check=True)
            snapshot.close()
            say("latest event only in WAL at quit")
            db.close()
            m.quit_app = quit_app
            quit_app(target)

        print("active journals", [p.name for d in (profile, user) for p in d.rglob("*-journal") if p.stat().st_size])
        m.quit_app = prove_recent
        for folder, expected in ((first, "full"), (second, "short")):
            assert m.Move(folder).route == expected
            execute(folder, "check")
            private("security", "unlock-keychain", "-p", unlock, chain)
            must("security", "list-keychains", "-d", "user", "-s", login, chain)
            saved = execute(folder, "backup")
            assert saved["phase"] == ("saved" if expected == "full" else "prepared")
            say("witness and hold", saved["proof"][:4], saved["phase"])
            staged = Path(saved["stage"]) / m.APP
            staged.chmod(0o755)
            try:
                for cert, row, why in [("0"*40, m.Move(folder).plan["new"], "unexpected signer"),
                                      (fingerprint, dict(a, version=OLD), "wrong Intel version")]:
                    try:
                        m.identity(staged, row, cert)
                        raise AssertionError("accepted wrong identity")
                    except ValueError as e:
                        assert str(e) == why, e
                        say("refused", why)
            finally:
                staged.chmod(0)
            with patch.object(m.sp, "run", launch):
                execute(folder, "swap")
            view(185, ALERTS)
            execute(folder, "verify", True)
        changed = dict(ALERTS, notifyOnFailure=False)
        page("window.txAlerts.set(" + json.dumps(changed) + ")")
        assert page("window.txAlerts.get()") == changed
        close()
        subprocess.run([sys.executable, "-u", here / "omp.py", app], check=True, timeout=600)
        execute(second, "back")
        start(app)
        view(185, changed)
        close()
        execute(second, "verify", True)
        s = execute(first, "back")
        assert s["phase"] == "sealed"
        execute(first, "back", m.digest(s))
        start(app)
        view(133, ALERTS)
        close()
        execute(first, "verify", True)
        assert (user / "attachments/sample").stat().st_size == 64_000_000
        assert (user / "state.sqlite").is_file()
        db = sqlite3.connect(live.as_uri() + "?mode=ro", uri=True)
        assert db.execute("SELECT event_id FROM orchestration_events ORDER BY sequence DESC LIMIT 1").fetchone()[0] == "latest-in-wal"
        db.close()
        say("latest event recovered on 5954")
        assert len(list(vault.glob("*/complete"))) == 2


original_send, m.Move.send = m.Move.send, send
original_run = subprocess.run
# Use the trial's ephemeral key and in-memory password for two unlocks.
source = (here / "sign.py").read_text().replace("yield chain, fingerprint", "yield chain, fingerprint, password")
exec(source.split("app = Path(sys.argv")[0])
compile_key = source.split("    subprocess.run([\"clang\"", 1)[1].split('    with signer("sample")')[0]
exec('subprocess.run(["clang"' + compile_key)
exercise()
