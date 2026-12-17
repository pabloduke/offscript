#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

# Give each test its own project-scoped volume, network and random host port.
project="offscript-test-$(date +%s)-$$"
export OFFSCRIPT_PORT=0
dev() { docker compose -p "$project" -f compose.yaml -f compose.override.yaml "$@"; }
broken() { docker compose -p "$project-broken" -f compose.yaml -f compose.override.yaml -f tests/compose.failure.yaml "$@"; }
base() { POSTGRES_PASSWORD=test docker compose -p "$project-base" -f compose.yaml "$@"; }
cleanup() {
    broken down -v --rmi local
    base down -v --rmi local
    dev down -v --rmi local
}
trap cleanup EXIT
trap 'echo "Smoke test failed at line $LINENO" >&2' ERR
sql() { dev exec -T db psql -U offscript -At -v ON_ERROR_STOP=1 -c "$1"; }
page() {
    local url response
    url="http://$(dev port app 8000)/"
    for _ in {1..15}; do
        if response=$(curl -fs --max-time 2 "$url"); then
            printf '%s' "$response"
            return
        fi
        sleep 1
    done
    dev logs app >&2
    return 1
}

# Upgrade an existing V1 database and verify its original integer IDs survive.
dev up -d --wait db
dev run --rm --no-deps flyway -target=1 migrate
sql "INSERT INTO cuts (title) VALUES ('After the Rain'), ('Night Train')"
dev up -d --build app
html=$(page)
[[ "$html" == *"After the Rain"* && "$html" == *"Night Train"* ]]
[[ "$html" == *'/static/htmx.min.js'* ]]
curl -fsS "http://$(dev port app 8000)/static/htmx.min.js" | cmp - app/static/htmx.min.js
history="SELECT * FROM flyway_schema_history ORDER BY installed_rank"
before=$(sql "$history")
[[ $(sql "SELECT count(*) FROM flyway_schema_history WHERE success AND version = '1'") == 1 ]]
[[ $(sql "SELECT count(*) FROM flyway_schema_history WHERE success AND version = '2'") == 1 ]]
[[ $(sql 'SELECT count(*) FROM cuts WHERE id IN (1,2) AND fps_num=30 AND fps_den=1 AND total_frames=2700') == 2 ]]
url="http://$(dev port app 8000)/api/v1/cuts/1"
curl -fsS "$url" | grep -q 'After the Rain'
curl -fsS "$url/notes" | grep -Fxq '[]'
echo "PASS: V1 upgrade, metadata, notes API and local HTMX"

add_note() {
    curl -fsS "$url/notes" -H "Content-Type: application/json" \
        -d "{\"at_frame\":100,\"body\":\"$1\"}" >/dev/null
}
submit() {
    curl -fsS -X POST "$url/revision-requests" -H "Idempotency-Key: restart"
}
add_note "Original"
receipt=$(submit)
sql "UPDATE cuts SET title = 'Edited & saved' WHERE title = 'Night Train'"
dev down
dev up -d app
html=$(page)
[[ "$html" == *"Edited &amp; saved"* && "$html" != *"Night Train"* ]]
[[ $(sql 'SELECT count(*) FROM cuts') == 2 ]]
[[ $(sql "$history") == "$before" ]]
echo "PASS: edited title, two rows and identical migration history after recreation"

url="http://$(dev port app 8000)/api/v1/cuts/1"
add_note "After restart"
[[ $(submit) == "$receipt" ]]
[[ $(sql 'SELECT count(*) FROM revision_jobs') == 1 ]]
[[ $(sql 'SELECT body FROM revision_snapshots') == Original ]]
[[ $(sql 'SELECT count(*) FROM notes') == 2 ]]
echo "PASS: replay after recreation returns the original receipt and leaves the new note unassigned"

dev down -v
dev up -d app
html=$(page)
[[ "$html" == *"After the Rain"* && "$html" == *"Night Train"* ]]
[[ $(sql 'SELECT count(*) FROM cuts') == 2 ]]
echo "PASS: explicit reset restored the two samples"

base up -d --build
[[ $(base exec -T db psql -U offscript -Atc "SELECT count(*) FROM cuts") == 0 ]]
[[ $(base config --services) != *seed* ]]
echo "PASS: base stack has no seed service or samples"

if broken up -d --build; then
    echo "Expected a migration failure" >&2
    exit 1
fi
logs=$(broken logs flyway)
[[ "$logs" == *"division by zero"* ]]
for service in seed app; do
    [[ $(broken ps -a --format '{{.State}}' "$service") == created ]]
done
echo "PASS: failed migration blocked seed and app"
