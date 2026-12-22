#!/usr/bin/env bash
# Run a read-only verification module inside a running service container.
# Usage: tests/verify_live.sh <service> <module> [arguments]
# The server enforces read-only sessions even if the module forgets to request them.
set -euo pipefail
cd "$(dirname "$0")/.."
service=${1:?service} module=${2:?module}
shift 2
[[ $module =~ ^verify_[a-z0-9_]+$|^test_live_guard$ ]] || { echo "Only verification modules may run here" >&2; exit 2; }
tar -cf - --exclude=__pycache__ tests |
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' \
    "${COMPOSE_PROJECT_NAME:-defi-fraud-detection}-$service-1" sh -ec '
      copy=$(mktemp -d)
      trap "rm -rf \"$copy\"" EXIT
      tar -xf - -C "$copy"
      module=$1
      shift
      PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="/workspace:$copy" python -m "tests.$module" "$@"
    ' sh "$module" "$@"
