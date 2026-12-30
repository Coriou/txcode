"""Small hosted conversion, using the old CLI, RPC, mock turns and clean shutdown."""
from pathlib import Path
seed=Path(__file__).with_name("restart.py").read_text().split("# Keep a running turn")[0]
exec(seed.replace('hold=name=="active"', 'hold=False').replace('        if hold:', '        if name=="active":')
     .replace('enabled=key!="off"', 'enabled=False').replace("continueThreadsAfterServerUpdate=True","continueThreadsAfterServerUpdate=False")
     .replace('print("send",json.loads(ask("thread","send",ids[name],"later","--json"))["delivery"])','pass'))
def stamp(delta=0):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z",time.gmtime(time.time()+delta))
now,past,later=stamp(),stamp(-200000),stamp(86400)
def compact(x): return json.dumps(x,separators=(',',':'),ensure_ascii=False)
def insert(table,row):
    q(f"insert into {table} ({','.join(row)}) values ({','.join('?'*len(row))})",list(row.values()))
def one(query,*args):
    cur=q(query,args)
    return dict(zip([x[0] for x in cur.description],cur.fetchone()))
def payload(row,**extra): return compact(dict(json.loads(row["payload_json"]),**extra))
def backup(path):
    with closing(sqlite3.connect(path)) as target: c.backup(target)
