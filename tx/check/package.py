"""Exercise the two packaged applications in a disposable runner account only."""
from contextlib import closing, contextmanager
import hashlib, json, os, plistlib, shutil, sqlite3, struct, subprocess, sys, time
from pathlib import Path

if not __debug__ or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
    raise SystemExit("Requires a disposable hosted runner with assertions enabled")
assert os.environ["GITHUB_REF"]=="refs/heads/tx/light-copy"
assert "T3CODE_HOME" not in os.environ
dmg, version = Path(sys.argv[1]), sys.argv[2]
OLD = "0.1.16-nightly.20261209.5954"
OLD_SHA = "f83200842769fe7fd2bae27d5b520587f5cf93d5670191919cf609ecc3cf5c0a"
PORT = "9333"
here = Path(__file__).resolve().parent
repo = here.parent.parent
work = Path(os.environ["RUNNER_TEMP"]) / "check"
home = Path.home()
support = home / "Library/Application Support"
ALERTS = dict(notifyOnTurnCompleted=False, notifyOnFailure=True, notifyOnApprovalRequested=True,
              notifyOnUserInputRequested=False, notificationFocusRule="unfocused", notificationForegroundKinds=None)

sys.path.insert(0,str(here))
from extract import copy
from observe import compare, files, listeners, processes, snapshot

