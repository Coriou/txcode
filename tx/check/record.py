"""Emit reviewed build inputs next to the unsigned image. Run in the renamed build tree."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["git", *args])


def record(commit, tree, version, checksum, revision="HEAD", built=False):
    base = "apps/server/src/persistence/Migrations.ts"
    code = Path(base).read_bytes() if built else git("show", revision + ":" + base)
    entries = code.decode().split("const migrationEntries = [", 1)[1].split("] as const;", 1)[0]
    history = [[int(i), name] for i, name in re.findall(r'\[\s*(\d+),\s*"(\w+)",', entries)]
    if not history or [n for n, _ in history] != list(range(1, len(history) + 1)):
        raise ValueError("review the migration manifest")
    # Conservative dependency boundary. A change outside the migrations can force a full backup.
    inputs = ["apps/server/src", "packages", "pnpm-lock.yaml"]
    source = hashlib.sha256(git("ls-tree", "-r", revision, "--", *inputs))
    if built:
        actual = subprocess.check_output(["node", "--input-type=module", "-e",
            'import {migrationManifest} from "./src/persistence/Migrations.ts"; console.log(JSON.stringify(migrationManifest))'],
            cwd="apps/server")
        if json.loads(actual) != history:
            raise ValueError("unrecognized manifest")
        source.update(git("diff", "--binary", "HEAD", "--", *inputs))
    return dict(commit=commit, tree=tree, version=version, dmg=checksum, history=history, sources=source.hexdigest())


if __name__ == "__main__":
    image = Path(sys.argv[1])
    with image.open("rb") as f:
        checksum = hashlib.file_digest(f, "sha256").hexdigest()
    row = record(git("rev-parse", "HEAD").decode().strip(), git("rev-parse", "HEAD^{tree}").decode().strip(),
                 sys.argv[2], checksum, built=True)
    row["object"] = git("cat-file", "commit", "HEAD").decode()
    data = (json.dumps(row, sort_keys=True) + "\n").encode()
    image.with_suffix(".json").write_bytes(data)
    print("Record SHA-256", hashlib.sha256(data).hexdigest(), "DMG SHA-256", checksum)
