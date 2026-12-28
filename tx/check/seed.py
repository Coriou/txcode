"""Export only DDL and migration numbers, never rows from a server."""
import base64, gzip, hashlib, json, os, sqlite3, subprocess, time
from pathlib import Path

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REF"] == "refs/heads/tx/light-copy"
home = Path(os.environ["RUNNER_TEMP"]) / "synthetic"
home.mkdir()
os.chdir(home)
version = "0.1.16-nightly.20261209.5954"
url = f"https://github.com/Coriou/txcode/releases/download/v{version}/Tx-Code-{version}-x64.dmg"
subprocess.run(["curl", "-fsSL", "--retry", "3", url, "-o", "old.dmg"], check=True)
with open("old.dmg", "rb") as dmg:
    assert hashlib.file_digest(dmg, "sha256").hexdigest() == "f83200842769fe7fd2bae27d5b520587f5cf93d5670191919cf609ecc3cf5c0a"
mount = home / "disk"
subprocess.run(["hdiutil","attach","-readonly","-nobrowse","-mountpoint",mount,"old.dmg"], check=True)
try:
    app, = mount.glob("*.app")
    data = home / ".txcode"
    env = dict(os.environ, HOME=str(home), T3CODE_HOME=str(data), ELECTRON_RUN_AS_NODE="1",
               T3CODE_TELEMETRY_ENABLED="false", T3CODE_DISABLE_AUTO_UPDATE="true")
    proc = subprocess.Popen([app/"Contents/MacOS/Tx Code", app/"Contents/Resources/app.asar/apps/server/dist/bin.mjs",
                             "serve","--host","127.0.0.1","--port","4557"], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            if (data/"userdata/server-runtime.json").exists(): break
            assert proc.poll() is None
            time.sleep(1)
        else: raise TimeoutError
    finally:
        proc.terminate()
        proc.wait(40)
finally:
    subprocess.run(["hdiutil","detach",mount], check=True)

db = sqlite3.connect((data/"userdata/statev2.sqlite").as_uri()+"?mode=ro", uri=True)
migrations = list(db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id"))
assert migrations[-1][0] == 133
ddl = list(db.execute("""SELECT type,name,sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'
  AND sql IS NOT NULL AND name NOT IN (SELECT name FROM pragma_table_list WHERE type='shadow')"""))
assert any(name == "orchestration_v2_message_search" for _,name,_ in ddl)
with open(os.environ["GITHUB_OUTPUT"], "a") as out:
    print("ddl="+base64.b64encode(gzip.compress(json.dumps([ddl,migrations]).encode())).decode(), file=out)
