"""Follows the update sheet on a disposable Mac: published applications, unmodified scripts, invented data."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import pty
import re
import select
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time

from fixture import database, seed, seed_history, snapshot

assert os.environ["GITHUB_ACTIONS"] == "true"
OLD, NEW = "0.1.16-nightly.20261209.5954", "0.1.18-nightly.20261222.6640"
here = Path(__file__).resolve().parent
kit = here.parent / "kit"
home = Path.home()
work = Path(os.environ["RUNNER_TEMP"]) / "work"
proof = Path(os.environ["RUNNER_TEMP"]) / "proof"
app = Path("/Applications/Tx Code.app")
user = home / ".txcode/userdata"
db = user / "statev2.sqlite"
library = home / "Library/Application Support"
root = library / "txcode-5954-6640"
PORT = "9333"
failures = []


def say(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


def check(name, good, detail=""):
    say("PASS" if good else "FAIL", name, detail)
    if not good:
        failures.append(name)
    return good


def must(name, good, detail=""):
    if not check(name, good, detail):
        raise SystemExit(f"stopped at: {name}")


def free():
    s = os.statvfs(home)
    return s.f_bavail * s.f_frsize / 1e9


rates, phases = [], {}


def watch_disk():
    """Whole-disk rate every 10 s, all disks added. The first line of iostat is an average since boot."""
    process = subprocess.Popen(["iostat", "-d", "-w", "10"], stdout=subprocess.PIPE, text=True)
    first = True
    for line in process.stdout:
        cells = line.split()
        if not cells or not re.fullmatch(r"[\d.]+", cells[0]):
            continue
        if not first:
            rates.append((time.monotonic(), sum(map(float, cells[2::3]))))
        first = False


def pace(direction):
    for name in ("copie", "contrôle"):
        begin, end = phases.get(f"DÉBUT {direction} {name}"), phases.get(f"FIN {direction} {name}")
        if begin and end:
            inside = sorted(rate for at, rate in rates if begin + 10 <= at <= end)
            measured = f"disk {sum(inside) / len(inside):.0f} MB/s on average, {inside[len(inside) // 2]:.0f} median, {inside[-1]:.0f} highest" if inside else "too short to sample"
            say(f"PACE {direction} {name}: {end - begin:.0f}s, database {db.stat().st_size / 1e9:.2f} GB, {measured}")


def terminal(*args, answer=None, stop=None):
    """Runs a script on its own terminal device and types the answer when it asks. stop: Ctrl-C this long after that line."""
    say("$", *args)
    begin, low = time.monotonic(), free()
    start_free = low
    pid, fd = pty.fork()
    if pid == 0:
        os.execv("/bin/bash", ["/bin/bash", *map(str, args)])
    seen = b""
    line = b""
    due = None
    while True:
        if due and time.monotonic() > due:
            print("  <- typed: Ctrl-C", flush=True)
            os.write(fd, b"\x03")
            due = None
        if not select.select([fd], [], [], 0.2)[0]:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        seen += chunk
        line += chunk
        while b"\n" in line:
            one, line = line.split(b"\n", 1)
            low = min(low, free())
            phases[one.decode(errors="replace").strip()] = time.monotonic()
            if stop and one.decode(errors="replace").strip() == stop[0]:
                due = time.monotonic() + stop[1]
            print(f"  [{time.monotonic() - begin:7.1f}s {free():6.1f} GB free] {one.decode(errors='replace').rstrip()}", flush=True)
        if answer and b"[oui/N]" in line:
            print("  " + line.decode(errors="replace"), "<- typed:", answer, flush=True)
            os.write(fd, answer.encode() + b"\n")
            answer = None
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    say(f"exit {code} after {time.monotonic() - begin:.1f}s, disk used {start_free - free():.2f} GB, at most {start_free - low:.2f} GB")
    return code, seen.decode(errors="replace")


def maj(command, expected, *texts):
    begin = time.monotonic()
    result = subprocess.run(["python3", kit / "tools/maj.py", command], text=True, capture_output=True)
    print(result.stdout + result.stderr, flush=True)
    good = result.returncode == expected and all(t in result.stdout for t in texts)
    return check(f"maj.py {command} answers {expected} {texts}", good, f"{time.monotonic() - begin:.1f}s")


def version(path):
    return plistlib.loads((path / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]


def processes():
    out = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, check=True).stdout
    return [line.strip() for line in out.splitlines() if f"{app}/" in line]


def schema():
    try:
        with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)) as link:
            return link.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0]
    except sqlite3.Error:
        return None


def open_app(expected):
    """As from the Applications folder. The mock keychain avoids a password dialog nobody can answer here."""
    begin = time.monotonic()
    subprocess.run(["open", "--env", "T3CODE_TELEMETRY_ENABLED=false", "--env", "T3CODE_DISABLE_AUTO_UPDATE=true",
                    "-a", app, "--args", "--use-mock-keychain", f"--remote-debugging-port={PORT}"], check=True)
    runtime = user / "server-runtime.json"
    limit = time.monotonic() + 900
    while time.monotonic() < limit:
        try:
            pid = json.loads(runtime.read_text())["pid"]
            os.kill(pid, 0)
            if schema() == expected and cli("project", "--help", quiet=True)[0] == 0:
                break
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(1)
    else:
        must(f"{version(app)} opens", False)
    check(f"{version(app)} opens, data at {expected}", True, f"{time.monotonic() - begin:.1f}s")


def quit_app():
    begin = time.monotonic()
    asked = subprocess.run(["osascript", "-e", f'tell application "{app}" to quit'], capture_output=True, text=True, timeout=120)
    if asked.returncode:
        say("quit event refused:", asked.stderr.strip())
        for line in processes():
            pid, command = line.split(None, 1)
            if command.startswith(f"{app}/Contents/MacOS/") and "--remote-debugging-port" in command:
                os.kill(int(pid), signal.SIGTERM)
    while processes() and time.monotonic() - begin < 120:
        time.sleep(0.5)
    must("the application is closed", not processes(), f"{time.monotonic() - begin:.1f}s {processes()}")


def cli(*args, quiet=False):
    contents = app / "Contents"
    exe = plistlib.loads((contents / "Info.plist").read_bytes())["CFBundleExecutable"]
    result = subprocess.run([contents / "MacOS" / exe, contents / "Resources/app.asar/apps/server/dist/bin.mjs", *args],
                            env=dict(os.environ, ELECTRON_RUN_AS_NODE="1", T3CODE_TELEMETRY_ENABLED="false"),
                            cwd=home, capture_output=True, text=True, timeout=180)
    if not quiet:
        say("cli", *args, "->", result.returncode, result.stdout.strip()[-600:], result.stderr.strip()[-600:])
    return result.returncode, result.stdout.strip()


def show(name, *wanted):
    result = subprocess.run(["node", here / "view.mjs", PORT, proof / f"{name}.png", json.dumps(wanted)],
                            capture_output=True, text=True, timeout=600)
    print(result.stdout + result.stderr, flush=True)
    check(f"{name}: the window shows the threads and messages", result.returncode == 0)


SKIP = {0: {"server-owner.sqlite", "logs", "browser-artifacts", "server-browser"}}
KEEP = re.compile(r"\A(?:Local Storage|IndexedDB|WebStorage|Local State|Preferences|Cookies(?:-.*)?|Session Storage|Network)\Z")


def manifest(data, desktop):
    """Every saved file: size, rights, date and SHA-256. Written apart from the script's own list on purpose."""
    found = {}
    for i, base in enumerate((data, desktop)):
        for folder, folders, files in os.walk(base):
            if Path(folder) == base:
                keep = (lambda n: n not in SKIP[0]) if i == 0 else KEEP.match
                folders[:] = [n for n in folders if keep(n)]
                files = [n for n in files if keep(n)]
            for name in folders + files:
                path = Path(folder) / name
                s = path.lstat()
                key = f"{i}/{path.relative_to(base)}"
                if stat.S_ISREG(s.st_mode):
                    digest = hashlib.sha256()
                    with path.open("rb") as f:
                        while block := f.read(1 << 22):
                            digest.update(block)
                    found[key] = [s.st_size, oct(s.st_mode), int(s.st_mtime), digest.hexdigest()]
                else:
                    found[key] = [oct(s.st_mode)]
    return found


