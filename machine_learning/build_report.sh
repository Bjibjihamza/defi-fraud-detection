#!/usr/bin/env bash
# Build data/ml/phase6.6 from the frozen Phase 4 artifacts and the stored live model inputs.
# PostgreSQL is only read. The container has no network and mounts the artifacts read-only.
# An existing report stays in place unless the new one is complete.
set -euo pipefail
cd "$(dirname "$0")/.."
output=data/ml/phase6.6
image=${ML_IMAGE:-defi-fraud-ml:phase4-study}
owner="$(id -u):$(id -g)"
for file in frozen/comparison.joblib results/metrics.json diagnostics/diagnostics.json; do
  [ -f "data/ml/phase4-study/$file" ] || {
    echo "Missing data/ml/phase4-study/$file. Run the Phase 4 commands in docs/deployment/local.md first." >&2; exit 1; }
done
mkdir -p "$output"
# Docker creates the folder as root when the API starts before the first build.
[ -w "$output" ] || docker run --rm --network none --user 0 -v "$PWD/$output:/output" \
  --entrypoint chown "$image" "$owner" /output
# Read everything first, so that a database failure cannot produce a report without explanations.
predictions=$(docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on -c search_path=defi_stream' \
  "${POSTGRES_CONTAINER:-defi-fraud-detection-postgres-1}" \
  sh -c 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<'SQL'
SELECT json_build_object('event_id',event_id,'revision',revision,'model_version',model_version,
                         'risk_score',risk_score,'features',features)
FROM predictions WHERE retracted_at IS NULL ORDER BY event_id
SQL
)
printf '%s\n' "$predictions" |
  docker run --rm -i --network none --user "$owner" -e PYTHONDONTWRITEBYTECODE=1 \
    -v "$PWD/machine_learning:/src/machine_learning:ro" -v "$PWD/processing:/src/processing:ro" \
    -v "$PWD/ingestion:/src/ingestion:ro" -v "$PWD/data/ml:/src/data/ml:ro" \
    -v "$PWD/$output:/output" -w /src --entrypoint python "$image" \
    -m machine_learning.report --root data/ml --output /output
