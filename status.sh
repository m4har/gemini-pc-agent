#!/usr/bin/env bash
# Report health, PIDs, ports and the capability summary. Read-only.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
exec /bin/bash "$ROOT/start.sh" --status
