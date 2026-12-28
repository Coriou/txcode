"""Disposable runner only. Neither server receives credentials or a real profile."""
import json, os, sys, hashlib, shutil, sqlite3, subprocess, time, urllib.request, uuid
from contextlib import closing, contextmanager
from pathlib import Path

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode" and os.environ["GITHUB_REF"] == "refs/heads/tx/way-c"
work = Path(os.environ["RUNNER_TEMP"])
repo, old = Path.cwd(), work/"previous"
home, project, other = work/"user", work/"fruit", work/"garden"
data = home/".txcode/userdata"
db = data/"statev2.sqlite"
large="--large" in sys.argv
P = "orchestration_v2_projection_"
settings = data/"settings.json"
data.mkdir(parents=True)
other.mkdir()
subprocess.run(["git","init","-q",project],check=True)
env = dict(HOME=str(home), PATH=f"{work}:{os.environ['PATH']}", LANG="C.UTF-8",
           T3CODE_TELEMETRY_ENABLED="false", T3CODE_DISABLE_AUTO_UPDATE="true")
def command(root,*args):
    return ["node",root/"apps/server/src/bin.ts",*args]
def ask(*args):
    result = subprocess.run(command(old,*args),env=env,cwd=project,capture_output=True,text=True,timeout=65)
    assert not result.returncode, (args[0],result.stderr[-650:])
    return result.stdout.strip()
def wait(f,seconds=2700):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            if f(): return
        except (OSError,ValueError): pass
        time.sleep(.2)
    raise TimeoutError()
@contextmanager
def serve(root,label):
    runtime=data/"server-runtime.json"
    def ready():
        if proc.poll() is not None: raise RuntimeError("exited",proc.returncode)
        state=json.loads(runtime.read_text())
        return state["pid"]==proc.pid and urllib.request.urlopen(state["origin"]+"/api/auth/session",timeout=2).status==200
    print("opening",label)
    with (work/"error").open("w") as log:
        proc=subprocess.Popen(command(root,"serve","--host","127.0.0.1","--port","4557"),cwd=project,
                              env=env,stdout=subprocess.DEVNULL,stderr=log)
        (work/"pid").write_text(str(proc.pid))
        try:
            wait(ready)
            yield
        except Exception:
            for line in (work/"error").read_text().splitlines()[-16:]:
                if not any(k in line.lower() for k in ("secret","token","http","pair","auth","key")): print(line[:200])
            raise
        finally:
            proc.terminate()
            proc.wait(40)

# Give each launch a different synthetic provider thread, reuse it on resume.
fixtures=repo/"apps/server/src/provider/testFixtures"
peer=(fixtures/"codexCollabMockPeer.mjs").read_text().replace("0.0.0","0.166.0")
peer=peer.replace("const { id, method } = message;", """
  const { id, method } = message;
  NodeFS.appendFileSync(process.env.T3_CODEX_COLLAB_SCRIPT+".calls",JSON.stringify([method,message.params?.threadId])+"\\n");
  if (method === "thread/start" || method === "turn/start") {
    Object.assign(script, JSON.parse(NodeFS.readFileSync(process.env.T3_CODEX_COLLAB_SCRIPT,"utf8")));
    turnStartCount = 0;
    if (method === "turn/start") script.rootThreadId = message.params.threadId;
  }
  if (method === "thread/resume") {
    script.rootThreadId = message.params.threadId;
  }
  if (method === "thread/start" || method === "thread/resume") {
    const thread = fixture.responses.threadStart.thread;
    thread.id = thread.sessionId = script.rootThreadId;
  }""")
(work/"peer.mjs").write_text(peer)
(work/"codexMultiAgentWire.json").write_text((fixtures/"codexMultiAgentWire.json").read_text().replace("0.145.0","0.166.0"))
script=work/"script"
calls=work/"script.calls"
starts=work/"starts"
for name in ("codex","claude"):
    binary=work/name
    binary.write_text(f"""#!/bin/sh
echo {name} >> "{starts}"
if [ "{name}" = claude ]; then echo "2.1.200 (Claude Code)"; exit 0; fi
if [ "$1" = --version ]; then echo "codex-cli 0.166.0"; exit 0; fi
export T3_CODEX_COLLAB_SCRIPT="{script}"
exec node "{work}/peer.mjs"
""")
    binary.chmod(0o700)
