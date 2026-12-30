#!/bin/sh
# Checks a running stack: container, Web UI, workbench, and every catalog of catalog/.
# Read-only: each catalog gets one SHOW SCHEMAS. Exit code 1 when anything fails.
# Usage: bin/check.sh   (from docker/cdata, or through: make check)
cd "$(dirname "$0")/.." || exit 1
fail=0
ok() { echo "OK    $1"; }
bad() { echo "FAIL  $1"; fail=1; }

id=$(docker compose ps -q trino 2>/dev/null)
if [ -z "$id" ] || [ "$(docker inspect -f '{{.State.Health.Status}}' "$id" 2>/dev/null)" != healthy ]; then
    echo "FAIL  Trino container is not running and healthy. Run: make start"
    exit 1
fi
ok "container healthy, image $(docker inspect -f '{{.Config.Image}}' "$id") built on $(sed -n 's/^TRINO_IMAGE=//p' .env)"

for path in /v1/info /ui/ /ui/workbench; do
    code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "http://localhost:8080$path")
    if [ "$code" = 200 ]; then
        ok "http://localhost:8080$path"
    elif [ "$path" = /ui/workbench ]; then
        bad "http://localhost:8080$path answers $code: the image has no SQL workbench. Run: make image, then make start"
    else
        bad "http://localhost:8080$path answers $code"
    fi
done

query() { docker compose exec -T trino timeout 120 trino --output-format TSV --execute "$1" 2>&1; }
loaded=$(query 'SHOW CATALOGS')
for file in catalog/*.properties; do
    name=$(basename "$file" .properties)
    if ! echo "$loaded" | grep -qx "$name"; then
        bad "catalog $name is not loaded: its plugin is missing in the image (run: make image), or see: make logs"
        continue
    fi
    # Second try: a sleeping warehouse fails the first query while it starts
    out=$(query "SHOW SCHEMAS FROM $name") || { sleep 10; out=$(query "SHOW SCHEMAS FROM $name"); }
    if echo "$out" | grep -q 'failed:'; then
        bad "catalog $name: $(echo "$out" | grep 'failed:' | head -1 | cut -c1-200)"
    else
        ok "catalog $name: $(echo "$out" | grep -c .) schemas"
    fi
done

[ $fail = 0 ] && echo "All checks passed" || echo "Some checks failed"
exit $fail
