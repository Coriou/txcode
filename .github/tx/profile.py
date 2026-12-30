"""Exercise the two packaged applications in a disposable runner account only."""
from contextlib import closing, contextmanager
import hashlib, ipaddress, json, os, plistlib, shutil, sqlite3, struct, subprocess, sys, time
from pathlib import Path

if not __debug__ or os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
    raise SystemExit("Requires a disposable hosted runner with assertions enabled")
assert os.environ["GITHUB_REF"]=="refs/heads/tx/way-c-20261230-checks"
assert "T3CODE_HOME" not in os.environ
dmg, version = Path(sys.argv[1]), sys.argv[2]
OLD = "0.1.16-nightly.20261209.5954"
OLD_SHA = "f83200842769fe7fd2bae27d5b520587f5cf93d5670191919cf609ecc3cf5c0a"
PORT = "9333"
here = Path(__file__).resolve().parent
repo = Path.cwd()
work = Path(os.environ["RUNNER_TEMP"]) / "check"
home = Path.home()
support = home / "Library/Application Support"
ALERTS = dict(notifyOnTurnCompleted=False, notifyOnFailure=True, notifyOnApprovalRequested=True,
              notifyOnUserInputRequested=False, notificationFocusRule="unfocused", notificationForegroundKinds=None)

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
    answer = json.loads(run("perl","-e","alarm 15; exec @ARGV","node", here / "page.mjs", port, expression).stdout or '{"error":"no answer"}')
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
    with closing(sqlite3.connect((user / "statev2.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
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
        pass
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

work.mkdir()
old_dmg = work/"old.dmg"
must("curl","-fsSL","--retry","3","-o",old_dmg,f"https://github.com/Coriou/txcode/releases/download/v{OLD}/Tx-Code-{OLD}-x64.dmg")
with old_dmg.open("rb") as f: assert hashlib.file_digest(f,"sha256").hexdigest()==OLD_SHA
old,new = install(old_dmg,"old"),install(dmg,"new")
assert old.name == new.name == "Tx Code.app"
assert plist(old)["CFBundleIdentifier"] == plist(new)["CFBundleIdentifier"] == "net.coriou.txcode"
manifest = packaged_manifest(new)
assert manifest["name"] == "t3code" and manifest["version"] == version
assert manifest["t3codeCommitHash"] == os.environ["TARGET"][:12], manifest["t3codeCommitHash"]
assert not list(new.rglob("*app-update.yml"))
say("Identity, revision and disabled update feed passed", manifest["t3codeCommitHash"])
import re, secrets, shlex
assert os.uname().machine == "x86_64"
base, first = home/".txcode", support/"txcode-v2"
source = base/"userdata"
assert not base.exists() and not first.exists()
say("macOS", must("sw_vers", "-productVersion").strip())
(work/"prompt.m").write_text("""
#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
int main(void) { @autoreleasepool {
  NSArray *all = (NSArray *)CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID);
  if (!all) return 2;
  for (NSDictionary *w in all) {
    NSString *n = w[(NSString *)kCGWindowOwnerName];
    if ([n isEqualToString:@"SecurityAgent"] || [n isEqualToString:@"authorizationhost"]) return 0;
  }
  return 1; } }
""")
must("clang", "-framework", "Foundation", "-framework", "CoreGraphics", work/"prompt.m", "-o", work/"prompt")


def cdhash(app):
    return re.search(r"^CDHash=(\w+)", run("codesign", "-dvvv", app).stderr, re.M)[1]


def items(chain):
    # Names only, never a value.
    text = must("security", "dump-keychain", chain)
    return sorted(set(zip(re.findall(r'"svce"<blob>="([^"]*)"', text), re.findall(r'"acct"<blob>="([^"]*)"', text))))


@contextmanager
def keychain(name):
    old = shlex.split(must("security", "list-keychains", "-d", "user"))
    default = shlex.split(must("security", "default-keychain", "-d", "user"))
    chain, password = work/f"{name}.keychain-db", secrets.token_hex(24)
    must("security", "create-keychain", "-p", password, chain)
    try:
        must("security", "unlock-keychain", "-p", password, chain)
        must("security", "set-keychain-settings", "-lut", "7200", chain)
        must("security", "list-keychains", "-d", "user", "-s", chain)
        must("security", "default-keychain", "-d", "user", "-s", chain)
        yield chain, password
    finally:
        must("security", "list-keychains", "-d", "user", "-s", *old)
        must("security", "default-keychain", "-d", "user", "-s", *default)
        must("security", "delete-keychain", chain)


common = dict(connectionId="bearer:garden", environmentId="garden", label="Garden")
catalog = dict(schemaVersion=1, targets=[dict(_tag="BearerConnectionTarget", **common)],
    profiles=[dict(_tag="BearerConnectionProfile", httpBaseUrl="http://127.0.0.1:41234/",
                   wsBaseUrl="ws://127.0.0.1:41234/", **common)],
    credentials=[dict(connectionId=common["connectionId"], credential=dict(_tag="BearerConnectionCredential", token="fruit"))],
    disabledEnvironmentIds=["garden"], remoteDpopTokens=[], pinnedEnvironmentIds=[])
COOKIE = """
const [port,method,params]=process.argv.slice(1);
const pages=await (await fetch('http://127.0.0.1:'+port+'/json')).json();
const ws=new WebSocket(pages.find(p=>p.type==='page').webSocketDebuggerUrl);
ws.onopen=()=>ws.send(JSON.stringify({id:1,method,params:JSON.parse(params)}));
ws.onmessage=e=>{const {id,result}=JSON.parse(e.data); if(id!==1)return;
  console.log(JSON.stringify(result.success??result.cookies.find(c=>c.name==='garden')?.value??null)); process.exit(0);};
setTimeout(()=>process.exit(1),10000);
"""


def cookie(value=None):
    params = {"urls": ["https://garden.invalid/"]}
    if value:
        params = dict(url=params["urls"][0], name="garden", value=value, expires=int(time.time())+3600, secure=True)
    return json.loads(must("node", "--input-type=module", "-e", COOKIE, PORT,
                           "Network.setCookie" if value else "Network.getCookies", json.dumps(params)))


def check(expected="pear"):
    stored = json.loads(page("window.desktopBridge.getConnectionCatalog()"))
    for key in ("targets", "profiles", "credentials"):
        assert catalog[key][0] in stored[key], key
    assert cookie() == expected
    say("Saved connection, credential and persistent cookie read")


def seed(chain):
    """The old application writes its own encrypted connection and cookie."""
    source.mkdir(parents=True)
    shutil.copyfile(repo/"scripts/fixtures/desktop-launch/statev2.sqlite", source/"statev2.sqlite")
    with desktop(old, base, OLD):
        assert page("window.desktopBridge.setConnectionCatalog("+json.dumps(json.dumps(catalog))+")")
        assert cookie("pear")
        check()
        time.sleep(3)
    saved = json.loads((source/"connection-catalog.json").read_text())
    assert saved["encryptedCatalog"] and "fruit" not in json.dumps(saved)
    say("Keychain items after the old application", items(chain))


def put_away(name):
    for path in (base, first):
        if path.exists():
            path.rename(work/f"{name}-{path.name}")


def check_loopback(app_pid, server_pid):
    # The normal feed proves that activation happened. Check again across two
    # five-second refresh intervals, including both IPv4 and IPv6 sockets.
    for sample in range(3):
        if sample:
            time.sleep(6)
        assert not os.path.lexists(base / "usage-feed-lan"), "unexpected LAN configuration"
        parents = [tuple(map(int, row.split())) for row in must("ps", "-axo", "pid=,ppid=").splitlines() if row.strip()]
        owned = {app_pid, server_pid}
        for _ in range(len(parents)):
            children = {pid for pid, parent in parents if parent in owned}
            if children <= owned:
                break
            owned.update(children)
        feed = False
        count = 0
        owner = None
        for line in must("lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn").splitlines():
            if line.startswith("p"):
                owner = int(line[1:])
            if not line.startswith("n"):
                continue
            host, port = line[1:].rsplit(":", 1)
            assert port != "3771", "unexpected LAN usage listener"
            if owner not in owned:
                continue
            count += 1
            assert host != "*" and ipaddress.ip_address(host.strip("[]")).is_loopback, "non-loopback TCP listener"
            if owner == server_pid and port == "3770" and host == "127.0.0.1":
                feed = True
        assert feed, "expected the bundled server's loopback usage feed"
        say("No LAN file, loopback feed active, no LAN listener, all app TCP listeners on loopback", count)


def with_access():
    with keychain("granted") as (chain, password):
        chosen = ["-s", "t3code Safe Storage", "-a", "t3code Key"]
        must("security", "add-generic-password", *chosen, "-T", old, "-T", new, "-w", secrets.token_urlsafe(16), chain)
        must("security", "set-generic-password-partition-list", *chosen, "-S",
             ",".join(["apple-tool:", "apple:", *(f"cdhash:{cdhash(app)}" for app in (old, new))]), "-k", password, chain)
        granted = items(chain)
        seed(chain)
        assert items(chain) == granted, "the old application uses another key"
        schema, rows, texts = threads(source)
        assert schema == 133 and first.is_dir() and len(rows) >= 2 and texts
        for path in (base, first):
            must("ditto", path, work/f"saved-{path.name}")
        assert not os.path.lexists(base / "usage-feed-lan")
        with desktop(new, base, version) as processes:
            check()
            check_loopback(*processes)
            assert cookie("plum") and cookie() == "plum"
        with desktop(new, base, version) as processes:
            check("plum")
            check_loopback(*processes)
        head, after, messages = threads(source)
        assert head == 191 and rows == after and texts == messages
        assert not list(source.glob("*undecryptable*"))
        assert items(chain) == granted, "the new application uses another key"
        say("UPDATE PASSED with access given, same key, schema", head)
        put_away("converted")
        for path in (base, first):
            must("ditto", work/f"saved-{path.name}", path)
        with desktop(old, base, OLD):
            check()
        assert threads(source) == (schema, rows, texts)
        assert items(chain) == granted
        say("RETURN PASSED, schema", schema)


def without_access():
    """What the new application does when nobody has allowed it yet."""
    with keychain("asked") as (chain, _):
        seed(chain)
        listed = re.findall(r"cdhash:([a-f0-9]+)", must("security", "dump-keychain", "-a", chain).lower())
        say("Access list holds old", cdhash(old).lower() in listed, "new", cdhash(new).lower() in listed)
        proc = subprocess.Popen([new/"Contents/MacOS"/plist(new)["CFBundleExecutable"], f"--remote-debugging-port={PORT}"],
            env=dict(os.environ, T3CODE_TELEMETRY_ENABLED="false", T3CODE_DISABLE_AUTO_UPDATE="true"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            shown = wait(lambda: run(work/"prompt").returncode == 0, 60)
            say("Authorization window", "SEEN" if shown else "NOT SEEN")
            stack = run("sample", proc.pid, "2", "-mayDie").stdout
            main = stack.split("Call graph:")[-1].split("Thread_")[1] if "Thread_" in stack else ""
            say("Main thread waits in", sorted(set(re.findall(r"\b(Sec\w+|\w*securityd\w*|OSCrypt\w*|\w*Keychain\w*|mach_msg\w*)", main)))[:25])
            try: ready = page("!!document.querySelector('li[data-thread-item]')") is True
            except Exception: ready = False
            say("Threads displayed without access", ready)
            say("Undecryptable copies", len(list(source.glob("*undecryptable*"))))
        finally:
            state = source/"server-runtime.json"
            server = json.loads(state.read_text())["pid"] if state.exists() else None
            proc.kill()
            proc.wait(30)
            if server:
                try: os.kill(server, 15)
                except ProcessLookupError: pass


try:
    with_access()
finally:
    put_away("first")
    without_access()
