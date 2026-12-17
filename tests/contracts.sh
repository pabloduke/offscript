#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

project="offscript-contract-$(date +%s)-$$"
stack() {
    docker compose -p "$project" -f compose.yaml -f compose.override.yaml \
        -f tests/compose.contract.yaml "$@"
}
trap 'stack down -v' EXIT
stack up -d seed
stack wait seed
address=$(stack port db 5432)
OFFSCRIPT_TEST_PORT="${address##*:}" uv run --locked python -m pytest tests --ignore=tests/dev_media "$@"
