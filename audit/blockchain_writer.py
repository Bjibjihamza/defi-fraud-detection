"""Persist critical work, reconcile uncertain submissions and anchor evidence on the configured chain."""

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import TransactionNotFound, Web3Exception

from audit.proof_generator import (
    EVIDENCE_ROOT,
    EvidenceConflict,
    evidence_document,
    event_identity,
    save_evidence,
)
from audit.registry import (
    ProofConflict,
    ProofObservationPending,
    block_matches,
    proof_entry,
    proof_receipt,
    receipt_for,
)
from ingestion.runtime import LOG, database, lock_role, running, settings, tick
from processing.inference_worker import CRITICAL
from processing.worker_io import InvalidMessage, consume, subscription
from simulator.local_chain import (
    FEES,
    NETWORK,
    connect,
    identifier,
    load_deployment,
    signing_accounts,
)

# Sepolia prices storage higher than local Anvil, so its limit is estimated.
GAS = {"gas": 150_000} if NETWORK == "anvil" else FEES

JOB = """
SELECT p.*,a.event_id,a.revision,a.model_version,a.severity,a.retracted_at,
       e.event_snapshot,v.scored_at,v.risk_score,v.features,v.critical_threshold,
       p.next_attempt_at<=clock_timestamp() AS due
FROM audit_proofs p JOIN alerts a USING (alert_id)
JOIN prediction_events e USING (event_id,revision)
JOIN predictions v USING (event_id,revision,model_version)
WHERE p.retryable AND p.status<>'CONFIRMED'
ORDER BY (p.nonce IS NOT NULL) DESC,p.next_attempt_at,p.requested_at,p.alert_id
LIMIT 1
"""


@contextmanager
def submission_slot():
    # The Phase 2 simulator owns the next block timestamp while this lock is held.
    with Path("data/simulations/.anvil.lock").open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def queue(db, key, payload):
    if set(payload) != {
        "schema_version",
        "kind",
        "alert_id",
        "event_id",
        "revision",
        "model_version",
    }:
        raise InvalidMessage("invalid critical message fields")
    alert_id = payload["alert_id"]
    if (
        payload["kind"] != "critical"
        or not isinstance(alert_id, str)
        or key != alert_id.encode()
        or type(payload["revision"]) is not int
    ):
        raise InvalidMessage("invalid critical message identity")
    row = db.execute(
        """
        SELECT event_id,revision,model_version,severity FROM alerts WHERE alert_id=%s
    """,
        (alert_id,),
    ).fetchone()
    if (
        row is None
        or row["severity"] != "CRITICAL"
        or any(
            payload[key] != row[key]
            for key in ("event_id", "revision", "model_version")
        )
    ):
        raise InvalidMessage("critical alert differs from database")
    db.execute(
        "INSERT INTO audit_proofs (alert_id) VALUES (%s) ON CONFLICT DO NOTHING",
        (alert_id,),
    )


def defer(db, row, retry, error=None):
    db.execute(
        """
        UPDATE audit_proofs SET next_attempt_at=clock_timestamp()+make_interval(secs=>%s),
            last_error=%s, status=CASE WHEN %s::text IS NOT NULL AND anchor_tx_hash IS NULL THEN 'FAILED' ELSE status END
        WHERE alert_id=%s
    """,
        (retry, error, error, row["alert_id"]),
    )


def fail(db, row, reason, retry, retryable=True):
    db.execute(
        """
        UPDATE audit_proofs SET status='FAILED',last_error=%s,retryable=%s,nonce=NULL,anchor_tx_hash=NULL,
            submitted_at=NULL,receipt_observed_at=NULL,next_attempt_at=clock_timestamp()+make_interval(secs=>%s)
        WHERE alert_id=%s
    """,
        (reason, retryable, retry, row["alert_id"]),
    )


def pending(web3, tx_hash):
    try:
        return web3.eth.get_transaction(tx_hash).blockNumber is None
    except TransactionNotFound:
        return False


def store_attempt(db, alert_id, tx_hash, receipt=None):
    if receipt is None:
        db.execute(
            "INSERT INTO audit_attempts (tx_hash,alert_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (tx_hash, alert_id),
        )
        return
    db.execute(
        """
        INSERT INTO audit_attempts (tx_hash,alert_id,receipt_status,block_number,block_hash,gas_used,effective_gas_price)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (tx_hash) DO UPDATE SET receipt_status=excluded.receipt_status,
            block_number=excluded.block_number,block_hash=excluded.block_hash,
            gas_used=excluded.gas_used,effective_gas_price=excluded.effective_gas_price
    """,
        (
            tx_hash,
            alert_id,
            receipt.status,
            receipt.blockNumber,
            Web3.to_hex(receipt.blockHash),
            receipt.gasUsed,
            receipt.effectiveGasPrice,
        ),
    )