drivers={k:dict(driver=k,enabled=True,config=dict(enabled=True,binaryPath=str(work/v)))
         for k,v in (("codex","codex"),("claudeAgent","claude"))}
settings.write_text(json.dumps(dict(providerInstances=drivers,worktreeCleanup=dict(mode="off"),continueThreadsAfterServerUpdate=True)))
def prepare(reply,hold=False):
    native,turn=str(uuid.uuid4()),str(uuid.uuid4())
    item=dict(type="agentMessage",id=str(uuid.uuid4()),text=reply,phase="final_answer")
    def event(method,**kw): return dict(method=method,params=dict(threadId=native,turnId=turn,**kw))
    now=int(time.time()*1000)
    notices=[event("item/started",item=dict(item,text=""),startedAtMs=now),
             event("item/agentMessage/delta",itemId=item["id"],delta=reply),
             event("item/completed",item=item,completedAtMs=now+1)]
    script.write_text(json.dumps(dict(rootThreadId=native,turnIds=[turn],notifications=[] if hold else notices,holdTurnOpen=hold)))
prepare("start")
ids={}
with serve(old,"seed"):
    token=ask("auth","session","issue","--token-only","--label","invented").splitlines()[-1]
    ask("project","add",project,"--track",other)
    for name in ("pinned","child","archive","interrupted","retry","active"):
        hold=name=="active"
        prepare("answer "+name,hold)
        result=json.loads(ask("thread","start",project,name,"--provider","codex","--model","gpt-5.4","--title",name,
                              "--json",*(() if hold else ("--wait",))))
        print(name,result.get("status"))
        ids[name]=result["threadId"]
        if hold:
            origin=json.loads((data/"server-runtime.json").read_text())["origin"]
            with closing(sqlite3.connect(db)) as c:
                pid,=c.execute("select project_id from projection_projects where workspace_root=?",(str(project),)).fetchone()
            edits=[dict(tag="orchestration.dispatchCommand",payload=dict(type="thread."+action,threadId=ids[name],
                   commandId=str(uuid.uuid4()))) for action,name in [("pin","pinned"),("settle","child"),("archive","archive")]]
            for key,thread in [("off","child"),("once","pinned"),("interval","interrupted"),("fixed","retry"),("overdue","retry")]:
                schedule=dict(type="interval",everyMs=14400000 if large else 3600000)
                if key=="fixed": schedule=dict(type="fixed_time",timeOfDay=time.strftime("%H:%M",time.gmtime(time.time()+(13800 if large else 3000))))
                if key in ("once","overdue"): schedule=dict(type="once",runAt=time.strftime("%Y-%m-%dT%H:%M:%S.000Z",time.gmtime(time.time()+(18000 if large else 7200))))
                edits.append(dict(tag="scheduledTasks.upsert",payload=dict(id=key,title=key,prompt="inspect "+key,
                    enabled=key!="off",schedule=schedule,projectId=pid,threadId=ids[thread],threadMode="continue",
                    workspaceStrategy=dict(type="root"),modelSelection=dict(instanceId="codex",model="gpt-5.4"),
                    runtimeMode="full-access",interactionMode="default")))
            results=json.loads(subprocess.run(["node",repo/"tx/check/rpc.mjs",origin],env=env,capture_output=True,text=True,
                input=json.dumps(dict(token=token,calls=edits)),timeout=60,check=True).stdout)
            print("mutations",[r["_tag"] for r in results])
            assert all(r["_tag"]=="Success" for r in results),[i for i,r in enumerate(results) if r["_tag"]!="Success"]
            wait(lambda: calls.read_text().count('"turn/start"')>=len(ids))
            print("send",json.loads(ask("thread","send",ids[name],"later","--json"))["delivery"])
            with closing(sqlite3.connect(db)) as c,closing(sqlite3.connect(work/"busy")) as busy:
                c.backup(busy)
                print("live",list(busy.execute(f"select status,count(*) from {P}runs group by status")))

with closing(sqlite3.connect(db)) as c:
    for t in ("runs","provider_threads","provider_sessions","messages","checkpoints","threads"):
        rows=list(c.execute(f"select payload_json from {P}{t}"))
        print(t,len(rows),list(json.loads(rows[0][0])) if rows else [])
    print(list(c.execute(f"select status,count(*) from {P}runs group by status")))
    print(list(c.execute("select effect_type,status,count(*) from orchestration_v2_effect_outbox group by 1,2")))