def live():
    return manifest(user, library / "txcode-v2")


def same(name, one, two):
    odd = sorted(k for k in one.keys() | two.keys() if one.get(k) != two.get(k))
    check(name, one and not odd, f"{len(one)} entries, {len(odd)} different {odd[:6]}")


def archive(when):
    same(f"the 5954 archive is byte for byte the data from before, {when}", before, manifest(root / "5954/data", root / "5954/desktop"))


def serve_once():
    """5954 brings the sample database to its own version without a window, before any window caches a thread list."""
    contents = app / "Contents"
    exe = contents / "MacOS" / plistlib.loads((contents / "Info.plist").read_bytes())["CFBundleExecutable"]
    with (work / "serve.log").open("wb") as log:
        process = subprocess.Popen([exe, contents / "Resources/app.asar/apps/server/dist/bin.mjs", "serve", "--host", "127.0.0.1", "--port", "4557"],
                                   env=dict(os.environ, ELECTRON_RUN_AS_NODE="1", T3CODE_TELEMETRY_ENABLED="false"), cwd=home, stdout=log, stderr=log)
        limit = time.monotonic() + 120
        while schema() != 133 and process.poll() is None and time.monotonic() < limit:
            time.sleep(1)
        time.sleep(5)
        process.terminate()
        process.wait(timeout=60)
    must("5954 brings the sample to 133", schema() == 133)


