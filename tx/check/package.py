"""Opens a profile made by Tx Code 5954 in the package just built. Invented data, on a throwaway runner only.

package.py <dmg> <version> <wrong>: with `wrong` other than "right", the package was built with one
deliberate mistake, and the run succeeds only if the checks meant to catch it do."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import time
import urllib.request

assert os.environ["GITHUB_ACTIONS"] == "true"
dmg, version, wrong = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
OLD = "0.1.16-nightly.20261209.5954"
OLD_SHA = "f83200842769fe7fd2bae27d5b520587f5cf93d5670191919cf609ecc3cf5c0a"
CATCHES = {
    "right": set(),
    "data": {"the expected server started", "decoy .t3 unchanged", "the threads are listed", "the alert choices are kept",
             "the alert choices outlive upstream's own save", "the saved connection is read",
             "threads and messages are unchanged in the database"},
    "profile": {"decoy t3code-v2 unchanged", "local storage is kept"},
    "feed": {"the package has no update address", "our updater script accepts it"},
    "name": {"the saved connection is read", "no other keychain item appears",
             "both use the same keychain item", "exact package name", "our updater script accepts it"},
}[wrong]
PORT = "9333"
here = Path(__file__).resolve().parent
repo = here.parent.parent
work = Path(os.environ["RUNNER_TEMP"]) / "check"
proof = work / "proof"
home = Path.home()
support = home / "Library/Application Support"
data, profile = home / ".txcode", support / "txcode-v2"
user = data / "userdata"
decoys = {".t3": home / ".t3", "t3code-v2": support / "t3code-v2", "T3 Code (Alpha)": support / "T3 Code (Alpha)"}
ALERTS = dict(notifyOnTurnCompleted=False, notifyOnFailure=True, notifyOnApprovalRequested=True,
              notifyOnUserInputRequested=False, notificationFocusRule="unfocused", notificationForegroundKinds=None)
CONNECTION = dict(environmentId="sample-environment", label="Sample machine")
CATALOG = dict(
    schemaVersion=1,
    targets=[dict(_tag="BearerConnectionTarget", connectionId="sample", **CONNECTION)],
    profiles=[dict(_tag="BearerConnectionProfile", connectionId="sample", **CONNECTION,
                   httpBaseUrl="https://sample.example.invalid", wsBaseUrl="wss://sample.example.invalid")],
    credentials=[dict(connectionId="sample", credential=dict(_tag="BearerConnectionCredential", token="invented"))],
    remoteDpopTokens=[], disabledEnvironmentIds=["sample-environment"], pinnedEnvironmentIds=[])
results = {}


def say(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


def check(name, good, detail=""):
    results[name] = bool(good)
    say("PASS" if good else "FAIL", name, "|", str(detail)[:900])


def attempt(name, action):
    try:
        check(name, *action())
    except Exception as error:
        check(name, False, f"{type(error).__name__}: {error}")


def run(*command, **options):
    return subprocess.run([str(part) for part in command], capture_output=True, text=True, timeout=300, **options)


def must(*command):
    done = run(*command)
    if done.returncode:
        raise RuntimeError(f"{command[0]} {command[1]}: {done.stderr[-400:]}")
    return done.stdout


# ---- packages


def install(file, name):
    mount = work / f"mount-{name}"
    must("hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mount, file)
    (source,) = mount.glob("*.app")
    must("ditto", source, work / name / source.name)
    must("hdiutil", "detach", mount)
    return work / name / source.name


def plist(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())


def identity(app):
    """What macOS knows the app and its helpers by."""
    keys = ("CFBundleIdentifier", "CFBundleName", "CFBundleDisplayName", "CFBundleExecutable")
    found = {"app": app.name, "links": sorted(s for t in plist(app)["CFBundleURLTypes"] for s in t["CFBundleURLSchemes"])}
    for info in sorted(app.rglob("*.app/Contents/Info.plist")) + [app / "Contents/Info.plist"]:
        inner = info.parent.parent
        found[str(inner.relative_to(app))] = [plistlib.loads(info.read_bytes()).get(key) for key in keys]
    return found


def packaged_manifest(app):
    with (app / "Contents/Resources/app.asar").open("rb") as file:
        _, header_size, _, length = struct.unpack("<4I", file.read(16))
        entry = json.loads(file.read(length))["files"]["package.json"]
        file.seek(8 + header_size + int(entry["offset"]))
        return json.loads(file.read(entry["size"]))


def cli(app, *args):
    return run(app / "Contents/MacOS" / plist(app)["CFBundleExecutable"], app / "Contents/Resources/app.asar/apps/server/dist/bin.mjs", *args,
               cwd=home, env=dict(os.environ, ELECTRON_RUN_AS_NODE="1"))


# ---- a real, temporary keychain


def keychain(name):
    path, password = work / f"{name}.keychain-db", secrets.token_hex(16)
    must("security", "create-keychain", "-p", password, path)
    must("security", "set-keychain-settings", path)
    must("security", "unlock-keychain", "-p", password, path)
    must("security", "list-keychains", "-d", "user", "-s", path)
    must("security", "default-keychain", "-d", "user", "-s", path)
    return path, password


def item_names(text):
    # A service without a text account must never borrow the next item's account.
    pairs = []
    for record in re.split(r"^class:", text, flags=re.M):
        fields = dict(re.findall(r'"(svce|acct)"<blob>="(.*)"', record))
        if "svce" in fields and "acct" in fields:
            pairs.append((fields["svce"], fields["acct"]))
    return sorted(pairs)


def items(path):
    return item_names(must("security", "dump-keychain", path))


def share(path, password, service, account, *allowed):
    """Unsigned packages differ in signature, so macOS would ask before the second reads the first's item. Nobody is there to answer."""
    hashes = [re.search(r"^CDHash=(\w+)", run("codesign", "-dvvv", app).stderr, re.M)[1] for app in allowed]
    must("security", "add-generic-password", "-A", "-s", service, "-a", account, "-w", secrets.token_urlsafe(16), path)
    must("security", "set-generic-password-partition-list", "-s", service, "-a", account,
         "-S", ",".join(["apple-tool:", "apple:", "unsigned:", *(f"cdhash:{h}" for h in hashes)]), "-k", password, path)


