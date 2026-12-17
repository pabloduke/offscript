#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

project="offscript-review-$(date +%s)-$$"
export OFFSCRIPT_PORT=0 OFFSCRIPT_JOB_SECONDS=4 OFFSCRIPT_FAIL_REQUEST=3
stack() { docker compose -p "$project" -f compose.yaml -f compose.override.yaml "$@"; }
trap 'stack down -v --rmi local' EXIT
trap 'stack logs --tail 12 app worker media' ERR
start() {
    stack up -d "$@"
    url="http://$(stack port app 8000)"
    for _ in {1..30}; do
        if curl -fs "$url/" >/dev/null; then return; fi
        sleep 1
    done
    return 1
}

start --build
uv run --locked python tests/review/browser.py "$url"
queue=/api/v1/cuts/1/revision-requests
history=$(curl -fsS "$url$queue")
stack down
start
[[ $(curl -fsS "$url$queue") == "$history" ]]
[[ $(stack exec -T db psql -U offscript -Atc 'SELECT count(*) FROM notes') == 10 ]]
[[ $(stack exec -T db psql -U offscript -Atc 'SELECT count(*) FROM cuts') == 8 ]]
curl -fsS --range 0-63 "$url/api/v1/cuts/2/media" >/dev/null
echo "PASS: notes, drafts, media and history survived recreation"
