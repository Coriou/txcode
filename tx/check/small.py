"""One disposable fixture only. Never run on an installed profile."""
import os, sys, uuid, gc
from contextlib import closing, contextmanager
from pathlib import Path
assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode" and os.environ["GITHUB_REF"] == "refs/heads/tx/light-small"
exec(Path(__file__).with_name("package.py").read_text().split('say("===== the package")')[0])
assert packaged_manifest(new)["t3codeCommitHash"] == "53cf9e9fe9e8"
base, trial = work / "original", work / "candidate"
dbfile, prefix = Path(".txcode/userdata/statev2.sqlite"), "orchestration_v2_projection_"
source, target = base / dbfile, trial / dbfile
archived = {f"child-{n}" for n in range(36)}
attachment = f"launch-check-thread-{uuid.uuid4()}-txt"
asset = Path("attachments", attachment + ".txt")
peer = repo / "apps/server/src/provider/testFixtures"
native = json.loads((peer / "codexMultiAgentWire.json").read_text())["rootThreadId"]
def extract():
    # Adapted from copySourceSlice. Only omit the fixture's explicitly retired helpers.
    assert not (sidecars := [s for s in ("-wal","-shm","-journal") if os.path.lexists(str(source)+s)]), sidecars
    target.parent.mkdir(parents=True, mode=0o700)
    with closing(sqlite3.connect(target.as_uri(), uri=True)) as db, db:
        q = db.execute
        db.executescript("PRAGMA temp_store=MEMORY; PRAGMA max_page_count=950000;")
        q("ATTACH ? AS src", (source.as_uri() + "?mode=ro&immutable=1",))
        q("BEGIN")
        assert q("SELECT MAX(migration_id) FROM src.effect_sql_migrations").fetchone() == (133,)
        q("CREATE TEMP TABLE retired(id TEXT PRIMARY KEY)")
        db.executemany("INSERT INTO retired VALUES(?)", [(i,) for i in archived])
        assert q(f"""SELECT count(*) FROM src.{prefix}threads WHERE thread_id IN retired
          AND json_extract(payload_json,'$.lineage.relationshipToParent')='subagent'
          AND json_extract(payload_json,'$.settledAt') IS NOT NULL""").fetchone() == (len(archived),)
        tables = {n:k for _,n,k,*_ in q("PRAGMA src.table_list") if not n.startswith("sqlite_")}
        schema = list(q("SELECT type,name,sql FROM src.sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'"))
        for kind,name,sql in sorted(schema, key=lambda row: row[0] != "table"):
            if kind == "table" and tables[name] != "shadow": q(sql)
            elif kind == "index" or name == "orchestration_v2_message_search_insert": q(sql)
        for name in sorted(tables, key=lambda n: n == prefix + "messages"):
            if tables[name] != "table" or name.startswith(("auth_", "peer_", "scheduled_", "workflow_")):
                continue
            if name in ("provider_session_runtime","orchestration_v2_effect_outbox","orchestration_command_receipts"): continue
            where = ""
            if name == "orchestration_events":
                where = "WHERE aggregate_kind <> 'thread' OR stream_id NOT IN retired"
            elif name == prefix + "context_transfers":
                where = "WHERE source_thread_id NOT IN retired AND target_thread_id NOT IN retired"
            elif "thread_id" in {r[1] for r in q(f'PRAGMA src.table_info("{name}")')} and name != prefix + "provider_sessions":
                where = "WHERE thread_id IS NULL OR thread_id NOT IN retired"
            q(f'INSERT INTO main."{name}" SELECT * FROM src."{name}" {where}')
        q("DELETE FROM main.sqlite_sequence")
        q("INSERT INTO main.sqlite_sequence SELECT * FROM src.sqlite_sequence")
        for kind,name,sql in schema:
            if kind in ("trigger","view") and name != "orchestration_v2_message_search_insert": q(sql)
        assert not q("PRAGMA main.foreign_key_check").fetchall()
    shutil.copytree(source.parent / "attachments", target.parent / "attachments")
    shutil.copyfile(source.parent / "settings.json", target.parent / "settings.json")
def fixture():
    sample(source)
    (source.parent / asset).parent.mkdir(exist_ok=True)
    (source.parent / asset).write_bytes(b"sample")
    att = dict(type="file", id=attachment, mimeType="text/plain", name="sample.txt", sizeBytes=6)
    with closing(sqlite3.connect(source)) as db, db:
        for table in (prefix+"messages", prefix+"turn_items", "orchestration_events"):
            db.execute(f"UPDATE {table} SET payload_json=json_set(payload_json,'$.attachments',json(?)) WHERE payload_json LIKE '%launch-check-user%'", (json.dumps([att]),))
        db.execute(f"""INSERT INTO {prefix}turn_items SELECT 'launch-check-other-out',thread_id,NULL,NULL,NULL,NULL,NULL,2,'command_execution','completed',updated_at,
          json_set(payload_json,'$.id','launch-check-other-out','$.type','command_execution','$.ordinal',2,'$.input','list','$.output',?) FROM {prefix}turn_items
          WHERE thread_id='launch-check-other'""", ("sample output "*12000,))
        db.execute("INSERT INTO orchestration_v2_turn_item_positions VALUES ('launch-check-other','launch-check-other-out',2)")
        for child in sorted(archived | {"child-open"}):
            for table,field in [(prefix+"threads","thread_id"),(prefix+"messages","thread_id"),
                                (prefix+"turn_items","thread_id"),("orchestration_v2_turn_item_positions","thread_id"),
                                ("orchestration_events","stream_id")]:
                for row in db.execute(f"SELECT * FROM {table} WHERE {field}='launch-check-other'").fetchall():
                    values = [x.replace("launch-check-other",child) if isinstance(x,str) else x for x in row]
                    if field == "stream_id": values[0] = None
                    for i,x in enumerate(values):
                        if isinstance(x,str) and '"lineage"' in x:
                            p = json.loads(x)
                            p["lineage"] = dict(relationshipToParent="subagent",parentThreadId="launch-check-other",rootThreadId="launch-check-other")
                            values[i] = json.dumps(dict(p,settledAt=p["updatedAt"] if child in archived else None))
                    db.execute(f"INSERT INTO {table} VALUES ({','.join('?'*len(values))})",values)
        db.execute(f"UPDATE {prefix}metadata SET last_sequence=(SELECT max(sequence) FROM orchestration_events)")
    binary = work / "codex"
    binary.write_text(f'#!/bin/sh\nif [ "$1" = --version ]; then echo "codex-cli 0.166.0"; exit; fi\nexport T3_CODEX_COLLAB_SCRIPT="{work}/script"\nexec "{shutil.which("node")}" "{peer}/codexCollabMockPeer.mjs"\n')
    binary.chmod(0o700)
    driver = dict(driver="codex",enabled=True,config=dict(enabled=True,binaryPath=str(binary)))
    settings = dict(providerInstances=dict(codex=driver),worktreeCleanup=dict(mode="off"),continueThreadsAfterServerUpdate=False)
    (source.parent / "settings.json").write_text(json.dumps(settings))
