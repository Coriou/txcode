"""Before/after observations on the disposable macOS runner. Never print captured data."""
import hashlib, os, re, stat, subprocess
from pathlib import Path


def files(base):
    result = {}
    if not base.exists():
        return result
    for path in [base, *base.rglob("*")]:
        try:
            info = path.lstat()
            digest = ""
            if stat.S_ISREG(info.st_mode):
                with path.open("rb") as f:
                    digest = hashlib.file_digest(f, "sha256").digest()
            elif stat.S_ISLNK(info.st_mode):
                digest = os.readlink(path)
            result[str(path.relative_to(base))] = info.st_mode, info.st_mtime_ns, digest
        except FileNotFoundError:
            # An active browser can rotate a log during enumeration.
            result[str(path.relative_to(base))] = None
    return result


def output(*args, timeout=30):
    return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=timeout)


def processes(app, roots):
    rows = [line.strip().split(None, 2) for line in output("ps", "-axo", "pid=,ppid=,comm=").splitlines()]
    found = {int(pid) for pid, _, path in rows if int(pid) in roots or str(app)+"/" in path}
    while True:
        children = {int(pid) for pid, parent, _ in rows if int(parent) in found}
        if children <= found:
            return found
        found |= children


def listeners():
    ports = {}
    done = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"],
                          capture_output=True, text=True, timeout=30)
    if done.returncode and not (done.returncode == 1 and not done.stderr and not done.stdout):
        raise RuntimeError("TCP listener inventory unavailable")
    for line in done.stdout.splitlines():
        if line.startswith("p"):
            pid = int(line[1:])
        if line.startswith("n"):
            ports.setdefault(int(line.rsplit(":", 1)[1]), set()).add(pid)
    return ports


def snapshot(work, schemes):
    library = Path.home()/"Library"
    result = {"LaunchAgents": (files(library/"LaunchAgents"), files(Path("/Library/LaunchAgents")))}
    try:
        labels = {row.split("\t")[-1] for row in output("launchctl", "list").splitlines()[1:]}
        if labels:
            result["launchd"] = labels
    except subprocess.SubprocessError:
        pass
    try:
        items = output("sfltool", "dumpbtm", timeout=5)
        ids = set(re.findall(r"^\s*Identifier:\s*(.+)$", items, re.M))
        if ids:
            result["login items"] = ids
    except subprocess.SubprocessError:
        pass
    keychain = library/"Keychains/login.keychain-db"
    if keychain.exists():
        # No queries for credentials. This cannot detect reads or attribute writes.
        result["login Keychain metadata"] = {
            p.name: (p.stat().st_size, p.stat().st_mtime_ns)
            for p in keychain.parent.glob(keychain.name+"*") if p.exists()
        }
    # Query existence only. Never request an item, its attributes, or user interaction.
    try:
        answers = output(work/"handlers", *(s+"://example.org" for s in schemes), work/"sample.html")
        *paths, storage = answers.splitlines()
        for key, path in zip([*schemes, "html"], paths, strict=True):
            result["handler "+key] = path
        if storage in ("present", "absent"):
            result["Light Safe Storage"] = storage
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return result


def compare(before, after, schemes, say):
    failed = []
    for key in ["LaunchAgents", "launchd", "login items", "login Keychain metadata", "Light Safe Storage",
                *("handler "+s for s in [*schemes, "html"])]:
        if key not in before or key not in after:
            say(key, "NOT SEEN")
        elif key == "Light Safe Storage":
            say(key, "SAME" if before[key] == after[key] else "CHANGED", before[key], "to", after[key])
        elif before[key] == after[key]:
            say(key, "SAME")
        elif isinstance(before[key], set):
            added = after[key] - before[key]
            related = any(re.search("tx.?code|t3code|coriou", item, re.I) for item in added)
            say(key, "CHANGED added", len(added), "removed", len(before[key]-after[key]),
                "app label added", related)
            if related:
                failed.append(key)
        else:
            say(key, "CHANGED", "to Light" if key.startswith("handler ") and
                after[key].endswith("/Tx Code Light.app") else "unattributed")
            if key != "login Keychain metadata":
                failed.append(key)
    say("Keychain requests and native prompts NOT SEEN")
    return failed
