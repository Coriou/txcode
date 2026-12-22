#!/bin/bash
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
out="$RUNNER_TEMP/out"
release() {
  local name="Tx-Code-$1-x64.dmg" url="https://github.com/Coriou/txcode/releases/download/v$1"
  mkdir -p "$2"
  for file in "$name" SHA256SUMS; do
    curl -fsSL --retry 3 "$url/$file" -o "$2/$file"
  done
}
if [[ "$1" != smoke && "$PACKAGE" == published ]]; then release "$VERSION" "$out"; fi
verify() {
  local name="Tx-Code-$1-x64.dmg"
  (cd "$2"; shasum -a 256 "$name" | grep -Fx -f - SHA256SUMS)
  hdiutil verify "$2/$name"
  hdiutil attach -readonly -nobrowse -mountpoint "$RUNNER_TEMP/mount" "$2/$name"
  ditto "$RUNNER_TEMP/mount/Tx Code.app" "$RUNNER_TEMP/Tx Code.app"
  hdiutil detach "$RUNNER_TEMP/mount"
}
app="$RUNNER_TEMP/Tx Code.app"
if [[ "$1" == rehearsal ]]; then
  release "$BASE_VERSION" "$RUNNER_TEMP/base"
  verify "$BASE_VERSION" "$RUNNER_TEMP/base"
  mv "$app" "$RUNNER_TEMP/previous.app"
fi
verify "$VERSION" "$out"
plist="$app/Contents/Info.plist"
test "$(plutil -extract CFBundleIdentifier raw "$plist")" = net.coriou.txcode
test "$(plutil -extract CFBundleShortVersionString raw "$plist")" = "$VERSION"
export EXE="$app/Contents/MacOS/$(plutil -extract CFBundleExecutable raw "$plist")"
export ASAR="$app/Contents/Resources/app.asar"
lipo "$EXE" -verify_arch x86_64
codesign --verify --deep --strict "$app"
codesign -dv --verbose=4 "$app" 2>&1 | grep 'Signature=adhoc'
(cd scripts; node --input-type=module - "$1" <<'JS'
import {extractFile} from '@electron/asar';
import assert from 'node:assert/strict';
const sha = JSON.parse(extractFile(process.env.ASAR, 'package.json')).t3codeCommitHash;
assert.match(process.env.TX_SHA, /^[a-f0-9]{40}$/);
assert.equal(sha, process.env.PACKAGE === "published" && process.argv[2] !== "smoke"
  ? process.env.TX_SHA.slice(0, 12) : process.env.TX_SHA);
console.log("Embedded revision", sha);
JS
)
find "$ASAR.unpacked" -name '*.node' ! -path '*/prebuilds/linux-*/*' ! -path '*/prebuilds/win32-*/*' > "$RUNNER_TEMP/native"
grep -q '/darwin-x64/pty.node$' "$RUNNER_TEMP/native"
while IFS= read -r module; do
  lipo "$module" -verify_arch x86_64
done < "$RUNNER_TEMP/native"
wc -l "$RUNNER_TEMP/native"
ELECTRON_RUN_AS_NODE=1 "$EXE" -e 'require(process.env.ASAR + "/node_modules/node-pty")'
case "$1" in
  smoke)
    runtime=$(node -p process.execPath)
    export T3CODE_ENVIRONMENT_LABEL="Launch fixture"
    export HOME="$RUNNER_TEMP/isolated" CFFIXED_USER_HOME="$RUNNER_TEMP/isolated"
    mkdir -p "$HOME"
    cat > "$RUNNER_TEMP/launch" <<'SH'
#!/bin/bash
exec "$EXE" --use-mock-keychain --user-data-dir="$HOME/profile" "$@"
SH
    chmod +x "$RUNNER_TEMP/launch"
    sed '/console.log("Desktop launch check passed/i\
    await page.screenshot({path: NodePath.join(artifactsDir, "window.png")});
    ' scripts/smoke-desktop-app.ts > scripts/tx-smoke.ts
    "$runtime" scripts/tx-smoke.ts --executable "$RUNNER_TEMP/launch" --artifacts-dir "$RUNNER_TEMP/proof" > "$RUNNER_TEMP/smoke.log" 2>&1 || {
      grep -E '^Desktop launch check failed|^TimeoutError:' "$RUNNER_TEMP/smoke.log" || true
      exit 1
    }
    grep '^Desktop launch check passed' "$RUNNER_TEMP/smoke.log" | tee "$RUNNER_TEMP/proof/launch.log"
    test -s "$RUNNER_TEMP/proof/window.png" ;;
  feed|rehearsal) python3 "$TX_CI/$1.py" ;;
esac
