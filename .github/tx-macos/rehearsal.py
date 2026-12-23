"""Public DMGs and generated data only. Always use the updater's fixture mode."""
import contextlib
import functools
import http.server
import json
import os
from pathlib import Path
import plistlib
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

assert os.environ["GITHUB_ACTIONS"] == "true"
temp = Path(os.environ["RUNNER_TEMP"])
version = os.environ["VERSION"]
tag = "v" + version
base = os.environ["BASE_VERSION"]
head = int(os.environ["SCHEMA"])
stamp = "2026-10-28T00:00:00.000Z"
future = "2099-01-03T00:00:00.000Z"
attachment = "thread-0-12345678-4321-4321-8321-000000000001-txt"
prefix = "orchestration_v2_projection_"


@contextlib.contextmanager
def database(path):
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        yield db


def seed(path):
    attachments = path.parent / "attachments"
    attachments.mkdir(exist_ok=True)
    (attachments / (attachment + ".txt")).write_bytes(b"fixture")
    with database(path) as db:
        template = json.loads(db.execute(f"SELECT payload_json FROM {prefix}threads WHERE thread_id='launch-check-other'").fetchone()[0])
        for i in range(3):
            project = f"project-{i}"
            db.execute("""INSERT INTO projection_projects
                (project_id,title,workspace_root,scripts_json,created_at,updated_at)
                VALUES (?,?,?,'[]',?,?)""", (project, project, str(path.parent / project), stamp, stamp))
            db.execute("""INSERT INTO scheduled_tasks
                (task_id,title,prompt,enabled,schedule_json,project_id,workspace_strategy_json,
                model_selection_json,runtime_mode,interaction_mode,created_by,creation_source,
                created_at,updated_at,next_run_at,last_run_status,run_count)
                VALUES (?,?,?, ?,?,?,'{"type":"root"}','{"instanceId":"codex","model":"test"}',
                'full-access','default','user','web',?,?,?,'never',0)""",
                (f"schedule-{i}", project, "Sample", int(i != 1),
                 json.dumps(dict(type="once", runAt=future)), project, stamp, stamp, future if i != 1 else None))
        for i in range(9):
            t, p = f"thread-{i}", f"project-{i % 3}"
            thread = dict(template, id=t, projectId=p, title=t,
                          group=dict(id=p, name=p), lineage=dict(template["lineage"], rootThreadId=t))
            if i < 3:
                thread.update(pinnedAt=stamp, pinOrderKey=["a2", "a0", "a1"][i])
            if i == 3:
                thread.update(settledAt=stamp, settledOverride="settled")
            if i == 4:
                thread.update(snoozedAt=stamp, snoozedUntil=future)
            if i >= 6:
                parent = f"thread-{i-6}"
                thread.update(lineage=dict(parentThreadId=parent, rootThreadId=parent, relationshipToParent="subagent"))
            db.execute(f"""INSERT INTO {prefix}threads
                (thread_id,project_id,title,default_provider,runtime_mode,interaction_mode,
                created_at,updated_at,payload_json,provider_instance_id)
                VALUES (?,?,?,'codex','full-access','default',?,?,?,'codex')""",
                (t, p, t, thread["createdAt"], thread["updatedAt"], json.dumps(thread)))
            run = dict(id=f"run-{i}", threadId=t, ordinal=1, providerInstanceId="codex",
                       modelSelection=thread["modelSelection"], providerThreadId=None,
                       userMessageId=f"{t}-00000", rootNodeId=None, activeAttemptId=None,
                       requestedAt=stamp, startedAt=stamp, completedAt=stamp,
                       status="completed", checkpointId=None, contextHandoffId=None)
            db.execute(f"""INSERT INTO {prefix}runs
                (run_id,thread_id,ordinal,provider,provider_instance_id,status,requested_at,completed_at,payload_json)
                VALUES (?,?,1,'codex','codex','completed',?,?,?)""",
                (run["id"], t, stamp, stamp, json.dumps(run)))
            if i >= 6:
                child = dict(id=f"child-{i}", threadId=parent, runId=f"run-{i-6}",
                             parentNodeId=f"node-{i-6}", origin="app_owned", createdBy="agent",
                             driver="codex", providerInstanceId="codex", providerThreadId=None,
                             childThreadId=t, nativeTaskRef=None, prompt="sample", title=t, model=None,
                             completionDelivery=dict(state="delivered", observedByRunId=None),
                             status="completed", result="done", startedAt=stamp, completedAt=stamp, updatedAt=stamp)
                db.execute(f"""INSERT INTO {prefix}subagents
                    (subagent_id,thread_id,run_id,parent_node_id,provider,child_thread_id,origin,status,
                     started_at,completed_at,updated_at,payload_json,driver,provider_instance_id,completion_delivery_state)
                    VALUES (?,?,?,?,'codex',?,'app_owned','completed',?,?,?,?,'codex','codex','delivered')""",
                    (child["id"], parent, child["runId"], child["parentNodeId"], t, stamp, stamp, stamp, json.dumps(child)))
            for n in range(3000 if i == 0 else 8):
                mid = f"{t}-{n:05}"
                when = f"2026-10-27T10:{n // 60:02}:{n % 60:02}.000Z"
                files = [dict(type="file", id=attachment, name="sample.txt", sizeBytes=7,
                              mimeType="text/plain")] if not i and not n else []
                text = f"Example {n}"
                shared = dict(threadId=t, runId=run["id"] if not n else None, nodeId=None, createdBy="user",
                              creationSource="server", text=text, attachments=files, updatedAt=when)
                message = dict(shared, id=mid, role="user", streaming=False, createdAt=when)
                item = dict(shared, id="item-" + mid, ordinal=n+1, type="user_message",
                            status="completed", title=None, startedAt=when, completedAt=when,
                            providerThreadId=None, providerTurnId=None, parentItemId=None,
                            nativeItemRef=None, messageId=mid, inputIntent="turn_start")
                db.execute(f"""INSERT INTO {prefix}messages
                    (message_id,thread_id,run_id,role,streaming,created_at,updated_at,payload_json,search_text)
                    VALUES (?,?,?,'user',0,?,?,?,?)""", (mid, t, shared['runId'], when, when, json.dumps(message), text))
                db.execute(f"""INSERT INTO {prefix}turn_items
                    (turn_item_id,thread_id,run_id,ordinal,type,status,updated_at,payload_json)
                    VALUES (?,?,?,?,'user_message','completed',?,?)""",
                    (item["id"], t, shared["runId"], n+1, when, json.dumps(item)))