# ---- the running app


def processes():
    """Ids of what runs from either package. Command names only, never arguments."""
    lines = must("ps", "-axww", "-o", "pid=,comm=").splitlines()
    return [int(line.split(None, 1)[0]) for line in lines if f"{work}/" in line]


def page(expression):
    answer = json.loads(run("node", here / "page.mjs", PORT, expression).stdout or '{"error":"no answer"}')
    if "error" in answer:
        raise RuntimeError(answer["error"])
    return answer["value"]


def wait(probe, seconds):
    end = time.monotonic() + seconds
    while True:
        try:
            if value := probe():
                return value
        except Exception:
            pass
        if time.monotonic() > end:
            return None
        time.sleep(0.5)


def start(app):
    assert not processes()
    for folder in (user, decoys[".t3"] / "userdata"):
        (folder / "server-runtime.json").unlink(missing_ok=True)
    flags = ["--env", "T3CODE_TELEMETRY_ENABLED=false", "--env", "T3CODE_DISABLE_AUTO_UPDATE=true"] if app == old else []
    must("open", *flags, "-a", app, "--args", f"--remote-debugging-port={PORT}")
    shown = wait(lambda: page("!!window.desktopBridge && document.querySelectorAll('li[data-thread-item]').length"), 90)
    say("started", app.parent.name, "threads in view:", shown)


def stop(app):
    run("osascript", "-e", f'tell application "{app}" to quit')
    if not wait(lambda: not processes(), 25):
        say("asked to stop by signal")
        for pid in processes():
            os.kill(pid, signal.SIGTERM)
    assert wait(lambda: not processes(), 30), "still running"


def picture(name):
    run("screencapture", "-x", proof / f"{wrong}-{name}.png")


def files(base):
    return {str(f.relative_to(base)): (f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "") for f in base.rglob("*")}


def threads():
    with sqlite3.connect(f"file:{user / 'statev2.sqlite'}?mode=ro", uri=True) as db:
        kept = ("title", "projectId", "pinnedAt", "archivedAt", "settledAt", "modelSelection")
        found = {i: [json.loads(p).get(k) for k in kept] for i, p in db.execute("SELECT thread_id,payload_json FROM orchestration_v2_projection_threads")}
        texts = {i: json.loads(p).get("text") for i, p in db.execute("SELECT message_id,payload_json FROM orchestration_v2_projection_messages")}
        return db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0], found, texts


