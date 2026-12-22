#!/usr/bin/env bash
set -euo pipefail
cd "$GITHUB_WORKSPACE"

if [[ -f scripts/fork/update-txcode-macos.test.ts && ( $JOB == packages-* || $JOB == changed ) ]]; then
  export BASH_ENV="$RUNNER_TEMP/tx/updater-fixture.sh"
  echo "Updater unit tests use Darwin command fixtures on Linux. Verify APFS on macOS." >> "$GITHUB_STEP_SUMMARY"
fi

failed=0
check() {
  echo "::group::$*"
  if ! "$@"; then
    echo "- Failed \`$*\`" | tee -a "$GITHUB_STEP_SUMMARY"
    failed=1
  fi
  echo "::endgroup::"
}

case "$JOB" in
  check)
    test -z "$(git ls-files .github/pr-assets)"
    check vp run check
    check vp run knip:check
    ;;
  generated)
    for package in @t3tools/source-control-github t3 @t3tools/issue-tracker-linear; do
      check vp run --filter "$package" generate --check
    done
    if jq -e '.scripts["html-render:generate"]' package.json >/dev/null; then
      check vp run html-render:generate --check
    fi
    check vp run i18n:check
    if test -f scripts/tx-brand-icons/verify.ts; then
      check node scripts/tx-brand-icons/verify.ts
    fi
    check python3 -B .github/scripts/stage-preview-bundle.test.py
    check node scripts/release-smoke.ts
    for crate in native/*/Cargo.toml; do
      check cargo fmt --manifest-path "$crate" -- --check
      check cargo test --locked --manifest-path "$crate"
    done
    ;;
  changed)
    vp run check:changed "$BASE" --concurrency 2 --timeout 3000 2>&1 | tee "$RUNNER_TEMP/changed.log" || failed=1
    ;;
  build)
    vp run build:desktop
    check node apps/desktop/scripts/verify-preload-bundle.mjs
    check node apps/web/scripts/verify-eager-chunks.ts
    check node apps/web/scripts/verify-built-boot.ts
    (
      export T3CODE_TELEMETRY_ENABLED=false
      node apps/server/dist/bin.mjs --no-browser --base-dir "$RUNNER_TEMP/smoke" \
        --host 127.0.0.1 --port 49178 > "$RUNNER_TEMP/server.log" 2>&1 &
      server=$!
      trap 'kill "$server" 2>/dev/null || true' EXIT
      curl -fsS --retry 30 --retry-connrefused --retry-delay 1 --max-time 5 \
        -o /dev/null http://127.0.0.1:49178/api/auth/session &&
        curl -fsS http://127.0.0.1:49178/ | grep 'id="root"' > /dev/null
    ) || failed=1
    check node apps/server/scripts/cli.ts build-exe
    check apps/server/dist-exe/t3 --version
    electron=$(node -p "require('./apps/desktop/node_modules/electron')")
    check timeout 240 xvfb-run -a node scripts/smoke-desktop-app.ts --executable "$electron" --app apps/desktop \
      --artifacts-dir "$RUNNER_TEMP/desktop-launch"
    ;;
  *)
    export T3CODE_TRANSFER_BUDGET_REPORT_PATH="$RUNNER_TEMP/budget.md"
    export T3CODE_TRANSFER_BUDGET_RESULT_PATH="$RUNNER_TEMP/budget.json"
    export T3CODE_TRANSFER_BUDGET_SCENARIOS_PATH="$RUNNER_TEMP/scenarios.json"
    export T3CODE_WIRE_BENCHMARK_REPORT_PATH="$RUNNER_TEMP/wire.md"
    export T3CODE_WIRE_BENCHMARK_RESULT_PATH="$RUNNER_TEMP/wire.json"
    export T3CODE_CLIENT_WIRE_BENCHMARK_REPORT_PATH="$RUNNER_TEMP/client.md"
    export T3CODE_CLIENT_WIRE_BENCHMARK_RESULT_PATH="$RUNNER_TEMP/client.json"
    python3 "$RUNNER_TEMP/tx/shards.py" 2>&1 | tee "$RUNNER_TEMP/tests.log" || failed=1
    ;;
esac
if (( failed )); then
  for log in "$RUNNER_TEMP/changed.log" "$RUNNER_TEMP/tests.log"; do
    if test -f "$log"; then
      sed -E $'s/\033\\[[0-9;]*m//g' "$log" | grep -E '^ *(FAIL |✖ |× |❯ )' | tail -15 | tee -a "$GITHUB_STEP_SUMMARY" || true
    fi
  done
fi
exit "$failed"