def snapshot(path, expected):
    with database(path) as db:
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        schema = db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0]
        assert schema == expected, (schema, expected)
        fields = ["group", "pinnedAt", "pinOrderKey", "settledOverride", "settledAt",
                  "snoozedUntil", "snoozedAt", "lineage", "delegatedFrom"]
        threads = [(t, p, [json.loads(data).get(k) for k in fields]) for t, p, data in
                   db.execute(f"SELECT thread_id,project_id,payload_json FROM {prefix}threads ORDER BY thread_id")]
        assert [row[0] for row in sorted(threads, key=lambda x: x[2][2] or "z")[:3]] == ["thread-1", "thread-2", "thread-0"]
        queries = {
            "projects": "SELECT project_id,title,workspace_root FROM projection_projects ORDER BY project_id",
            "messages": f"SELECT thread_id,message_id,role,payload_json FROM {prefix}messages ORDER BY thread_id,created_at,message_id",
            "items": f"SELECT thread_id,ordinal,turn_item_id,payload_json FROM {prefix}turn_items ORDER BY thread_id,ordinal,turn_item_id",
            "children": f"SELECT subagent_id,thread_id,child_thread_id,status,completion_delivery_state,payload_json FROM {prefix}subagents ORDER BY subagent_id",
            "runs": f"SELECT thread_id,run_id,ordinal,status,payload_json FROM {prefix}runs ORDER BY thread_id,ordinal",
            "tasks": """SELECT task_id,title,prompt,enabled,schedule_json,project_id,thread_id,
                workspace_strategy_json,model_selection_json,runtime_mode,interaction_mode,thread_mode,
                next_run_at,last_run_at,last_run_status,run_count FROM scheduled_tasks ORDER BY task_id""",
        }
        state = {key: db.execute(sql).fetchall() for key, sql in queries.items()}
        columns = {row[1] for row in db.execute("PRAGMA table_info(scheduled_tasks)")}
        assert ("gate_script" in columns) == (expected >= 135)
        assert ("send_mode" in columns) == (expected >= 144)
        if expected >= 144:
            overrides = db.execute("""SELECT task_id, gate_script, send_mode FROM scheduled_tasks
                WHERE gate_script IS NOT NULL OR send_mode != 'queue' ORDER BY task_id""").fetchall()
            if overrides:
                state["overrides"] = overrides
        state.update(threads=threads, attachment=(path.parent / "attachments" / (attachment + ".txt")).read_bytes())
        print("Verified", schema, {k: len(v) for k, v in state.items()}, flush=True)
        return state


