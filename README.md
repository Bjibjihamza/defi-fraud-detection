# DeFi fraud detection

Academic prototype for real-time fraud detection in DeFi transactions, with machine learning and on-chain audit proofs. The current setup covers Phase 1 in the [technical specification](docs/Cahier_des_charges_technique_Groupe4.pdf).

## Local infrastructure

Phase 1 uses Docker Desktop with WSL integration and Docker Compose. It was verified on Ubuntu 22.04 under WSL 2 with Docker Engine 29.9.2, Compose v5.6.1, Foundry v1.11.0 and Python 3.10.12. The design document targets Ubuntu 24.04 and Python 3.12 for the full project. Python 3 is used here to generate the local database password.

| Service | Official image | Address inside Compose |
| --- | --- | --- |
| Anvil | `ghcr.io/foundry-rs/foundry:v1.11.0` | `http://anvil:8545` |
| Apache Kafka, single-node KRaft | `apache/kafka:4.1.2` | `kafka:9092` |
| PostgreSQL | `postgres:17.11-bookworm` | `postgres:5432` |

All three services share an isolated Docker network. Ports are unpublished, so run the verification commands through Compose. Anvil uses chain ID `31337` and the standard development accounts. Kafka uses one process as both broker and controller. Each service has a named volume.

### Start

Run from the repository root. The first command creates `.env` with a generated password if the file is absent. If you copied the example manually, fill in `POSTGRES_PASSWORD` before startup. Keep `.env` and any key files local. PostgreSQL reads the initial database, user and password settings when its data volume is empty.

```bash
if [ ! -e .env ]; then
  (
    umask 077
    local_db_password=$(python3 -c 'import secrets; print(secrets.token_hex(24))') || exit
    sed "s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$local_db_password/" .env.example > .env
  )
fi
docker compose --profile local config --quiet
docker compose --profile local pull
docker compose --profile local up --wait --wait-timeout 120
docker compose --profile local ps
```

The `local` profile enables Anvil. An internet connection is needed for the initial image pull. The running services communicate over the private network.

### Verify

Query the Ethereum RPC. Expect chain ID `31337` with the example configuration and an integer block height.

```bash
docker compose --profile local exec -T anvil cast chain-id --rpc-url http://anvil:8545
docker compose --profile local exec -T anvil cast block-number --rpc-url http://anvil:8545
```

Connect to PostgreSQL over TCP with the configured credentials and execute a query. Expect `1`.

```bash
docker compose exec -T postgres sh -ec '
  PGPASSWORD="$POSTGRES_PASSWORD" psql -h postgres -U "$POSTGRES_USER" \
    -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -Atc "SELECT 1"
'
```

Create a temporary Kafka topic, publish one message with broker acknowledgement, then consume and compare it. Expect `phase-1-ok`. Application topics are defined in §7 of the technical specification.

```bash
docker compose exec -T kafka sh -ec '
  topic="phase1-smoke-$(date +%s)-$$"
  bin=/opt/kafka/bin
  "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 --create \
    --topic "$topic" --partitions 1 --replication-factor 1
  printf "%s\n" phase-1-ok | "$bin/kafka-console-producer.sh" \
    --bootstrap-server kafka:9092 --topic "$topic" --producer-property acks=all
  message=$("$bin/kafka-console-consumer.sh" --bootstrap-server kafka:9092 \
    --topic "$topic" --from-beginning --max-messages 1 --timeout-ms 15000)
  test "$message" = phase-1-ok
  printf "%s\n" "$message"
  "$bin/kafka-topics.sh" --bootstrap-server kafka:9092 --delete --topic "$topic"
'
```

If a service fails to start, inspect its status and logs.

```bash
docker compose --profile local ps -a
docker compose --profile local logs --tail=100 anvil kafka postgres
```

### Stop

```bash
docker compose --profile local down
```

Shutdown preserves the named volumes. Anvil writes its state every 30 seconds and on graceful shutdown. The next startup loads that snapshot. Use `docker compose --profile local down --volumes` only to start a fresh local campaign, since it deletes the Anvil state, Kafka topics and PostgreSQL database.
