#!/usr/bin/env python3
"""Checks around one Tx Code update. Reads only: it never writes to the app, its data or its database.
  maj.py avant   is everything stopped, is there room, are the expected files there?
  maj.py apres   compares the updated data with the backup the updater made."""
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote

cli = argparse.ArgumentParser(add_help=False)
cli.add_argument("command", choices=["avant", "apres"])
cli.add_argument("--home", type=Path, default=Path.home())
cli.add_argument("--apps", type=Path, default=Path("/Applications"))
cli.add_argument("--backups", type=Path)
cli.add_argument("--records", type=Path, default=Path(__file__).resolve().parent.parent / "maj")
cli.add_argument("--free-gb", type=float, default=26)
args = cli.parse_args()

SCHEMA_BEFORE, SCHEMA_AFTER, CACHE_BEFORE = 133, 178, 18
desktop = args.home / "Library/Application Support/txcode-v2"
backups = args.backups or args.home / "Library/Application Support/txcode-desktop-backups"
userdata = args.home / ".txcode/userdata"
live = userdata / "statev2.sqlite"
V2 = "orchestration_v2_projection_"
ENDED = "('completed','failed','cancelled','interrupted')"
old_limit = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 48 * 3600))
stop, look, fine = [], [], []


def running():
    out = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True, check=True).stdout
    starts = tuple(f"{args.apps}/{name}.app/" for name in ("Tx Code", "Tx Code (Nightly)"))
    return any(line.lstrip().startswith(starts) for line in out.splitlines())


def connect(path, closed):
    wal = Path(f"{path}-wal")
    # A closed database without a log has no writer to miss. A log must stay visible.
    mode = "immutable=1" if closed and not (wal.exists() and wal.stat().st_size) else "mode=ro"
    db = sqlite3.connect(f"file:{quote(str(path))}?{mode}", uri=True, timeout=10, isolation_level=None)
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def show(label, rows, most=8):
    lines = [f"{label} : {len(rows)}"]
    lines += [f"      - {str(row[0] or 'sans titre')[:70]}" for row in rows[:most]]
    if most and len(rows) > most:
        lines.append(f"      … et {len(rows) - most} autres")
    return "\n".join(lines)


def finish(good, bad):
    for text in fine:
        print("  ok   ", text)
    for text in look:
        print("  note ", text)
    for text in stop:
        print("  STOP ", text)
    print()
    print(bad if stop else good)
    sys.exit(1 if stop else 0)


def check_files():
    if not live.is_file() or live.is_symlink() or live.stat().st_size == 0:
        stop.append("la base de données est introuvable ou vide")
        return False
    for path in (args.home / ".txcode", userdata, desktop, backups, *userdata.glob("*")):
        if path.is_symlink():
            stop.append(f"lien symbolique inattendu : {path.name}")
    if not (userdata / "settings.json").is_file():
        stop.append("settings.json est introuvable")
    caches = [p.name for p in userdata.glob("usage-scan-cache*")]
    odd = [n for n in caches if not re.fullmatch(r"usage-scan-cache-v\d+\.json(\.changes)?", n)]
    newer = [n for n in caches if (m := re.search(r"-v(\d+)\.", n)) and int(m[1]) > CACHE_BEFORE]
    if odd or newer:
        stop.append("historique d'utilisation inattendu : " + ", ".join(odd + newer))
    elif f"usage-scan-cache-v{CACHE_BEFORE}.json" not in caches:
        stop.append(f"historique d'utilisation introuvable (usage-scan-cache-v{CACHE_BEFORE}.json)")
    else:
        fine.append("fichiers attendus présents")
    return True


def check_space(closed):
    places = [args.home / ".txcode", desktop, args.apps, backups if backups.exists() else backups.parent,
              Path(os.environ.get("TMPDIR", "/tmp"))]
    if len({p.stat().st_dev for p in places if p.exists()}) != 1:
        stop.append("l'application, les données et les sauvegardes ne sont pas sur le même disque")
    disk = os.statvfs(userdata)
    free = disk.f_bavail * disk.f_frsize / 1e9
    text = f"espace libre : {free:.1f} Go (minimum {args.free_gb:g})"
    (fine if free >= args.free_gb else stop).append(text)
    log = sum(p.stat().st_size for p in userdata.glob("state*.sqlite-wal")) / 1e9
    if log > 0.5:
        (stop if closed else look).append(f"journal de la base : {log:.1f} Go, il doit descendre sous 0,5 à la fermeture")