def compare(path, expected, state):
    observed = snapshot(path, expected)
    for name in state:
        assert observed[name] == state[name], name


def info(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())


def check_drain(path):
    query = f"""SELECT subagent_id FROM {prefix}subagents
        WHERE origin='app_owned' AND (status NOT IN ('completed','failed','cancelled','interrupted')
        OR coalesce(completion_delivery_state,'') NOT IN ('acknowledged','delivered','disposed'))"""
    with database(path) as db:
        assert not db.execute(query).fetchall()
        for state in ("pending", "claimed", None):
            db.execute(f"""UPDATE {prefix}subagents SET completion_delivery_state=?
                WHERE subagent_id='child-6' AND status='completed'""", (state,))
            assert db.execute(query).fetchall() == [("child-6",)]
        db.rollback()
        assert not db.execute(query).fetchall()
        print("Drain check caught completed children with pending, claimed or missing delivery")


def seed_history(home, directory):
    profile = home / "sample"
    sessions = profile / "sessions"
    sessions.mkdir(parents=True)
    settings = directory / "settings.json"
    config = json.loads(settings.read_text()) if settings.exists() else {}
    config["providerInstances"] = {"codex": dict(driver="codex", enabled=True,
        usageAccess="allowed", config=dict(homePath=str(profile)))}
    settings.write_text(json.dumps(config))
    when = int(time.time() * 1000)
    missing = str(sessions / "removed.jsonl")
    row = [when, 0, 0, 17, 0, 0, 5, 0, None, None, 0, None]
    entry = dict(s=123, m=when, p="codex", r=[row], t=[], mr=0, o=0, gl=0, gh=0, cs=None)
    legacy = dict(version=18, models=["gpt-5"], sessions=["removed"], files={missing: entry})
    (directory / "usage-scan-cache-v18.json").write_text(json.dumps(legacy))
    return legacy


def verify_history(directory, expected, version):
    document = json.loads((directory / f"usage-scan-cache-v{version}.json").read_text())
    assert document["version"] == version
    for path, entry in expected["files"].items():
        assert not Path(path).exists()
        actual = document["files"][path]
        assert actual["p"] == "codex" and len(actual["r"]) == 1
        row, = actual["r"]
        original, = entry["r"]
        assert row[0] == original[0] and row[3:] == original[3:]
        assert document["sessions"][row[2]] == expected["sessions"][original[2]]
        assert document["models"][row[1]] == expected["models"][original[1]]
    print("Verified deleted transcript history", version, len(expected["files"]), flush=True)
    return document


