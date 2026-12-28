"""Real server, disposable homes. Never print server output or connection details."""
from contextlib import closing
from datetime import datetime, timezone, timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tempfile

sys.path.insert(0, str(Path(__file__).parent))
from boundary import check, digest, refuse, tool

check(os.environ["RUNNER_ENVIRONMENT"] == "github-hosted")
check(os.environ["GITHUB_REF"] == "refs/heads/tx/copy-tool")
root = Path(os.environ["RUNNER_TEMP"]).resolve()
repo = Path(os.environ["GITHUB_WORKSPACE"])
server = repo / "apps/server"
project = root / "example"
tree = project / "work"
project.mkdir()
src, dst, control = [root / n for n in ("original", "exported", "control")]
P, DB = tool.P, tool.DB
now = datetime.now(timezone.utc)
iso = lambda dt: dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
stamp, old, future = [iso(now + delta) for delta in (timedelta(), timedelta(days=-20), timedelta(seconds=12))]
model = dict(instanceId="codex", model="gpt-5.4")
provider = dict(driver="codex", providerInstanceId="codex")
meta = dict(createdBy="user", creationSource="web", createdAt=old, updatedAt=stamp)
caps = json.loads(subprocess.check_output(["node", "--input-type=module", "-e",
    'import {CodexProviderCapabilities as c} from "./src/orchestration-v2/Adapters/CodexAdapterSupport.ts"; console.log(JSON.stringify(c))'], cwd=server))