def sample(database):
    database.parent.mkdir(parents=True)
    fixture = (repo / "scripts/fixtures/desktop-launch/statev2.sqlite").read_bytes()
    if database.is_relative_to(decoys[".t3"]):
        # The fixture contains this ID in its event history, projections and indexes.
        # Keep the byte length and sort order, and check SQLite before the app sees it.
        fixture = fixture.replace(b"launch-check-thread", b"launch-decoy-thread")
    database.write_bytes(fixture)
    # One thread belongs to 5954's own Oh My Pi, which upstream does not know.
    omp, thread = json.dumps(dict(instanceId="omp", model="sample/sample-model")), ("launch-check-thread",)
    if database.is_relative_to(decoys[".t3"]):
        thread = ("launch-decoy-thread",)
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("SELECT count(*) FROM orchestration_v2_projection_threads WHERE thread_id=?", thread).fetchone() == (1,)
        db.execute("""UPDATE orchestration_v2_projection_threads SET provider_instance_id='omp', default_provider='omp',
            payload_json=json_set(payload_json, '$.providerInstanceId', 'omp', '$.modelSelection', json(?)) WHERE thread_id=?""", (omp, *thread))
        db.execute("UPDATE projection_threads SET model_selection_json=? WHERE thread_id=?", (omp, *thread))
    db.close()


def forget():
    for folder in (data, profile):
        shutil.rmtree(folder, ignore_errors=True)


# ---- the run

proof.mkdir(parents=True)
assert not any(folder.exists() for folder in (data, profile, *decoys.values())), "not a clean Mac"
old_dmg = work / "old.dmg"
must("curl", "-fsSL", "--retry", "3", "-o", old_dmg, f"https://github.com/Coriou/txcode/releases/download/v{OLD}/Tx-Code-{OLD}-x64.dmg")
assert hashlib.sha256(old_dmg.read_bytes()).hexdigest() == OLD_SHA
old, new = install(old_dmg, "old"), install(dmg, "new")

say("===== the package")
before, after = identity(old), identity(new)
for key in sorted({*before, *after}):
    say("5954 " if before.get(key) == after.get(key) else "DIFF ", key, before.get(key), "" if before.get(key) == after.get(key) else f"-> {after.get(key)}")
check("ids, names, helpers and links are 5954's", before == after)
manifests = [packaged_manifest(app) for app in (old, new)]
say("packaged name and productName:", [(m.get("name"), m.get("productName")) for m in manifests])
check("exact package name", all(m["name"] == "t3code" and "productName" not in m for m in manifests))
commit = must("git", "rev-parse", "--short=12", "HEAD").strip()
check("expected version and commit", manifests[1]["version"] == version and manifests[1]["t3codeCommitHash"] == commit, commit)
feeds = [str(f.relative_to(new)) for f in new.rglob("*app-update.yml")]
check("the package has no update address", not feeds, feeds)
sys.path.insert(0, str(repo / "tx"))
from move import identity as check_bundle


def accepts(expected):
    try:
        check_bundle(new.resolve(), {"version": expected, "commit": must("git", "rev-parse", "HEAD").strip()}, "0" * 40, staged=True)
        return True
    except (ValueError, KeyError, subprocess.CalledProcessError):
        return False


check("our updater script accepts it", dmg.name == f"Tx-Code-{version}-x64.dmg" and accepts(version), dmg.name)
check("our updater script refuses another version", not accepts(OLD))

say("===== the keychain item each makes by itself")
assert item_names('''class: "genp"
    "svce"<blob>="MetadataKeychain"
class: "genp"
    "acct"<blob>="account"
    "svce"<blob>="service"
class: "genp"
    "acct"<blob>="unrelated"
''') == [("service", "account")]
names = {}
for label, app in (("old", old), ("new", new)):
    path, _ = keychain(f"alone-{label}")
    sample(user / "statev2.sqlite")
    start(app)
    if label == "new":
        check("desktop updates disabled by default", page("window.desktopBridge.getUpdateState()")["status"] == "disabled")
    say("saves a connection:", wait(lambda: page(f"window.desktopBridge.setConnectionCatalog({json.dumps(json.dumps(CATALOG))})"), 60))
    names[label] = items(path)
    say("KEYCHAIN ITEM", label, names[label])
    if not names[label]:
        picture(f"alone-{label}")
    stop(app)
    forget()
    for folder in decoys.values():
        shutil.rmtree(folder, ignore_errors=True)
check("both use the same keychain item", names["old"] == names["new"] == [("t3code Safe Storage", "t3code Key")], names)

say("===== 5954 makes the profile")
path, password = keychain("shared")
((service, account),) = names["old"]
share(path, password, service, account, old, new)
sample(user / "statev2.sqlite")
sample(decoys[".t3"] / "userdata/statev2.sqlite")
(decoys[".t3"] / "userdata/settings.json").write_text('{"defaultTheme":"example"}')
for folder in (decoys["t3code-v2"], decoys["T3 Code (Alpha)"]):
    folder.mkdir()
    (folder / "Preferences").write_text('{"decoy":true}')
    (folder / "Local State").write_text("{}")
