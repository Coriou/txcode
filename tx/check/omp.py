"""Oh My Pi through upstream's « Local ACP command », with no code of ours. Its public program, an invented
model on this machine, no key. Prints what works and which start arguments make it ask."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

assert os.environ["GITHUB_ACTIONS"] == "true"
VERSION, SHA = "19.8.14", "91383cac9bee60ff5c4c8434a4121766828c4b1e2639c5ef4e0a85637c6a725a"
here = Path(__file__).resolve().parent
packaged = len(sys.argv) > 1
if packaged:
    app = Path(sys.argv[1])
    SHA = "0c148e2de214f04cf3396e202ef3ba41c83b348796ce976ac96d07899d71c385"
    command = [app / "Contents/MacOS/Tx Code Light", app / "Contents/Resources/app.asar/apps/server/dist/bin.mjs"]
else:
    command = ["node", Path("apps/server/dist/bin.mjs").resolve()]
work = Path(os.environ["RUNNER_TEMP"]) / "omp"
home, project = work / "home", work / "sample project"
user = home / ".txcode-light/userdata"
omp = work / "omp"
asked = []
results = []


def say(*text):
    print(time.strftime("%H:%M:%S"), *text, flush=True)


def check(name, good, detail=""):
    results.append((bool(good), name))
    say("PASS" if good else "FAIL", name, "|", str(detail)[:700])


class Model(http.server.BaseHTTPRequestHandler):
    """Answers like a chat service: repeats a word it was told, or asks for one tool."""

    def log_message(self, *_):
        pass

    def reply(self, kind, body):
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply("application/json", json.dumps(dict(object="list", data=[dict(id="sample-model", object="model")])).encode())

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        said = [(m["role"], m["content"] if isinstance(m.get("content"), str) else " ".join(part.get("text", "") for part in m.get("content") or [])) for m in request["messages"]]
        role, last = said[-1]
        tools = {t["function"]["name"]: t["function"]["parameters"] for t in request.get("tools", [])}
        asked.append(dict(messages=len(said), last=last[-400:], role=role, tools=sorted(tools)))
        delta, reason = dict(content="Hello from the sample model."), "stop"
        if role == "tool":
            delta = dict(content="Tool answered: " + last[:200])
        elif "Which word" in last:
            delta = dict(content="It was plum." if any("The word is plum" in text for _, text in said[:-1]) else "I was told no word.")
        elif "please use" in last:
            name, target = last.split("please use ", 1)[1].split()[:2]
            values = dict(command=f"echo sample > '{target}'", path=target, content="sample\n")
            shape = tools.get(name, dict(properties={}))
            arguments = {k: values.get(k, "sample") for k in shape["properties"] if k in values or k in shape.get("required", [])}
            delta, reason = dict(tool_calls=[dict(index=0, id="call_" + uuid.uuid4().hex[:8], type="function",
                                                  function=dict(name=name, arguments=json.dumps(arguments)))]), "tool_calls"
        shared = dict(id="sample", object="chat.completion.chunk", created=0, model="sample-model")
        chunks = [dict(shared, choices=[dict(index=0, delta=dict(role="assistant", **delta), finish_reason=None)]),
                  dict(shared, choices=[dict(index=0, delta={}, finish_reason=reason)], usage=dict(prompt_tokens=5, completion_tokens=5, total_tokens=10))]
        self.reply("text/event-stream", b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n")


environment = {k: v for k, v in os.environ.items() if not k.endswith(("_KEY", "_TOKEN"))} | dict(HOME=str(home), T3CODE_TELEMETRY_ENABLED="false")


environment["T3CODE_HOME"] = str(user.parent)
if packaged:
    environment["ELECTRON_RUN_AS_NODE"] = "1"


def t3(*args):
    done = subprocess.run([*command, *args], cwd=project, env=environment, capture_output=True, text=True, timeout=150)
    if args[0] != "auth":
        say("t3", *(str(a)[:50] for a in args[:3]), "-> exit", done.returncode, (done.stdout + done.stderr).strip()[-250:])
    return done.stdout.strip()


def origin():
    return json.loads((user / "server-runtime.json").read_text())["origin"]


def rpc(tag, payload):
    token = t3("auth", "session", "issue", "--token-only", "--label", "sample").splitlines()[-1]
    done = subprocess.run(["node", here / "rpc.mjs", origin()], input=json.dumps(dict(token=token, calls=[dict(tag=tag, payload=payload)])),
                          capture_output=True, text=True, timeout=60)
    (answer,) = json.loads(done.stdout)
    assert answer["_tag"] == "Success", json.dumps(answer)[:700]
    return answer.get("value")


def dispatch(kind, thread, **fields):
    rpc("orchestration.dispatchCommand", dict(type=kind, commandId=str(uuid.uuid4()), threadId=thread, **fields))


def rows(sql, *values):
    with sqlite3.connect(f"file:{user / 'statev2.sqlite'}?mode=ro", uri=True) as db:
        return [json.loads(row[0]) for row in db.execute(sql, values)]


def wait(probe, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := probe():
            return value
        time.sleep(0.5)


def serve():
    (user / "server-runtime.json").unlink(missing_ok=True)
    log = (work / "server.log").open("ab")
    process = subprocess.Popen([*command, "serve", "--host", "127.0.0.1", "--port", "4557"], cwd=home, env=environment, stdout=log, stderr=log)

    def ready():
        try:
            return urllib.request.urlopen(origin() + "/api/auth/session", timeout=5).status == 200
        except (OSError, ValueError):
            return False

    assert wait(ready, 90), "the server did not start"
    return process


def runs(thread):
    return rows("SELECT payload_json FROM orchestration_v2_projection_runs WHERE thread_id=? ORDER BY ordinal", thread)


def pending(thread):
    return [r for r in rows("SELECT payload_json FROM orchestration_v2_projection_runtime_requests WHERE thread_id=?", thread) if r["status"] == "pending"]


def tool(instance, thread, name, decision):
    """Has the model ask for one tool. Returns whether the person was asked, and whether it ran."""
    target = project / f"{uuid.uuid4().hex[:8]}.txt"
    before = len(runs(thread))
    t3("thread", "send", thread, f"please use {name} {target.name}")
    over = lambda: len(runs(thread)) > before and runs(thread)[-1]["status"] in ("completed", "failed", "interrupted", "cancelled")
    questions = []
    end = time.monotonic() + 60
    while not over() and time.monotonic() < end:
        for request in pending(thread):
            questions.append(request["kind"])
            assert not target.exists(), "it ran before the answer"
            dispatch("runtime-request.respond", thread, requestId=request["id"], **(
                dict(decision=decision) if "input" not in request["kind"] else dict(answers={})))
            wait(lambda: request["id"] not in [r["id"] for r in pending(thread)], 20)
        time.sleep(0.5)
    outcome = dict(asked=questions, ran=target.exists(), status=runs(thread)[-1]["status"])
    say("TOOL", instance, name, decision, outcome, "| told the model:", [a["last"] for a in asked[-2:] if a["role"] == "tool"])
    return outcome


for folder in (home / ".omp/agent", project, user):
    folder.mkdir(parents=True)
asset = "omp-darwin-x64" if packaged else "omp-linux-x64"
subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", omp, f"https://github.com/can1357/oh-my-pi/releases/download/v{VERSION}/{asset}"], check=True)
assert hashlib.sha256(omp.read_bytes()).hexdigest() == SHA
omp.chmod(0o755)
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 8099), Model).serve_forever, daemon=True).start()
(home / ".omp/agent/models.yml").write_text("""providers:
   sample:
      baseUrl: http://127.0.0.1:8099/v1
      apiKey: invented
      api: openai-completions
      models:
         - id: sample-model
           name: Sample Model
           reasoning: false
           input: [text]
           cost: {input: 0, output: 0, cacheRead: 0, cacheWrite: 0}
           contextWindow: 128000
           maxTokens: 4096
