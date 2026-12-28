"""Offline export from a closed schema-133 home into a fresh sibling."""
from contextlib import closing, contextmanager
import ctypes
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile
import uuid

DB = "statev2.sqlite"
P = "orchestration_v2_projection_"


class Refused(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def snapshot(root):
    # Include other directories too. In particular never follow a linked bin,
    # attachment, worktree or browser profile, even if it would be skipped.
    pending = [root]
    files = {}
    while pending:
        path = pending.pop()
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                    "Linked or special file in source")
        files[path] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return files


@contextmanager
def offline(home):
    # 5954 holds BEGIN EXCLUSIVE on this separate file for the server lifetime.
    # A POSIX read lock over the whole file conflicts with it even for an empty
    # file. Never open a second descriptor on this inode while holding the lock.
    state = home / "userdata"
    files = snapshot(home)
    with (state / "server-owner.sqlite").open("rb") as owner:
        try:
            fcntl.lockf(owner, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("Server still running. Quit it first.") from None
        for name in (DB, "server-owner.sqlite"):
            for suffix in ("-wal", "-shm", "-journal"):
                require(state / (name + suffix) not in files,
                        "SQLite sidecar found. Close the app cleanly. Never delete journals.")
        yield state, files
        require(files == snapshot(home), "Source changed during export")


def publish(folder, target):
    # Plain rename can replace a directory created after the preflight.
    libc = ctypes.CDLL(None, use_errno=True)
    paths = os.fsencode(folder), os.fsencode(target)
    if sys.platform == "darwin":
        result = libc.renamex_np(*paths, 4)  # RENAME_EXCL
    elif sys.platform == "linux":
        result = libc.renameat2(-100, paths[0], -100, paths[1], 1)  # RENAME_NOREPLACE
    else:
        raise Refused("Unsupported system")
    require(result == 0, "Cannot publish into a fresh destination")


def export(home, target, build):
    require(home != home.parent and home.is_absolute() and home.resolve(strict=True) == home and
            target.parent == home.parent and not os.path.lexists(target),
            "Use an absolute physical path and a new sibling destination")
    with tempfile.TemporaryDirectory(prefix=".offline-", dir=target.parent) as temp:
        stage = Path(temp)
        with offline(home) as (state, files):
            build(state, files, stage, target)
        publish(stage, target)


# sqlite_schema from the empty 8715a6cf24 server, including FTS shadow tables.
SCHEMA = "ae4353dfdeb75217f49cbf352d33b1ef1fbec1f61e065fd0b1f686c11af25136"
SEARCH = "orchestration_v2_message_search_insert"
HISTORY = {
    "effect_sql_migrations", "projection_projects", "scheduled_tasks",
    "orchestration_v2_turn_item_positions", "projection_threads",
    "projection_thread_messages", "orchestration_v2_legacy_imports",
    "orchestration_events",
} | {P + s for s in (
    "threads", "messages", "runs", "nodes", "run_attempts", "turn_items",
    "provider_turns", "provider_threads", "plans", "subagents", "checkpoints",
    "checkpoint_scopes", "turn_item_counts", "thread_item_counts",
)}


def contract(q):
    rows = list(q("SELECT type,name,sql FROM src.sqlite_schema "
                  "WHERE name NOT GLOB 'sqlite_*' ORDER BY name,type"))
    require(hashlib.sha256(json.dumps(rows).encode()).hexdigest() == SCHEMA,
            "Unknown database structure")
    require(q("SELECT max(migration_id) FROM src.effect_sql_migrations").fetchone() == (133,),
            "Unknown migration")
    tables = {n: k for _, n, k, *_ in q("PRAGMA src.table_list") if not n.startswith("sqlite_")}
    ddl = [(t, n, s) for t, n, s in rows if s and tables.get(n) != "shadow"]
    for kind in ("table", "index", "trigger"):
        for t, n, sql in ddl:
            if t == kind and (kind != "trigger" or n == SEARCH):
                q(sql)
    return [n for n, k in tables.items() if k == "table"], [
        s for t, n, s in ddl if t in ("trigger", "view") and n != SEARCH
    ]


def select_history(q, stamp, report):
    q("CREATE TEMP TABLE retired(id TEXT PRIMARY KEY NOT NULL)")
    q(f"""INSERT INTO retired SELECT thread_id FROM src.{P}threads
        WHERE json_extract(payload_json,'$.lineage.relationshipToParent')='subagent'
        AND julianday(json_extract(payload_json,'$.settledAt'))<julianday(?)-7
        AND thread_id NOT IN (SELECT thread_id FROM src.scheduled_tasks WHERE thread_id IS NOT NULL)""", (stamp,))
    q(f"""WITH RECURSIVE needed(id) AS (
          SELECT thread_id FROM src.{P}threads WHERE thread_id NOT IN retired
          UNION SELECT json_extract(t.payload_json,'$.lineage.parentThreadId')
          FROM src.{P}threads t JOIN needed ON t.thread_id=needed.id
        ) DELETE FROM retired WHERE id IN needed""")
    report["omitted helpers (links to these IDs still refer to the original)"] = list(q(
        f"SELECT thread_id,title FROM src.{P}threads WHERE thread_id IN retired"))
    report["removed child links"] = list(q(
        f"SELECT thread_id,child_thread_id FROM src.{P}subagents "
        f"WHERE thread_id NOT IN retired AND child_thread_id IN retired"))
    report["disconnected thread folders"] = list(q(
        f"SELECT thread_id,json_extract(payload_json,'$.worktreePath') FROM src.{P}threads "
        "WHERE thread_id NOT IN retired AND json_extract(payload_json,'$.worktreePath') IS NOT NULL"))
    report["omitted transfers"] = list(q(
        f"SELECT source_thread_id,target_thread_id FROM src.{P}context_transfers"))
    report["removed provider sessions"] = list(q(
        f"SELECT provider_session_id,thread_id FROM src.{P}provider_sessions"))
    report["detached projects"] = list(q("SELECT project_id,title,workspace_root FROM src.projection_projects"))
    report["omitted handoffs"] = list(q(
        f"SELECT thread_id,context_handoff_id FROM src.{P}context_handoffs"))
    report["cancelled runs"] = list(q(
        f"SELECT thread_id,run_id,status FROM src.{P}runs WHERE status IN {ACTIVE}"))
    tasks = list(q("SELECT task_id,title,enabled,json_extract(schedule_json,'$.type'),thread_id "
                   "FROM src.scheduled_tasks"))
    for label in ("paused", "already disabled", "omitted webhook"):
        entries = [(i, name, tid) for i, name, on, kind, tid in tasks
                   if label == ("omitted webhook" if kind == "webhook" else "paused" if on else "already disabled")]
        report[label] = dict(count=len(entries), tasks=entries)


ACTIVE = "('preparing','queued','starting','running','waiting','pending')"


def transfer(q, name, target, report):
    total = q(f'SELECT count(*) FROM src."{name}"').fetchone()[0]
    if name not in HISTORY:
        if total:
            report["excluded"][name] = total
        return
    fields = [r[1] for r in q(f'PRAGMA src.table_info("{name}")')]
    where = "thread_id NOT IN retired" if "thread_id" in fields else "1"
    edits = {}
    params = ()
    if name == "projection_projects":
        edits.update(workspace_root="? || rowid", auto_pull="0", scripts_json="'[]'",
                     tracked_folders_json="'[]'", favicon_path="NULL", project_icon_json="NULL")
        params = (str(target / "detached" / "project-"),)
    elif name == "scheduled_tasks":
        where = "json_extract(schedule_json,'$.type') IS NOT 'webhook'"
        edits.update(enabled="0", webhook_secret="NULL", webhook_token="NULL",
                     last_run_webhook_delivery_id="NULL", pending_outcome_thread_id="NULL",
                     pending_outcome_message_id="NULL", last_run_error="NULL")
    elif name == "orchestration_events":
        # Keep the creation markers that prevent legacy transcript re-import.
        where = """aggregate_kind='thread' AND stream_id NOT IN retired AND
                   application_event_version=2 AND event_type='thread.created'"""
    elif name == "projection_threads":
        edits.update(worktree_path="NULL", linked_pull_request_json="NULL", branch_pull_request_json="NULL",
                     title_regeneration_request_id="NULL", snoozed_until="NULL", snoozed_at="NULL")
    elif name == P + "subagents":
        where += " AND (child_thread_id IS NULL OR child_thread_id NOT IN retired)"
        edits.update(completion_delivery_state="NULL",
                     payload_json="json_remove(payload_json,'$.completionDelivery','$.remoteChild','$.completionWake')")
    elif name == P + "provider_threads":
        edits.update(provider_session_id="NULL", status="'idle'",
                     payload_json="""json_set(payload_json,'$.providerSessionId',NULL,
                     '$.nativeThreadRef',NULL,'$.nativeConversationHeadRef',NULL,
                     '$.handoffIds',json('[]'),'$.status','idle','$.pendingBackgroundTasks',json('[]'))""")
    elif name == P + "runs":
        edits.update(payload_json="""json_remove(json_replace(payload_json,'$.contextHandoffId',NULL),
                     '$.delegatedCompletion','$.workspacePreparation','$.steerWhenReadyRunId')""")
    elif name == P + "threads":
        edits.update(active_provider_thread_id="NULL", payload_json="""json_remove(
          json_replace(payload_json,'$.activeProviderThreadId',NULL,'$.worktreePath',NULL),
          '$.handoff','$.guestShare','$.limitRecovery','$.snoozedUntil','$.snoozedAt',
          '$.linkedPullRequest','$.branchPullRequest','$.pullRequests','$.titleRegeneration',
          '$.rollbackRequestId','$.workflowRun','$.toolOverrides')""")
    if name in {P + s for s in ("runs", "subagents", "run_attempts", "provider_turns", "nodes", "turn_items")}:
        payload = edits.get("payload_json", "payload_json")
        edits["status"] = f"CASE WHEN status IN {ACTIVE} THEN 'cancelled' ELSE status END"
        edits["payload_json"] = (f"CASE WHEN status IN {ACTIVE} THEN "
                                 f"json_set({payload},'$.status','cancelled') ELSE {payload} END")
    require(edits.keys() <= set(fields), "Unknown column")
    projection = ",".join(edits.get(f, f'"{f}"') for f in fields)
    expected = q(f'SELECT count(*) FROM src."{name}" WHERE {where}').fetchone()[0]
    q(f'INSERT INTO main."{name}" SELECT {projection} FROM src."{name}" WHERE {where}', params)
    require(q(f'SELECT count(*) FROM main."{name}"').fetchone()[0] == expected, "Count mismatch")
    report["copied"][name] = expected
    if expected != total:
        report["excluded"][name] = total - expected


def attachments(q, state, files, output, report):
    wanted = set()
    for (raw,) in q(f"""SELECT json_extract(payload_json,'$.attachments') FROM main.{P}messages
                         UNION ALL SELECT attachments_json FROM main.projection_thread_messages"""):
        for item in json.loads(raw or "[]") or []:
            wanted.add(item["id"])

    def references(value, recording=False):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "attachmentId" or (recording and key == "id" and isinstance(child, str)
                                              and child in available):
                    wanted.add(child)
                references(child, recording)
        elif isinstance(value, list):
            for child in value:
                references(child, recording)
        elif isinstance(value, str) and value.startswith(("{", "[")):
            try:
                references(json.loads(value), recording)
            except json.JSONDecodeError:
                pass

    folder = state / "attachments"
    available = {}
    for path in files:
        if path.parent == folder and path.is_file():
            available.setdefault(path.stem, []).append(path)
    for (raw,) in q(f"""SELECT payload_json FROM main.{P}turn_items
                       WHERE instr(payload_json,'attachmentId') OR instr(payload_json,'preview_recording_stop')"""):
        item = json.loads(raw)
        references(item.get("output"), "preview_recording_stop" in raw)
    output.mkdir()
    for key in wanted:
        matches = available.get(key, [])
        require(len(matches) == 1, "Missing or ambiguous attachment")
        source, = matches
        dest = output / source.name
        with source.open("rb") as src, dest.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        with source.open("rb") as src, dest.open("rb") as dst:
            require(hashlib.file_digest(src, "sha256").digest() == hashlib.file_digest(dst, "sha256").digest(),
                    "Attachment mismatch")
    report["copied"]["attachments"] = len(wanted)
    report["excluded"]["other attachment files and caches"] = sum(map(len, available.values())) - len(wanted)


def build(state, files, stage, target, stamp=None):
    stamp = stamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
    report = dict(copied={}, excluded={}, asOf=stamp, notes=[
        "Only conversation history and disabled schedules. Project roots are detached.",
        "No sign-ins, key stores, settings, peers, webhooks, workflows, scripts or browser drafts.",
        "Messages, prompts, tool output and attachments are private and may themselves contain secrets.",
        "Resume and replay are unavailable. Check links to omitted IDs in the original.",
        "Do not run both apps. Reconnect projects and review due times before enabling any task."
    ])
    source = state / DB
    needed = files[source][2] + sum(v[2] for p, v in files.items() if p.parent == state / "attachments")
    require(shutil.disk_usage(stage).free > needed + 10**9, "Insufficient staging space")
    out = stage / "userdata"
    out.mkdir()
    scratch = stage / "building"
    with closing(sqlite3.connect(scratch.as_uri(), uri=True)) as db, db:
        q = db.execute
        q("PRAGMA temp_store=MEMORY")
        q("PRAGMA cache_size=-128000")
        q("ATTACH ? AS src", (source.as_uri() + "?mode=ro&immutable=1",))
        q("BEGIN")
        tables, deferred = contract(q)
        select_history(q, stamp, report)
        require(HISTORY <= set(tables), "Missing history table")
        for name in sorted(tables, key=lambda n: n == P + "messages"):
            transfer(q, name, target, report)
        q("DELETE FROM main.sqlite_sequence")
        q("INSERT INTO main.sqlite_sequence SELECT * FROM src.sqlite_sequence")
        for sql in deferred:
            q(sql)
        require(not q("PRAGMA main.foreign_key_check").fetchone(), "Broken references")
        require(q("PRAGMA main.quick_check").fetchall() == [("ok",)], "Database verification failed")
        attachments(q, state, files, out / "attachments", report)
    (out / "settings.json").write_text(json.dumps(dict(
        continueThreadsAfterServerUpdate=False, sidebarAutoSettleAfterDays=None,
        sidebarAutoSettleOnMerge=False, enableProviderUpdateChecks=False,
        providerInstances={name: dict(driver=name, enabled=False) for name in (
            "codex", "claudeAgent", "cursor", "grok", "opencode", "antigravity", "kiro",
            "pi", "muse", "fx", "copilot",
        )},
        backgroundCompactionEnabled=False, autoResumeLimitedThreads=False,
    )))
    identity = (state / "environment-id").read_text().strip()
    require(str(uuid.UUID(identity)) == identity, "Unknown environment identity")
    (out / "environment-id").write_text(identity + "\n")
    report["history"] = dict(threads=report["copied"][P+"threads"],
                             messages=report["copied"][P+"messages"],
                             attachments=report["copied"]["attachments"])
    receipt = stage / "inventory.json"
    receipt.write_text(json.dumps(report, indent=2, ensure_ascii=False))
    receipt.chmod(0o600)
    scratch.rename(out / DB)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        require(len(sys.argv) == 3, "Expected source home and new sibling home")
        export(Path(sys.argv[1]), Path(sys.argv[2]), build)
    except Refused as error:
        sys.exit(str(error))
    except Exception:
        sys.exit("Export stopped. Check the closed source, database, permissions and free space.")
    print("Export complete. Review inventory.json in the new home before opening.")