def start(app, home, interrupt=False, history=None):
    contents = app / "Contents"
    env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home),
               ELECTRON_RUN_AS_NODE="1", T3CODE_TELEMETRY_ENABLED="false",
               T3CODE_HOME=str(home / ".txcode"))
    args = [contents / "MacOS" / info(app)["CFBundleExecutable"],
            contents / "Resources/app.asar/apps/server/dist/bin.mjs", "serve",
            "--host", "127.0.0.1", "--port", "4556"]
    with (home / "server.log").open("wb") as out:
        process = subprocess.Popen(args, cwd=home, env=env, stdout=out, stderr=out)
        try:
            deadline = time.monotonic() + 90
            if interrupt:
                path = home / ".txcode/userdata/statev2.sqlite"
                with database(path) as db:
                    db.execute("PRAGMA busy_timeout=0")
                    while time.monotonic() < deadline:
                        assert process.poll() is None
                        step = db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0]
                        assert step <= 138, step
                        if step == 138:
                            try:
                                db.execute("BEGIN IMMEDIATE")
                                db.rollback()
                            except sqlite3.OperationalError as error:
                                assert "locked" in str(error)
                                process.kill()
                                assert process.wait(timeout=10) < 0
                                print("Interrupted active writer after migration 138")
                                return
                        time.sleep(0.05)
                    raise TimeoutError("migration 139")
            while time.monotonic() < deadline:
                assert process.poll() is None, process.returncode
                try:
                    with urllib.request.urlopen("http://127.0.0.1:4556/api/auth/session", timeout=10) as response:
                        assert response.status == 200
                        break
                except urllib.error.HTTPError as error:
                    if error.code != 503:
                        raise
                    time.sleep(0.5)
                except urllib.error.URLError:
                    time.sleep(0.5)
            else:
                raise TimeoutError("packaged server")
            if history:
                directory = home / ".txcode/userdata"
                since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400))
                report = subprocess.check_output(
                    [*args[:2], "usage", "tokens", "--since", since],
                    cwd=home, env=env, timeout=60)
                assert json.loads(report)["totalTokens"] == 22 * len(history["files"])
                deadline = time.monotonic() + 30
                while (directory / "usage-scan-cache-v18.json").exists():
                    if time.monotonic() > deadline:
                        raise TimeoutError("usage cache migration")
                    time.sleep(0.25)
                verify_history(directory, history, 22)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=30)


