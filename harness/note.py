"""Stops the unmodified scripts for real, with the published applications and invented data, then follows the written blocks."""
from pathlib import Path
import faulthandler
source = (Path(__file__).resolve().parent / "drive.py").read_text()
# Only the tools of the earlier rehearsal, not its story.
exec(compile(source.split("\nwork.mkdir(parents=True)\n")[0], "drive.py", "exec"))

UP, BACK = here.parent / "kit/update-6640.sh", here.parent / "kit/back-to-5954.sh"
blocks = {n: (here.parent / f"blocks/{n}").read_text() for n in "034"}
desktop = library / "txcode-v2"
images = {}


def script(tool, *args, on=None, answer="oui", ctrl_c=None, hang_up=None, kill=None):
    """on: {line: action}. ctrl_c, hang_up, kill: (line, seconds later)."""
    say("$", tool.name, *args, "ctrl-c" if ctrl_c else "window closed" if hang_up else "killed" if kill else "")
    pid, fd = pty.fork()
    if pid == 0:
        os.execv("/bin/bash", ["/bin/bash", str(tool), *args])
    text, line, due = "", b"", None
    while True:
        if due and time.monotonic() > due:
            due = None
            if ctrl_c:
                os.write(fd, b"\x03")
            elif hang_up:
                os.close(fd)
                os.waitpid(pid, 0)
                return None, text
            else:
                for victim in subprocess.run(["pgrep", "perl"], capture_output=True, text=True).stdout.split():
                    os.kill(int(victim), signal.SIGKILL)
        if not select.select([fd], [], [], 0.05)[0]:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        line += chunk
        while b"\n" in line:
            one, line = line.split(b"\n", 1)
            one = one.decode(errors="replace").strip()
            text += one + "\n"
            print("   ", one, flush=True)
            if on and one in on:
                on.pop(one)()
            for stop in (ctrl_c, hang_up, kill):
                if stop and one == stop[0]:
                    due = time.monotonic() + stop[1]
        if answer and b"[oui/N]" in line:
            os.write(fd, answer.encode() + b"\n")
            answer = None
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), text


