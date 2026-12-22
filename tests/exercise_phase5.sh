#!/usr/bin/env bash
set -euo pipefail

# Creates a disposable Compose project. All grants, reverts and SQL fault injection stay inside it.
project_root=$(cd "$(dirname "$0")/.." && pwd)
sandbox=$(mktemp -d /tmp/defi-phase5-isolated.XXXXXX)
suffix=${sandbox##*.}
export COMPOSE_PROJECT_NAME="defi-phase5-${suffix,,}"
export STREAM_DEPLOYMENT=phase5-isolated STREAM_SCHEMA=defi_stream STREAM_TOPIC_PREFIX=
export LOCAL_UID=$(id -u) LOCAL_GID=$(id -g) AUDIT_CONFIRMATIONS=0 AUDIT_RETRY_SECONDS=0.5

(
    cd "$project_root"
    tar -cf - .env.example docker-compose.yml infrastructure/compose.phase2.yml \
        infrastructure/compose.phase3.yml infrastructure/compose.phase5.yml blockchain/out blockchain/script simulator
) | tar -xf - -C "$sandbox"
cd "$sandbox"
mkdir -p data/{deployments,simulations,evidence,ml/phase4-study/frozen}
cp "$project_root"/data/ml/phase4-study/frozen/{model.joblib,metadata.json} data/ml/phase4-study/frozen/
(umask 077; sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(24))')/" .env.example > .env)
# Mark this server as disposable. Tests refuse to write to any server without the marker.
printf 'services:\n  postgres:\n    command: [postgres, -c, cluster_name=sentinel-disposable]\n' > disposable.yml
base=(docker compose -f docker-compose.yml -f disposable.yml --profile local)
all=(docker compose -f docker-compose.yml -f disposable.yml -f infrastructure/compose.phase2.yml -f infrastructure/compose.phase3.yml
     -f infrastructure/compose.phase5.yml --profile local --profile phase2 --profile phase3 --profile phase5)
cleanup() {
    status=$?
    if (( status != 0 )); then
        "${all[@]}" logs --tail=15 ml-worker audit-worker collector >&2 || true
    fi
    "${all[@]}" down --volumes >/dev/null || true
}
trap cleanup EXIT
printf 'Disposable project %s in %s\n' "$COMPOSE_PROJECT_NAME" "$sandbox"
docker tag defi-fraud-detection-simulator:latest "${COMPOSE_PROJECT_NAME}-simulator:latest"
"${base[@]}" up -d --wait --wait-timeout 90
"${all[@]}" run --rm --no-deps simulator blockchain.script.deploy_local --deployment-id phase5-isolated
"${all[@]}" up --no-build -d --wait --wait-timeout 120 collector session-producer enricher ml-worker audit-worker

marker=$("${base[@]}" exec -T postgres sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SHOW cluster_name"')
[[ $marker == sentinel-disposable ]] || { echo 'Refusing to inject faults: the server is not disposable' >&2; exit 1; }

rpc() { "${base[@]}" exec -T anvil cast rpc --rpc-url http://anvil:8545 "$@"; }
query() {
    "${base[@]}" exec -T postgres sh -ec 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -Atc "$1"' sh "$1"
}
await_value() {
    local statement=$1 expected=$2 actual retry
    for retry in $(seq 1 60); do
        actual=$(query "$statement")
        if [[ "$actual" == "$expected" ]]; then return; fi
        sleep 1
    done
    printf 'Expected %s, observed %s\n' "$expected" "$actual" >&2
    return 1
}
await_any() {
    local statement=$1 actual retry
    for retry in $(seq 1 60); do
        actual=$(query "$statement")
        if [[ -n "$actual" ]]; then printf '%s\n' "$actual"; return; fi
        sleep 1
    done
    printf 'Timed out waiting for evidence of the expected transition\n' >&2
    return 1
}

read -r admin auditor registry < <(python3 - <<'PY'
import json
m = json.load(open('data/deployments/phase5-isolated.json'))
print(m['admin'], m['auditor'], m['contracts']['AuditRegistry']['address'])
PY
)
role=$("${base[@]}" exec -T anvil cast call --rpc-url http://anvil:8545 "$registry" 'AUDITOR_ROLE()(bytes32)')
snapshot=$(rpc evm_snapshot | tr -d '"')
change_role() {
    "${base[@]}" exec -T anvil cast send --rpc-url http://anvil:8545 --unlocked --from "$admin" \
        "$registry" "$1(bytes32,address)" "$role" "$auditor" >/dev/null
}

change_role revokeRole
"${all[@]}" run --rm --no-deps simulator simulator.generator \
    --deployment-id phase5-isolated --run-id branch-a --seed 42 --count 4
await_value 'SELECT count(*) FROM defi_stream.predictions' 32
failed_id=$(await_any "SELECT alert_id FROM defi_stream.audit_attempts WHERE receipt_status=0 ORDER BY first_seen_at LIMIT 1")
change_role grantRole
anchor=$(await_any "SELECT anchor_tx_hash FROM defi_stream.audit_proofs WHERE alert_id='$failed_id' AND status='CONFIRMED'")
test "$(query "SELECT count(*) FROM defi_stream.audit_attempts WHERE alert_id='$failed_id' AND receipt_status=1")" = 1
attempts=$(query "SELECT attempt_count FROM defi_stream.audit_proofs WHERE alert_id='$failed_id'")
printf 'Recovered a mined revert for %s at %s\n' "$failed_id" "$anchor"

# Simulate interruption after mining but before the write recording the receipt.
"${all[@]}" stop audit-worker
query "UPDATE defi_stream.audit_proofs SET status='PENDING',nonce=NULL,anchor_tx_hash=NULL,confirmed_at=NULL,next_attempt_at=now() WHERE alert_id='$failed_id'"
query "UPDATE defi_stream.outbox SET sent_at=NULL WHERE message_id IN ('critical:$failed_id',
    (SELECT 'enriched:'||event_id||':'||revision FROM defi_stream.alerts WHERE alert_id='$failed_id'))"
"${all[@]}" restart ml-worker
"${all[@]}" start audit-worker
await_value "SELECT anchor_tx_hash FROM defi_stream.audit_proofs WHERE alert_id='$failed_id' AND status='CONFIRMED'" "$anchor"
await_value "SELECT count(*) FROM defi_stream.outbox WHERE sent_at IS NULL" 0
test "$(query "SELECT attempt_count FROM defi_stream.audit_proofs WHERE alert_id='$failed_id'")" = "$attempts"
test "$(query 'SELECT count(*) FROM defi_stream.predictions')" = 32
printf 'Restart and duplicate delivery recovered the same transaction without a second successful attempt\n'

tx=$(query 'SELECT tx_hash FROM defi_stream.transactions ORDER BY block_number,tx_index,log_index LIMIT 1')
raw=$(rpc eth_getRawTransactionByHash "$tx" | tr -d '"')
[[ "$raw" =~ ^0x[0-9a-f]+$ ]]
old_block_hash=$(query "SELECT block_hash FROM defi_stream.transactions WHERE tx_hash='$tx'")
test "$(rpc evm_revert "$snapshot")" = true
await_value 'SELECT count(*) FROM defi_stream.predictions WHERE retracted_at IS NOT NULL' 32
await_value "SELECT count(*) FROM defi_stream.audit_attempts WHERE tx_hash='$anchor' AND orphaned_at IS NOT NULL" 1
test "$(query "SELECT count(*) FROM defi_stream.alerts WHERE alert_id='$failed_id' AND retracted_at IS NOT NULL")" = 1
test "$(query "SELECT anchor_tx_hash FROM defi_stream.audit_proofs WHERE alert_id='$failed_id'")" = "$anchor"

# Re-include a real signed simulator transaction on the replacement chain.
test "$(rpc eth_sendRawTransaction "$raw" | tr -d '"')" = "$tx"
await_value "SELECT count(*) FROM defi_stream.prediction_events WHERE event_snapshot->>'tx_hash'='$tx'" 2
await_value "SELECT count(*) FROM defi_stream.predictions p JOIN defi_stream.prediction_events e USING(event_id,revision)
    WHERE e.event_snapshot->>'tx_hash'='$tx' AND p.revision=1 AND p.retracted_at IS NULL AND e.block_hash<>'$old_block_hash'" 1
printf 'Reorg preserved the old prediction and proof history and produced revision 1 for the same event ID\n'