start(old)
assert page(f"""(async () => {{
  const bridge = window.desktopBridge;
  await bridge.setClientSettings({{ ...(await bridge.getClientSettings() ?? {{}}), notificationMode: "notifications", ...{json.dumps(ALERTS)} }});
  localStorage.setItem("t3code:tx-check", "kept");
  return bridge.setConnectionCatalog({json.dumps(json.dumps(CATALOG))});
}})()""")
time.sleep(3)
stop(old)
saved = json.loads((user / "client-settings.json").read_text())
assert {key: saved.get(key) for key in ALERTS} == ALERTS, saved
assert "encryptedCatalog" in (user / "connection-catalog.json").read_text()
assert items(path) == names["old"], items(path)
schema, old_threads, old_texts = threads()
assert "omp" in json.dumps(old_threads["launch-check-thread"]), old_threads
still = {name: files(folder) for name, folder in decoys.items()}
say("schema", schema, "threads", len(old_threads), "messages", len(old_texts), "decoy files", {k: len(v) for k, v in still.items()})

say("===== the new package opens it")
start(new)
picture("opened")
def listed():
    shown = page("[...document.querySelectorAll('li[data-thread-item]')].map(r => r.dataset.threadItem)")
    return sorted(item.split(":", 1)[1] for item in shown) == sorted(old_threads), shown


attempt("the threads are listed", listed)
attempt("the expected server started", lambda: ((value := json.loads((user / "server-runtime.json").read_text())["serverVersion"]) == version, value))
attempt("the sidebar logo says Tx", lambda: (page("!!document.querySelector('svg[aria-label=\"Tx\"]')"), ""))
attempt("an old Oh My Pi thread opens with its text", lambda: (page("[...document.querySelectorAll('li[data-thread-item]')].find((r) => r.innerText.includes('Release launch check')).querySelector('a,button,[role=button]').click()") or
                                                 wait(lambda: page("document.body.innerText.includes('The release opens and shows this thread.')"), 40), ""))
attempt("local storage is kept", lambda: ((value := page("localStorage.getItem('t3code:tx-check')")) == "kept", value))
attempt("the alert choices are kept", lambda: ((value := page("window.txAlerts.get()")) == ALERTS, value))


def save_again():
    mode = page("(async () => { const b = window.desktopBridge; const s = await b.getClientSettings(); await b.setClientSettings(s); return s.notificationMode; })()")
    left = json.loads((user / "tx-alerts.json").read_text())
    return mode == "notifications" and left == ALERTS and page("window.txAlerts.get()") == ALERTS, (mode, left)


attempt("the alert choices outlive upstream's own save", save_again)


def connection():
    read = json.loads(page("window.desktopBridge.getConnectionCatalog()") or "{}")
    lost = [f.name for f in user.glob("*.undecryptable")]
    return all(read.get(k) == CATALOG[k] for k in ("targets", "profiles", "credentials")) and not lost, (sorted(read), lost)


attempt("the saved connection is read", connection)
attempt("no other keychain item appears", lambda: (items(path) == names["old"], items(path)))