# Keep a running turn even when orderly shutdown reconciles it.
with closing(sqlite3.connect(work/"busy")) as busy,closing(sqlite3.connect(db)) as c:
    busy.backup(c)
def stamp(delta):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z",time.gmtime(time.time()+delta))

# Controlled offline states on genuine CLI-written threads.
past,due,later=stamp(-7200),stamp(-900),stamp(7200)
attachment=f"{ids['pinned'].replace(':','-')}-{uuid.uuid4()}-txt"
asset=data/"attachments"/(attachment+".txt")
asset.parent.mkdir(exist_ok=True)
asset.write_bytes(b"sample")
att=dict(type="file",id=attachment,mimeType="text/plain",name="sample.txt",sizeBytes=6)
with closing(sqlite3.connect(db)) as c,c:
    q=c.execute
    q(f"""update {P}threads set payload_json=json_set(payload_json,'$.lineage',json(?)) where thread_id=?""",
        (json.dumps(dict(relationshipToParent="subagent",parentThreadId=ids["pinned"],rootThreadId=ids["pinned"])),ids["child"]))
    for table in ("messages","turn_items"):
        where="role='user'" if table=="messages" else "type='user_message'"
        q(f"update {P}{table} set payload_json=json_set(payload_json,'$.attachments',json(?)) where thread_id=? and {where}",
          (json.dumps([att]),ids["pinned"]))
    for table in ("runs","run_attempts","provider_turns"):
        q(f"update {P}{table} set status='interrupted',payload_json=json_set(payload_json,'$.status','interrupted') where thread_id=?",
          (ids["interrupted"],))
    sid=str(uuid.uuid4())
    tid=ids["archive"]
    q(f"""insert into {P}provider_sessions(provider_session_id,thread_id,provider,status,updated_at,payload_json,driver,provider_instance_id)
        select ?,?,'claudeAgent','stopped',updated_at,json_set(payload_json,'$.driver','claudeAgent','$.providerInstanceId','claudeAgent',
        '$.status','stopped','$.id',?),'claudeAgent','claudeAgent' from {P}provider_sessions limit 1""",(sid,tid,sid))
    q(f"delete from {P}provider_session_bindings where thread_id=?",(tid,))
    q(f"insert into {P}provider_session_bindings values (?,?)",(sid,tid))
    q(f"""update {P}provider_threads set driver='claudeAgent',provider='claudeAgent',provider_instance_id='claudeAgent',
        provider_session_id=?,payload_json=json_set(replace(payload_json,'"codex"','"claudeAgent"'),'$.providerSessionId',?)
        where thread_id=?""",(sid,sid,tid))
    q("""update orchestration_v2_effect_outbox set status='pending',completed_at=null,last_error='fixture retry',
          available_at=?,lease_owner=null,lease_expires_at=null where effect_id=(select effect_id from
          orchestration_v2_effect_outbox where thread_id=? order by created_at desc limit 1)""",(later,ids["retry"]))
    assert q("select changes()").fetchone()==(1,)
    q("""update scheduled_tasks set created_at=?,updated_at=?,next_run_at=?,schedule_json=json_set(schedule_json,'$.runAt',?)
        where task_id='overdue'""",(past,past,due,due))
    q("""update scheduled_tasks set created_at=?,updated_at=?,last_run_at=?,last_run_status='succeeded',run_count=1,next_run_at=?
        where task_id='interval'""",(past,stamp(-600),stamp(-600),stamp(13800 if large else 3000)))
    q("""update scheduled_tasks set created_at=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ',next_run_at,'-1 day'),
        last_run_at=strftime('%Y-%m-%dT%H:%M:%fZ',next_run_at,'-1 day'),last_run_status='succeeded',run_count=1
        where task_id='fixed'""",(stamp(-90000),))
    assert q("select count(*) from scheduled_tasks").fetchone()==(5,)
    print("history",q("select max(migration_id) from effect_sql_migrations").fetchone())

if large:
    sys.path.insert(0,str(Path(__file__).parent))
    from volume import expand
    expand(db,P,pid,past)

