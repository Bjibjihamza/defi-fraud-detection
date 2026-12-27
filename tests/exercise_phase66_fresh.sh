#!/usr/bin/env bash
# Rehearse Phase 6.6 on a fresh copy of the repository, without training or a blockchain.
# 1. The API starts without a report. 2. The documented build works on the files that the
# deployment guide creates. 3. The API picks up the report, and refuses a damaged one.
# Everything runs in a temporary folder, a separate Compose project and a disposable database.
# The live database is only read by pg_dump, and the retained Phase 4 files are only copied.
set -euo pipefail
cd "$(dirname "$0")/.."
source_db=${POSTGRES_CONTAINER:-defi-fraud-detection-postgres-1}
project="sentinel-fresh-$$" fresh=$(mktemp -d) db="$project-db" api="$project-api"
image=${ML_IMAGE:-defi-fraud-ml:phase4-study}
cleanup() {
  docker rm -f "$api" "$db" >/dev/null 2>&1 || true
  docker network rm $(docker network ls -q --filter "name=$project") >/dev/null 2>&1 || true
  # Empty volumes that Compose creates for this temporary project only.
  for volume in postgres_data kafka_data anvil_state; do docker volume rm "${project}_$volume" >/dev/null 2>&1 || true; done
  rm -rf "$fresh"
}
trap cleanup EXIT

git ls-files -co --exclude-standard -z | tar --null -T - -cf - | tar -xf - -C "$fresh"
mkdir -p "$fresh"/data/{deployments,evidence,ml/phase4-study/frozen}
cp data/deployments/phase2-reference.json "$fresh/data/deployments/"
cp data/ml/phase4-study/frozen/metadata.json "$fresh/data/ml/phase4-study/frozen/"
[ ! -e "$fresh/data/ml/phase6.6" ]

export POSTGRES_PASSWORD=disposable
compose=(docker compose -p "$project" --project-directory "$fresh" -f "$fresh/docker-compose.yml")
for phase in 3 5 6 6.1; do compose+=(-f "$fresh/infrastructure/compose.phase$phase.yml"); done
compose+=(--profile local --profile phase3 --profile phase5 --profile phase6 --profile phase61)
"${compose[@]}" run -d --no-deps --name "$api" -e PGHOST="$db" -e PGUSER=postgres -e PGDATABASE=postgres api >/dev/null 2>&1
network=$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$api" | grep pipeline)
docker run -d --rm --name "$db" --network "$network" --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_USER=postgres -e POSTGRES_DB=postgres \
  "$(docker inspect -f '{{.Config.Image}}' "$source_db")" -c cluster_name=sentinel-disposable >/dev/null
for _ in $(seq 60); do docker exec "$db" pg_isready -q -h 127.0.0.1 -U postgres && break; sleep 0.5; done
docker exec "$source_db" sh -c 'PGOPTIONS="-c default_transaction_read_only=on" pg_dump -n defi_stream -O -x -U "$POSTGRES_USER" "$POSTGRES_DB"' |
  grep -v '^\\\(un\)\?restrict ' | docker exec -i "$db" psql -q -v ON_ERROR_STOP=1 -U postgres >/dev/null

request() { docker exec "$api" python -c '
import sys, urllib.error, urllib.request
try: reply = urllib.request.urlopen("http://127.0.0.1:8000" + sys.argv[1], timeout=20)
except urllib.error.HTTPError as error: reply = error
print(reply.status, reply.read().decode())' "$1"; }
expect() { # path, status, text that the answer must contain
  local answer; answer=$(request "$1")
  [[ $answer == "$2 "* && $answer == *"${3-}"* ]] || { echo "FAILED $1: ${answer:0:300}" >&2; exit 1; }
}
for _ in $(seq 60); do request /live >/dev/null 2>&1 && break; sleep 0.5; done
reports=(/ml/model /ml/evaluation /ml/datasets '/ml/features?name=amount' /ml/explainability /ml/coverage /ml/shift)
core=(/live /metrics '/transactions?limit=1' '/alerts?limit=1' '/proofs?limit=1' '/investigation/events?limit=1' /audit/summary /ml/quality)
for path in "${reports[@]}"; do expect "$path" 503 "has not been built"; done
for path in "${core[@]}"; do expect "$path" 200; done
echo "1. Without a report the API starts, ${#core[@]} core routes work and ${#reports[@]} report routes are unavailable."

# Without the Phase 4 files the build explains what is missing and writes nothing.
if POSTGRES_CONTAINER="$db" ML_IMAGE="$image" "$fresh/machine_learning/build_report.sh" 2>"$fresh/error"; then exit 1; fi
grep -q "Run the Phase 4 commands" "$fresh/error"
# Only the folders that the documented commands create, not the later regeneration copies.
cp -r data/ml/phase4-{dataset,model,evaluation,live} "$fresh/data/ml/"
cp -r data/ml/phase4-study/{data,frozen,results,diagnostics} "$fresh/data/ml/phase4-study/"
if POSTGRES_CONTAINER="$db-missing" ML_IMAGE="$image" "$fresh/machine_learning/build_report.sh" 2>/dev/null; then exit 1; fi
[ ! -e "$fresh/data/ml/phase6.6/report.json" ]
POSTGRES_CONTAINER="$db" ML_IMAGE="$image" "$fresh/machine_learning/build_report.sh" >"$fresh/log"
tail -n 3 "$fresh/log"
[ "$(grep -c '^not available' "$fresh/log")" = 2 ]
for path in "${reports[@]}" "${core[@]}"; do expect "$path" 200; done
expect /ml/coverage 200 '"not_explained":0'
echo "2. The documented build works, and the running API uses the report without a restart."

# A prediction that differs from the explained one, in the disposable database only.
event=$(docker exec "$db" psql -XAt -U postgres -c "SET session_replication_role=replica" -c \
  "UPDATE defi_stream.predictions SET risk_score=risk_score/2 WHERE event_id=(SELECT min(event_id) FROM defi_stream.predictions) RETURNING event_id" | grep ^31337)
expect "/ml/explanations/$event" 200 '"state":"NOT_COMPUTED"'
expect /ml/coverage 200 '"not_explained":1'
report="$fresh/data/ml/phase6.6/report.json"
cp -p "$report" "$fresh/saved"
sed -i 's/"seed":731/"seed":732/' "$report"
touch -r "$fresh/saved" "$report"
for path in "${reports[@]}"; do expect "$path" 503 "damaged"; done
for path in "${core[@]}"; do expect "$path" 200; done
cp "$fresh/saved" "$report"
expect /ml/model 200
echo "3. Uncovered predictions are unavailable, and a damaged report is refused until it is restored."
