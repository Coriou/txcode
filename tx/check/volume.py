"""Synthetic index workload. Keep real server-written test rows separate from inert padding."""
import os, shutil, sqlite3, time
from contextlib import closing

def expand(db,P,pid,stamp):
    assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["GITHUB_REF"]=="refs/heads/tx/way-c"
    free=shutil.disk_usage(db.parent).free
    goal=min(20_000_000_000,(free-6_000_000_000)//3)
    print("available",free,"goal",goal)
    assert goal>=10_000_000_000
    with closing(sqlite3.connect(db)) as c,c:
        q=c.execute
        c.executescript("pragma journal_mode=off; pragma synchronous=off; pragma temp_store=memory; pragma cache_size=-128000;")
        q("create temp table nums(i integer primary key,id text,tid text)")
        q("""with recursive n(i) as (values(1) union all select i+1 from n where i<160000)
             insert into nums select i,printf('bulk-%08d',i),printf('bulk-%08d',1+(i-1)%10000) from n""")
        q(f"""insert into {P}threads(thread_id,project_id,title,default_provider,runtime_mode,interaction_mode,created_at,
           updated_at,archived_at,provider_instance_id,payload_json)
           select id,?,id,'codex','full-access','default',?,?,?,'codex',json_set(template,'$.id',id,'$.title',id,
           '$.activeProviderThreadId',null,'$.archivedAt',?) from nums cross join
           (select payload_json template from {P}threads where archived_at is not null limit 1) where i<=10000""",(pid,stamp,stamp,stamp,stamp))
        q(f"""insert into {P}runs(run_id,thread_id,ordinal,provider,provider_thread_id,status,requested_at,completed_at,payload_json,provider_instance_id)
            select id,tid,1+(i-1)/10000,'codex',tid,'completed',?,?,json_object('id',id,'threadId',tid,'status','completed'),'codex'
            from nums where i<=36000""",(stamp,stamp))
        q(f"""insert into {P}run_attempts(attempt_id,thread_id,run_id,attempt_ordinal,root_node_id,provider,provider_thread_id,status,payload_json)
            select id,tid,id,1,id,'codex',tid,'completed',json_object('id',id,'threadId',tid) from nums where i<=36000""")
        q(f"""insert into {P}provider_turns(provider_turn_id,thread_id,provider_thread_id,node_id,ordinal,status,payload_json)
            select id,tid,tid,id,1+(i-1)/10000,'completed',json_object('id',id,'threadId',tid) from nums where i<=37000""")
        q(f"""insert into {P}checkpoints(checkpoint_id,thread_id,scope_id,node_id,ordinal_within_scope,status,captured_at,payload_json)
            select id,tid,tid,id,1+(i-1)/10000,'completed',?,json_object('id',id,'threadId',tid) from nums where i<=44000""",(stamp,))
        q("""insert into orchestration_command_receipts(command_id,aggregate_kind,aggregate_id,accepted_at,result_sequence,status)
            select id,'thread',tid,?,i,'accepted' from nums""",(stamp,))
        q("""insert into orchestration_v2_effect_outbox(effect_id,command_id,thread_id,effect_type,payload_json,status,attempt_count,
            available_at,created_at,updated_at,completed_at) select id,id,tid,'checkpoint.capture','{}','succeeded',1,?,?,?,?
            from nums where i<=38000""",(stamp,stamp,stamp,stamp))
        q(f"""insert into {P}provider_sessions(provider_session_id,thread_id,provider,status,updated_at,payload_json,driver,provider_instance_id)
            select id,tid,'codex','stopped',?,json_object('id',id,'driver','codex','status','stopped'),'codex','codex'
            from nums where i<=4000""",(stamp,))
        q(f"""insert into {P}provider_threads(provider_thread_id,thread_id,provider,status,updated_at,payload_json,driver,provider_instance_id)
            select id,tid,'codex','stopped',?,json_object('id',id,'driver','codex','nativeThreadRef',json_object('nativeId',id)),
            'codex','codex' from nums where i<=9000""",(stamp,))
        q(f"""insert into {P}provider_session_bindings select id,tid from nums where i<=4000""")
        q("""insert into scheduled_tasks(task_id,title,prompt,enabled,schedule_json,project_id,thread_id,workspace_strategy_json,
            model_selection_json,runtime_mode,interaction_mode,created_by,creation_source,created_at,updated_at,last_run_status,run_count,thread_mode)
            select id,id,prompt,0,schedule_json,project_id,tid,workspace_strategy_json,model_selection_json,runtime_mode,interaction_mode,
            created_by,creation_source,created_at,updated_at,'never',0,thread_mode from nums cross join scheduled_tasks where task_id='off' and i<=55""")
        q("create temp table batch(n integer, id text, tid text, rn text)")
        def used(): return q("pragma page_count").fetchone()[0]*4096
        for g in range(100):
            q("delete from batch")
            q("""insert into batch select i,printf('bulk-%08d',?+i),printf('bulk-%08d',?+1+(i-1)/120),
                printf('bulk-%08d',?+1+(i-1)/40) from nums where i<=12000""",(12000*g,100*g,300*g))
            q("""insert into orchestration_events(event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,
                actor_kind,payload_json,metadata_json,application_event_version)
                select id,'thread',tid,n,'item.completed',?,'system',json_object('threadId',tid,'text',id||printf('%02100d',n)),
                '{}',2 from batch where (n-1)%120<40""",(stamp,))
            q(f"""insert into {P}nodes(node_id,thread_id,run_id,root_node_id,kind,status,payload_json)
                select id,tid,rn,id,'tool','completed',json_object('id',id,'threadId',tid,'text',id||printf('%0*d',?,n))
                from batch where (n-1)%120<93""",(4600 if goal>=17e9 else 1350,))
            q(f"""insert into {P}messages(message_id,thread_id,run_id,node_id,role,streaming,created_at,updated_at,payload_json)
                select id,tid,rn,id,case when n%4=0 then 'user' else 'assistant' end,0,?,?,
                json_object('id',id,'threadId',tid,'createdBy','user','text','apricot '||id||printf('%01500d',n))
                from batch where (n-1)%120<18""",(stamp,stamp))
            target=goal*.94*(g+1)/100
            width=max(250,min(15000,int((target-used())/12000)-900))
            q(f"""insert into {P}turn_items(turn_item_id,thread_id,run_id,node_id,ordinal,type,status,updated_at,payload_json)
                select id,tid,rn,id,n,'command_execution','completed',?,json_object('threadId',tid,'id',id,'type','command_execution',
                'ordinal',n,'output',id||printf('%0*d',?,n)) from batch""",(stamp,width))
            q("insert into orchestration_v2_turn_item_positions select tid,id,n from batch")
            if g%10==9:
                c.commit()
                print("generated",g+1,used(),"output chars",width)
        q(f"update {P}metadata set last_sequence=(select max(sequence) from orchestration_events)")
        q("create table padding(x blob)")
        for _ in range(max(0,(goal-used())//1000000)): q("insert into padding values(zeroblob(1000000))")
        c.commit()
        q("drop table padding")
        c.commit()
        q("pragma journal_mode=wal")
        print("file",used(),"free pages",q("pragma freelist_count").fetchone()[0])
