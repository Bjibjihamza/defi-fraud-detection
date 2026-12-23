"""What each deployed service does and which connections its code opens.

Images, networks, ports, volumes and health checks come from backend/deployment.json, which
infrastructure/describe_deployment.py extracts from the Compose files. Roles and connections
cannot be read from Compose, so they are declared here with the file that implements them.
tests/test_phase67.py checks both parts against the repository.
"""

HEARTBEAT = 45  # The same limit as the Docker health check of the workers.

# Consumer groups with the topics they read.
MONITORED_GROUPS = {
    "enricher": (
        "phase3-enricher-v1",
        ("transactions.onchain", "transactions.offchain"),
    ),
    "ml-worker": ("phase5-inference-v1", ("transactions.enriched",)),
    "audit-worker": ("phase5-audit-v1", ("alerts.critical",)),
}
# The name each worker passes to ingestion.runtime.lock_role(). It holds the lock while it runs.
ROLES = {
    "collector": "collector",
    "session-producer": "session-producer",
    "enricher": "enricher",
    "ml-worker": "inference",
    "audit-worker": "audit",
    "simulation-runner": "simulation-runner",
}
TOPICS = {
    "transactions.onchain": "On-chain events",
    "transactions.offchain": "Session context",
    "transactions.enriched": "Enriched events",
    "alerts.critical": "Critical alerts",
}


def node(label, group, kind, role, parent=None):
    return {"label": label, "group": group, "kind": kind, "role": role, "parent": parent}


# Every node named like a Compose service is a container. The others are logical.
NODES = {
    "sentinel": node("DeFi Sentinel", "APPLICATION", "FRONTEND", "Serves this React application and forwards an allowlist of API paths."),
    "dashboard": node("Streamlit dashboard", "APPLICATION", "FRONTEND", "Earlier dashboard, kept until its replacement is accepted."),
    "api": node("Monitoring API", "APPLICATION", "API", "FastAPI service. Reads stored records, checks proofs on the chain and queues Lab jobs."),
    "simulation-runner": node("Simulation runner", "APPLICATION", "WORKER", "Runs one queued Lab or campaign job at a time and submits its transactions."),
    "anvil": node("Anvil", "BLOCKCHAIN", "CHAIN", "Local Ethereum node that holds the deployed contracts."),
    "DeFiPlatform": node("DeFiPlatform", "BLOCKCHAIN", "CONTRACT", "Contract for payments, loans and repayments.", "anvil"),
    "AuditRegistry": node("AuditRegistry", "BLOCKCHAIN", "CONTRACT", "Contract that stores one evidence digest per critical alert.", "anvil"),
    "collector": node("Blockchain collector", "INGESTION", "WORKER", "Reads contract events in block order and detects reorganizations."),
    "session-producer": node("Session producer", "INGESTION", "WORKER", "Reads session files and publishes their off-chain context."),
    "kafka": node("Apache Kafka", "STREAMING", "BROKER", "Single broker that keeps the four pipeline topics."),
    **{
        name: node(label, "STREAMING", "TOPIC", role, "kafka")
        for (name, label), role in zip(
            TOPICS.items(),
            (
                "Contract events and reorganization notices.",
                "Session, device and submission time of each transaction.",
                "Events with their session and 11 model inputs.",
                "One message per critical alert that needs a proof.",
            ),
            strict=True,
        )
    },
    "enricher": node("Enrichment worker", "PROCESSING", "WORKER", "Joins events with sessions and computes the 11 model inputs."),
    "ml-worker": node("ML inference worker", "MACHINE_LEARNING", "WORKER", "Scores enriched events with the frozen Random Forest and raises alerts."),
    "audit-worker": node("Audit worker", "AUDIT", "WORKER", "Writes evidence for critical alerts and anchors its digest."),
    "postgres": node("PostgreSQL", "PERSISTENCE", "DATABASE", "Holds all operational records and the outbox of every producer."),
    "session-files": node("Session files", "PERSISTENCE", "FILES", "data/simulations, written by the simulator and read by the session producer."),
    "evidence-files": node("Evidence files", "PERSISTENCE", "FILES", "data/evidence, one immutable JSON file per critical alert."),
}  # fmt: skip


def edge(source, target, kind, label, detail, code, two_way=False):
    return {
        "id": f"{source}>{target}",
        "source": source,
        "target": target,
        "kind": kind,
        "label": label,
        "detail": detail,
        "code": code,
        "two_way": two_way,
    }


