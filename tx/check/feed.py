"""Measure the bundled server on a disposable Linux runner with no external network."""
import concurrent.futures
import contextlib
import datetime
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time

assert os.environ.get("GITHUB_ACTIONS") == "true"
assert [name for _, name in socket.if_nameindex()] == ["lo"]
node = subprocess.check_output(["node", "-p", "process.execPath"], text=True).strip()
bundle = Path("apps/server/dist/bin.mjs").resolve()
headers = {"Host": "sample.example.ts.net", "Tailscale-User-Login": "reader@example.org"}
errors = []


def check(label, passed):
    print(label, "PASS" if passed else "FAIL")
    if not passed:
        errors.append(label)


peer = """#!/usr/bin/python3
import json, os, sys, time
from pathlib import Path
base = Path(__file__).parent
if 'app-server' not in sys.argv:
    print('codex-cli 0.150.0')
    exit()
for line in sys.stdin:
    call = json.loads(line)
    if 'id' not in call: continue
    method = call['method']
    mode = (base/'mode').read_text()
    with (base/'calls').open('a') as f:
        print(os.getpid(), method, mode, file=f)
    account = dict(type='chatgpt', email='sample@example.org', planType='pro')
    reply = dict(id=call['id'], result={'data': []})
    if method == 'initialize':
        reply['result'] = dict(userAgent='codex-cli/0.150.0', codexHome=str(base/'.codex'),
                               platformFamily='unix', platformOs='linux')
    if method == 'account/read':
        reply['result'] = dict(account=None if mode=='out' else account, requiresOpenaiAuth=True)
    if method == 'config/read': reply['result'] = dict(config={}, origins={})
    if method == 'configRequirements/read': reply['result'] = dict(requirements=None)
    if method == 'account/rateLimits/read':
        time.sleep(6 if mode=='slow' else 0.2)
        window = dict(usedPercent=int(mode) if mode.isdigit() else 70,
                      windowDurationMins=10080, resetsAt=int(time.time())+172800)
        reply['result'] = dict(rateLimits=dict(primary=window, planType='pro'))
        if mode=='fail':
            reply = dict(id=call['id'], error=dict(code=-32000, message='unavailable'))
    print(json.dumps(reply), flush=True)
"""


def seed(home, base, count, pair):
    data = base / "userdata"
    data.mkdir(parents=True)
    instances = {}
    for driver, name, contents in [("codex", "codex", peer), ("claudeAgent", "claude", "#!/bin/sh\nexit 1\n")]:
        exe = home / name
        exe.write_text(contents)
        exe.chmod(0o755)
        instances[driver] = dict(driver=driver, usageAccess="allowed", enabled=True,
                                 config=dict(binaryPath=str(exe), homePath=str(home / ("." + name))))
    if pair:
        # Distinct instance names and limits over the same transcript directory.
        second = home / "second"
        second.write_text(peer.replace("sample@example.org", "other@example.org")
                          .replace("int(mode)", "int(mode)+10"))
        second.chmod(0o755)
        instances["codex"]["displayName"] = "One"
        instances["second"] = dict(driver="codex", displayName="Two", enabled=True,
            usageAccess="allowed", config=dict(binaryPath=str(second), homePath=str(home/".codex")))
    (data / "settings.json").write_text(json.dumps(dict(providerInstances=instances,
        enableProviderUpdateChecks=False, providerHealthRefreshInterval=0)))
    (home / "mode").write_text("20")
    (home / "calls").touch()
    sessions = home / ".codex/sessions"
    archive = home / ".codex/archived_sessions"
    claude = home / ".claude/projects/sample"
    for folder in sessions, archive, claude:
        folder.mkdir(parents=True)
    stamp = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    for i in range(count):
        folder = archive if i % 2 else sessions
        when = (stamp - datetime.timedelta(days=i % 85)).isoformat()
        header = [dict(type="session_meta", payload=dict(id=f"session-{i}")),
                  dict(type="turn_context", payload=dict(model="gpt-6-astra"))]
        # Repeated legacy last_token_usage snapshots represent one event, not 40 new calls.
        records = [dict(type="token_usage_record", timestamp=when, payload=dict(
            response_id=f"reply-{i}-{j}", usage=dict(input_tokens=0, output_tokens=i+1)))
            for j in range(40)]
        path = folder / f"{i}.jsonl"
        path.write_text("".join(json.dumps(row)+"\n" for row in header + records))
        if i == 0:
            shutil.copyfile(path, archive / "duplicate.jsonl")
        (claude / f"{i}.jsonl").write_text("".join(json.dumps(dict(type="assistant",
            timestamp=when, requestId=f"r-{i}-{j}", sessionId=f"s-{i}", message=dict(
            id=f"m-{i}-{j}", model="claude-fable-5", usage=dict(input_tokens=10, output_tokens=3)
            )))+"\n" for j in range(40)))
    print("history", count*2+1, "files", sum(f.stat().st_size for f in home.rglob("*.jsonl")), "bytes")


