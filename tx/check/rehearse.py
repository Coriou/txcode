"""Disposable Intel runner only. Reuse the package fixture and signing key setup."""
from pathlib import Path
import os
import sys
import subprocess

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode" and os.environ.get("RUNNER_DEBUG") != "1"
here = Path(__file__).resolve().parent
sys.argv[1:] = ["unused", "unused", "right"]
exec((here / "package.py").read_text().split("old, new = install")[0])
old = install(old_dmg, "installed")
print("manifest", packaged_manifest(old)["t3codeCommitHash"], plist(old)["CFBundleShortVersionString"])
print("codesign", run("codesign", "--verify", "--deep", "--strict", old).returncode)
sample(user / "statev2.sqlite")
path, password = keychain("fixture")
try:
    start(old)
    assert page("!!window.desktopBridge")
    stop(old)
    for root in [user, profile]:
        print("top", sorted(p.name for p in root.iterdir()))
        print("special", [str(p.relative_to(root)) for p in root.rglob("*")
                          if p.is_symlink() or not (p.is_dir() or p.is_file() and p.stat().st_nlink == 1)])
        found = run("/usr/sbin/lsof", "-nP", "+D", root)
        print("lsof", found.returncode, len(found.stdout), found.stderr[:300])
    with sqlite3.connect(user / "statev2.sqlite") as db:
        history = db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id").fetchall()
        source = must("git", "show", "8715a6cf24:apps/server/src/persistence/Migrations.ts")
        expected = [(int(i), n) for i, n in re.findall(r'\[(\d+), "(\w+)", Migration', source)]
        print("history", len(history), len(expected), sorted(set(history) ^ set(expected))[:10])
        print("foreign keys", db.execute("PRAGMA foreign_key_check").fetchmany(2))
        for table in ["scheduled_tasks", "orchestration_v2_projection_subagents", "orchestration_v2_effect_outbox"]:
            print(table, [r[1] for r in db.execute(f"PRAGMA table_info({table})")])
finally:
    must("security", "delete-keychain", path)
