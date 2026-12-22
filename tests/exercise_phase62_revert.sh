#!/usr/bin/env bash
set -euo pipefail

# Provision a disposable Anvil and PostgreSQL. The live chain is never used.
root=$(cd "$(dirname "$0")/.." && pwd)
sandbox=$(mktemp -d /tmp/defi-lab-revert.XXXXXX)
export COMPOSE_PROJECT_NAME="defi-lab-revert-${sandbox##*.}"
COMPOSE_PROJECT_NAME=${COMPOSE_PROJECT_NAME,,}
export STREAM_DEPLOYMENT=lab-revert STREAM_SCHEMA=defi_lab_isolated
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g)
(
    cd "$root"
    tar -cf - docker-compose.yml infrastructure/compose.phase2.yml infrastructure/compose.phase6.yml \
        blockchain/out blockchain/script simulator
) | tar -xf - -C "$sandbox"
cd "$sandbox"
mkdir -p data/{deployments,simulations}
( umask 077; python3 -c 'import secrets; print("POSTGRES_PASSWORD=" + secrets.token_hex(24))' > .env )
# Mark this server as disposable. Tests refuse to write to any server without the marker.
printf 'services:\n  postgres:\n    command: [postgres, -c, cluster_name=sentinel-disposable]\n' > disposable.yml
base=(docker compose -f docker-compose.yml -f disposable.yml --profile local)
phase2=(docker compose -f docker-compose.yml -f disposable.yml -f infrastructure/compose.phase2.yml --profile local --profile phase2)
cleanup() {
    "${base[@]}" down --volumes >/dev/null
}
trap cleanup EXIT

"${base[@]}" up -d --wait --wait-timeout 90 anvil postgres
docker tag defi-fraud-detection-simulator:latest "${COMPOSE_PROJECT_NAME}-simulator:latest"
"${phase2[@]}" run --rm --no-deps simulator blockchain.script.deploy_local --deployment-id lab-revert
docker run --rm --network "${COMPOSE_PROJECT_NAME}_pipeline" --env-file "$sandbox/.env" \
    -e PGHOST=postgres -e PGDATABASE=defi_fraud -e PGUSER=defi \
    -e STREAM_DEPLOYMENT -e STREAM_SCHEMA -u "$LOCAL_UID:$LOCAL_GID" \
    -v "$root/tests:/workspace/tests:ro" -v "$root/database:/workspace/database:ro" -v "$sandbox/data:/workspace/data" \
    defi-fraud-monitoring:phase6 sh -ec '
        export PGPASSWORD="$POSTGRES_PASSWORD"
        python -m tests.verify_phase62_revert
    '
