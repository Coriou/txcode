"""Split tracked test files once, then compare each Vitest report to its assignment."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

temp = Path(os.environ["RUNNER_TEMP"])
summary = Path(os.environ["GITHUB_STEP_SUMMARY"])
job = os.getenv("JOB")
source = temp / "tx/upstream"
paths = subprocess.check_output(["git", "ls-files", "-z"], text=True).split("\0")
files = sorted(p for p in paths if not p.startswith(".repos/")
               and re.search(r"\.(test|spec|story)\.[cm]?[jt]sx?$", p))
selected = source.read_text().splitlines() if source.exists() else []
if selected:
    unknown = set(selected) - set(files)
    if unknown:
        sys.exit(f"Unknown test paths: {sorted(unknown)}")
    files = sorted(set(selected))


def group(path):
    if path.startswith(".github/scripts/"):
        return "node"
    if path.startswith("apps/server/"):
        return "server"
    if path.startswith("apps/web/"):
        return "browser" if ".browser.test." in path else "web"
    return "packages"


def report(line):
    print(line, flush=True)
    with summary.open("a") as out:
        print(line, file=out)


parts = {}
for name, count in [("server", 5), ("web", 1), ("browser", 2), ("packages", 3), ("node", 1)]:
    batch = [p for p in files if group(p) == name]
    for i in range(min(count, len(batch))):
        parts[f"{name}-{i+1}"] = batch[i::count]
if not files or sorted(p for batch in parts.values() for p in batch) != files:
    sys.exit("Incomplete partition")

if not job:
    jobs = [] if selected else ["check", "changed", "build", "generated"]
    jobs.extend(parts)
    report(f"**{len(files)} distinct test files** assigned exactly once in {len(parts)} shards.")
    for name, batch in parts.items():
        report(f"- {name} — {len(batch)} files")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print("matrix=" + json.dumps({"job": jobs}), file=out)
    sys.exit()

batch = parts[job]
report(f"**{job}** assigned {len(batch)} files of {len(files)}")
if job.startswith("node-"):
    sys.exit(subprocess.call(["node", "--test", *batch]))

output = temp / "vitest.json"
result = subprocess.run(["vp", "test", "run", "--reporter=default", "--reporter=json",
                         f"--outputFile.json={output}", *batch])
if not output.exists():
    sys.exit("Vitest produced no report")
data = json.loads(output.read_text())
actual = []
failures = []
for suite in data["testResults"]:
    path = str(Path(suite["name"]).resolve().relative_to(Path.cwd()))
    actual.append(path)
    failed = [test["fullName"] for test in suite["assertionResults"] if test["status"] == "failed"]
    if suite["status"] == "failed" or failed:
        failures.extend(f"{path} > {test}" for test in failed or ["suite failure"])
for test, measurement in [
    ("apps/server/benchmarks/transferBudgetV2.integration.test.ts", "budget"),
    ("apps/server/benchmarks/wireTransferBenchmark.integration.test.ts", "wire"),
    ("packages/client-runtime/src/state/wireEfficiency.test.ts", "client"),
    ("packages/client-runtime/benchmarks/wireEfficiency.test.ts", "client"),
]:
    if test in batch and not (temp / f"{measurement}.json").is_file():
        failures.append(f"Missing measurement for {test}")
report(f"Reported {len(actual)} files, {data['numPassedTests']} passed, "
       f"{data['numFailedTests']} failed, {data['numPendingTests']} pending.")
if sorted(actual) != batch:
    report(f"Missing files {sorted(set(batch) - set(actual))}")
    report(f"Extra files {sorted(set(actual) - set(batch))}, duplicates {len(actual) - len(set(actual))}")
if failures:
    report("**Failures**")
    for failure in failures[:20]:
        report(f"- `{failure[:300]}`")
sys.exit(int(bool(result.returncode or failures or sorted(actual) != batch)))
