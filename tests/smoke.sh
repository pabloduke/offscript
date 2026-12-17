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

dev up -d --build
html=$(page)
[[ "$html" == *"After the Rain"* && "$html" == *"Night Train"* ]]
[[ "$html" == *'/static/htmx.min.js'* ]]
curl -fsS "http://$(dev port app 8000)/static/htmx.min.js" | cmp - app/static/htmx.min.js
history="SELECT * FROM flyway_schema_history ORDER BY installed_rank"
before=$(sql "$history")
[[ $(sql "SELECT count(*) FROM flyway_schema_history WHERE success AND version = '1'") == 1 ]]
echo "PASS: initial samples and local HTMX"

sql "UPDATE cuts SET title = 'Edited & saved' WHERE title = 'Night Train'"
dev down
dev up -d
html=$(page)
[[ "$html" == *"Edited &amp; saved"* && "$html" != *"Night Train"* ]]
[[ $(sql 'SELECT count(*) FROM cuts') == 2 ]]
[[ $(sql "$history") == "$before" ]]
echo "PASS: edited title, two rows and identical migration history after recreation"

dev down -v
dev up -d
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