def disk(path, when):
    """The scripts give up when one 16 MB read takes over 5 s. Says how this disk behaves, first 4 GB, cache off."""
    slow, count, begin = [], 0, time.monotonic()
    with path.open("rb", buffering=0) as f:
        fcntl.fcntl(f, 48, 1)
        while count < 256:
            t = time.monotonic()
            if not f.read(16 << 20):
                break
            slow.append(time.monotonic() - t)
            count += 1
    say(f"disk {when}: {count * 16 / 1024:.1f} GB read in {time.monotonic() - begin:.0f}s, slowest 16 MB reads {[round(x, 2) for x in sorted(slow)[-4:]]} s")


def reader():
    """Tx Code closed, another program still reading the database: only the real lsof can tell."""
    process = subprocess.Popen(["tail", "-f", db], stdout=subprocess.DEVNULL)
    try:
        time.sleep(1)
        code, text = terminal(kit / "oneoff/update-6640.sh", "--dry-run")
        check("real lsof: a program holding the data stops the script, nothing created",
              code != 0 and f"Données ouvertes par tail (PID {process.pid})" in text and "essai 3 sur 3" in text and not root.exists())
    finally:
        process.kill()
        process.wait()


@contextlib.contextmanager
def busy():
    """Another program that keeps writing to the disk, 1 MB at a time, at ordinary priority."""
    if os.environ["MODE"] != "busy":
        yield
        return
    code = ("import fcntl,os,sys\nf=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT);fcntl.fcntl(f,48,1);b=os.urandom(1<<20);n=0\n"
            "while True: os.lseek(f,(n*7919%2800)<<20,0);n+=1;os.write(f,b)")
    other = subprocess.Popen(["python3", "-c", code, work / "other"])
    try:
        time.sleep(2)
        yield
        must("the other program was writing all along", other.poll() is None)
    finally:
        other.kill()
        other.wait()


