"""Sign the disposable package last. Keep the ephemeral private key in memory."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tempfile

assert __debug__ and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
assert os.environ["GITHUB_REPOSITORY"] == "Coriou/txcode"
assert os.environ.get("RUNNER_DEBUG") != "1"

def must(*cmd):
    return subprocess.check_output(cmd, text=True, timeout=45)


def private(*cmd, data=None):
    """No argument, stdout or secret in exceptions, including timeouts."""
    try:
        job = subprocess.run(cmd, input=data, capture_output=True, timeout=30)
    except Exception:
        raise RuntimeError("key setup failed") from None
    if job.returncode:
        status = re.search(rb"Import status (-?[0-9]+)", job.stderr)
        error = int(status[1]) if status else job.returncode
        raise RuntimeError(f"{Path(cmd[0]).name} failed ({error})")
    return job.stdout


@contextmanager
def temporary_chain(name):
    old = shlex.split(must("security", "list-keychains", "-d", "user"))
    default = shlex.split(must("security", "default-keychain", "-d", "user"))
    chain = work / f"{name}.keychain-db"
    password = secrets.token_hex(24)
    private("security", "create-keychain", "-p", password, chain)
    try:
        private("security", "unlock-keychain", "-p", password, chain)
        must("security", "set-keychain-settings", "-lut", "3600", chain)
        must("security", "list-keychains", "-d", "user", "-s", chain)
        must("security", "default-keychain", "-d", "user", "-s", chain)
        yield chain, password
    finally:
        try:
            must("security", "list-keychains", "-d", "user", "-s", *old)
            must("security", "default-keychain", "-d", "user", "-s", *default)
        finally:
            must("security", "delete-keychain", chain)
            assert not chain.exists()



@contextmanager
def signer(name):
    with temporary_chain(name) as (chain, password):
        config = work / "trial.cnf"
        config.write_text("""[req]
distinguished_name=subject
prompt=no
x509_extensions=signing
[subject]
CN=Disposable signing trial
[signing]
basicConstraints=critical,CA:false
keyUsage=critical,digitalSignature
extendedKeyUsage=critical,codeSigning
""")
        openssl = Path("/usr/local/opt/openssl@3/bin/openssl")
        key = private(openssl, "genrsa", "-traditional", "2048")
        cert = private(openssl, "req", "-new", "-x509", "-sha256", "-days", "1",
                       "-config", config, "-key", "/dev/stdin", data=key)
        private(work / "import", chain, data=key + cert)
        del key
        private("security", "set-key-partition-list", "-S", "apple-tool:,apple:", "-s", "-k", password, chain)
        fingerprint = hashlib.sha1(private(openssl, "x509", "-outform", "DER", data=cert)).hexdigest().upper()
        assert fingerprint in must("security", "find-identity", "-p", "codesigning", chain)
        yield chain, fingerprint


app = Path(sys.argv[1])
commit = must("git", "rev-parse", "HEAD").strip()
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    subprocess.run(["clang", "-Wno-deprecated-declarations", "-framework", "Foundation", "-framework", "Security",
                    "-x", "objective-c", "-", "-o", work / "import"], input=r"""// Feed a disposable PEM identity directly into the runner's file keychain via stdin.
#import <Foundation/Foundation.h>
#import <Security/Security.h>

int main(int argc, char **argv) {
  @autoreleasepool {
    if (argc != 2) return 1;
    SecKeychainRef chain;
    if (SecKeychainOpen(argv[1], &chain)) return 2;
    SecTrustedApplicationRef signer;
    if (SecTrustedApplicationCreateFromPath("/usr/bin/codesign", &signer)) return 3;
    SecAccessRef access;
    if (SecAccessCreate(CFSTR("Trial"), (CFArrayRef)@[ (id)signer ], &access)) return 4;
    NSData *input = [[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
    SecExternalFormat format = kSecFormatPEMSequence;
    SecExternalItemType type = kSecItemTypeAggregate;
    SecItemImportExportKeyParameters params = { .version = SEC_KEY_IMPORT_EXPORT_PARAMS_VERSION, .accessRef = access };
    OSStatus status = SecItemImport((CFDataRef)input, NULL, &format, &type, 0, &params, chain, NULL);
    if (status) fprintf(stderr, "Import status %d\n", (int)status);
    return status ? 5 : 0;
  }
}
""", text=True, check=True)
    with signer("sample") as (chain, fingerprint):
        command = [sys.executable, "tx/sign.py", app]
        subprocess.run([*command, fingerprint, commit, "--sign-with", chain], check=True)
        for cert, sha, reason in [("0" * 40, commit, "unexpected signer"),
                                  (fingerprint, "0" * 40, "unexpected commit")]:
            result = subprocess.run([*command, cert, sha], capture_output=True, text=True)
            assert result.returncode and reason in result.stderr, result.stderr[-500:]
            print("Rejected", reason)
        subprocess.run([*command, fingerprint, commit], check=True)
        print("Verified expected signer and package commit")