def paste(n):
    """Block n pasted in a new interactive zsh, as in a Terminal window."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execv("/bin/zsh", ["/bin/zsh", "-i"])
    fcntl.fcntl(fd, fcntl.F_SETFL, os.O_NONBLOCK)
    seen, sent, limit, data = b"", False, time.monotonic() + 60, (blocks[n] + "echo STATUS:$?:\n").encode()
    begin = time.monotonic()
    while time.monotonic() < limit:
        ready, room, _ = select.select([fd], [fd] if data and time.monotonic() - begin > 2 else [], [], 0.2)
        if ready:
            try:
                seen += os.read(fd, 4096)
            except OSError:
                break
        if room:
            data = data[os.write(fd, data[:200]):]
        if re.search(rb"STATUS:\d+:", seen):
            break
    os.kill(pid, signal.SIGKILL)
    # Closed first: on macOS a dying shell waits for its unread screen output.
    os.close(fd)
    os.waitpid(pid, 0)
    text = seen.decode(errors="replace")
    # What was typed is echoed: keep only what the block itself printed.
    lines = [l.strip() for l in text.splitlines()]
    kept = [l for l in lines if re.match(r"(RUN: |LAST LINE: |THE LAST|[+-] .*app$|Tx Code is|REFUSED|BACK: |READY: |NOT SURE)", l) and "'" not in l]
    status = re.findall(r"STATUS:(\d+):", text)
    print("".join(f"    | {l}\n" for l in kept), end="", flush=True)
    return int(status[-1]) if status else None, "\n".join(kept)


def look(name, *wanted):
    code, text = paste("0")
    return check(f"{name}: block 0", code == 0 and all(w in text for w in wanted), wanted)


def refuses(name, n, reason):
    was = [(str(p), p.lstat().st_ino) for p in sorted(root.rglob("*"))] if root.exists() else None
    code, text = paste(n)
    now = [(str(p), p.lstat().st_ino) for p in sorted(root.rglob("*"))] if root.exists() else None
    check(f"{name}: block {n} refuses, nothing moved", code == 1 and "REFUSED" in text and reason in text and was == now, reason)


def put_back(name, v, full):
    code, text = paste("3")
    must(f"{name}: block 3 puts {v} back", code == 0 and f"BACK: {v} is in Applications" in text and version(app) == full and not (root / f"{v}.app").exists())
    signed = subprocess.run(["codesign", "--verify", "--deep", "--strict", app], capture_output=True, text=True)
    check(f"{name}: the application put back is whole", signed.returncode == 0, signed.stderr.strip()[-200:])


def set_aside(name):
    code, text = paste("4")
    must(f"{name}: block 4 sets aside", code == 0 and "READY: set aside" in text and not root.exists())
    kept = list(library.glob("txcode-5954-6640-stopped-*"))
    check(f"{name}: folder kept, image gone", len(kept) == 1 and (kept[0] / "record.txt").is_file() and not os.path.ismount(kept[0] / "mount"))


def fresh(pad=20):
    for old in library.glob("txcode-5954-6640*"):
        if os.path.ismount(old / "mount"):
            subprocess.run(["hdiutil", "detach", "-force", old / "mount"], check=True, stdout=subprocess.DEVNULL)
        shutil.rmtree(old)
    for old in (app, home / ".txcode", desktop):
        shutil.rmtree(old, ignore_errors=True)
    subprocess.run(["cp", "-cRp", work / "5954.app", app], check=True)
    (user / "attachments/one").mkdir(parents=True)
    (user / "attachments/one/file").write_bytes(b"sample")
    (desktop / "Local Storage").mkdir(parents=True)
    (desktop / "Local Storage/data").write_text("draft")
    (user / "settings.json").write_text("{}\n")
    (user / "server-owner.sqlite").touch()
    with database(db) as link:
        link.executescript("""PRAGMA journal_mode=WAL; CREATE TABLE effect_sql_migrations(migration_id INTEGER);
            INSERT INTO effect_sql_migrations VALUES(133); CREATE TABLE scheduled_tasks(enabled INTEGER);
            CREATE TABLE orchestration_v2_effect_outbox(status TEXT); CREATE TABLE messages(body);
            INSERT INTO messages VALUES('first'); CREATE TABLE padding(x BLOB);""")
        link.execute("INSERT INTO padding WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<?) SELECT randomblob(16000) FROM n", (pad * 62,))
    return live()


def upgraded():
    before = fresh()
    code, text = script(UP)
    must("update", code == 0 and "Terminé" in text)
    with database(db) as link:
        link.execute("INSERT INTO messages VALUES('newer')")
        link.execute("UPDATE effect_sql_migrations SET migration_id=178")
    return before, live()


readers = []


def read_data():
    readers.append(subprocess.Popen(["tail", "-f", db], stdout=subprocess.DEVNULL))


def read_after(full):
    """Reads the data as soon as that version is in Applications."""
    def wait():
        limit = time.monotonic() + 60
        while time.monotonic() < limit:
            try:
                if version(app) == full:
                    return read_data()
            except (OSError, ValueError):
                pass
            time.sleep(0.005)
    return lambda: threading.Thread(target=wait, daemon=True).start()


def leave():
    for one in readers:
        one.kill()
        one.wait()
    readers.clear()


def last():
    return (root / "record.txt").read_text().splitlines()[-1]


def stopped(name, line, code, text, reason="Données ouvertes par tail"):
    leave()
    must(f"{name}: stopped there", code not in (0, None) and last() == line and reason in text, last())


def until_over(name):
    begin = time.monotonic()
    while time.monotonic() - begin < 60:
        if "RUN: OVER" in paste("0")[1]:
            break
    else:
        must(f"{name}: the run ends", False)
    out = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
    left = [l.strip()[:160] for l in out.splitlines() if "txcode-5954-6640" in l or "server-owner.sqlite" in l]
    say(f"MEASURE {name}: block 0 says OVER within {time.monotonic() - begin:.1f}s; programs left on the folder or the lock file: {left}")


def section(name):
    say("==", name)
    faulthandler.dump_traceback_later(900, exit=True)


work.mkdir(parents=True)
proof.mkdir(parents=True, exist_ok=True)
(home / "Downloads").mkdir(exist_ok=True)
must("a clean Mac", not app.exists() and not (home / ".txcode").exists())
image, mount = fetch(OLD), work / "mount"
subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, image], check=True, stdout=subprocess.DEVNULL)
subprocess.run(["ditto", mount / "Tx Code.app", work / "5954.app"], check=True)
subprocess.run(["hdiutil", "detach", mount], check=True, stdout=subprocess.DEVNULL)
fetch(NEW)

section("update, Ctrl-C with the image attached")
before = fresh()
code, text = script(UP, ctrl_c=("DÉBUT aller préparation", 1))
must("Ctrl-C: stopped with the image attached, and no list on screen", code != 0 and os.path.ismount(root / "mount") and "ARRÊT" not in text, last())
look("Ctrl-C", "RUN: OVER", "LAST LINE: DÉBUT aller préparation", f"+ {OLD}  {app}")
refuses("Ctrl-C", "3", "does not call for block 3")
set_aside("Ctrl-C")
same("Ctrl-C: data untouched", before, live())

section("update, seen alive during the silent check, then the window is closed")
before = fresh(1500)
seen = []


def during():
    def ask():
        time.sleep(1)
        for n in "034":
            seen.append(paste(n))
    threading.Thread(target=ask).start()


code, text = script(UP, on={"DÉBUT aller contrôle": during}, hang_up=("DÉBUT aller contrôle", 16))
must("the window was closed during the check", code is None and last() == "DÉBUT aller contrôle", last())
check("alive: block 0 says so, blocks 3 and 4 refuse", len(seen) == 3 and "RUN: STILL ACTIVE" in seen[0][1]
      and all("the run is still active" in s[1] for s in seen[1:]))
until_over("window closed")
set_aside("window closed")
same("window closed: data untouched", before, live())

section("update, killed during the copy")
before = fresh(1500)
code, text = script(UP, kill=("DÉBUT aller copie", 5))
must("killed during the copy", code != 0 and last() == "DÉBUT aller copie", last())
until_over("killed")
set_aside("killed")
same("killed: data untouched", before, live())

section("update, refused before 5954 leaves")
before = fresh()
code, text = script(UP, on={"FIN aller contrôle": read_data})
stopped("retrait refused", "DÉBUT aller retrait", code, text)
look("retrait refused", "RUN: OVER", f"+ {OLD}  {app}", f"- {root}/5954.app")
refuses("retrait refused", "3", "Applications already has")
set_aside("retrait refused")
same("retrait refused: data untouched", before, live())

section("update, refused with Applications empty")
before = fresh()
code, text = script(UP, on={"FIN aller retrait": read_data})
stopped("installation refused", "DÉBUT aller installation", code, text)
look("installation refused", "RUN: OVER", f"- {app}", f"+ {OLD}  {root}/5954.app", f"+ {NEW}  {root}/6640.app")
code, text = script(BACK)
check("the way back is no way out there", code != 0 and "Application absente" in text)
refuses("installation refused", "4", "5954 is not in Applications")
put_back("installation refused", "5954", OLD)
same("installation refused: data untouched", before, live())
set_aside("installation refused")
code, text = script(UP)
check("another day: the whole update passes", code == 0 and "Terminé" in text and version(app) == NEW)

section("update, refused once 6640 is in")
before = fresh()
code, text = script(UP, on={"DÉBUT aller installation": read_after(NEW)})
stopped("last check", "DÉBUT aller installation", code, text)
look("last check", "RUN: OVER", f"+ {NEW}  {app}")
refuses("last check", "3", "Applications already has")
refuses("last check", "4", "5954 is not in Applications")
code, text = script(BACK, "--dry-run")
must("last check: dry run of the way back", code == 0)
code, text = script(BACK)
must("last check: way back", code == 0 and version(app) == OLD)
same("last check: data as before", before, live())

section("way back, refused before 6640 leaves, then again")
before, newer = upgraded()
code, text = script(BACK, on={"FIN retour contrôle": read_data})
stopped("back, retrait refused", "DÉBUT retour retrait", code, text)
look("back, retrait refused", "RUN: OVER", f"+ {NEW}  {app}")
refuses("back, retrait refused", "4", "block 4")
same("back, retrait refused: data untouched", newer, live())
code, text = script(BACK)
must("back, second try", code == 0 and version(app) == OLD)
same("back, second try: data as before", before, live())

section("way back, refused with Applications empty, data not moved")
before, newer = upgraded()
code, text = script(BACK, on={"FIN retour retrait": read_data})
stopped("rangement refused", "DÉBUT retour rangement", code, text)
look("rangement refused", "RUN: OVER", f"- {app}", f"+ {NEW}  {root}/6640.app")
put_back("rangement refused", "6640", NEW)
same("rangement refused: data untouched", newer, live())
code, text = script(BACK)
check("no other way back that day", code != 0 and "Pas de nouvelle tentative" in text)

section("way back, refused with the data back and Applications empty")
before, newer = upgraded()
code, text = script(BACK, on={"FIN retour remise": read_data})
stopped("back, installation refused", "DÉBUT retour installation", code, text)
look("back, installation refused", "RUN: OVER", f"- {app}", f"+ {OLD}  {root}/5954.app")
refuses("back, installation refused", "4", "block 4")
put_back("back, installation refused", "5954", OLD)
same("back, installation refused: data as before", before, live())
same("what 6640 wrote is kept apart", newer, manifest(root / "6640/data", root / "6640/desktop"))

section("way back, refused once 5954 is in")
before, newer = upgraded()
code, text = script(BACK, on={"DÉBUT retour installation": read_after(OLD)})
stopped("back, last check", "DÉBUT retour installation", code, text)
look("back, last check", "RUN: OVER", f"+ {OLD}  {app}")
refuses("back, last check", "3", "Applications already has")
refuses("back, last check", "4", "block 4")
same("back, last check: data as before", before, live())

section("5954 itself: the lock file after a clean and an unclean end, then reopened after block 3")
fresh()
shutil.rmtree(home / ".txcode")
shutil.rmtree(desktop)
user.mkdir(parents=True)
shutil.copyfile(here / "statev2.sqlite", db)
serve_once()
if not (user / "settings.json").exists():
    (user / "settings.json").write_text("{}\n")


def lock_files(when):
    found = {p.name: p.stat().st_size for p in user.glob("server-owner.sqlite*")}
    say(f"MEASURE lock files {when}: {found}")
    return found


open_app(133)
lock_files("while 5954 is open")
look("5954 open", "Tx Code is OPEN")
quit_app()
lock_files("after a clean end")
code, text = script(UP, "--dry-run")
check("a clean end: dry run accepted", code == 0)
open_app(133)
for line in processes():
    with contextlib.suppress(ProcessLookupError):
        os.kill(int(line.split(None, 1)[0]), signal.SIGKILL)
time.sleep(3)
left = lock_files("after a forced end")
code, text = script(UP, "--dry-run")
say("MEASURE dry run after a forced end:", code, "Fichier de verrou inattendu" in text)
check("a forced end: refused only for the lock file, nothing created", not root.exists() and (code == 0 or "Fichier de verrou inattendu" in text))
open_app(133)
quit_app()
lock_files("after reopening and a clean end")
code, text = script(UP, "--dry-run")
check("reopened, then a clean end: dry run accepted", code == 0)
code, text = script(UP, on={"FIN aller retrait": read_data})
stopped("5954 for real", "DÉBUT aller installation", code, text)
put_back("5954 for real", "5954", OLD)
open_app(133)
check("block 4 beside an open 5954", paste("4")[0] == 0 and not root.exists())
quit_app()

say(f"{len(failures)} failed: {failures}" if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
