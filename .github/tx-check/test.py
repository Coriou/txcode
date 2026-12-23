"""Runs the read-only check against synthetic data served by the packaged 5954 and 6640 apps."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

here = Path(__file__).parent
code = (here / "rehearsal.py").read_text()
exec(compile(code[:code.index("def rehearse")], "rehearsal", "exec"))
root = Path(tempfile.mkdtemp(dir="/private/tmp"))
home, apps, backups, records = [root / n for n in ("home", "apps", "backups", "records")]
folder = home / ".txcode/userdata"
data = folder / "statev2.sqlite"
for path in (folder, apps, backups, records, home / "Library/Application Support/txcode-v2"):
    path.mkdir(parents=True)
subprocess.run(["/bin/cp", "-cR", temp / "previous.app", apps / "Tx Code.app"], check=True)
shutil.copyfile("scripts/fixtures/desktop-launch/statev2.sqlite", data)
start(apps / "Tx Code.app", home)
seed(data)
seed_history(home, folder)
old, recent = "2026-01-01T00:00:00.000Z", time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def check(command, code, *texts):
    for python in ("/usr/bin/python3", sys.executable) if code == 0 else (sys.executable,):
        begin = time.monotonic()
        result = subprocess.run([python, here / "check.py", command, "--home", home, "--apps", apps, "--backups", backups,
                                 "--records", records, "--free-gb", "1"], text=True, capture_output=True, env=dict(os.environ, TMPDIR=str(root)))
        print(f"--- {command} {time.monotonic() - begin:.1f}s\n{result.stdout}{result.stderr}", flush=True)
        assert result.returncode == code, (result.returncode, code)
        for text in texts:
            assert text in result.stdout, text


digest = lambda: hashlib.sha256(data.read_bytes()).hexdigest()
check("avant", 1, "tâches programmées encore actives : 2")
assert len(json.loads((records / "taches-programmees.json").read_text())) == 2
with database(data) as db:
    db.execute("UPDATE scheduled_tasks SET enabled=0")
clean = root / "clean.sqlite"
shutil.copyfile(data, clean)
before = digest()
check("avant", 0, "vous pouvez installer")
assert digest() == before
assert len(json.loads((records / "taches-programmees.json").read_text())) == 2

run, child = f"{prefix}runs", f"{prefix}subagents"
item = f"""INSERT INTO {prefix}turn_items (turn_item_id,thread_id,ordinal,type,status,updated_at,payload_json)
    VALUES ('x','thread-1',99999,'command_execution','running',?,'{{}}')"""
request = f"""INSERT INTO {prefix}runtime_requests (runtime_request_id,thread_id,node_id,kind,status,created_at,payload_json)
    VALUES ('x','thread-1','n','question','pending',?,'{{}}')"""
effect = """INSERT INTO orchestration_v2_effect_outbox (effect_id,command_id,thread_id,effect_type,payload_json,status,available_at,created_at,updated_at)
    VALUES ('x','c','thread-1','t','{}','pending',?,?,?)"""
cases = [(f"UPDATE {run} SET status='{s}' WHERE run_id='run-1'", (), 1, "messages en file : 1")
         for s in ("queued", "preparing", "starting", "running", "waiting")]
cases += [(f"UPDATE {child} SET completion_delivery_state={s} WHERE subagent_id='child-6'", (), 1, "remis : 1") for s in ("'pending'", "'claimed'")]
cases += [
    (f"UPDATE {child} SET completion_delivery_state=NULL, updated_at=? WHERE subagent_id='child-6'", (recent,), 1, "remis : 1"),
    (f"UPDATE {child} SET completion_delivery_state=NULL, updated_at=? WHERE subagent_id='child-6'", (old,), 0, "remis : 0"),
    (f"UPDATE {child} SET status='running' WHERE subagent_id='child-6'", (), 1, "remis : 1"),
    (f"UPDATE {run} SET payload_json=json_set(payload_json,'$.delegatedCompletion',json('{{\"delivery\":{{\"messageId\":\"m\"}}}}')) WHERE run_id='run-1'", (), 1, "attente : 1"),
    (effect, (recent,) * 3, 1, "internes en attente : 1"),
    (item, (recent,), 1, "commandes ou demandes en attente : 1"),
    (item, (old,), 0, "ne bloque pas) : 1"),
    (request, (recent,), 1, "sans réponse : 1"),
    (request, (old,), 0, "ne bloque pas) : 1"),
    ("INSERT INTO pending_settle_scripts VALUES ('thread-1',?)", (recent,), 1, "rangement en attente : 1"),
    ("DELETE FROM effect_sql_migrations WHERE migration_id=133", (), 1, "133 attendue"),
]
for sql, values, expected, text in cases:
    with database(data) as db:
        assert db.execute(sql, values).rowcount == 1, sql
    check("avant", expected, text)
    shutil.copyfile(clean, data)

cache = folder / "usage-scan-cache-v18.json"
cache.rename(root / "cache")
check("avant", 1, "introuvable (usage-scan-cache-v18.json)")
(root / "cache").rename(cache)
(folder / "usage-scan-cache-v22.json").write_text("{}")
check("avant", 1, "inattendu : usage-scan-cache-v22.json")
(folder / "usage-scan-cache-v22.json").unlink()

# A change still in the log must be seen, with the app closed and while it runs.
writer = sqlite3.connect(data)
writer.execute("PRAGMA wal_autocheckpoint=0")
writer.execute(f"UPDATE {run} SET status='running' WHERE run_id='run-1'")
writer.commit()
assert Path(f"{data}-wal").stat().st_size
check("avant", 1, "messages en file : 1")
writer.execute(f"UPDATE {run} SET status='completed' WHERE run_id='run-1'")
writer.commit()
writer.close()

app = apps / "Tx Code.app"
contents = app / "Contents"
env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home), ELECTRON_RUN_AS_NODE="1",
           T3CODE_TELEMETRY_ENABLED="false", T3CODE_HOME=str(home / ".txcode"))
process = subprocess.Popen([contents / "MacOS" / info(app)["CFBundleExecutable"], contents / "Resources/app.asar/apps/server/dist/bin.mjs",
                            "serve", "--host", "127.0.0.1", "--port", "4557"], cwd=home, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(120):
        try:
            urllib.request.urlopen("http://127.0.0.1:4557/api/auth/session", timeout=5).close()
            break
        except OSError:
            time.sleep(0.5)
    time.sleep(5)
    check("avant", 0, "ouvert", "Quittez Tx Code")
    with database(data) as db:
        db.execute(f"UPDATE {child} SET completion_delivery_state='pending' WHERE subagent_id='child-6'")
    check("avant", 1, "ouvert", "remis : 1")
    with database(data) as db:
        db.execute(f"UPDATE {child} SET completion_delivery_state='delivered' WHERE subagent_id='child-6'")
finally:
    process.terminate()
    process.wait(timeout=30)
check("avant", 0, "vous pouvez installer")

check("apres", 1, "aucune sauvegarde")
saved = backups / "20261223T100000Z"
(saved / "userdata").mkdir(parents=True)
(saved / "manifest").write_text("format\ttxcode-backup-v3\nkind\tupdate\n")
(saved / "complete").touch()
shutil.copyfile(data, saved / "userdata/statev2.sqlite")
check("apres", 1, "133 sur 178")
shutil.rmtree(app)
subprocess.run(["/bin/cp", "-cR", temp / "Tx Code.app", app], check=True)
start(app, home)
check("apres", 0, "Tout est là", "remettre en marche : 2")
upgraded = root / "upgraded.sqlite"
shutil.copyfile(data, upgraded)
for sql in (f"DELETE FROM {prefix}messages WHERE message_id='thread-0-00007'",
            f"UPDATE {prefix}threads SET payload_json=json_set(payload_json,'$.pinOrderKey','a9') WHERE thread_id='thread-0'",
            "DELETE FROM projection_projects WHERE project_id='project-1'"):
    with database(data) as db:
        assert db.execute(sql).rowcount == 1
    check("apres", 1, "1 manquant")
    shutil.copyfile(upgraded, data)
print("ALL CHECKS PASSED")