def say(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


def run(*command, **options):
    return subprocess.run([str(part) for part in command], capture_output=True, text=True, timeout=300, **options)


def must(*command):
    done = run(*command)
    if done.returncode:
        raise RuntimeError(f"command failed with status {done.returncode}")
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


def packaged_manifest(app):
    with (app / "Contents/Resources/app.asar").open("rb") as file:
        _, header_size, _, length = struct.unpack("<4I", file.read(16))
        entry = json.loads(file.read(length))["files"]["package.json"]
        file.seek(8 + header_size + int(entry["offset"]))
        return json.loads(file.read(entry["size"]))


def page(expression, port=PORT):
    answer = json.loads(run("node", here / "page.mjs", port, expression).stdout or '{"error":"no answer"}')
    if "error" in answer:
        raise RuntimeError("window unavailable")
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


def threads(user):
    with closing(sqlite3.connect((user / "statev2.sqlite").as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        kept = ("title", "projectId", "pinnedAt", "archivedAt", "settledAt", "modelSelection")
        found = {i: [json.loads(p).get(k) for k in kept] for i, p in db.execute("SELECT thread_id,payload_json FROM orchestration_v2_projection_threads")}
        texts = {i: json.loads(p).get("text") for i, p in db.execute("SELECT message_id,payload_json FROM orchestration_v2_projection_messages")}
        return db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0], found, texts


@contextmanager
def desktop(app, data, expected, *, empty=False, overrides=None, port=PORT, foreign=False):
    user = data / "userdata"
    say("Starting",app.name)
    executable = app/"Contents/MacOS"/plist(app)["CFBundleExecutable"]
    args = [executable, f"--remote-debugging-port={port}"]
    env = dict(os.environ, T3CODE_TELEMETRY_ENABLED="false")
    if not empty:
        args.append("--use-mock-keychain")
        env["T3CODE_DISABLE_AUTO_UPDATE"] = "true"
    proc = subprocess.Popen(args, env=env | (overrides or {}),
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    server = None
    try:
        seconds = 420 if os.uname().machine=="arm64" else 120
        began = time.monotonic()
        ready = '[role="main"] h1' if empty else 'li[data-thread-item]'
        if not wait(lambda: page(f"!!window.desktopBridge && !!document.querySelector('{ready}')", port),seconds):
            for flag, probe in (("loaded","document.readyState === 'complete'"),
                                ("bridge","!!window.desktopBridge"),
                                ("main","!!document.querySelector('[role=main]')"),
                                ("threads","!!document.querySelector('li[data-thread-item]')")):
                try: say(flag, page(probe, port) is True)
                except Exception: say(flag, "NOT SEEN")
            say("exited",proc.poll() is not None,"server state",(user/"server-runtime.json").exists())
            raise AssertionError(f"{app.name} did not reach its start screen within {seconds} s")
        say(app.name,"opened after",round(time.monotonic()-began),"s")
        state = json.loads((user/"server-runtime.json").read_text())
        server = state["pid"]
        assert state["serverVersion"]==expected
        if not foreign:
            launcher = data/"bin/t3"
            assert wait(launcher.exists,20)
            assert str(data) in launcher.read_text() and str(app) in launcher.read_text()
            if not empty:
                assert "launch-check-other" in must(launcher,"thread","show","launch-check-other","--json")
            say("Server version and bundled CLI passed",expected)
        yield proc.pid, server
    finally:
        if proc.poll() is None:
            run("osascript","-e",f'tell application "{app}" to quit')
            try: proc.wait(40)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(30)
                raise AssertionError("quit required termination")
        def stopped():
            try: os.kill(server,0)
            except ProcessLookupError: return True
            return False
        if server: assert wait(stopped,30), "server still running"

def current():
    return {"home": files(base), "browser": files(first), "launcher": files(base/"bin")}


def changes(before, after):
    return {key: {path for path in a.keys() | after[key].keys() if a.get(path) != after[key].get(path)}
            for key, a in before.items()}


def update_files():
    caches = home/"Library/Caches"
    return (files(old), {d.name: files(d) for d in caches.iterdir()
                         if "updater" in d.name.lower() or "net.coriou.txcode.ShipIt" == d.name})


def empty_start(running, inherited, baseline):
    say("Empty start, original", "open" if running else "closed", "inherited", inherited)
    assert not light.exists() and not second.exists()
    env = dict(T3CODE_HOME=str(base), VITE_DEV_SERVER_URL="http://127.0.0.1:1",
               T3CODE_DESKTOP_USER_DATA_DIR=str(first), T3CODE_PORT="3773",
               T3CODE_CLI_PATH=str(base/"bin/t3")) if inherited else {}
    before = snapshot(work, handlers)
    update = update_files()
    original = current()
    failed = []
    with desktop(new,light,version,empty=True,overrides=env) as roots:
        assert page("location.protocol === 'txcode-light:'")
        assert second.is_dir() and page("localStorage.getItem('fixture')") is None
        assert "Written by Tx Code Light:" in (light/"bin/t3").read_text()
        assert "Written by T3 Code:" not in (light/"bin/t3").read_text()
        assert not page("!!document.querySelector('li[data-thread-item]')")
        # The local agent setup heading has a subtitle. The account gate has none.
        for _ in range(3):
            if not page("""!!document.querySelector('[role=main] h1 span') &&
                        !document.querySelector('input[type=password],.cl-signIn-root') &&
                        !/sign in below|sign in with (github|google|email|a passkey)/i.test(document.body.innerText)"""):
                failed.append("sign-in")
                break
            time.sleep(1)
        say("sign-in", "CHANGED account gate or unexpected screen" if failed else "SAME local setup")
        disabled = page("window.desktopBridge.getUpdateState()")["status"]=="disabled"
        say("Light updates", "SAME disabled" if disabled else "CHANGED")
        if not disabled: failed.append("updates")
        owned = processes(new, roots)
        assert set(roots) <= owned
        ports = {port for port,pids in listeners().items() if pids & owned}
        assert int(PORT) in ports and len(ports) >= 2
    gone = wait(lambda: not processes(new, owned), 30)
    say("processes", "SAME none left" if gone else "CHANGED still running")
    if not gone: failed.append("processes")
    remaining = ports & listeners().keys()
    say("listening TCP ports", "SAME none left" if not remaining else "CHANGED still listening", len(ports), "observed")
    if remaining: failed.append("ports")
    for key, paths in changes(original,current()).items():
        if not paths:
            say("original", key, "SAME")
        elif running and key != "launcher":
            extra = paths - baseline[key]
            say("original", key, "CHANGED", len(paths), "also changed alone", len(paths)-len(extra),
                "writer NOT SEEN" if extra else "SAME paths as control")
        else:
            say("original", key, "CHANGED", len(paths))
            failed.append(key)
    unchanged = update == update_files()
    say("original bundle and update caches", "SAME" if unchanged else "CHANGED")
    if not unchanged: failed.append("original update")
    failed.extend(compare(before, snapshot(work, handlers), handlers, say))
    observations.extend(failed)
    for directory in (light, second):
        directory.rename(work/(directory.name+f"-{running}-{inherited}"))


work.mkdir()
old_dmg = work/"old.dmg"
must("curl","-fsSL","--retry","3","-o",old_dmg,f"https://github.com/Coriou/txcode/releases/download/v{OLD}/Tx-Code-{OLD}-x64.dmg")
with old_dmg.open("rb") as f: assert hashlib.file_digest(f,"sha256").hexdigest()==OLD_SHA
old,new = install(old_dmg,"old"),install(dmg,"new")
assert old.name=="Tx Code.app" and new.name=="Tx Code Light.app"
assert plist(old)["CFBundleIdentifier"]!=plist(new)["CFBundleIdentifier"]=="net.coriou.txcodelight"
schemes = {s for t in plist(new)["CFBundleURLTypes"] for s in t["CFBundleURLSchemes"]}
assert "txcode-light" in schemes and not schemes.intersection({"t3code","t3code-dev"})
manifest = packaged_manifest(new)
assert manifest["name"]=="txcode-light" and manifest["version"]==version
assert manifest["t3codeCommitHash"]==os.environ["GITHUB_SHA"][:12]
assert not list(new.rglob("*app-update.yml"))
say("Package identifiers, protocols, version and update feed passed")
base,light = home/".txcode",home/".txcode-light"
source,target = base/"userdata",light/"userdata"
first,second = support/"txcode-v2",support/"txcode-light-v2"
assert not any(f.exists() for f in (base,light,first,second))
source.mkdir(parents=True)
db = "statev2.sqlite"
shutil.copyfile(repo/"scripts/fixtures/desktop-launch"/db,source/db)
with desktop(old,base,OLD):
    assert page(f"""(async () => {{
      const bridge = window.desktopBridge;
      await bridge.setClientSettings({{ ...(await bridge.getClientSettings() ?? {{}}), notificationMode: "notifications", ...{json.dumps(ALERTS)} }});
      localStorage.setItem("fixture","original");
      return true;
    }})()""")
    time.sleep(3)
assert first.is_dir() and not second.exists() and not light.exists()
(source/"attachments").mkdir(exist_ok=True)
(source/"attachments/sample.txt").write_bytes(b"fixture")
schema,rows,texts = threads(source)
assert schema==133 and len(rows)>=2 and texts
say("Runner", must("uname","-m").strip(), must("sw_vers","-productVersion").strip())
handlers = sorted({"http","https","t3code","t3code-dev"} |
                  {s for t in plist(old)["CFBundleURLTypes"] for s in t["CFBundleURLSchemes"]})
(work/"sample.html").touch()
must("swiftc", here/"handlers.swift", "-o", work/"handlers")
observations = []
for inherited in (False, True):
    empty_start(False, inherited, {})
with desktop(old,base,OLD,port="9334"):
    alone = current()
    time.sleep(20)
    baseline = changes(alone,current())
    for inherited in (False, True):
        empty_start(True, inherited, baseline)
        assert page("localStorage.getItem('fixture')", "9334")=="original"
        assert page("!!document.querySelector('li[data-thread-item]')", "9334")

original = current()
second.symlink_to(first)
try:
    executable = new/"Contents/MacOS"/plist(new)["CFBundleExecutable"]
    refused = run(executable)
    assert refused.returncode==78 and current()==original
    say("Linked browser refused, original SAME")
finally:
    second.unlink()
# Even an empty linked bin is foreign. A copied 5954 launcher must be left alone too.
for linked in (True, False):
    light.mkdir()
    folder = light/"bin"
    if linked:
        other = work/"other-bin"
        other.mkdir()
        folder.symlink_to(other)
    else:
        folder.mkdir()
        shutil.copyfile(base/"bin/t3", folder/"t3")
    protected = other if linked else folder
    saved = files(protected)
    with desktop(new,light,version,empty=True,foreign=True):
        assert files(protected)==saved
    assert files(protected)==saved and current()==original
    say("Linked" if linked else "Foreign", "launcher SAME")
    for directory in (light, second):
        directory.rename(work/(directory.name+f"-bin-{linked}"))
schema,rows,texts = threads(source)
original = files(base),files(first)
copy(source/db,target/db,"2026-05-01T00:00:00Z")
for name in ("environment-id","client-settings.json"):
    shutil.copyfile(source/name,target/name)
with desktop(new,light,version):
    assert second.is_dir()
    assert page("localStorage.getItem('fixture')") is None
    assert page("localStorage.setItem('fixture','candidate'); localStorage.getItem('fixture')")=="candidate"
    assert page("window.txAlerts.get()")==ALERTS
    assert page("window.desktopBridge.getUpdateState()")["status"]=="disabled"
    assert page("!!document.querySelector('svg[aria-label=Tx]')")
    denied = run(light/"bin/t3","thread","show","launch-check-other","--json",env=dict(os.environ,T3CODE_HOME=str(base)))
    assert denied.returncode!=0 and "Refusing to" in denied.stderr
assert threads(target)==(185,rows,texts)
assert (target/"attachments/sample.txt").read_bytes()==b"fixture"
assert (target/"environment-id").read_bytes()==(source/"environment-id").read_bytes()
assert original==(files(base),files(first))
say("Light preserved texts, environment ID, alerts, attachment and both original directories")
candidate = files(light),files(second)
with desktop(old,base,OLD): assert page("localStorage.getItem('fixture')")=="original"
assert candidate==(files(light),files(second))
original = files(base),files(first)
with desktop(new,light,version): assert page("localStorage.getItem('fixture')")=="candidate"
assert original==(files(base),files(first))
say("Both packaged apps reopened with independent local storage and unchanged idle directories")
assert not observations, observations
