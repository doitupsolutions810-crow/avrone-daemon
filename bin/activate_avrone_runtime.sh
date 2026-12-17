#!/usr/bin/env bash
# Safe, idempotent activation entrypoint. All wiring lives in reviewed source files.
set -Eeuo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$ROOT/bin/avrone_master.sh" "$@"