def request(fields=headers, method="GET", path="/usage.json", port=3770):
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=16)) as conn:
        conn.request(method, path, headers=fields)
        response = conn.getresponse()
        return response.status, response.read()


def ready(server, port):
    for _ in range(200):
        assert server.poll() is None, "server exited"
        try:
            if request({}, port=port, path="/api/auth/session")[0] == (403 if port == 3770 else 200):
                return
        except ConnectionError:
            pass
        time.sleep(.15)
    raise RuntimeError(f"no listener on {port}")


def probes(home):
    return [line.split() for line in (home/"calls").read_text().splitlines()
            if "account/rateLimits/read" in line]


@contextlib.contextmanager
def serve(active=True, count=4, busy=False, pair=False):
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        home = Path(tmp)
        base = home / (".txcode-light" if active else "scratch")
        seed(home, base, count, pair)
        args = [node, bundle, "serve", "--host", "127.0.0.1", "--port", "4557", "--no-browser"]
        if not active:
            args += ["--base-dir", base]
        env = dict(PATH=f"{tmp}:/usr/bin:/bin", HOME=tmp, TZ="UTC", T3CODE_TELEMETRY_ENABLED="false")
        if busy:
            holder = stack.enter_context(socket.create_server(("127.0.0.1", 3770)))
        with subprocess.Popen(args, cwd=home, env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL) as server:
            try:
                ready(server, 4557)
                if busy:
                    time.sleep(4)
                    holder.close()
                    released = time.monotonic()
                if active:
                    ready(server, 3770)
                else:
                    with socket.create_server(("127.0.0.1", 3770)):
                        pass
                if busy:
                    print("bind after release seconds", round(time.monotonic()-released, 2))
                for _ in range(60):
                    if probes(home):
                        break
                    time.sleep(.1)
                # Provider discovery still waits for the optional model catalog after the first probe.
                time.sleep(8)
                print("startup probes", len(probes(home)), "calls", sorted(set(
                    row.split()[1] for row in (home/"calls").read_text().splitlines())))
                yield home, server
            finally:
                server.terminate()
                try:
                    server.wait(10)
                except subprocess.TimeoutExpired:
                    server.kill()


def read():
    status, body = request()
    assert status == 200, status
    return json.loads(body)


def tokens(body):
    return {name: sum(p["tokens"] for d in body["days"] or [] for p in d["providers"]
                      if p["provider"] == name) for name in ("codex", "claude")}


def limit(body):
    return [(pool["checkedAt"], w["remainingPercent"]) for pool in body["limits"]
            if pool["provider"] == "codex" for w in pool["windows"]]


def burst(n, home, mode):
    (home/"mode").write_text(mode)
    before = len(probes(home))
    start = time.monotonic()
    with contextlib.ExitStack() as stack:
        clients = [stack.enter_context(contextlib.closing(
            http.client.HTTPConnection("127.0.0.1", 3770, timeout=16))) for _ in range(n)]
        for conn in clients:
            conn.connect()
        for conn in clients:
            conn.request("GET", "/", headers=headers)
        results = [json.loads(conn.getresponse().read()) for conn in clients]
    calls = probes(home)[before:]
    different = len({json.dumps([r["limits"], r["days"]], sort_keys=True) for r in results})
    live = {pid for pid, _, _ in probes(home) if Path(f"/proc/{pid}").exists()}
    print("live peers", len(live))
    print("clients", n, "seconds", round(time.monotonic()-start, 3), "distinct", different,
          "probes", len(calls), "helpers", len(set(c[0] for c in calls)), limit(results[0]), tokens(results[0]))
    check(f"coalesced {n}", different == len(calls) == 1 and len(live) <= 1)
    check(f"fresh {n}", [p for _, p in limit(results[0])] == [100-int(mode)])
    return results[0]