def stopped_update():
    """Ctrl-C while the image is attached, then exactly the block written for the desk."""
    code, text = terminal(kit / "oneoff/update-6640.sh", answer="oui", stop=("DÉBUT aller préparation", 1))
    must("the update is stopped with the image attached", code != 0 and os.path.ismount(root / "mount") and version(app) == OLD)
    same("live data unchanged by the stopped update", before, live())
    code, text = terminal(kit / "oneoff/update-6640.sh")
    check("the update alone refuses a second try", code != 0 and "Pas de nouvelle tentative" in text)
    kept = sum(1 for _ in root.rglob("*") if "mount" not in _.parts)
    block = re.search(r"```bash\n(.*?)```", (kit / "oneoff/after-a-stop.md").read_text(), re.S).group(1)
    def steps(shell, **broken):
        """The block as written, with some of the tools it might call made to fail."""
        tools = work / "broken"
        shutil.rmtree(tools, ignore_errors=True)
        tools.mkdir()
        for name, code in broken.items():
            (tools / name).write_text(f"#!/bin/sh\nexit {code}\n")
            (tools / name).chmod(0o755)
        got = subprocess.run([shell, "-c", block], capture_output=True, text=True, env=dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}"))
        print(got.stdout + got.stderr, flush=True)
        return got

    def refused(name, got):
        check(f"the written steps refuse: {name}", got.returncode != 0 and "READY" not in got.stdout and root.exists() and os.path.ismount(root / "mount"))

    with (root / "record.txt").open() as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        refused("the record is still held, lsof failing", steps("zsh", lsof=1))
    refused("the image cannot be detached", steps("zsh", lsof=1, mount=1, hdiutil=1))
    refused("detach says yes and the image stays", steps("zsh", lsof=1, mount=1, hdiutil=0))
    result = steps("zsh", lsof=1, mount=1)
    aside = list(library.glob("txcode-5954-6640-stopped-*"))
    must("the written steps set the folder aside", result.returncode == 0 and "READY" in result.stdout and not root.exists()
         and len(aside) == 1 and not os.path.ismount(aside[0] / "mount"))
    check("nothing in the folder set aside is lost", sum(1 for _ in aside[0].rglob("*")) >= kept, kept)
    again = subprocess.run(["bash", "-c", block], capture_output=True, text=True)
    check("the written steps do nothing without a stopped update", again.returncode != 0 and "READY" not in again.stdout)
    maj("avant", 0, "vous pouvez installer")


def stopped_back():
    code, text = terminal(kit / "oneoff/back-to-5954.sh", answer="oui", stop=("DÉBUT retour copie", 6))
    must("the way back is stopped during its copy", code != 0 and version(app) == NEW and (root / "restore/data/statev2.sqlite").exists())
    same("live data unchanged by the stopped way back", newer, live())
    result = subprocess.run(["bash", "-c", re.search(r"```bash\n(.*?)```", (kit / "oneoff/after-a-stop.md").read_text(), re.S).group(1)], capture_output=True, text=True)
    check("the update's written steps refuse a stopped way back", result.returncode != 0 and root.exists())
    code, text = terminal(kit / "oneoff/back-to-5954.sh", "--dry-run")
    must("dry run of the second way back", code == 0 and (root / "restore").exists())


def fetch(v, *extra):
    name = f"Tx-Code-{v}-x64.dmg"
    subprocess.run(["curl", "-fL", "-sS", "--retry", "3", "--output-dir", home / "Downloads", "-O",
                    f"https://github.com/Coriou/txcode/releases/download/v{v}/{name}"], check=True)
    return home / "Downloads" / name


work.mkdir(parents=True)
proof.mkdir(parents=True, exist_ok=True)
(home / "Downloads").mkdir(exist_ok=True)
threading.Thread(target=watch_disk, daemon=True).start()
must("a clean Mac", not app.exists() and not (home / ".txcode").exists() and not (library / "txcode-v2").exists())
say(f"{free():.1f} GB free")

say("== 5954 installed, opened, closed")
image = fetch(OLD)
mount = work / "mount"
subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, image], check=True, stdout=subprocess.DEVNULL)
subprocess.run(["ditto", mount / "Tx Code.app", app], check=True)
subprocess.run(["hdiutil", "detach", mount], check=True, stdout=subprocess.DEVNULL)
must("5954 is in Applications", version(app) == OLD)
user.mkdir(parents=True)
shutil.copyfile(here / "statev2.sqlite", db)
serve_once()
say("== generated history added while closed")
seed(db)
seed_history(home, user)
pad = int(os.environ["PAD_MB"])
begin = time.monotonic()
with database(db) as link:
    link.execute("CREATE TABLE padding (x BLOB)")