def seed():
    state = src / "userdata"
    assets = state / "attachments"
    assets.mkdir(parents=True)
    (assets / "sample.txt").write_bytes(b"fixture")
    (assets / "retired.txt").write_bytes(b"excluded")
    (state / "server-owner.sqlite").touch()
    (state / "environment-id").write_text("01234567-1234-4321-8123-123456789abc")
    shutil.copyfile(root / "empty.sqlite", state / DB)
    with closing(sqlite3.connect(state / DB)) as db, db:
        q = db.execute

        def add(table, **fields):
            q(f"INSERT INTO {table}({','.join(fields)}) VALUES({','.join('?'*len(fields))})",
              [json.dumps(x) if isinstance(x, (dict,list)) else x for x in fields.values()])

        script = dict(id="mark", name="mark", icon="play", command=f"touch {root}/settled",
                      runOnWorktreeCreate=False, runOnSettle=True)
        add("projection_projects", project_id="p", title="Example", workspace_root=str(project),
            scripts_json=[script], auto_pull=1, created_at=old, updated_at=stamp)
        for tid in ("main", "child", "recover", "queue"):
            child = tid == "child"
            parent = "main" if child else None
            settled = tid in ("main", "child")
            payload = dict(**meta, id=tid, projectId="p", title=tid, modelSelection=model,
                runtimeMode="full-access", interactionMode="default", providerInstanceId="codex",
                branch=None, worktreePath=str(tree) if tid=="main" else None,
                activeProviderThreadId="native" if tid=="recover" else None,
                lineage=dict(parentThreadId=parent, rootThreadId=parent or tid,
                             relationshipToParent="subagent" if child else None),
                forkedFrom=None, archivedAt=None, deletedAt=None, settledAt=old if settled else None,
                settledOverride="settled" if settled else None)
            add(P+"threads", thread_id=tid, project_id="p", title=tid, default_provider="codex",
                runtime_mode="full-access", interaction_mode="default", provider_instance_id="codex",
                created_at=old, updated_at=stamp, payload_json=payload,
                active_provider_thread_id=payload["activeProviderThreadId"])
            run = "run-"+tid if not settled else None
            asset = "retired" if child else "sample"
            msg = dict(**meta, threadId=tid, id="msg-"+tid, runId=run, nodeId=None, role="user",
                       text="hello "+tid, streaming=False, attachments=[dict(type="file",id=asset,
                       name=asset+".txt",mimeType="text/plain",sizeBytes=7)] if settled else [])
            add(P+"messages", message_id=msg["id"], thread_id=tid, run_id=run, role="user",
                streaming=0, created_at=old, updated_at=stamp, payload_json=msg)
            if settled:
                item = dict(id="item-"+tid,threadId=tid,runId=None,nodeId=None,providerThreadId=None,
                    providerTurnId=None,nativeItemRef=None,parentItemId=None,ordinal=1,status="completed",
                    title=None,startedAt=old,completedAt=stamp,updatedAt=stamp,createdBy="user",
                    creationSource="web",type="user_message",messageId=msg["id"],inputIntent="turn_start",
                    text=msg["text"],attachments=msg["attachments"])
                add(P+"turn_items",turn_item_id=item["id"],thread_id=tid,ordinal=1,type="user_message",
                    status="completed",updated_at=stamp,payload_json=item)
                q("INSERT INTO orchestration_v2_turn_item_positions VALUES (?,?,1)",(tid,item["id"]))
            if run:
                live = tid == "recover"
                record = dict(id=run, threadId=tid, ordinal=1, providerInstanceId="codex",
                    modelSelection=model, providerThreadId="native" if live else "pending",
                    userMessageId=msg["id"], rootNodeId="node" if live else "next", activeAttemptId="attempt" if live else "next-attempt",
                    status="running" if live else "queued", requestedAt=stamp,
                    startedAt=stamp if live else None, completedAt=None, checkpointId=None,
                    contextHandoffId=None, queuePosition=None if live else 1)
                add(P+"runs", run_id=run, thread_id=tid, ordinal=1, provider="codex",
                    provider_instance_id="codex", provider_thread_id=record["providerThreadId"],
                    status=record["status"], requested_at=stamp, payload_json=record)
        add("pending_settle_scripts", thread_id="main", settled_at=old)
        session = dict(**provider, id="session", status="ready", cwd=str(project), model=model["model"],
                       capabilities=caps, createdAt=stamp, updatedAt=stamp, lastError=None)
        for tid in ("recover", "child"):
            add(P+"provider_sessions", provider_session_id=tid+"-session", thread_id=tid, status="ready",
                provider="codex", driver="codex", provider_instance_id="codex", updated_at=stamp,
                payload_json=dict(session, id=tid+"-session"))
        add(P+"provider_session_bindings", provider_session_id="recover-session",thread_id="recover")
        add(P+"provider_threads", provider_thread_id="native",thread_id="recover",status="active",
            provider="codex",driver="codex",provider_instance_id="codex",updated_at=stamp,
            provider_session_id="recover-session",payload_json=dict(**provider,id="native",
            appThreadId="recover",ownerNodeId=None,providerSessionId="recover-session",
            nativeThreadRef=dict(driver="codex",nativeId="sample",strength="strong"),
            nativeConversationHeadRef=None,status="active",firstRunOrdinal=1,lastRunOrdinal=1,
            handoffIds=[],forkedFrom=None,createdAt=stamp,updatedAt=stamp))
        add(P+"provider_threads", provider_thread_id="pending",thread_id="queue",status="not_loaded",
            provider="codex",driver="codex",provider_instance_id="codex",updated_at=stamp,
            payload_json=dict(**provider,id="pending",appThreadId="queue",ownerNodeId=None,
            providerSessionId=None,nativeThreadRef=None,nativeConversationHeadRef=None,
            status="not_loaded",firstRunOrdinal=1,lastRunOrdinal=1,handoffIds=[],forkedFrom=None,
            createdAt=stamp,updatedAt=stamp))
        add(P+"run_attempts", attempt_id="next-attempt", thread_id="queue", run_id="run-queue",
            attempt_ordinal=1, root_node_id="next", provider="codex", provider_instance_id="codex",
            provider_thread_id="pending", status="pending",
            payload_json=dict(id="next-attempt",runId="run-queue",attemptOrdinal=1,rootNodeId="next",
                providerInstanceId="codex",providerThreadId="pending",providerTurnId=None,
                reason="initial",status="pending",startedAt=None,completedAt=None))
        add(P+"nodes",node_id="next",thread_id="queue",run_id="run-queue",root_node_id="next",
            kind="root_turn",status="pending",provider_thread_id="pending",
            payload_json=dict(id="next",threadId="queue",runId="run-queue",parentNodeId=None,
                rootNodeId="next",kind="root_turn",status="pending",countsForRun=True,
                providerThreadId="pending",providerTurnId=None,nativeItemRef=None,runtimeRequestId=None,
                checkpointScopeId=None,startedAt=None,completedAt=None))
        add(P+"run_attempts", attempt_id="attempt", thread_id="recover", run_id="run-recover",
            attempt_ordinal=1, root_node_id="node", provider="codex", provider_instance_id="codex",
            provider_thread_id="native", provider_turn_id="turn", status="running",
            payload_json=dict(id="attempt",runId="run-recover",attemptOrdinal=1,rootNodeId="node",
                providerInstanceId="codex",providerThreadId="native",providerTurnId="turn",
                reason="initial",status="running",startedAt=stamp,completedAt=None))
        add(P+"nodes",node_id="node",thread_id="recover",run_id="run-recover",root_node_id="node",
            kind="root_turn",status="running",provider_thread_id="native",provider_turn_id="turn",
            started_at=stamp,payload_json=dict(id="node",threadId="recover",runId="run-recover",
                parentNodeId=None,rootNodeId="node",kind="root_turn",status="running",countsForRun=True,
                providerThreadId="native",providerTurnId="turn",nativeItemRef=None,runtimeRequestId=None,
                checkpointScopeId=None,startedAt=stamp,completedAt=None))
        add(P+"provider_turns", provider_turn_id="turn",thread_id="recover",provider_thread_id="native",
            node_id="node",run_attempt_id="attempt",ordinal=1,status="running",started_at=stamp,payload_json=dict(id="turn",
            providerThreadId="native",nodeId="node",runAttemptId="attempt",nativeTurnRef=None,ordinal=1,
            status="running",startedAt=stamp,completedAt=None))
        add(P+"subagents", subagent_id="task", thread_id="main", parent_node_id="node",
            provider="codex",driver="codex",provider_instance_id="codex",child_thread_id="child",
            origin="app_owned",status="completed",updated_at=stamp,payload_json=dict(childThreadId="child"))
        for name, due in (("past", old), ("future", future), ("hook", None)):
            schedule = dict(type="once", runAt=due) if due else dict(type="webhook",signature=None)
            add("scheduled_tasks", task_id=name, title=name, prompt="test "+name, enabled=1,
                schedule_json=schedule, project_id="p", workspace_strategy_json=dict(type="root"),
                model_selection_json=model, runtime_mode="full-access", interaction_mode="default",
                created_by="user", creation_source="server",created_at=old, updated_at=stamp,
                last_run_status="never", run_count=0, thread_mode="new_thread",next_run_at=due,
                webhook_token="fixture-token" if not due else None, webhook_secret="fixture-secret" if not due else None)
        add("peer_environment_links",environment_id="peer",secret_name="fixture-name",label="peer",
            urls_json=[peer_url],fenced=1,access="read-only",linked_at=stamp,expires_at=iso(now+timedelta(days=1)))
        add("orchestration_v2_effect_outbox",effect_id="cleanup",command_id="cmd",thread_id="child",
            effect_type="terminal.cleanup",payload_json=dict(type="terminal.cleanup"),status="pending",
            attempt_count=0,available_at=old,created_at=old,updated_at=old)


