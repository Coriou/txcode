#!/usr/bin/env bash
# Extend the updater test's Darwin command fixtures on Linux. Only macOS can
# establish APFS block sharing. Here we exercise both snapshot code paths.
if [[ ${TXCODE_UPDATE_FIXTURE:-} == 1 && ${TXCODE_UPDATE_FIXTURE_ROOT:-} == /tmp/* ]]; then
  plutil() {
    [[ $1 == -extract && $3 == raw && $4 == -o && $5 == - ]] || return 1
    jq -r --arg key "$2" '
      getpath($key | split(".") | map(tonumber? // .))
      | if . == null then error("missing key") else . end
    ' "$6"
  }
  mount() { printf 'fixture on / (apfs, local)\n'; }
  stat() {
    if [[ $1 == -f && $2 == %d ]]; then
      command stat -c %d "$3"
    else
      command stat "$@"
    fi
  }
  cp() {
    if [[ $1 == -c ]]; then
      shift
      command cp --reflink=auto "$@"
    else
      command cp "$@"
    fi
  }
fi
