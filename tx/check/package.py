"""Exercise the two packaged applications in a disposable runner account only."""
from contextlib import closing, contextmanager
import hashlib, json, os, plistlib, shutil, sqlite3, struct, subprocess, sys, time
from pathlib import Path

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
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

def say(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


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


def packaged_manifest(app):
    with (app / "Contents/Resources/app.asar").open("rb") as file:
        _, header_size, _, length = struct.unpack("<4I", file.read(16))
        entry = json.loads(file.read(length))["files"]["package.json"]
        file.seek(8 + header_size + int(entry["offset"]))
        return json.loads(file.read(entry["size"]))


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


def files(base):
    return {str(f.relative_to(base)): (f.stat().st_mtime_ns, hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else "") for f in base.rglob("*")}


def threads(user):
    with closing(sqlite3.connect((user / "statev2.sqlite").as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        kept = ("title", "projectId", "pinnedAt", "archivedAt", "settledAt", "modelSelection")
        found = {i: [json.loads(p).get(k) for k in kept] for i, p in db.execute("SELECT thread_id,payload_json FROM orchestration_v2_projection_threads")}
        texts = {i: json.loads(p).get("text") for i, p in db.execute("SELECT message_id,payload_json FROM orchestration_v2_projection_messages")}
        return db.execute("SELECT max(migration_id) FROM effect_sql_migrations").fetchone()[0], found, texts


@contextmanager
def desktop(app, data, expected):
    user = data / "userdata"
    say("Starting",app.name)
    executable = app/"Contents/MacOS"/plist(app)["CFBundleExecutable"]
    proc = subprocess.Popen([executable,f"--remote-debugging-port={PORT}","--use-mock-keychain"],
        env=dict(os.environ,T3CODE_TELEMETRY_ENABLED="false",T3CODE_DISABLE_AUTO_UPDATE="true"),
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    server = None
    try:
        # The first start under translation compiles the whole app, so an Intel app gets longer on Apple silicon.
        seconds = 420 if os.uname().machine=="arm64" else 120
        began = time.monotonic()
        if not wait(lambda: page("!!window.desktopBridge && document.querySelectorAll('li[data-thread-item]').length"),seconds):
            for probe in ("location.href","document.readyState","!!window.desktopBridge","(document.body?.innerText ?? '').slice(0,400)"):
                try: say(probe,"=",repr(page(probe)))
                except Exception as error: say(probe,"failed:",repr(error))
            say("Exit code",proc.poll(),"· server state file",(user/"server-runtime.json").exists())
            raise AssertionError(f"{app.name} listed no thread within {seconds} s")
        say(app.name,"listed its threads after",round(time.monotonic()-began),"s")
        state = json.loads((user/"server-runtime.json").read_text())
        server = state["pid"]
        assert state["serverVersion"]==expected
        launcher = data/"bin/t3"
        assert wait(launcher.exists,20)
        assert str(data) in launcher.read_text() and str(app) in launcher.read_text()
        assert "launch-check-other" in must(launcher,"thread","show","launch-check-other","--json")
        say("Server version and bundled CLI passed",expected)
        yield
    finally:
        if proc.poll() is None:
            run("osascript","-e",f'tell application "{app}" to quit')
            try: proc.wait(40)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(30)
        def stopped():
            try: os.kill(server,0)
            except ProcessLookupError: return True
            return False
        if server: assert wait(stopped,30), "server still running"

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