def snapshot():
    with closing(sqlite3.connect(db)) as c:
        q=c.execute
        if large: q("pragma cache_size=-2097152")
        assert list(q("pragma integrity_check"))==[("ok",)] and not list(q("pragma foreign_key_check"))
        def rows(table,cols):
            return {k:rest for k,*rest in q(f"select {cols} from {table} where {cols.split(',')[0]} not glob 'bulk-*'")}
        def payloads(table,key,fields):
            return {k:[json.loads(p).get(f) for f in fields.split()] for k,p in q(f"select {key},payload_json from {P}{table} where {key} not glob 'bulk-*'")}
        summary={}
        if large:
            for table,field in (("threads","thread_id"),("messages","message_id"),("runs","run_id"),("provider_threads","provider_thread_id"),
                                ("provider_sessions","provider_session_id"),("checkpoints","checkpoint_id")):
                digest=hashlib.sha256()
                count=0
                for item,body in q(f"select {field},payload_json from {P}{table} where {field} glob 'bulk-*' order by rowid"):
                    digest.update((item+body).encode())
                    count+=1
                summary[table]=[count,digest.hexdigest()]
            for table in (P+"turn_items",P+"nodes","orchestration_events","orchestration_command_receipts"):
                summary[table]=q(f"select count(*) from {table} where "+("thread_id" if table.startswith(P) else "stream_id" if table=="orchestration_events" else "aggregate_id")+" glob 'bulk-*'").fetchone()
            print("volume",[(k,v[0]) for k,v in summary.items()])
        return dict(bulk=summary,threads=payloads("threads","thread_id","id title projectId lineage pinnedAt archivedAt settledAt modelSelection"),
            messages=payloads("messages","message_id","threadId role text attachments"),
            sessions=payloads("provider_sessions","provider_session_id","id driver providerInstanceId"),
            native=payloads("provider_threads","provider_thread_id","nativeThreadRef providerSessionId"),
            checkpoints=rows(P+"checkpoints","checkpoint_id,thread_id,scope_id,node_id"),
            tasks=rows("scheduled_tasks","task_id,enabled,next_run_at,last_run_status,run_count,thread_id,schedule_json"),
            projects=rows("projection_projects","project_id,title,workspace_root,tracked_folders_json"),
            settings=json.loads(settings.read_text()),attachment={asset.name:asset.read_bytes()},
            runs=rows(P+"runs","run_id,thread_id,status"),
            retry=rows("orchestration_v2_effect_outbox","effect_id,status,available_at,last_error"))

import threading, resource
from collections import Counter
scratch=work/"scratch"
scratch.mkdir()
env.update(TMPDIR=str(scratch),SQLITE_TMPDIR=str(scratch))
def size(path):
    try: return path.stat().st_size
    except FileNotFoundError: return 0
@contextmanager
def meter(label):
    stop=threading.Event()
    available=shutil.disk_usage(work).free
    peak=[0]*7
    def sample():
        while not stop.is_set():
            sizes=[size(db),size(Path(str(db)+"-wal")),sum(size(p) for p in scratch.glob("*")),
                   available-shutil.disk_usage(work).free,0,0,0]
            if label.startswith("restore") or (work/"pid").exists():
                try:
                    pid=str(os.getpid()) if label.startswith("restore") else (work/"pid").read_text()
                    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                        if line.startswith("VmRSS:" if label.startswith("restore") else "VmHWM:"): sizes[4]=int(line.split()[1])*1024
                    io=dict(line.split(":") for line in Path(f"/proc/{pid}/io").read_text().splitlines())
                    sizes[5:]=[int(io["read_bytes"]),int(io["write_bytes"])]
                    if large:
                        for fd in Path(f"/proc/{pid}/fd").iterdir():
                            if "(deleted)" in os.readlink(fd) and fd.is_file(): sizes[2]+=size(fd)
                except OSError: pass
            peak[:]=map(max,peak,sizes)
            stop.wait(.02)
    thread=threading.Thread(target=sample)
    thread.start()
    start=time.monotonic()
    try: yield start
    finally:
        stop.set()
        thread.join()
        print(label,"elapsed",round(time.monotonic()-start,3),"peaks db wal temp fs_delta rss read write",peak)
