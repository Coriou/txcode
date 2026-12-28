"""A storage experiment, not an importer. Disposable, synthetic profiles only."""
import base64, gzip, json, os, resource, shutil, sqlite3, subprocess, sys, threading, time
from pathlib import Path
from contextlib import closing

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REF"] == "refs/heads/tx/light-copy"
assert Path.cwd() == Path(os.environ["RUNNER_TEMP"]).resolve()
ddl, migrations = json.loads(gzip.decompress(base64.b64decode(os.environ["DDL"])))
P = "orchestration_v2_projection_"
print("SQLite", sqlite3.sqlite_version, "objects", len(ddl))
G = 10**9
stamp = "2026-05-01T00:00:00.000Z"
old = "2026-04-01T00:00:00.000Z"

def schema(q, rows):
    for kind in ("table","index","trigger","view"):
        for t,n,sql in rows:
            if t == kind: q(sql)

def populate(db, goal):
    q = db.execute
    db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA cache_size=-128000; PRAGMA temp_store=MEMORY;")
    schema(q,ddl)
    db.executemany("INSERT INTO effect_sql_migrations(migration_id,name) VALUES (?,?)",migrations)
    q("CREATE TEMP TABLE work(i INTEGER, id TEXT, tid TEXT, typ TEXT)")
    q("CREATE TEMP TABLE numbers(n INTEGER)")
    q("WITH RECURSIVE seq(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM seq WHERE n<3000) INSERT INTO numbers SELECT n FROM seq")
    size = 0
    for group in range(1000):
        for j in range(10):
            number = 10*group+j
            tid = f"synthetic-conversation-{number:08}"
            parent = f"synthetic-conversation-{10*group:08}"
            relation = "subagent" if j else ("fork" if group%5 == 1 else None)
            archive = old if j == 0 and group%5 == 2 else None
            settled = None if not j or (j == 9 and group%10 == 0) else (stamp if j <= 3 else old)
            lineage = dict(relationshipToParent=relation, parentThreadId=parent if j else
                           ("synthetic-conversation-00000000" if relation else None), rootThreadId=parent)
            payload = json.dumps(dict(id=tid, lineage=lineage, settledAt=settled, archivedAt=archive))
            q(f"""INSERT INTO {P}threads(thread_id,project_id,title,default_provider,runtime_mode,interaction_mode,
              created_at,updated_at,archived_at,payload_json) VALUES (?,'project',?,'codex','full-access','default',?,?,?,?)""",
              (tid,tid,old,stamp,archive,payload))
            if j == 8 and group%20 == 0:
                q("""INSERT INTO scheduled_tasks(task_id,title,prompt,enabled,schedule_json,project_id,thread_id,
                  workspace_strategy_json,model_selection_json,runtime_mode,interaction_mode,created_by,creation_source,
                  created_at,updated_at,last_run_status,run_count,thread_mode)
                  VALUES (?,?,'Inspect',?,'{}','project',?,'{}','{}','full-access','default','user','server',?,?,'never',0,'continue')""",
                  (tid,tid,int(group%40==0),tid,old,stamp))
        if group%20 == 0:
            # Adjust the density, retaining the same population even on smaller disks.
            size = q("PRAGMA page_count").fetchone()[0]*4096
            count = 180 if not group else max(5,min(900,round((goal*.95-size)*group/(1000-group)/size*mean)))
            mean = (mean*group+count*20)/(group+20) if group else count
            if group%100 == 0: print("generation",group,size,count)
        q("DELETE FROM work")
        q(f"""INSERT INTO work SELECT n, thread_id||'-item-'||printf('%06d',n),thread_id,
          CASE WHEN n%5=0 THEN 'assistant_message' ELSE 'command_execution' END
          FROM {P}threads CROSS JOIN numbers WHERE thread_id BETWEEN ? AND ?
          AND n<=CASE WHEN thread_id=? THEN 3 ELSE 1 END * ?""",(parent,tid,parent,count))
        q(f"""INSERT INTO {P}turn_items(turn_item_id,thread_id,node_id,ordinal,type,status,updated_at,payload_json)
          SELECT id,tid,id,i,typ,'completed',?, json_object('threadId',tid,'id',id,'type',typ,'ordinal',i,
          'output',id||printf('%.*c',CASE WHEN i%5=0 THEN 250 ELSE 2250 END,'x')) FROM work""",(stamp,))
        q("INSERT INTO orchestration_v2_turn_item_positions SELECT tid,id,i FROM work")
        q(f"""INSERT INTO {P}nodes(node_id,thread_id,root_node_id,kind,status,payload_json)
          SELECT id,tid,id,'tool','completed',json_object('id',id,'threadId',tid,'text',id||printf('%0850d',i)) FROM work""")
        q("""INSERT INTO orchestration_events(event_id,aggregate_kind,stream_id,stream_version,event_type,
          occurred_at,actor_kind,payload_json,metadata_json,application_event_version)
          SELECT id,'thread',tid,i,'item.completed',?,'system',json_object('threadId',tid,'text',id||printf('%0800d',i)),'{}',2 FROM work""",(stamp,))
        q(f"""INSERT INTO {P}messages(message_id,thread_id,node_id,role,streaming,created_at,updated_at,payload_json)
          SELECT id,tid,id,'assistant',0,?,?,json_object('threadId',tid,'id',id,'text','apricot '||id||printf('%0550d',i),
          'attachments',json('[{{"id":"sample","name":"sample.txt","type":"file"}}]')) FROM work WHERE i%5=0""",(stamp,stamp))
        if group%20==19: db.commit()
    q("CREATE TABLE scratch(x BLOB)")
    for _ in range(round(goal/20/1000000)): q("INSERT INTO scratch VALUES(zeroblob(1000000))")
    db.commit()
    q("DROP TABLE scratch")
    db.commit()
    print("counts",q("SELECT count(*) FROM orchestration_events").fetchone(),
          "free bytes",q("PRAGMA freelist_count").fetchone()[0]*4096)

