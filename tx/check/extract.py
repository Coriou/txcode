"""Only for synthetic data on disposable runners. Never operate on installed data."""
from contextlib import closing
import os, shutil, sqlite3

P = "orchestration_v2_projection_"

def schema(q, rows):
    for kind in ("table","index","trigger","view"):
        for t,n,sql in rows:
            if t == kind: q(sql)

def copy(src,dst,stamp):
    assert __debug__ and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
    assert os.environ["GITHUB_REF"]=="refs/heads/tx/light-copy"
    assert not any(os.path.lexists(str(src)+s) for s in ("-wal","-shm","-journal"))
    dst.parent.mkdir(parents=True)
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
        # Keep the entire ancestor chain of a retained child, including forks.
        q(f"""WITH RECURSIVE needed(id) AS (
          SELECT thread_id FROM src.{P}threads WHERE thread_id NOT IN retired
          UNION SELECT json_extract(t.payload_json,'$.lineage.parentThreadId')
          FROM src.{P}threads t JOIN needed ON t.thread_id=needed.id
        ) DELETE FROM retired WHERE id IN needed""")
        print("retired",q("SELECT count(*) FROM retired").fetchone())
        tables = {n:k for _,n,k,*_ in q("PRAGMA src.table_list") if not n.startswith("sqlite_")}
        rows = list(q("SELECT type,name,sql FROM src.sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'"))
        schema(q,[(t,n,s) for t,n,s in rows if tables.get(n) != "shadow" and
                  (t in ("table","index") or n=="orchestration_v2_message_search_insert")])
        for name in sorted(tables,key=lambda n:n==P+"messages"):
            if tables[name]!="table" or name.startswith(("auth_","peer_","scheduled_task_webhook","workflow_")): continue
            if name in ("provider_session_runtime","orchestration_v2_effect_outbox","orchestration_command_receipts"): continue
            fields = [r[1] for r in q(f'PRAGMA src.table_info("{name}")')]
            where = ""
            projection = "*"
            if name=="scheduled_tasks":
                projection = ",".join("0" if f=="enabled" else f for f in fields)
            elif name=="orchestration_events":
                where = "WHERE aggregate_kind!='thread' OR stream_id NOT IN retired"
            elif name==P+"context_transfers":
                where = "WHERE source_thread_id NOT IN retired AND target_thread_id NOT IN retired"
            elif "thread_id" in fields and name != P+"provider_sessions":
                where = "WHERE thread_id IS NULL OR thread_id NOT IN retired"
            q(f'INSERT INTO main."{name}" SELECT {projection} FROM src."{name}" {where}')
        q("DELETE FROM main.sqlite_sequence")
        q("INSERT INTO main.sqlite_sequence SELECT * FROM src.sqlite_sequence")
        schema(q,[(t,n,s) for t,n,s in rows if t in ("trigger","view") and n!="orchestration_v2_message_search_insert"])
        assert not q("PRAGMA main.foreign_key_check").fetchall()
    shutil.copytree(src.parent/"attachments",dst.parent/"attachments")