def rows(table,cols="*",where="1"): return sorted(q(f"select {cols} from {table} where {where}"),key=repr)
def head(): return q("select max(migration_id) from effect_sql_migrations").fetchone()[0]
T,R,I,M=P+"threads",P+"runs",P+"turn_items",P+"messages"
E="orchestration_v2_effect_outbox"
t=ids["pinned"]
dead=ids["archive"]
asset=data/"attachments"/(t.replace(":","-")+"-"+str(uuid.uuid4())+".txt")
asset.parent.mkdir(exist_ok=True)
asset.write_bytes(b"sample")
att=dict(type="file",id=asset.stem,mimeType="text/plain",name="sample.txt",sizeBytes=6)
with closing(sqlite3.connect(db)) as c:
    q=c.execute
    assert head()==133
    q("update scheduled_tasks set enabled=0,next_run_at=null")
    assert len(rows("scheduled_tasks"))==5
    for i,key in enumerate(("off","once","fixed","interval")):
        root=work/f"folder{i}"
        root.mkdir()
        repos=[dict(repositoryPath=str(other),worktreePath=str(root/"garden"),name="garden")]
        q("insert into task_folders values (?,?,?,?,?,?,?,?,?)",(str(root),str(root),pid,str(project),str(work),str(root/"fruit"),1,compact(repos),now))
        q("update scheduled_tasks set workspace_strategy_json=? where task_id=?",
          (compact(dict(type="existing_worktree",worktreePath=str(root/"fruit"))),key))
    insert("workflow_runs",dict(run_id="garden",workflow="fruit",version=1,engine_tag="fruit",idempotency_key="a",title="Fruit",status="completed",started_at=now,updated_at=now,ended_at=now))
    insert("workflow_steps",dict(run_id="garden",name="pear",kind="agent",status="completed",thread_id=t,started_at=now,ended_at=now))
    q(f"update {T} set deleted_at=?,payload_json=json_set(payload_json,'$.deletedAt',?) where thread_id=?",(past,past,dead))
    q("insert into orchestration_v2_legacy_imports(thread_id,source_updated_at,shell_imported_at,transcript_imported_at,imported_message_count) values(?,?,?,?,2)",(t,past,past,past))
    cur=one("select * from orchestration_events where stream_id=? order by sequence desc limit 1",t)
    cur.pop("sequence")
    insert("orchestration_events",dict(cur,event_id="legacy",command_id="legacy",application_event_version=1,stream_version=cur["stream_version"]+1,occurred_at=past))
    q("insert into orchestration_command_receipts values ('legacy','thread',?,?,last_insert_rowid(),'accepted',null,'legacy')",(t,past))
    q("insert or replace into orchestration_v2_projection_metadata values ('event-log-prune-mark',1,(select max(sequence)-1 from orchestration_events),?)",(past,))
    c.commit()
    retired = {
        P + table: set(q(f"select {key} from {P}{table} where thread_id=?", (dead,)))
        for table, key in [("checkpoints", "checkpoint_id"), ("checkpoint_scopes", "scope_id")]
    }
    assert all(retired.values())
    backup(work/"maintenance")
    for name in ("once","interval","fixed"):
        assert not one("select enabled from scheduled_tasks where task_id=?",name)["enabled"]
    # Real turn rows for each model-anchor predicate, with matching message and run identities.
    cases=[("pinned","prompt",1),("child","queued",0),("archive","answer",0),("retry","compact",0),("active","file",1),("interrupted","handoff",1)]
    anchors={}
    for name,kind,flag in cases:
        thread=ids[name]
        r=one(f"select * from {R} where thread_id=? and status='completed'",thread)
        rid=r["run_id"]
        anchors[rid]=flag
        msg=one(f"select * from {M} where run_id=? and role='user'",rid)
        item=one(f"select * from {I} where run_id=? and type='user_message'",rid)
        mid="async-answer:apple" if kind=="answer" else msg["message_id"]
        prompt=" /compact " if kind in ("file","compact","handoff") else kind
        change=dict(text=prompt,attachments=[att] if kind=="file" else [])
        q(f"update {M} set message_id=?,payload_json=? where message_id=?",(mid,payload(msg,id=mid,**change),msg["message_id"]))
        if kind=="queued": change.update(inputIntent="queued_turn",status="pending")
        q(f"update {I} set status=?,payload_json=? where turn_item_id=?",(change.get("status",item["status"]),payload(item,messageId=mid,**change),item["turn_item_id"]))
        if kind=="handoff":
            target=json.loads(r["payload_json"])["providerThreadId"]
            handoff=dict(id="handoff",threadId=thread,targetRunId=rid,fromProviderThreadIds=[],toProviderThreadId=target,
                coveredRunOrdinals={"from":1,"to":1},strategy="manual_context",status="ready",summaryMessageId=None,
                summaryText="garden",createdByProviderInstanceId=None,createdAt=now,updatedAt=now)
            q(f"insert into {P}context_handoffs values(?,?,?,?,?,?,?,?)",("handoff",thread,rid,target,"manual_context","ready",now,compact(handoff)))
        extra=dict(contextHandoffId="handoff") if kind=="handoff" else {}
        q(f"update {R} set payload_json=? where run_id=?",(payload(r,userMessageId=mid,**extra),rid))
    msg=one(f"select * from {M} where thread_id=? and role='assistant'",t)
    item=one(f"select * from {I} where thread_id=? and type='assistant_message'",t)
    def add(i,ordinal,text,stream=False,tool=None):
        mid,key=f"orchard{i}",f"apple{i}"
        if not tool:
            insert(M,dict(msg,message_id=mid,streaming=int(stream),search_text=None if stream else "stale",payload_json=payload(msg,id=mid,text=text,streaming=stream)))
        info=dict(id=key,ordinal=ordinal,messageId=mid,text=text)
        if tool: info=dict(id=key,ordinal=ordinal,type="dynamic_tool",toolName=tool,status="completed",output=text)
        insert(I,dict(item,turn_item_id=key,ordinal=ordinal,type=info.get("type",item["type"]),updated_at=now,inline_work_output=0,payload_json=payload(item,**info)))
        q("insert into orchestration_v2_turn_item_positions values(?,?,?)",(t,key,ordinal))
    for i in range(1000):
        add(i,1000+i,r"[orchard\.pear](file:///fruit) 桃園 café")
    add(1000,2**26-1,r"garden\_pear &#91;seed&#93; `[code](path)` 桃園")
    add(1001,2**26,r"[orchard\.pear](file:///fruit) 桃園",True)
    add(1002,2**26+1,"fruit",tool="t3_widget_set")
    add(1003,2**26+2,"fruit",tool="t3_other")
    add(1004,2**26+4,"Find `before\nold\\_東京\nafter`.")
    q("insert into orchestration_v2_turn_item_positions values(?,?,?)",(t,"removed",2**26+3))
    flags={}
    for k,typ in enumerate(("thread-content.purge","attachment.cleanup","terminal.cleanup","preview.cleanup","scheduled-tasks.cleanup","thread-title.generate","attachment.cleanup","attachment.cleanup")):
        thread=dead if k!=7 else t
        status="running" if k==1 else "succeeded" if k==6 else "pending"
        key=f"effect{k}"
        insert(E,dict(effect_id=key,command_id="delete",thread_id=thread,effect_type=typ,status=status,available_at=later,created_at=now,updated_at=now,payload_json=compact(dict(type=typ,threadId=thread))))
        flags[key]=int(k<5)
    c.commit()
    baseline={}
    for table in (T,R,I,M,E,"scheduled_tasks","task_folders","workflow_steps","workflow_runs","orchestration_v2_turn_item_positions",P+"nodes",P+"context_handoffs",P+"run_attempts",P+"provider_threads",P+"provider_sessions",P+"checkpoints","projection_projects"):
        cols=",".join(x[1] for x in q("pragma table_info("+table+")") if x[1] not in ("search_text","inline_work_output"))
        baseline[table]=(cols,rows(table,cols))
    backup(work/"original")