def measure(server, label, action=None):
    ticks = os.sysconf("SC_CLK_TCK")
    stat = Path(f"/proc/{server.pid}/stat")
    def sample():
        fields = stat.read_text().split(") ", 1)[1].split()
        return int(fields[21])*os.sysconf("SC_PAGE_SIZE")/2**20, (int(fields[11])+int(fields[12]))/ticks
    start = time.monotonic()
    samples = [sample()]
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        job = pool.submit(action) if action else None
        while time.monotonic()-start < 5 or (job and not job.done()):
            time.sleep(.025)
            samples.append(sample())
        if job:
            result = tokens(job.result())
            print("scan tokens", result)
            if "warm" in label:
                check("full history", result == dict(codex=20020000, claude=520000))
    print(label, "s/start MiB/peak MiB/end MiB/CPU s", *(round(x, 2) for x in
          (time.monotonic()-start, samples[0][0], max(s[0] for s in samples),
           samples[-1][0], samples[-1][1]-samples[0][1])))


for active in (False, True, True, False, False, True):
    with serve(active, count=1000) as (home, server):
        kind = "on" if active else "off"
        measure(server, kind+" idle")
        measure(server, kind+" interval", read if active else None)
        measure(server, kind+" warm", read if active else None)

for mode in ("fail", "out", "slow"):
    with serve() as (home, server):
        (home/"mode").write_text(mode)
        start = time.monotonic()
        first = read()
        elapsed = time.monotonic()-start
        time.sleep(2)
        again = read()
        calls = [line.split()[1] for line in (home/"calls").read_text().splitlines()
                 if line.split()[2] == mode]
        check(mode+" executed", "account/read" in calls and
              ("account/rateLimits/read" in calls) == (mode != "out"))
        print(mode, "seconds", round(elapsed, 2), "generated", first["generatedAt"],
              "limits", limit(first), "next", limit(again), "probes", len(probes(home)))

with serve(pair=True) as (home, server):
    body = read()
    accounts = {a["name"]: a["remainingPercent"] for pool in body["limits"] if pool["provider"] == "codex"
                for w in pool["windows"] if w["kind"] == "weekly" for a in w["byAccount"]}
    print("weekly", accounts, tokens(body))
    check("two accounts and shared history", accounts == {"One": 80, "Two": 70}
          and tokens(body) == dict(codex=400, claude=2080))

with serve(busy=True) as (home, server):
    first = burst(10, home, "35")
    print("sample", first["limits"], next((d for d in first["days"] or [] if d["providers"]), None))
    check("archive", tokens(first) == dict(codex=400, claude=2080))
    check("schema", first["version"] == 1 and len(first["days"] or []) == 90)
    for key, fields, method, expected in [
        ("identity", {"Host": headers["Host"]}, "GET", 403),
        ("host", {**headers, "Host": "wrong.example.org"}, "GET", 403),
        ("cross-site", {**headers, "Sec-Fetch-Site": "cross-site"}, "GET", 403),
        ("origin", {**headers, "Origin": "https://other.example.org"}, "GET", 403),
        ("method", headers, "POST", 405), ("head", headers, "HEAD", 200)]:
        status, body = request(fields, method)
        print(key, status, len(body))
        check(key, status == expected and not body)
    moved = home / ".codex/sessions/2.jsonl"
    with moved.open("a") as out:
        final = json.loads(moved.read_text().splitlines()[-1])
        final["payload"]["response_id"] = "reply-final"
        out.write(json.dumps(final)+"\n")
    moved.rename(home / ".codex/archived_sessions/2.jsonl")
    (home/"mode").write_text("60")
    cached = read()
    print("cached before expiry", limit(cached), tokens(cached))
    check("cache", limit(cached) == limit(first) and tokens(cached) == tokens(first))
    time.sleep(302)
    second = burst(50, home, "60")
    check("moved", tokens(second) == dict(codex=403, claude=2080))
assert not errors, errors