class Peer(BaseHTTPRequestHandler):
    def do_GET(self):
        (root/"peer-contact").touch()
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


def webhook(home):
    # Exercise the same inbound request and peer listing on both homes.
    conn = HTTPConnection("127.0.0.1",41923,timeout=10)
    try:
        conn.request("POST","/api/hooks/hook/fixture-token",b"{}",{"Content-Type":"application/json"})
        response = conn.getresponse()
        print("local webhook",response.status)
        check(response.status == (202 if home == control else 404))
    finally:
        conn.close()


def list_peers(home, env):
    done = subprocess.run(["node",server/"src/bin.ts","environment","list","--json","--base-dir",home],
                          cwd=root/"sandbox",env=env,capture_output=True,timeout=30)
    check(done.returncode == 0)
    check((root/"peer-contact").exists() == (home == control))
    print("local peer contacted", (root/"peer-contact").exists())


def marks(home):
    with closing(sqlite3.connect(home / "userdata" / DB)) as db:
        q = db.execute
        check(q("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()==(185,))
        seen = set()
        if (root/"settled").exists():
            seen.add("settle")
        if (root/"git-used").exists():
            seen.add("git")
        if (root/"provider").exists():
            seen.add("provider")
        for task, count in q("SELECT task_id,run_count FROM scheduled_tasks"):
            if count:
                seen.add(task)
        if q("SELECT 1 FROM orchestration_v2_effect_outbox WHERE effect_id='cleanup' AND status!='pending'").fetchone():
            seen.add("outbox")
        if q("SELECT 1 FROM orchestration_v2_effect_outbox WHERE effect_id LIKE 'effect:restart-continuation:%'").fetchone():
            seen.add("restart")
        # On restart the server holds queued user messages instead of sending them.
        if q(f"""SELECT 1 FROM {P}runs WHERE thread_id='queue' AND status='queued'
                 AND json_extract(payload_json,'$.queueHeld')=1""").fetchone():
            seen.add("queue-held")
        if q(f"SELECT 1 FROM {P}runs WHERE thread_id='queue' AND status NOT IN ('cancelled','queued')").fetchone():
            seen.add("queue-started")
        if q(f"SELECT 1 FROM {P}runs WHERE run_id NOT IN ('run-queue','run-recover')").fetchone():
            seen.add("new-run")
        if home == dst:
            check(not q("SELECT 1 FROM orchestration_v2_effect_outbox").fetchone())
            check(q(f"SELECT count(*) FROM {P}runs WHERE status='cancelled'").fetchone()==(2,))
            check(q(f"SELECT count(*) FROM {P}messages").fetchone()==(3,))
            check(q("SELECT count(*) FROM scheduled_tasks WHERE enabled=0").fetchone()==(2,))
        return seen


def launch(home):
    env = dict(HOME=str(root/"sandbox"), PATH=f"{root}/bin:"+os.environ["PATH"],
               SHELL="/bin/bash", TERM="xterm", T3CODE_AUTO_BOOTSTRAP_PROJECT_FROM_CWD="false",
               T3CODE_NO_BROWSER="true", CI="true", LANG="C.UTF-8")
    output = tempfile.TemporaryFile()
    process = subprocess.Popen(["node", server/"src/bin.ts", "serve","--base-dir", home,
                                "--port","41923","--host","127.0.0.1","--no-browser"],
        cwd=root/"sandbox", env=env, start_new_session=True, stdout=output,
        stderr=subprocess.STDOUT)
    try:
        for i in range(90):
            if process.poll() is not None:
                break
            if (home/"userdata/server-runtime.json").exists():
                webhook(home)
                if home == dst:
                    read = subprocess.run(["node",server/"src/bin.ts","thread","show","main","--json",
                                           "--base-dir",home],cwd=root/"sandbox",env=env,
                                          capture_output=True,timeout=30)
                    check(read.returncode == 0 and b"hello main" in read.stdout)
                    print("settled message read through server CLI")
                time.sleep(22)
                break
            time.sleep(1)
        else:
            raise RuntimeError("server did not become ready")
        check(process.poll() is None)
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=20)
            output.seek(0)
            log = output.read()
            output.close()
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
        for label in (b"ERR_MODULE_NOT_FOUND",b"Error",b"no such",b"Invalid",b"Failed",
                      b"undecodable",b"SQLITE",b"Unknown",b"Cannot",b"Usage:",b"settle script",b"running a settle",b"terminal",
                      b"pty",b"recovery",b"restart-continuation",b"queue",b"schema",b"decode",
                      b"invalid",b"ENOENT",b"permission",b"ProjectScript",b"spawn",b"shell",
                      b"settle failed",b"Workspace",b"SQL error",b"not found",b"Unsupported"):
            if label in log:
                print("diagnostic",label,log.count(label))


    list_peers(home, env)


def negative():
    for sql, reason in [
        ("CREATE TABLE extra(id)", "structure"),
        ("ALTER TABLE scheduled_tasks ADD COLUMN extra TEXT", "structure"),
        ("UPDATE effect_sql_migrations SET migration_id=900 WHERE migration_id=133", "migration"),
        (f"UPDATE {P}messages SET payload_json=json_set(payload_json,'$.attachments[0].id','missing') WHERE thread_id='main'", "attachment"),
    ]:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            bad = Path(tmp)/"source"
            shutil.copytree(src, bad)
            with closing(sqlite3.connect(bad/"userdata"/DB)) as db, db:
                db.execute(sql)
            refuse(bad, Path(tmp)/"new", reason, tool.build)
            check(not (Path(tmp)/"new").exists())
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.execute("ATTACH ? AS src", ((src/"userdata"/DB).as_uri()+"?mode=ro&immutable=1",))
        tool.contract(db.execute)
        db.execute("CREATE TRIGGER mismatch BEFORE INSERT ON projection_projects BEGIN SELECT RAISE(IGNORE); END")
        try:
            tool.transfer(db.execute, "projection_projects", dst, dict(copied={},excluded={}))
        except tool.Refused as error:
            check("Count" in str(error))
        else:
            raise RuntimeError("expected count mismatch")
    print("extra table, extra column, version, missing asset and short insert refused")


def run():
    subprocess.run(["git","init","-q",project],check=True)
    subprocess.run(["git","-C",project,"-c","user.name=Fixture","-c","user.email=test@example.invalid",
                    "commit","-qm","seed","--allow-empty"],check=True)
    subprocess.run(["git","-C",project,"worktree","add","-q","--detach",tree],check=True)
    seed()
    negative()
    (root/"sandbox").mkdir()
    (root/"bin").mkdir()
    for exe, body in (("git",f'case "$PWD $*" in *{project}*) touch {root}/git-used;; esac\nexec /usr/bin/git "$@"'),
                      ("codex",f'case "$*" in *app-server*|*exec*) touch {root}/provider;; esac\nexit 1')):
        wrapper = root/"bin"/exe
        wrapper.write_text("#!/bin/sh\n"+body+"\n")
        wrapper.chmod(0o700)
    shutil.copytree(src,control)
    with closing(sqlite3.connect(control/"userdata"/DB)) as db, db:
        db.execute(f"DELETE FROM {P}subagents")
        db.execute(f"DELETE FROM {P}provider_sessions WHERE thread_id='child'")
    launch(control)
    with closing(sqlite3.connect(control/"userdata"/DB)) as db:
        for table,field in [(P+"runs","status"), ("pending_settle_scripts","1"),
                            ("orchestration_v2_effect_outbox","effect_type,status")]:
            print(table,list(db.execute(f"SELECT {field},count(*) FROM {table} GROUP BY {field}")))
        print("control scripts", db.execute("SELECT json_array_length(scripts_json) FROM projection_projects").fetchall())
    observed = marks(control)
    print("control", sorted(observed))
    for file in ("settled","provider","git-used","peer-contact"):
        (root/file).unlink(missing_ok=True)
    before = digest(src)
    tool.export(src,dst,tool.build)
    check(before==digest(src))
    inventory = json.loads((dst/"inventory.json").read_text())
    check(inventory["removed child links"]==[["main","child"]])
    check(inventory["paused"]["count"]==2 and inventory["omitted webhook"]["count"]==1)
    check((dst/"inventory.json").stat().st_mode & 0o777 == 0o600)
    check([f.name for f in (dst/"userdata/attachments").iterdir()]==["sample.txt"])
    check(b"fixture-secret" not in (dst/"userdata"/DB).read_bytes())
    with closing(sqlite3.connect(dst/"userdata"/DB)) as db:
        for name in (P+"subagents",P+"provider_sessions","peer_environment_links","pending_settle_scripts"):
            check(not db.execute(f"SELECT 1 FROM {name}").fetchone())
        check(not db.execute("SELECT 1 FROM projection_projects WHERE auto_pull OR scripts_json!='[]'").fetchone())
    for i in range(2):
        launch(dst)
        effects = marks(dst)
        print("copy",i,sorted(effects))
        check(not effects and before==digest(src))
    check({"provider","git","hook","settle","past","future","outbox","restart","queue-held"} <= observed)


with HTTPServer(("127.0.0.1",0),Peer) as peer:
    peer_url = f"http://127.0.0.1:{peer.server_port}"
    worker = Thread(target=peer.serve_forever)
    worker.start()
    try:
        run()
    finally:
        peer.shutdown()
        worker.join()
