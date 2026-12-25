"""Runs one share of the repository's tests and fails if a test file was left out."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

name, _, number = sys.argv[1].partition("-")
SHARES = dict(server=5, web=1, browser=2, packages=3, node=1)


def group(path):
    if path.startswith(".github/scripts/") or path.startswith("tx/"):
        return "node"
    if path.startswith("apps/server/"):
        return "server"
    if path.startswith("apps/web/"):
        return "browser" if ".browser.test." in path else "web"
    return "packages"


paths = subprocess.check_output(["git", "ls-files", "-z"], text=True).split("\0")
# The updater's own tests stand in for macOS commands, so they run on a Mac.
files = sorted(p for p in paths if re.search(r"\.(test|spec|story)\.[cm]?[jt]sx?$", p) and not p.startswith((".repos/", "scripts/fork/")))
batch = [p for p in files if group(p) == name][int(number) - 1 :: SHARES[name]]
print(len(batch), "of", len(files), "test files", flush=True)
if name == "node":
    sys.exit(subprocess.call(["node", "--test", *batch]))

report = Path(os.environ["RUNNER_TEMP"]) / "vitest.json"
status = subprocess.call(["vp", "test", "run", "--reporter=default", "--reporter=json", f"--outputFile.json={report}", *batch])
data = json.loads(report.read_text())
ran = {str(Path(suite["name"]).resolve().relative_to(Path.cwd())): suite for suite in data["testResults"]}
failures = [f"never ran: {p}" for p in batch if p not in ran]
for path, suite in ran.items():
    failed = [test["fullName"] for test in suite["assertionResults"] if test["status"] == "failed"]
    if suite["status"] == "failed" or failed:
        failures += [f"{path} > {test}" for test in failed or ["the whole file"]]
lines = [f"**{sys.argv[1]}**: {len(ran)} files, {data['numPassedTests']} passed, {data['numFailedTests']} failed, {data['numPendingTests']} skipped"]
lines += [f"- `{failure[:300]}`" for failure in failures]
print("RESULT", "\nRESULT ".join(lines))
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
    print("\n".join(lines), file=out)
sys.exit(bool(status or failures))