# Exercise the real migrator. Faults exist only in the throwaway checkout.
driver=repo/"apps/server/migrate-fixture.mjs"
driver.write_text("""
import * as Effect from 'effect/Effect';
import * as Sql from '@t3tools/shared/nodeSqliteClient';
import {runMigrations} from './src/persistence/Migrations.ts';
await Effect.runPromise(runMigrations().pipe(Effect.provide(Sql.layer({filename:process.argv[2]}))));
""")
source=repo/"apps/server/src/persistence/Migrations/163_ThreadMessageCjkSearch.ts"
original=source.read_text()
def migrate(path,fault=None):
    if fault:
        hook='process.kill(process.pid, "SIGKILL");' if fault=="kill" else """
        yield* sql.unsafe("PRAGMA max_page_count=1");
        yield* sql.unsafe("CREATE TABLE fixture_space AS SELECT zeroblob(10000000) AS padding");"""
        source.write_text(original.replace("if (rows.length < pageSize)",hook+"\n    if (rows.length < pageSize)"))
    try:
        p=subprocess.run(["node",driver,path],env=env,capture_output=True,text=True,timeout=60)
    finally:
        if fault: source.write_text(original)
    if fault=="kill" and p.returncode==-9: return
    if fault=="full" and p.returncode and any(x in (p.stderr+p.stdout).lower() for x in ("sqlite_full","disk is full","database or disk is full","errcode: 13")): return
    if fault or p.returncode: raise RuntimeError(fault,p.returncode,p.stderr[-1000:])
