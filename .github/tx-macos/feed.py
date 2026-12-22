#!/usr/bin/env python3
"""Exercise the packaged feed without credentials or network provider calls."""
import datetime
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

assert os.environ["GITHUB_ACTIONS"] == "true"


def provider(index):
    if "--version" in sys.argv:
        print("codex-cli 0.180.0")
        return
    now = int(time.time())
    name = "fixture" + str(index)
    results = {
        "initialize": dict(codexHome=os.environ["CODEX_HOME"], platformFamily="unix",
                           platformOs="macos", userAgent="codex/0.180.0"),
        "account/read": dict(requiresOpenaiAuth=True, account=dict(
            type="chatgpt", email=name + "@example.invalid", planType="pro")),
        "config/read": dict(config={}, origins={}),
        "account/rateLimits/read": dict(
            accountId=name, rateLimitResetCredits=dict(availableCount=index),
            rateLimits=dict(planType="pro", limitId="codex",
                            primary=dict(usedPercent=10, resetsAt=now + 7200, windowDurationMins=300),
                            secondary=dict(usedPercent=20 * index, resetsAt=now + 259200,
                                           windowDurationMins=10080))),
    }
    for line in sys.stdin:
        frame = json.loads(line)
        if "id" in frame:
            method = frame["method"]
            with (Path.home() / "calls").open("a") as out:
                print(index, method, file=out)
            if method == "model/list":
                stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
                (Path(os.environ["CODEX_HOME"]) / "models_cache.json").write_text(json.dumps(dict(fetched_at=stamp)))
            result = results.get(method, dict(data=[], nextCursor=None))
            print(json.dumps(dict(id=frame["id"], result=result)), flush=True)


def get(port, endpoint):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        connection.request("GET", endpoint, headers={
            "Host": "fixture.ts.net" if port == 3770 else f"127.0.0.1:{port}",
            "Tailscale-User-Login": "fixture",
        })
        response = connection.getresponse()
        if response.status == 503:
            raise ConnectionRefusedError("still starting")
        assert response.status == 200, response.status
        return response.read()
    finally:
        connection.close()


def timestamp(value):
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def check(home, count):
    settings = home / ".txcode/userdata/settings.json"
    settings.parent.mkdir(parents=True)
    instances = {}
    for i in (1, 2):
        binary = home / f"fixture{i}"
        if i <= count:
            binary.write_bytes(Path(__file__).read_bytes())
            binary.chmod(0o755)
        directory = home / f"profile{i}"
        directory.mkdir()
        instances["codex" if i == 1 else "codex-two"] = dict(
            driver="codex", enabled=True, displayName=f"Sample {i}",
            config=dict(binaryPath=str(binary), homePath=str(directory)))
    settings.write_text(json.dumps(dict(providerInstances=instances)))
    env = dict(os.environ, HOME=str(home), CFFIXED_USER_HOME=str(home),
               ELECTRON_RUN_AS_NODE="1", T3CODE_TELEMETRY_ENABLED="false")
    env.pop("T3CODE_HOME", None)
    with socket.socket() as guard, (home / "output").open("wb") as log:
        if not count:
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            guard.bind(("127.0.0.1", 3770))
            guard.listen()
        command = [env["EXE"], env["ASAR"] + "/apps/server/dist/bin.mjs",
                   "serve", "--host", "127.0.0.1", "--port", "4555"]
        process = subprocess.Popen(command, cwd=home, env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                assert process.poll() is None, process.returncode
                try:
                    get(4555, "/api/auth/session")
                    if not count:
                        if b"usage feed is off" in (home / "output").read_bytes():
                            print("Port collision left the server available")
                            return
                    else:
                        data = get(3770, "/usage.json")
                        assert b"@" not in data
                        accounts = [a for p in json.loads(data)["limits"] if p["provider"] == "codex"
                                    for w in p["windows"] if w["kind"] == "weekly" for a in w["byAccount"]]
                        if accounts:
                            print("Weekly rows", len(accounts), "fixture labels",
                                  [a["name"] in ("Sample 1", "Sample 2") for a in accounts])
                        if len(accounts) >= count:
                            break
                except ConnectionRefusedError:
                    pass
                time.sleep(0.5)
            else:
                raise TimeoutError("server readiness")
            assert sorted(a["name"] for a in accounts) == [f"Sample {i+1}" for i in range(count)]
            for a in accounts:
                i = int(a["name"][-1])
                assert a["remainingPercent"] == 100 - 20 * i and a["pace"] == "under"
                assert 42 <= a["paceRemainingPercent"] <= 44
                assert a["bankedResets"]["available"] == i
                assert abs(timestamp(a["checkedAt"]) - time.time()) < 900
                assert abs(timestamp(a["resetsAt"]) - time.time() - 259200) < 120
            print("Validated weekly accounts", count)
        except Exception:
            if (home / "calls").exists():
                print(sorted(set((home / "calls").read_text().splitlines())))
            raise
        finally:
            process.terminate()
            process.wait(timeout=30)


if Path(sys.argv[0]).name.startswith("fixture"):
    provider(int(sys.argv[0][-1]))
else:
    for size in (2, 1, 0):
        with tempfile.TemporaryDirectory() as root:
            check(Path(root), size)
