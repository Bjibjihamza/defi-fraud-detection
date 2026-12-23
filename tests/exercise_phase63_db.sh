#!/usr/bin/env bash
# Run the database state tests (Phase 6, 6.3 to 6.5 and 6.7) on a disposable copy of the database.
# The live database is only read, by pg_dump. The copy has no network and lives in memory.
set -euo pipefail
cd "$(dirname "$0")/.."
source_db=${POSTGRES_CONTAINER:-defi-fraud-detection-postgres-1}
copy="phase63-db-$$"
trap 'docker stop "$copy" >/dev/null 2>&1 || true' EXIT
docker run -d --rm --name "$copy" --network none --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_HOST_AUTH_METHOD=trust "$(docker inspect -f '{{.Config.Image}}' "$source_db")" \
  -c cluster_name=sentinel-disposable >/dev/null
for _ in $(seq 60); do
  docker exec "$copy" pg_isready -q -h 127.0.0.1 -U postgres && break
  sleep 0.5
done
dump() { docker exec "$1" sh -c "$2" | grep -v '^\\\(un\)\?restrict '; }
dump "$source_db" 'PGOPTIONS="-c default_transaction_read_only=on" pg_dump -n defi_stream -O -x -U "$POSTGRES_USER" "$POSTGRES_DB"' |
  docker exec -i "$copy" psql -q -v ON_ERROR_STOP=1 -U postgres >/dev/null
before=$(dump "$copy" 'pg_dump --data-only -U postgres' | sha256sum)
docker run --rm --network "container:$copy" -v "$PWD:/src:ro" -w /src \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e PGHOST=127.0.0.1 -e PGUSER=postgres -e PGDATABASE=postgres \
  --entrypoint python defi-fraud-monitoring:phase6 -m unittest -v tests.test_phase63 tests.test_phase64 tests.test_phase65 tests.test_phase67_db tests.test_phase6
[ "$before" = "$(dump "$copy" 'pg_dump --data-only -U postgres' | sha256sum)" ]
echo "Real tables of the copy are unchanged."