def compare():
    assert head()==191 and rows("pragma_integrity_check")==[("ok",)] and not rows("pragma_foreign_key_check")
    for table,(cols,expected) in baseline.items(): assert rows(table,cols)==expected,table
    assert not rows("launch_notices")
    assert rows(M,"search_text,cjk_bigrams","message_id='orchard1004'")==[(None,"東京")]
    for table, suffix, columns in [
        ("messages", "resuming", ["thread_id", "updated_at", "message_id"]),
        ("subagents", "running_native", ["thread_id"]),
        ("provider_threads", "session", ["provider_session_id", "provider_thread_id"]),
        ("subagents", "provider_thread", ["provider_thread_id", "thread_id"]),
        ("subagents", "id_thread", ["subagent_id", "thread_id"]),
    ]:
        assert [x[2] for x in q(f"pragma index_info({P}{table}_{suffix}_idx)")] == columns, suffix
    assert asset.read_bytes()==b"sample"
    assert set(rows("scheduled_tasks","gate_script,send_mode,last_run_queued,created_from_json"))=={(None,"queue",0,None)}
    assert rows("task_folders","base_branch")==[(None,)]*4 and rows("workflow_steps","message_id")==[(None,)]
    assert dict(rows(R,"run_id,model_anchor"))==anchors
    assert dict(rows(E,"effect_id,deleted_thread_cleanup","effect_id glob 'effect[0-7]'"))==flags
    assert dict(rows(I,"turn_item_id,inline_work_output","turn_item_id in ('apple1002','apple1003')"))=={"apple1002":1,"apple1003":0}
    assert rows(M,"search_text,cjk_bigrams","message_id='orchard1001'")==[(None,None)]
    def hits(index,term):
        return {r[0] for r in q(f"select message_id from {M} where rowid in (select rowid from orchestration_v2_message_{index}search(?) )",('"'+term+'"',))}
    def search(active):
        apples={f"orchard{i}" for i in range(1000)} if active else set()
        pears={"orchard1000"} if active else set()
        assert hits("","orchard.pear")==apples and hits("cjk_","桃園")==apples|pears
        assert hits("","garden_pear")==hits("","[seed]")==pears
        assert not hits("","stale")
    search(True)
    for change in ("archived_at='now'","deleted_at='now'","payload_json=json_set(payload_json,'$.handoff.state','departed')"):
        q("savepoint exclusion")
        q(f"update {T} set {change} where thread_id=?",(t,))
        search(False)
        q(f"update {T} set archived_at=null,deleted_at=null,payload_json=json_remove(payload_json,'$.handoff') where thread_id=?",(t,))
        search(True)
        q("rollback to exclusion")
        q("release exclusion")
    def buckets():
        for level,shift in [(1,26),(2,10)]:
            assert rows(P+"turn_item_ordinal_buckets","thread_id,bucket,item_count",f"level={level}")==sorted(q(f"select thread_id,ordinal>>{shift},count(*) from {I} group by 1,2"),key=repr)
    buckets()
    q(f"update {I} set ordinal=134217728 where turn_item_id='apple23'")
    buckets()
    q(f"delete from {I} where turn_item_id='apple23'")
    buckets()
    c.rollback()
for fault in (None,"kill","full"):
    path=work/(fault or "clean")
    shutil.copyfile(work/"original",path)
    if fault:
        migrate(path,fault)
        with closing(sqlite3.connect(path)) as c:
            q=c.execute
            print(fault,"last commit",head())
            assert head()==162 and "cjk_bigrams" not in [r[1] for r in q(f"pragma table_info({M})")]
    migrate(path)
    with closing(sqlite3.connect(path)) as c:
        q=c.execute
        compare()
        print(fault or "clean","history, links, defaults, indexes and trigger transitions passed")

def scan():
    with closing(sqlite3.connect(db)) as c:
        found={}
        for table, in c.execute("select name from sqlite_master where type='table' and name like 'orchestration_%' and name not like '%search%'"):
            keys=[x[1] for x in c.execute(f"pragma table_info({table})") if x[5]]
            if keys: found[table]=set(c.execute(f"select {','.join(keys)} from {table}"))
        messages=dict(c.execute(f"select message_id,payload_json from {M} where thread_id<>?",(dead,)))
        return found,messages
def maintenance(root):
    with closing(sqlite3.connect(work/"maintenance")) as start, closing(sqlite3.connect(db)) as dest: start.backup(dest)
    mark=data/"compacted-at-v2"
    mark.unlink(missing_ok=True)
    before,kept=scan()
    with serve(root,"maintenance"):
        ready,_=scan()
        wait(lambda: mark.exists() and mark.stat().st_size,125)
        after,current=scan()
        assert current==kept and asset.read_bytes()==b"sample"
        with closing(sqlite3.connect(db)) as c:
            assert not c.execute(f"select 1 from {M} where thread_id=?",(dead,)).fetchall()
            assert not c.execute("select 1 from orchestration_events where event_id='legacy'").fetchall()
            assert not c.execute("select 1 from orchestration_command_receipts where command_id='legacy'").fetchall()
        def missing(first,last):
            return {k:v-last[k] for k,v in first.items() if v-last[k]}
        for label,a in [("startup",missing(before,ready)),("pass",missing(ready,after))]:
            print(label,{k:len(v) for k,v in a.items()})
        return missing(before,after)
control=maintenance(old)
updated=maintenance(repo)
assert not control.keys() & retired.keys()
assert updated == {**control, **retired}, {k: len(v) for k,v in updated.items()}
print("133 to 191 passed. Only extra losses were the deleted thread's checkpoint and scope IDs.")
