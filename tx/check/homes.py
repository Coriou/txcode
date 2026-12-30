"""Run both renamed developer commands against synthetic homes, including aliases."""
import os
from pathlib import Path
import subprocess
import tempfile

assert os.environ["GITHUB_ACTIONS"] == "true"
with tempfile.TemporaryDirectory() as home:
    root = Path(home)
    source = root / "seed"
    source.write_bytes(b"fixture")
    def guard(target, expected):
        done = subprocess.run(["node", "--input-type=module", "-e",
            'import { guardHome } from "./tx/protect.mjs"; guardHome(process.argv[1])', target],
            env=dict(os.environ, HOME=home), capture_output=True, text=True, timeout=30)
        assert done.returncode == expected, (target.name, done.returncode)
        if expected: assert "Refusing to" in done.stderr

    guard(root / ".txcode/worktrees/example/.t3", 0)
    for folder in (".t3", ".txcode", ".txcode-light"):
        real = root / folder
        database = real / "userdata/statev2.sqlite"
        database.parent.mkdir(parents=True)
        database.write_bytes(b"untouched")
        alias = root / (folder + "-alias")
        alias.symlink_to(real)
        linked = root / (folder + "-link")
        (linked / "userdata").mkdir(parents=True)
        (linked / "userdata/statev2.sqlite").hardlink_to(database)
        targets = [real, alias, linked]
        for suffix in ("-wal", "-shm", "-journal"):
            original = database.with_name(database.name + suffix)
            original.write_bytes(b"untouched")
            for kind in ("hardlink_to", "symlink_to"):
                target = root / (folder + suffix + kind)
                sidecar = target / ("userdata/statev2.sqlite" + suffix)
                sidecar.parent.mkdir(parents=True)
                (sidecar.parent / database.name).write_bytes(b"separate")
                getattr(sidecar, kind)(original)
                targets.append(target)
        for target in targets:
            guard(target, 0 if target == root / ".txcode" else 78)
            for script, args in (
                ("migrate-dev-db", ["--source", source, "--base-dir", target]),
                ("migrate-dev-db", ["--drop-resumable", target / "userdata/statev2.sqlite"]),
                ("t3-sqlite-state", ["exec", "--base-dir", target, "--sql", "SELECT 1"]),
            ):
                done = subprocess.run(["node", f"apps/server/scripts/{script}.ts", *args],
                                      env=dict(os.environ, HOME=home), capture_output=True, text=True, timeout=60)
                assert done.returncode and "Refusing to" in done.stderr + done.stdout, (target, script, done.stderr[-800:])
                assert database.read_bytes() == b"untouched"
                assert all(file.read_bytes() == b"untouched" for file in database.parent.iterdir())
                print("refused", script, args[0], target.name)