def feed():
    request = urllib.request.Request("http://127.0.0.1:3770/usage.json", headers={"Host": "sample.ts.net", "Tailscale-User-Login": "sample"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status == 200 and "limits" in json.loads(response.read()), response.status


attempt("the usage feed answers", feed)
picture("used")
stop(new)


if wrong == "right":
    # Exercise both real entry points against the seeded upstream profile.
    official = decoys[".t3"]
    alias = work / "alias"
    alias.symlink_to(official)
    launcher = data / "bin/t3"
    binary = new / "Contents/MacOS" / plist(new)["CFBundleExecutable"]
    dangling = work / "dangling"
    dangling.symlink_to(official / "not-created")
    for target in (official, alias, alias / "new", home / ".T3", dangling):
        for command in ([binary], [launcher, "theme", "clear"]):
            result = run(*command, env=dict(os.environ, T3CODE_HOME=str(target)))
            check(f"{command[0].name} refuses {target.name}", result.returncode == 78 and
                  "Refusing to use T3 Code data" in result.stderr, result.stderr[-200:])
    for name, inherited, extra, status in (
        ("default", None, [], 0),
        ("app home", data, [], 0),
        ("safe override", official, ["--base-dir", work / "separate"], 0),
        ("explicit upstream", data, ["--base-dir", official], 78),
        ("explicit dangling", data, ["--base-dir", dangling], 78),
    ):
        env = dict(os.environ)
        if inherited:
            env["T3CODE_HOME"] = str(inherited)
        done = run(launcher, "theme", "clear", *extra, cwd=work, env=env)
        check("launcher " + name, done.returncode == status, done.stderr[-200:])
    checkout = work / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text("gitdir: ../repo/.git/worktrees/checkout\n")
    (checkout / ".t3").symlink_to(official)
    for label, args in (
        ("worktree pairing", ["pair"]),
        ("service launcher", ["__service-launcher", "--base-dir", official]),
    ):
        result = run(launcher, *args, cwd=checkout)
        check(label + " refused", result.returncode == 78 and
              "Refusing to use T3 Code data" in result.stderr, result.stderr[-200:])
    official.rename(work / "saved")
    official.symlink_to(work / "unmounted")
    try:
        check("version ignores offline upstream", run(launcher, "--version", cwd=work).returncode == 0)
        check("offline destination refused", run(launcher, "theme", "clear", "--base-dir",
              work / "unmounted", cwd=work).returncode == 78)
    finally:
        official.unlink()
        (work / "saved").rename(official)
    data.rename(work / "normal")
    data.symlink_to(official)
    try:
        check("default link refused before startup", run(binary).returncode == 78)
        check("default link refused by CLI", run(work / "normal/bin/t3", "theme", "clear").returncode == 78)
    finally:
        data.unlink()
        (work / "normal").rename(data)
    # A damaged choice leaves both writers available and the first copy intact.
    alerts = user / "tx-alerts.json"
    client = user / "client-settings.json"
    backup = user / "client-settings.before-alerts.json"
    original = backup.read_bytes()
    check("original saved before edits", json.loads(original) == saved)
    good = alerts.read_bytes()
    alerts.write_text("{")
    start(new)
    try:
        page('document.querySelector("[aria-label=Settings]")?.click()')
        check("default alert guidance", wait(lambda: page(
            'document.body.innerText.includes("client-settings.before-alerts.json") && document.body.innerText.includes("Failure alerts")'), 15))
        check("both saves succeed", page("""(async () => {
          const b = window.desktopBridge;
          const settings = await b.getClientSettings();
          const results = await Promise.allSettled([
            b.setClientSettings({...settings, inAppNotificationsEnabled: !settings.inAppNotificationsEnabled}),
            window.txAlerts.set({notifyOnUserInputRequested: false})
          ]);
          return results.every(r => r.status === "fulfilled");
        })()"""))
    finally:
        stop(new)
    check("saved new choice", json.loads(alerts.read_text())["notifyOnUserInputRequested"] is False)
    check("original unchanged", backup.read_bytes() == original)
    alerts.write_bytes(good)
    # Take the port immediately after exit. A collision must not prevent startup.
    with socket.socket() as previous:
        previous.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        previous.bind(("127.0.0.1", 3770))
        previous.listen()
        start(new)
        attempt("later saves preserve choices", save_again)
        attempt("a busy feed port does not prevent startup", listed)
        stop(new)
    start(new)
    attempt("the feed takes over port 3770 after restart", feed)
    stop(new)
    # Replay an older flat profile with just one approval opt-in.
    backup.rename(work / "first-copy")
    alerts.rename(work / "first-choices")
    client.rename(work / "first-settings")
    client.write_text('{"notificationMode":"off","notifyOnApprovalRequested":true}')
    start(new)
    try:
        check("unversioned approval enabled", page("window.txAlerts.get().notifyOnApprovalRequested") and
              page("window.desktopBridge.getClientSettings().then(s=>s.notificationMode)") == "notifications")
    finally:
        stop(new)
        (work / "first-copy").replace(backup)
        (work / "first-choices").replace(alerts)
        (work / "first-settings").replace(client)


def same_threads():
    now, found, texts = threads()
    return now > schema and found == old_threads and texts == old_texts, f"schema {schema} -> {now}"


attempt("threads and messages are unchanged in the database", same_threads)
for command in (("update",), ("install",)):
    done = cli(new, *command)
    say("t3", *command, "-> exit", done.returncode, (done.stdout + done.stderr).strip()[-300:])
    check(f"t3 {command[0]} is refused", done.returncode != 0 and "Tx Code does not" in done.stdout + done.stderr)
for name, folder in decoys.items():
    now = files(folder)
    changed = sorted(k for k in {*now, *still[name]} if now.get(k) != still[name].get(k))
    check(f"decoy {name} unchanged", not changed, f"{len(changed)} changed {changed[:6]}")

failed = {name for name, good in results.items() if not good}
say(f"===== {wrong}: {len(results) - len(failed)} right, {len(failed)} wrong {sorted(failed)}")
if failed != CATCHES:
    say("NOT CAUGHT", sorted(CATCHES - failed), "UNEXPECTED", sorted(failed - CATCHES))
    sys.exit(1)
