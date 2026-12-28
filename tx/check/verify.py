"""Independent oracle from the fixture numbering, without consulting the retention query."""
import json
import sqlite3, sys, time
from itertools import zip_longest
from pathlib import Path

start = time.monotonic()
source, target = map(Path,sys.argv[1:])
left,right = [sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) for path in (source,target)]
kept = {f"synthetic-conversation-{n:08}" for n in range(10000)
        if n%10 in (0,1,2,3) or n%100==9 or n%200==8}
prefix = "orchestration_v2_projection_"
for table,key in [(prefix+n,"thread_id") for n in ("threads","messages","turn_items","nodes")]+[
        ("orchestration_events","stream_id"),("orchestration_v2_turn_item_positions","thread_id")]:
    if table=="orchestration_events" and target.name=="statev2.sqlite":
        assert right.execute("SELECT count(*) FROM orchestration_events").fetchone()==(0,)
        continue
    fields = ",".join(r[1] for r in left.execute(f"PRAGMA table_info({table})"))
    query = f"SELECT {key}, {fields} FROM {table} ORDER BY rowid"
    expected = (row for row in left.execute(query) if row[0] in kept)
    count = 0
    for a,b in zip_longest(expected,right.execute(query)):
        if table==prefix+"threads" and target.name=="statev2.sqlite":
            i = fields.split(",").index("payload_json")+1
            assert a[:i]+a[i+1:]==b[:i]+b[i+1:] and json.loads(a[i])==json.loads(b[i])
        else:
            assert a==b, (table,count)
        count += 1
    assert count>0
    print(table,"identical rows",count)
assert {row[0] for row in right.execute(f"SELECT thread_id FROM {prefix}threads")}==kept
tasks = list(left.execute("SELECT * FROM scheduled_tasks ORDER BY task_id"))
assert len(tasks)==50 and any(t[3] for t in tasks)
assert [(*t[:3],0,*t[4:]) for t in tasks]==[row[:len(tasks[0])] for row in right.execute("SELECT * FROM scheduled_tasks ORDER BY task_id")]
assert (source.parent/"attachments/sample.txt").read_bytes()==(target.parent/"attachments/sample.txt").read_bytes()==b"fixture"
search = "SELECT count(*) FROM orchestration_v2_message_search WHERE orchestration_v2_message_search MATCH 'apricot'"
expected, = left.execute(search).fetchone()
assert expected>0 and right.execute(search).fetchone()==(expected,)
print("attachment, 50 paused tasks and search hits",expected,"verified in seconds",round(time.monotonic()-start,2))