def copy(src,dst):
    dst.parent.mkdir()
    with closing(sqlite3.connect(dst.as_uri(),uri=True)) as db, db:
        q = db.execute
        db.executescript("PRAGMA temp_store=MEMORY; PRAGMA cache_size=-128000;")
        q("ATTACH ? AS src",(src.as_uri()+"?mode=ro&immutable=1",))
        q("BEGIN")
        assert q("SELECT max(migration_id) FROM src.effect_sql_migrations").fetchone()==(133,)
        q("CREATE TEMP TABLE retired(id TEXT PRIMARY KEY)")
        q(f"""INSERT INTO retired SELECT thread_id FROM src.{P}threads
          WHERE json_extract(payload_json,'$.lineage.relationshipToParent')='subagent'
          AND julianday(json_extract(payload_json,'$.settledAt'))<julianday(?)-7
          AND thread_id NOT IN (SELECT thread_id FROM src.scheduled_tasks WHERE thread_id IS NOT NULL)""",(stamp,))
        print("retired",q("SELECT count(*) FROM retired").fetchone())
        tables = {n:k for _,n,k,*_ in q("PRAGMA src.table_list") if not n.startswith("sqlite_")}
        rows = list(q("SELECT type,name,sql FROM src.sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'"))
        schema(q,[(t,n,s) for t,n,s in rows if tables.get(n) != "shadow" and
                  (t in ("table","index") or n=="orchestration_v2_message_search_insert")])
        for name in sorted(tables,key=lambda n:n==P+"messages"):
            if tables[name]!="table": continue
            fields = [r[1] for r in q(f'PRAGMA src.table_info("{name}")')]
            where = ""
            projection = "*"
            if name=="scheduled_tasks":
                projection = ",".join("0" if f=="enabled" else f for f in fields)
            elif name=="orchestration_events":
                where = "WHERE aggregate_kind!='thread' OR stream_id NOT IN retired"
            elif "thread_id" in fields:
                where = "WHERE thread_id IS NULL OR thread_id NOT IN retired"
            q(f'INSERT INTO main."{name}" SELECT {projection} FROM src."{name}" {where}')
        schema(q,[(t,n,s) for t,n,s in rows if t in ("trigger","view") and n!="orchestration_v2_message_search_insert"])
        assert not q("PRAGMA main.foreign_key_check").fetchall()
    shutil.copytree(src.parent/"attachments",dst.parent/"attachments")

def io():
    return {k:int(v) for k,v in (s.split(":") for s in Path("/proc/self/io").read_text().splitlines())}

def measure(src,dst):
    start = time.monotonic()
    disk = [shutil.disk_usage(".").free]
    stop = threading.Event()
    def sample():
        while not stop.wait(.2): disk.append(shutil.disk_usage(".").free)
    sampler = threading.Thread(target=sample)
    sampler.start()
    try:
        before = io()
        copy(src,dst)
        after = io()
    finally:
        stop.set()
        sampler.join()
    disk.append(shutil.disk_usage(".").free)
    print("copy seconds",round(time.monotonic()-start,2),"peak RSS KiB",resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
          "extra disk peak bytes",disk[0]-min(disk),"source",src.stat().st_size,"result",dst.stat().st_size,
          "IO", {k:after[k]-before[k] for k in after})
    subprocess.run([sys.executable,"-IuB","verify.py",src,dst],check=True)

limit = min(20,(shutil.disk_usage(".").free//G-3)//2)
assert limit>=2
for scale in ([20] if limit==20 else [limit//2,limit]):
    root = Path.cwd()/f"experiment-{scale}"
    src,dst = root/"old/history.sqlite",root/"new/history.sqlite"
    (src.parent/"attachments").mkdir(parents=True)
    (src.parent/"attachments/sample.txt").write_bytes(b"fixture")
    child = os.fork()
    if child == 0:
        with closing(sqlite3.connect(src)) as db: populate(db,scale*G)
        os._exit(0)
    assert os.waitpid(child,0)[1] == 0
    print("source ready",src.stat().st_size)
    with src.open("rb") as f: os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_DONTNEED)
    measure(src,dst)
    if scale!=limit: shutil.rmtree(root)