def persist_receipt(db, row, receipt, confirmed, retry):
    tx_hash = Web3.to_hex(receipt.transactionHash)
    with db.transaction():
        store_attempt(db, row["alert_id"], tx_hash, receipt)
        db.execute(
            """
            UPDATE audit_proofs SET status=%s,anchor_tx_hash=%s,anchor_block=%s,anchor_block_hash=%s,
                issuer=%s,gas_used=%s,effective_gas_price=%s,last_error=NULL,anchor_orphaned_at=NULL,
                receipt_observed_at=coalesce(receipt_observed_at,clock_timestamp()),
                confirmed_at=CASE WHEN %s THEN clock_timestamp() ELSE NULL END,
                nonce=CASE WHEN %s THEN NULL ELSE nonce END,
                next_attempt_at=clock_timestamp()+make_interval(secs=>%s)
            WHERE alert_id=%s
        """,
            (
                "CONFIRMED" if confirmed else "SUBMITTED",
                tx_hash,
                receipt.blockNumber,
                Web3.to_hex(receipt.blockHash),
                receipt["from"],
                receipt.gasUsed,
                receipt.effectiveGasPrice,
                confirmed,
                confirmed,
                retry,
                row["alert_id"],
            ),
        )
    if confirmed:
        LOG.info(
            "proof_confirmed alert_id=%s tx_hash=%s gas=%s",
            row["alert_id"],
            tx_hash,
            receipt.gasUsed,
        )


def confirm_job(db, web3, registry, audit_start, auditor, row, confirmations, retry):
    document = evidence_document(row)
    filename, digest = save_evidence(EVIDENCE_ROOT, document)
    if row["digest"] is not None and (row["digest"], row["evidence_file"]) != (
        digest,
        filename,
    ):
        raise EvidenceConflict("Persisted evidence file or digest differs")
    if row["digest"] is None:
        db.execute(
            """
            UPDATE audit_proofs SET digest=%s,evidence_file=%s,evidence_at=clock_timestamp()
            WHERE alert_id=%s
        """,
            (digest, filename, row["alert_id"]),
        )

    alert_id = row["alert_id"]
    event_digest = event_identity(row["event_id"])
    entry = proof_entry(registry, alert_id)
    if entry is not None:
        if (Web3.to_hex(entry[0]), Web3.to_hex(entry[1]), entry[2]) != (
            event_digest,
            digest,
            auditor,
        ):
            raise ProofConflict(
                "Existing proof does not match the expected identifiers, digest and issuer"
            )
        receipt = proof_receipt(web3, registry, audit_start, alert_id, entry)
        persist_receipt(
            db,
            row,
            receipt,
            web3.eth.block_number - receipt.blockNumber >= confirmations,
            retry,
        )
        return

    tx_hash = row["anchor_tx_hash"]
    if tx_hash:
        receipt = receipt_for(web3, tx_hash)
        if receipt is not None and block_matches(
            web3, receipt.blockNumber, Web3.to_hex(receipt.blockHash)
        ):
            if receipt.status == 1:
                # The transaction can mine between the missing-entry lookup and the receipt lookup.
                raise ProofObservationPending(
                    "Successful audit receipt appeared after registry lookup"
                )
            with db.transaction():
                store_attempt(db, alert_id, tx_hash, receipt)
                fail(db, row, "transaction reverted", retry)
            return
        if pending(web3, tx_hash):
            defer(db, row, retry)
            return

    latest = web3.eth.get_transaction_count(auditor, "latest")
    pending_nonce = web3.eth.get_transaction_count(auditor, "pending")
    if row["nonce"] is not None and pending_nonce > row["nonce"] >= latest:
        # RPC may have accepted the transaction before returning its hash. Keep its nonce reserved.
        defer(db, row, retry)
        return
    if pending_nonce != latest:
        defer(db, row, retry)
        return

    with submission_slot() as acquired:
        if not acquired:
            defer(db, row, retry)
            return
        with db.transaction():
            if not canonical_origin(db, web3, row):
                fail(
                    db,
                    row,
                    "original event is no longer canonical",
                    retry,
                    retryable=False,
                )
                return
            # Commit the intent first so a restart never loses the reserved nonce.
            db.execute(
                """
                UPDATE audit_proofs SET status='PENDING',nonce=%s,submitted_at=clock_timestamp(),
                    attempt_count=attempt_count+1,next_attempt_at=clock_timestamp()+make_interval(secs=>%s)
                WHERE alert_id=%s
            """,
                (latest, retry, alert_id),
            )
        with db.transaction():
            if not canonical_origin(db, web3, row):
                fail(
                    db,
                    row,
                    "original event is no longer canonical",
                    retry,
                    retryable=False,
                )
                return
            tx_hash = Web3.to_hex(
                registry.functions.anchorProof(
                    Web3.to_bytes(hexstr=alert_id),
                    Web3.to_bytes(hexstr=event_digest),
                    Web3.to_bytes(hexstr=digest),
                ).transact({"from": auditor, "nonce": latest} | GAS)
            )
            store_attempt(db, alert_id, tx_hash)
            db.execute(
                "UPDATE audit_proofs SET status='SUBMITTED',anchor_tx_hash=%s,last_error=NULL,"
                "next_attempt_at=clock_timestamp() WHERE alert_id=%s",
                (tx_hash, alert_id),
            )