""")
(home / ".omp/agent/config.yml").write_text("modelRoles:\n   default: sample/sample-model\n")
listed = subprocess.run([omp, "models"], env=environment, cwd=project, capture_output=True, text=True, timeout=60)
say("omp models:", (listed.stdout + listed.stderr)[-500:])
ARGS = {"omp": ["acp", "--approval-mode", "always-ask"], "omp-plain": ["acp"]}
(user / "settings.json").write_text(json.dumps(dict(providerInstances={
    name: dict(driver="acpRegistry", enabled=True, displayName=name, config=dict(source="local", commandPath=str(omp), commandArgs=args))
    for name, args in ARGS.items()})))
subprocess.run(["git", "init", "-q", project], check=True)
process = serve()
try:
    t3("project", "add", str(project))
    find = lambda: next((p for p in rpc("server.getConfig", {})["providers"] if p["instanceId"] == "omp"), {})
    listing = lambda: any("sample-model" in m["slug"] for m in find().get("models", []))
    if not wait(listing, 45):
        say("not listed by itself after 45 s, so refreshed as the settings page does")
        rpc("server.refreshProviders", {})
        wait(listing, 45)
    provider = find()
    models = [m["slug"] for m in provider.get("models", [])]
    check("it starts and lists its models", any("sample-model" in m for m in models), (provider.get("status"), provider.get("version"), len(models), models[:8]))
    model = next((m for m in models if "sample-model" in m), "sample/sample-model")
    say("model options:", json.dumps([m for m in provider.get("models", []) if m["slug"] == model])[:900])
    said = t3("thread", "start", str(project), "The word is plum.", "--title", "sample", "--provider", "omp", "--model", model, "--wait", "--json")
    (thread,) = {r["threadId"] for r in rows("SELECT payload_json FROM orchestration_v2_projection_runs")}
    check("it answers", "Hello from the sample model" in said, said[-200:])
    dispatch("thread.runtime-mode.set", thread, runtimeMode="approval-required")
    process.terminate()
    process.wait(30)
    process = serve()
    said = t3("thread", "send", thread, "Which word did I tell you?", "--wait", "--json")
    check("it resumes after a restart", "plum" in said, (said[-200:], asked[-1]))
    say("tools offered:", asked[-1]["tools"])
    refused, accepted = tool("omp", thread, "bash", "decline"), tool("omp", thread, "bash", "accept")
    check("it asks before a command, and obeys", refused["asked"] and not refused["ran"] and accepted["asked"] and accepted["ran"], (refused, accepted))
    refused, accepted = tool("omp", thread, "write", "decline"), tool("omp", thread, "write", "accept")
    check("it asks before writing a file, and obeys", refused["asked"] and not refused["ran"] and accepted["asked"] and accepted["ran"], (refused, accepted))
    dispatch("thread.runtime-mode.set", thread, runtimeMode="auto-accept-edits")
    edits = tool("omp", thread, "write", "decline"), tool("omp", thread, "bash", "decline")
    check("accepting edits: writes alone, asks before a command", edits[0]["ran"] and not edits[0]["asked"] and edits[1]["asked"] and not edits[1]["ran"], edits)
    dispatch("thread.runtime-mode.set", thread, runtimeMode="full-access")
    free = tool("omp", thread, "bash", "decline"), tool("omp", thread, "write", "decline")
    check("full access: runs without asking", all(f["ran"] and not f["asked"] for f in free), free)
    dispatch("thread.runtime-mode.set", thread, runtimeMode="approval-required")
    back = tool("omp", thread, "bash", "decline")
    check("returning to Supervised asks again", back["asked"] and not back["ran"], back)
    t3("thread", "start", str(project), "Hello", "--title", "plain", "--provider", "omp-plain", "--model", model, "--wait", "--json")
    (plain,) = {r["threadId"] for r in rows("SELECT payload_json FROM orchestration_v2_projection_runs")} - {thread}
    dispatch("thread.runtime-mode.set", plain, runtimeMode="approval-required")
    control = tool("omp-plain", plain, "write", "decline")
    check("without always-ask the file is written unasked", control["ran"] and not control["asked"], control)
    say("usage recorded:", json.dumps(runs(thread)[0])[-600:])
except Exception:
    say("SERVER LOG", "\n".join(l for l in (work / "server.log").read_text(errors="replace").splitlines() if "omp" in l.lower() or "acp" in l.lower())[-3000:])
    say("MODEL CALLS", asked[-5:])
    raise
finally:
    process.terminate()
    process.wait(30)
print("\n".join(f"{'right' if good else 'WRONG'} {name}" for good, name in results))
sys.exit(not all(good for good, _ in results))