def check_work(db):
    schema = db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0]
    if schema != SCHEMA_BEFORE:
        stop.append(f"version des données {schema}, {SCHEMA_BEFORE} attendue")
        return
    title = f"(SELECT title FROM {V2}threads t WHERE t.thread_id = x.thread_id)"
    # Nothing here may wait: a restart would replay it or lose the link to its parent.
    blocking = {
        "tours en cours ou messages en file": f"""SELECT {title} FROM {V2}runs x
            WHERE status IN ('queued','preparing','starting','running','waiting')""",
        "agents délégués pas finis ou résultat pas encore remis": f"""SELECT {title} FROM {V2}subagents x
            WHERE (status NOT IN {ENDED} AND (origin = 'app_owned' OR updated_at >= :old))
            OR (origin = 'app_owned' AND completion_delivery_state IN ('pending','claimed'))
            OR (origin = 'app_owned' AND completion_delivery_state IS NULL AND updated_at >= :old)""",
        "remises de résultat en attente": f"""SELECT {title} FROM {V2}runs x WHERE CASE WHEN json_valid(payload_json)
            THEN json_type(payload_json, '$.delegatedCompletion.delivery') = 'object' ELSE 0 END""",
        "opérations internes en attente": f"""SELECT {title} FROM orchestration_v2_effect_outbox x
            WHERE status IN ('pending','running')""",
        "tâches programmées encore actives": """SELECT title FROM scheduled_tasks WHERE enabled <> 0
            OR last_run_status = 'running' OR pending_outcome_message_id IS NOT NULL OR pending_outcome_thread_id IS NOT NULL""",
        "webhooks en attente": "SELECT task_id FROM scheduled_task_webhook_pending",
        "workflows en cours": "SELECT title FROM workflow_runs WHERE ended_at IS NULL",
        "scripts de rangement en attente": f"SELECT {title} FROM pending_settle_scripts x",
    }
    # These can be leftovers from long ago. Recent ones block, older ones survived earlier restarts.
    dated = {
        "questions ou autorisations sans réponse": f"""SELECT {title}, coalesce(resolved_at, created_at)
            FROM {V2}runtime_requests x WHERE status = 'pending'""",
        "messages, commandes ou demandes en attente": f"""SELECT {title}, updated_at FROM {V2}turn_items x
            WHERE status IN ('pending','running','waiting') AND type IN ('user_message','notification',
            'secret_request','link_request','handoff_request','feedback_request','command_execution','dynamic_tool','subagent')""",
        "commandes en arrière-plan ou sessions actives": f"""SELECT {title}, updated_at FROM {V2}provider_threads x
            WHERE status = 'active' OR CASE WHEN json_valid(payload_json)
            THEN json_array_length(payload_json, '$.pendingBackgroundTasks') > 0 ELSE 0 END""",
    }
    for label, query in blocking.items():
        rows = db.execute(query, {"old": old_limit} if ":old" in query else {}).fetchall()
        (stop if rows else fine).append(show(label, rows))
    for label, query in dated.items():
        rows = db.execute(query).fetchall()
        recent = [r for r in rows if r[1] >= old_limit]
        (stop if recent else fine).append(show(label, recent))
        if len(rows) > len(recent):
            look.append(show(f"{label}, de plus de 48 h (ne bloque pas)", [r for r in rows if r[1] < old_limit]))
    save_schedules(db)


def save_schedules(db):
    """Remember what was enabled before everything is paused."""
    path = args.records / "taches-programmees.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    fields = ("task_id", "title", "schedule_json", "next_run_at")
    for row in db.execute(f"SELECT {','.join(fields)} FROM scheduled_tasks WHERE enabled <> 0"):
        known[row[0]] = dict(zip(fields, row))
    args.records.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(known, ensure_ascii=False, indent=1))
    if known:
        fine.append(f"{len(known)} tâche(s) programmée(s) à remettre en marche après, notées dans {path}")


def before():
    closed = not running()
    print("Tx Code est", "fermé." if closed else "ouvert.", "Vérification en cours…\n")
    if check_files():
        check_space(closed)
        check_work(connect(live, closed))
    if closed:
        finish("Rien en cours, Tx Code est fermé : vous pouvez installer.", "N'installez pas encore : réglez chaque ligne STOP, puis relancez.")
    finish("Rien en cours. Quittez Tx Code avec Cmd+Q, puis relancez cette vérification.",
           "N'installez pas encore : réglez chaque ligne STOP, puis relancez.")


def after():
    done = [b for b in backups.glob("*") if (b / "complete").is_file() and "kind\tupdate" in (b / "manifest").read_text()]
    if not done:
        stop.append("aucune sauvegarde complète trouvée")
        finish("", "Ne touchez à rien et montrez ce message.")
    saved = max(done, key=lambda b: b.name)
    print(f"Comparaison avec la sauvegarde {saved.name}…\n")
    old, new = connect(saved / "userdata/statev2.sqlite", True), connect(live, not running())
    ledger = [r[0] for r in new.execute("SELECT migration_id FROM effect_sql_migrations ORDER BY 1")]
    if ledger[-1] != SCHEMA_AFTER or not set(range(SCHEMA_BEFORE + 1, SCHEMA_AFTER + 1)) <= set(ledger):
        stop.append(f"mise à jour des données pas terminée ({ledger[-1]} sur {SCHEMA_AFTER}) : attendez, puis relancez")
        finish("", "Pas encore.")
    fine.append("données à jour")
    field = lambda name: f"json_extract(payload_json, '$.{name}')"
    place = ",".join(map(field, ("pinnedAt", "pinOrderKey", "group.id")))
    same = {
        "projets": "SELECT project_id, workspace_root FROM projection_projects",
        "fils, épingles et dossiers": f"SELECT thread_id, project_id, {place} FROM {V2}threads",
        "messages": f"SELECT message_id FROM {V2}messages",
        "étapes des fils": f"SELECT turn_item_id FROM {V2}turn_items",
        "tâches programmées": "SELECT task_id, title, prompt, schedule_json FROM scheduled_tasks",
    }
    for label, query in same.items():
        before_rows, after_rows = (set(db.execute(query)) for db in (old, new))
        missing = before_rows - after_rows
        text = f"{label} : {len(before_rows)} avant, {len(missing)} manquant(s) ou changé(s)"
        (stop if missing else fine).append(text)
    path = args.records / "taches-programmees.json"
    if path.exists():
        look.append(show("tâches programmées à remettre en marche", [(t["title"],) for t in json.loads(path.read_text()).values()], None))
    finish("Tout est là. Remettez les tâches programmées en marche, puis les bureaux.",
           "Une différence peut venir de ce que vous avez fait depuis. Sinon, ne travaillez pas encore et montrez ce message.")


try:
    before() if args.command == "avant" else after()
except (sqlite3.Error, OSError) as error:
    print(f"  STOP  lecture impossible : {error}\n\nN'allez pas plus loin et montrez ce message.")
    sys.exit(2)