def ask(*args):
    r = cli(app,*args)
    assert r.returncode == 0, (args[0],r.stderr[-450:] if args[0]=="thread" else r.returncode)
    return r.stdout.strip()
@contextmanager
def server(bundle,reply):
    global app, home, user
    app, home, user = (old,base,source.parent) if bundle == old else (new,trial,target.parent)
    os.environ.update(HOME=str(home),T3CODE_HOME=str(user.parent),T3CODE_TELEMETRY_ENABLED="false",T3CODE_DISABLE_AUTO_UPDATE="true")
    say("Running", packaged_manifest(app)["version"], reply)
    turn, now = str(uuid.uuid4()), int(time.time()*1000)
    item = dict(type="agentMessage",id=str(uuid.uuid4()),text=reply,phase="final_answer")
    def event(method,**data): return dict(method=method,params=dict(threadId=native,turnId=turn,**data))
    notices = [event("item/started",item=dict(item,text=""),startedAtMs=now), event("item/agentMessage/delta",itemId=item["id"],delta=reply),
               event("item/completed",item=item,completedAtMs=now+1)]
    (work / "script").write_text(json.dumps(dict(rootThreadId=native,notifications=notices,turnIds=[turn],recordRequests=True)))
    launch = [app/"Contents/MacOS/Tx Code",app/"Contents/Resources/app.asar/apps/server/dist/bin.mjs","serve","--host","127.0.0.1","--port","4557"]
    proc = subprocess.Popen(launch,cwd=home,env=dict(os.environ,ELECTRON_RUN_AS_NODE="1"),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        assert wait(lambda: (state:=json.loads((user/"server-runtime.json").read_text()))["pid"] == proc.pid and
                    state["serverVersion"] == (OLD if app == old else version) and urllib.request.urlopen(state["origin"]+"/api/auth/session",timeout=3).status==200,90), proc.poll()
        assert (user / asset).read_bytes() == b"sample"
        yield
    finally:
        gc.collect()
        proc.terminate()
        proc.wait(40)
def search(word):
    token = ask("auth","session","issue","--token-only","--label","fixture").splitlines()[-1]
    origin = json.loads((user/"server-runtime.json").read_text())["origin"]
    payload = dict(token=token,calls=[dict(tag="orchestration.searchThreads",payload=dict(query=word))])
    answer, = json.loads(run("node",here/"rpc.mjs",origin,input=json.dumps(payload)).stdout)
    assert any(hit["threadId"] == thread and hit["source"] == "assistant" for hit in answer["value"]["matches"]), word
fixture()
must("git","init","-q","/tmp/t3-launch-check-workspace")
with server(old,"first reply apricot"):
    first = ask("thread","start","launch-check-project","apricot","--provider","codex","--model","gpt-5.4","--title","Fruit","--wait","--json")
    thread = json.loads(first)["threadId"]
    assert "first reply" in ask("thread","show",thread,"--json"), first[-500:]
    search("apricot")
    before = threads()
(work/"script.requests").unlink(missing_ok=True)
original = files(base)
extract()
assert original == files(base)
say("Bytes",source.stat().st_size,target.stat().st_size,"threads",len(before[1]))
with server(new,"second reply nectarine"):
    current = threads()
    assert current[0] == 185 and current[1] == {k:v for k,v in before[1].items() if k not in archived}, (current[0],len(current[1]))
    assert current[2] == {k:v for k,v in before[2].items() if not k.startswith("child-") or k.startswith("child-open")}
    search("apricot")
    assert "second reply" in (result:=ask("thread","send",thread,"nectarine","--wait","--json")), result[-500:]
    assert any((e:=json.loads(x))["method"]=="thread/resume" and e["params"]["threadId"]==native for x in (work/"script.requests").read_text().splitlines())
assert original == files(base)
changed = files(trial)
with server(old,"unused"):
    assert threads() == before and "nectarine" not in ask("thread","show",thread,"--json")
    search("apricot")
assert changed == files(trial)
with server(new,"unused"):
    search("nectarine")
    assert "second reply" in ask("thread","show",thread,"--json")
say("Both servers reopened, provider resume and separate search passed", len(current[1]))