for _ in range(pad // 500):
    with database(db) as link:
        link.execute("INSERT INTO padding WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<32768) SELECT randomblob(16000) FROM n")
say(f"database {db.stat().st_size / 1e9:.2f} GB, padded in {time.monotonic() - begin:.0f}s, {free():.1f} GB free")
say("== 5954 opened, writes, closed")
open_app(133)
folder = work / "sample project"
folder.mkdir()
subprocess.run(["git", "init", "-q", folder], check=True)
must("5954 adds a project", cli("project", "add", str(folder), "--title", "Made by 5954")[0] == 0)
code, thread = cli("thread", "start", str(folder), "A message written through 5954", "--title", "Thread made by 5954",
                   "--provider", "codex", "--model", "gpt-5")
own = check("5954 starts a thread itself", code == 0)
thread = thread.splitlines()[-1] if own else None
if own:
    time.sleep(10)
    cli("thread", "show", thread)
quit_app()

say("== the sheet, preparation")
fetch(NEW)
open_app(133)
wanted = [["Release launch check", "The release opens and shows this thread."], ["thread-1", "Example 7"]]
if own:
    wanted.append(["Thread made by 5954", "A message written through 5954"])
show("5954-before", *wanted)
maj("avant", 1, "ouvert", "tâches programmées encore actives : 2")
quit_app()
with database(db) as link:
    link.execute("UPDATE scheduled_tasks SET enabled=0")
open_app(133)
maj("avant", 0, "Quittez Tx Code")
maj("avant", 0, "Quittez Tx Code")

say("== refusals with the real application")
for extra in ([], ["--dry-run"]):
    code, text = terminal(kit / "oneoff/update-6640.sh", *extra, answer="oui")
    check(f"Tx Code open stops the script {extra}, nothing created", code != 0 and "n'a rien changé" in text and not root.exists())
    check("the reason shown is the open application", "Tx Code ouvert" in text)
quit_app()
reader()

say("== the sheet, installation")
maj("avant", 0, "vous pouvez installer")
before = live()
disk(db, "before the update")
rows = snapshot(db, 133)
code, text = terminal(kit / "oneoff/update-6640.sh", "--dry-run")
must("dry run", code == 0 and "Simulation réussie. Rien n'a été changé." in text and not root.exists())
if os.environ["MODE"] == "stops":
    stopped_update()
with busy():
    code, text = terminal(kit / "oneoff/update-6640.sh", answer="oui")
pace("aller")
must("update", code == 0 and "Terminé" in text)
must("6640 is in Applications, 5954 aside", version(app) == NEW and version(root / "5954.app") == OLD)
same("live data unchanged by the update", before, live())
archive("after the update")

say("== 6640")
open_app(178)
show("6640", *wanted)
maj("apres", 0, "Tout est là")
archive("after the check with 6640 open")
check("6640 adds a project", cli("project", "add", str(work), "--title", "Made by 6640")[0] == 0)
if own:
    check("6640 takes a message in the old thread", cli("thread", "send", thread, "A message written through 6640")[0] == 0)
    time.sleep(10)
quit_app()
say(f"{db.stat().st_size / 1e9:.2f} GB database, {free():.1f} GB free")
maj("apres", 0, "Tout est là")
archive("after the check with 6640 closed")
newer = live()

say("== the way back")
disk(root / "5954/data/statev2.sqlite", "before the way back")
code, text = terminal(kit / "oneoff/back-to-5954.sh", "--dry-run")
must("dry run of the way back", code == 0 and "Simulation réussie. Rien n'a été changé." in text)
if os.environ["MODE"] == "stops":
    stopped_back()
with busy():
    code, text = terminal(kit / "oneoff/back-to-5954.sh", answer="oui")
pace("retour")
must("way back", code == 0 and "Terminé" in text)
check("the stopped way back is kept", len(list(root.glob("arret-*/restore/data/statev2.sqlite"))) == (os.environ["MODE"] == "stops"))
must("5954 is in Applications, 6640 aside", version(app) == OLD and version(root / "6640.app") == NEW)
same("live data is byte for byte the data from before", before, live())
same("what 6640 wrote is kept apart, whole", newer, manifest(root / "6640/data", root / "6640/desktop"))
archive("after the way back")
open_app(133)
show("5954-after", *wanted)
if own:
    cli("thread", "show", thread)
quit_app()
check("5954 has the same projects, threads, messages, steps and schedules", snapshot(db, 133) == rows)
archive("after 5954 opened again")
code, text = terminal(kit / "oneoff/back-to-5954.sh", answer="oui")
check("a second way back is refused", code != 0 and "Pas de nouvelle tentative" in text)
shutil.copyfile(root / "record.txt", proof / "record.txt")

say(f"{len(failures)} failed: {failures}" if failures else "ALL PASSED")
sys.exit(1 if failures else 0)
