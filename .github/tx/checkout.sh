#!/usr/bin/env bash
set -euo pipefail

(
  initial=$(df -Pm . | awk 'END {print $4}')
  free=$initial
  rss=0
  until test -e "$RUNNER_TEMP/done"; do
    available=$(df -Pm . | awk 'END {print $4}')
    resident=$(ps -e -o rss= | awk '{sum+=$1} END {print int(sum/1024)}')
    free=$(( available < free ? available : free ))
    rss=$(( resident > rss ? resident : rss ))
    echo "$(( initial - free )) $free $rss" > "$RUNNER_TEMP/peak.tmp"
    mv "$RUNNER_TEMP/peak.tmp" "$RUNNER_TEMP/peak"
    sleep 2
  done
) </dev/null >/dev/null 2>&1 &

# Commit .github/tx/upstream with one test path per line, or empty for all checks.
# Keep the harness outside the pristine checkout, including its local actions.
if test -f "$RUNNER_TEMP/tx/upstream"; then
  git remote add upstream https://github.com/pingdotgg/t3code.git
  git fetch --no-tags --filter=blob:none --depth=1 upstream "$UPSTREAM"
  git checkout -q --detach "$UPSTREAM"
  if [[ ${JOB:-} == changed ]]; then
    git fetch --no-tags --filter=blob:none --depth=4000 upstream "$UPSTREAM"
    git fetch --no-tags --filter=blob:none --depth=400 origin "$BASE"
    git merge-base HEAD "$BASE"
  fi
elif [[ ${JOB:-} == changed ]]; then
  git fetch --no-tags --filter=blob:none --depth=64 origin "$GITHUB_SHA"
  git merge-base --is-ancestor "$BASE" HEAD
fi
git rev-parse HEAD | tee -a "$GITHUB_STEP_SUMMARY"
if [[ -n ${JOB:-} ]]; then
  git sparse-checkout set --no-cone '/*' '!/.repos/' '!/apps/mobile/modules/t3-terminal/Vendor/**/*.a'
fi