baseline=snapshot()
with closing(sqlite3.connect(db)) as c:
    owners=dict(c.execute(f"select provider_thread_id,thread_id from {P}provider_threads"))
print("initial",Counter(s for t,s in baseline["runs"].values()),"providers",Counter(r[1] for r in baseline["sessions"].values()))
saved=work/"saved"
def cold():
    with db.open("rb") as f:
        os.fsync(f.fileno())
        os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_DONTNEED)
def recover():
    shutil.copytree(saved,data)
    cold()
if large:
    print("available before copies",shutil.disk_usage(work).free)
    data.rename(saved)
    recover()
else:
    shutil.copytree(data,saved)
prepare("restarted",True)
def trial(root,label):
    calls.write_text("")
    starts.write_text("")
    with meter(label) as start:
        with serve(root,label):
            print("ready",round(time.monotonic()-start,3))
            time.sleep(14)
    now=snapshot()
    assert now["bulk"]==baseline["bulk"]
    for field in ("threads","projects","attachment","sessions","native","checkpoints","messages"):
        assert all(now[field].get(k)==v for k,v in baseline[field].items()), field
    with closing(sqlite3.connect(db)) as c:
        print("failed tasks",list(c.execute("select task_id,substr(last_run_error,1,160) from scheduled_tasks where last_run_status='failed'")))
        print("integrity ok, migration",c.execute("select max(migration_id) from effect_sql_migrations").fetchone()[0])
    names={v:k for k,v in ids.items()}
    native={v[0]["nativeId"]:names.get(owners.get(k),"?") for k,v in baseline["native"].items() if v[0]}
    print("binaries",dict(Counter(starts.read_text().split())))
    requests=[json.loads(line) for line in calls.read_text().splitlines()]
    print("methods",dict(Counter(m for m,t in requests)))
    print("starts",[(m,native.get(t,"other")) for m,t in requests if m in ("thread/resume","thread/start","turn/start")])
    for key,rows in baseline.items():
        new=now[key]
        changed=[k for k in rows if k in new and rows[k]!=new[k]]
        print(key,"before after missing changed",len(rows),len(new),len(rows.keys()-new.keys()),len(changed))
        if key in ("threads","settings","messages","native","sessions"):
            for k in changed: print("changed",names.get(k,"item"),key,[i for i,(a,b) in enumerate(zip(rows[k],new[k])) if a!=b] if isinstance(rows[k],list) else "value")
    print("setting keys",sorted(now["settings"]),"continuation",now["settings"].get("continueThreadsAfterServerUpdate",True))
    print("runs",[(names.get(t,"new"),s) for t,s in now["runs"].values()])
    print("retry state",[now["retry"].get(k) for k,v in baseline["retry"].items() if v[2]=="fixture retry"])
    print("tasks",[(k,v[:4]) for k,v in now["tasks"].items()])
    if label=="update":
        with closing(sqlite3.connect(db)) as c:
            assert c.execute("select max(migration_id) from effect_sql_migrations").fetchone()==(185,)
    if label=="update" and control: print("same settings",now["settings"]==control["settings"])
    for key in ("once","interval","fixed","off"):
        assert now["tasks"][key]==baseline["tasks"][key],key
    return now
def restore():
    with meter("replace"):
        if large: data.rename(work/"control")
        else: shutil.rmtree(data)
        recover()
    assert snapshot()==baseline
    cold()
print("initial settings",sorted(baseline["settings"]))
print("before",[(k,v[:4]) for k,v in baseline["tasks"].items()])
if not large or shutil.disk_usage(work).free>=2*size(db)+5_000_000_000:
    control=trial(old,"control")
    restore()
else:
    control=None
updated=trial(repo,"update")

# Compare a clean return first. Try the wrong file last, in isolation.
converted=work/"converted"
data.rename(converted)
with meter("restore clean"):
    print("restore process peak KiB before",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    recover()
    print("restore process peak KiB after",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
assert baseline==snapshot()
cold()
back=trial(old,"restored")
if control: print("same recovery",[(k,back[k]==control[k]) for k in ("threads","settings","projects","attachment","tasks","checkpoints")])
if large: sys.exit(0)
data.rename(work/"returned")
converted.rename(data)
try:
    wrong=trial(old,"wrong file")
except Exception as error:
    print("wrong file",type(error).__name__)