def rehearse(root):
    apps, home, backups, tools, mirror = [root / n for n in ("apps", "home", "backups", "bin", "mirror")]
    data = home / ".txcode/userdata/statev2.sqlite"
    assets = mirror / "download" / tag
    metadata = mirror / "releases/tags"
    for folder in (apps, data.parent, backups, tools, metadata, assets):
        folder.mkdir(parents=True)
    previous = apps / "Tx Code.app"
    subprocess.run(["/bin/cp", "-cR", temp / "previous.app", previous], check=True)
    assert info(previous)["CFBundleShortVersionString"] == base
    shutil.copyfile("scripts/fixtures/desktop-launch/statev2.sqlite", data)
    start(previous, home)
    seed(data)
    history = seed_history(home, data.parent) if head >= 178 else None
    pad = int(os.environ.get("PAD_MB") or 0)
    if pad:
        with database(data) as db:
            db.execute("CREATE TABLE padding (x BLOB)")
            db.executemany("INSERT INTO padding VALUES (randomblob(1048576))", [()] * pad)
    baseline = snapshot(data, 133)
    check_drain(data)
    dmg = next((temp / "out").glob("*.dmg"))
    (assets / dmg.name).symlink_to(dmg)
    sums = assets / "SHA256SUMS"
    sums.write_text("0" * 64 + "  " + dmg.name + "\n")
    (metadata / tag).write_text(json.dumps(dict(tag_name=tag, draft=False, prerelease=True,
        published_at=stamp, assets=[dict(name=f.name, size=f.stat().st_size) for f in assets.iterdir()])))
    (root / "ps").touch()
    commands = {"sudo": "exit 99", "osascript": "exit 99", "open": 'test -d "$1"',
                "launchctl": 'test "$1" = list',
                "curl": r'''args=()
for arg in "$@"; do
  args+=("${arg/https:\/\/github.com\/Coriou\/txcode\/releases/$MIRROR}")
done
exec /usr/bin/curl "${args[@]}"'''}
    for name, body in commands.items():
        path = tools / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(mirror))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"
        env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home),
                   PATH=f"{tools}:{os.environ['PATH']}", TXCODE_UPDATE_FIXTURE="1",
                   TXCODE_UPDATE_FIXTURE_ROOT=str(root), TXCODE_UPDATE_APPS=str(apps),
                   TXCODE_UPDATE_BACKUPS=str(backups), TXCODE_UPDATE_PS=str(root / "ps"),
                   TXCODE_UPDATE_API=origin, MIRROR=origin)

        def updater(*args, expected=0, message=""):
            result = subprocess.run(["/bin/bash", "scripts/fork/update-txcode-macos.sh", *args, "--yes"],
                                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True)
            print(result.stdout, flush=True)
            assert result.returncode == expected and message in result.stdout

        updater("update", "--version", tag, expected=5, message="Checksum mismatch")
        compare(data, 133, baseline)
        assert info(previous)["CFBundleShortVersionString"] == base
        shutil.copyfile(temp / "out/SHA256SUMS", sums)
        updater("update", "--version", tag, message="statev2.sqlite: copy read back, SHA-256 identical")
        backup, = [b for b in backups.iterdir() if (b / "complete").exists()]
        assert "clone\tno" in (backup / "manifest").read_text()
        compare(backup / "userdata/statev2.sqlite", 133, baseline)
        if history:
            assert verify_history(backup / "userdata", history, 18) == history
        installed, = apps.glob("*.app")
        assert info(installed)["CFBundleShortVersionString"] == version
        # Hold the transaction open long enough to interrupt the actual writer.
        with database(data) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON effect_sql_migrations
                WHEN NEW.migration_id=139 BEGIN
                  SELECT sum(x) FROM (WITH RECURSIVE seq(x) AS
                  (VALUES(0) UNION ALL SELECT x+1 FROM seq WHERE x<20000000) SELECT x FROM seq);
                END""")
        start(installed, home, interrupt=True)
        compare(data, 138, baseline)
        with database(data) as db:
            db.execute("DROP TRIGGER interrupt")
        start(installed, home, history=history)
        compare(data, head, baseline)
        if history:
            current = verify_history(data.parent, history, 22)
            changes = data.parent / "usage-scan-cache-v22.json.changes"
            if not changes.exists():
                changes.write_text(json.dumps(dict(version=22, baseId=current["baseId"],
                                                   models=[], sessions=[], files={})))
            overlay = changes.read_bytes()
        with database(data) as db:
            db.execute("UPDATE projection_projects SET title='upgrade marker'")
            db.execute("""UPDATE scheduled_tasks SET gate_script='exit 1', send_mode='auto'
                WHERE task_id='schedule-0'""")
        changed = snapshot(data, head)
        assert changed["overrides"] == [("schedule-0", "exit 1", "auto")]
        assert changed != baseline
        updater("rollback", backup.name, expected=6, message="enabled schedule")
        compare(data, head, changed)
        original = data.stat().st_ino
        updater("rollback", backup.name, "--accept-pending")
        restored, = apps.glob("*.app")
        assert info(restored)["CFBundleShortVersionString"] == base
        compare(data, 133, baseline)
        safety, = [b for b in backups.iterdir() if b != backup and (b / "complete").exists()]
        assert (safety / "userdata/statev2.sqlite").stat().st_ino == original, "moved, not copied"
        assert not (safety / "restoring").exists()
        compare(safety / "userdata/statev2.sqlite", head, changed)
        print("Gate and automatic send retained only in safety backup, original enabled schedule restored")
        print("Verified restored profile and rollback safety backup")
        if history:
            assert verify_history(safety / "userdata", history, 22) == current
            assert (safety / "userdata" / changes.name).read_bytes() == overlay
            assert not changes.exists() and not (data.parent / "usage-scan-cache-v22.json").exists()
            assert verify_history(data.parent, history, 18) == history
            start(restored, home)
            compare(data, 133, baseline)
            assert verify_history(data.parent, history, 18) == history
            # A stale v22 would mask usage saved only during the rollback interval.
            first, = history["files"].keys()
            extra = json.loads(json.dumps(history["files"][first]))
            extra["r"][0][2] = 1
            history["sessions"].append("rollback")
            history["files"][str(Path(first).with_name("rollback.jsonl"))] = extra
            (data.parent / "usage-scan-cache-v18.json").write_text(json.dumps(history))
            updater("update", "--version", tag)
            retried, = apps.glob("*.app")
            assert info(retried)["CFBundleShortVersionString"] == version
            start(retried, home, history=history)
            compare(data, head, baseline)
            verify_history(data.parent, history, 22)
            print("Verified both missing transcripts after second update")
        server.shutdown()


with tempfile.TemporaryDirectory(dir="/private/tmp") as root:
    rehearse(Path(root))