# Source to target is the direction of the data. Two-way edges carry requests and answers.
EDGES = [
    edge("sentinel", "api", "HTTP", "REST requests", "Nginx forwards allowlisted /api paths to port 8000.", "infrastructure/sentinel.nginx.conf", True),
    edge("dashboard", "api", "HTTP", "REST requests", "Streamlit calls the API from the server side.", "dashboard/app.py", True),
    edge("api", "anvil", "RPC", "Chain reads", "Reads blocks, receipts, balances and registry entries. It never signs a transaction.", "backend/lab_chain.py", True),
    edge("api", "postgres", "DATABASE", "Reads, job queue", "Reads all records in read-only snapshots. Its only write is a new job in simulation_runs, which the runner picks up.", "backend/store.py", True),
    edge("evidence-files", "api", "FILE", "Evidence bytes", "Read-only mount, served by alert ID.", "backend/audit_explorer.py"),
    edge("simulation-runner", "DeFiPlatform", "BLOCKCHAIN_WRITE", "Signed operations", "Submits payments, loans and repayments from local test wallets and waits for each receipt.", "backend/lab_execution.py"),
    edge("simulation-runner", "session-files", "FILE", "Session records", "Appends one line per mined transaction.", "simulator/generator.py"),
    edge("simulation-runner", "postgres", "DATABASE", "Jobs, receipts", "Takes queued jobs and records progress, receipts and a heartbeat.", "backend/simulations.py", True),
    edge("DeFiPlatform", "collector", "RPC", "Contract events", "The collector polls new blocks and reads the contract's event logs.", "ingestion/blockchain_collector.py"),
    edge("collector", "transactions.onchain", "KAFKA_PRODUCE", "Produces events", "Publishes from the outbox after the events and checkpoint are committed.", "ingestion/blockchain_collector.py"),
    edge("collector", "postgres", "DATABASE", "Checkpoint, outbox", "Stores collected blocks, the checkpoint and outgoing events in one transaction.", "ingestion/blockchain_collector.py", True),
    edge("session-files", "session-producer", "FILE", "Session lines", "Read-only mount. The byte offset of each file is kept in PostgreSQL.", "ingestion/producer.py"),
    edge("session-producer", "transactions.offchain", "KAFKA_PRODUCE", "Produces sessions", "Publishes from the outbox.", "ingestion/producer.py"),
    edge("session-producer", "postgres", "DATABASE", "Offsets, outbox", "Stores file offsets and outgoing sessions in one transaction.", "ingestion/producer.py", True),
    edge("transactions.onchain", "enricher", "KAFKA_CONSUME", "Consumes events", "Group phase3-enricher-v1. Offsets are committed after the database transaction.", "processing/consumer.py"),
    edge("transactions.offchain", "enricher", "KAFKA_CONSUME", "Consumes sessions", "Group phase3-enricher-v1. Offsets are committed after the database transaction.", "processing/consumer.py"),
    edge("enricher", "transactions.enriched", "KAFKA_PRODUCE", "Produces features", "Publishes from the outbox.", "processing/consumer.py"),
    edge("enricher", "postgres", "DATABASE", "Events, features", "Stores events, sessions, loans and features, and reads wallet history.", "processing/consumer.py", True),
    edge("transactions.enriched", "ml-worker", "KAFKA_CONSUME", "Consumes features", "Group phase5-inference-v1.", "processing/inference_worker.py"),
    edge("ml-worker", "alerts.critical", "KAFKA_PRODUCE", "Produces critical", "Only critical alerts are published. Elevated alerts stay in PostgreSQL.", "processing/inference_worker.py"),
    edge("ml-worker", "postgres", "DATABASE", "Predictions, alerts", "Stores each prediction with its alert and outgoing message in one transaction.", "processing/inference_worker.py", True),
    edge("alerts.critical", "audit-worker", "KAFKA_CONSUME", "Consumes critical", "Group phase5-audit-v1.", "audit/blockchain_writer.py"),
    edge("audit-worker", "AuditRegistry", "BLOCKCHAIN_WRITE", "Anchors digest", "Submits the evidence digest as a transaction, then checks its receipt and event over RPC.", "audit/blockchain_writer.py"),
    edge("audit-worker", "evidence-files", "FILE", "Evidence", "Writes each evidence file once, before anchoring.", "audit/proof_generator.py"),
    edge("audit-worker", "postgres", "DATABASE", "Proof state", "Stores requests, attempts, receipts and gas.", "audit/blockchain_writer.py", True),
]  # fmt: skip
