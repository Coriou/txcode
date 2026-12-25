#!/bin/bash
set -eu
exec /bin/bash "$(dirname "$0")/update-6640.sh" --back "$@"