def canonical_origin(db, web3, row):
    origin = db.execute(
        """
        SELECT t.block_number,t.block_hash FROM alerts a
        JOIN transactions t ON (t.event_id,t.revision)=(a.event_id,a.revision)
        WHERE a.alert_id=%s AND a.retracted_at IS NULL FOR KEY SHARE OF t FOR UPDATE OF a
    """,
        (row["alert_id"],),
    ).fetchone()
    return (
        origin is not None
        and origin["block_hash"] == row["event_snapshot"]["block_hash"]
        and block_matches(web3, origin["block_number"], origin["block_hash"])
    )


def reconcile_confirmed(db, web3):
    for row in db.execute("""
        SELECT p.*,a.retracted_at,e.event_snapshot FROM audit_proofs p JOIN alerts a USING (alert_id)
        JOIN prediction_events e USING (event_id,revision)
        WHERE p.status='CONFIRMED' AND p.anchor_orphaned_at IS NULL
    """):
        if block_matches(web3, row["anchor_block"], row["anchor_block_hash"]):
            continue
        with db.transaction():
            db.execute(
                "UPDATE audit_attempts SET orphaned_at=clock_timestamp() WHERE tx_hash=%s",
                (row["anchor_tx_hash"],),
            )
            db.execute(
                "UPDATE audit_proofs SET anchor_orphaned_at=clock_timestamp() WHERE alert_id=%s",
                (row["alert_id"],),
            )
            original = row["event_snapshot"]
            if row["retracted_at"] is None and block_matches(
                web3, original["block_number"], original["block_hash"]
            ):
                fail(db, row, "anchoring block orphaned", 0)


def main():
    deployment_id = identifier(settings(worker=True))
    confirmations = int(os.environ.get("AUDIT_CONFIRMATIONS", "0"))
    retry = float(os.environ.get("AUDIT_RETRY_SECONDS", "2"))
    if confirmations < 0 or not 0.1 <= retry <= 300:
        raise ValueError("Invalid audit confirmation or retry setting")
    EVIDENCE_ROOT.mkdir(parents=True, exist_ok=True)
    web3 = connect()
    manifest, contracts = load_deployment(web3, deployment_id)
    registry = contracts["AuditRegistry"]
    audit_start = manifest["contracts"]["AuditRegistry"]["block_number"]
    auditor = manifest["auditor"]
    if auditor not in signing_accounts(web3):
        raise RuntimeError("The manifest audit account cannot sign here")
    consumer = subscription("phase5-audit-v1", CRITICAL)
    last_tip = None
    try:
        with database() as db:
            lock_role(db, "audit")
            while running():
                tick()
                consume(db, consumer, queue)
                row = db.execute(JOB).fetchone()
                try:
                    tip = web3.eth.get_block("latest").hash
                    if tip != last_tip:
                        reconcile_confirmed(db, web3)
                        last_tip = tip
                    if row and row["due"]:
                        confirm_job(
                            db,
                            web3,
                            registry,
                            audit_start,
                            auditor,
                            row,
                            confirmations,
                            retry,
                        )
                except (ProofConflict, EvidenceConflict) as error:
                    if row is None:
                        raise
                    fail(db, row, type(error).__name__, retry, retryable=False)
                    LOG.error(
                        "audit_conflict alert_id=%s type=%s",
                        row["alert_id"],
                        type(error).__name__,
                    )
                except (
                    RequestException,
                    Web3Exception,
                    OSError,
                    ProofObservationPending,
                ) as error:
                    if row and row["due"]:
                        # A timeout may have occurred after submission. The next attempt queries the registry first.
                        defer(db, row, retry, type(error).__name__)
                        LOG.warning(
                            "audit_retry alert_id=%s type=%s",
                            row["alert_id"],
                            type(error).__name__,
                        )
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
