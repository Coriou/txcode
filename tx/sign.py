"""Sign a staged Tx Code.app or check it before replacement. Verify the download separately."""
import argparse
import json
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import tempfile

MEDIA = {"com.apple.security." + name for name in
         ("device.audio-input", "device.camera", "automation.apple-events")}


def must(*args):
    return subprocess.check_output(args, timeout=90, text=True)


def packaged_manifest(app):
    with (app / "Contents/Resources/app.asar").open("rb") as file:
        _, header_size, _, length = struct.unpack("<4I", file.read(16))
        entry = json.loads(file.read(length))["files"]["package.json"]
        file.seek(8 + header_size + int(entry["offset"]))
        return json.loads(file.read(entry["size"]))


def components(app):
    """Sign the main executable of a code bundle only through that bundle."""
    nested, bundled, loose = {app}, set(), set()
    for path in app.rglob("*"):
        if path.is_symlink():
            continue
        if path.is_dir() and path.suffix in (".framework", ".app", ".xpc", ".bundle"):
            if path.suffix == ".framework":
                binary = path / path.stem
            else:
                info = path / "Contents/Info.plist"
                if not info.exists():
                    continue
                binary = path / "Contents/MacOS" / plistlib.loads(info.read_bytes()).get("CFBundleExecutable", "")
            if binary.is_file():
                nested.add(path)
                bundled.add(binary.resolve())
        elif path.is_file():
            with path.open("rb") as stream:
                magic = stream.read(4).hex()
            if magic in ("feedface", "cefaedfe", "feedfacf", "cffaedfe", "cafebabe", "bebafeca", "cafebabf", "bfbafeca"):
                loose.add(path)
    bundled.add((app / "Contents/MacOS" / plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleExecutable"]).resolve())
    children = nested | {p for p in loose if p.resolve() not in bundled}
    return sorted(children, key=lambda p: (-len(p.parts), str(p)))


def check_build(app, fingerprint, commit):
    if not re.fullmatch("[A-F0-9]{40}", fingerprint):
        raise ValueError("expected certificate fingerprint")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if info["CFBundleIdentifier"] != "net.coriou.txcode":
        raise ValueError("unexpected bundle")
    manifest = packaged_manifest(app)
    if not re.fullmatch("[a-f0-9]{40}", commit) or manifest["t3codeCommitHash"] != commit[:12]:
        raise ValueError("unexpected commit")


def verify(app, fingerprint, commit):
    check_build(app, fingerprint, commit)
    must("codesign", "--verify", "--deep", "--strict", "--all-architectures", app)
    for path in components(app):
        try:
            must("codesign", "-v", "--strict", f'-R=certificate leaf = H"{fingerprint}"', path)
        except subprocess.CalledProcessError as error:
            if error.returncode == 3:
                raise ValueError("unexpected signer") from error
            raise


def sign(app, fingerprint, commit, chain):
    check_build(app, fingerprint, commit)
    with tempfile.TemporaryDirectory() as tmp:
        plist = Path(tmp) / "rights.plist"
        plist.write_bytes(plistlib.dumps(dict.fromkeys(MEDIA, True)))
        for path in components(app):
            executable = path.suffix in (".app", ".xpc") or (path.is_file() and "executable" in must("file", "-b", path))
            rights = ["--entitlements", plist] if executable else []
            must("codesign", "--force", "--sign", fingerprint, "--keychain", chain,
                 "--timestamp=none", "--options", "runtime", *rights, path)
    verify(app, fingerprint, commit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("fingerprint", help="pinned uppercase certificate SHA-1")
    parser.add_argument("commit", help="full package commit from the trial summary (app stores 12 digits)")
    parser.add_argument("--sign-with", type=Path, help="unlocked keychain, omit for verification only")
    args = parser.parse_args()
    if args.sign_with:
        sign(args.app, args.fingerprint, args.commit, args.sign_with)
    else:
        verify(args.app, args.fingerprint, args.commit)
