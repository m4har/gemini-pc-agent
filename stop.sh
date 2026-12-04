#!/usr/bin/env bash
# Stop the Gemini PC Agent. Thin wrapper so `./stop.sh` exists as its own verb.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
exec /bin/bash "$ROOT/start.sh" --stop
