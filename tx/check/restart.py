"""Disposable runner only. Neither server receives credentials or a real profile."""
import json, os, sys, hashlib, shutil, sqlite3, subprocess, time, urllib.request, uuid
from contextlib import closing, contextmanager
from pathlib import Path

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode" and os.environ["GITHUB_REF"] == "refs/heads/tx/way-c-20261230-checks"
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
