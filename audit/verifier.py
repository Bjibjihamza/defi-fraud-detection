"""Independently compare saved evidence bytes with the AuditRegistry on local Anvil."""

import argparse
import json
import re
from pathlib import Path

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception

from audit.proof_generator import digest_hex, event_identity
from audit.registry import (
    ProofConflict,
    ProofObservationPending,
    proof_entry,
    proof_receipt,
)
from ingestion.runtime import database, settings
from simulator.local_chain import connect, identifier, load_deployment


def verify_evidence(
    path, chain, registry, audit_start, *, alert_id=None, confirmations=0, queued=False
):
    return verify_evidence_bytes(
        path.read_bytes(),
        chain,
        registry,
        audit_start,
        alert_id=alert_id,
        confirmations=confirmations,
        queued=queued,
    )


def verify_evidence_bytes(
    content,
    chain,
    registry,
    audit_start,
    *,
    alert_id=None,
    confirmations=0,
    queued=False,
):
    try:
        metadata = json.loads(content)
    except (ValueError, RecursionError):
        metadata = None
    if not isinstance(metadata, dict):
        metadata = {}
    alert_id = alert_id or metadata.get("alert_id")
    if not isinstance(alert_id, str) or not re.fullmatch(r"0x[0-9a-f]{64}", alert_id):
        return {"status": "INVALID_EVIDENCE", "reason": "provide a valid alert ID"}
    result = {"alert_id": alert_id, "file_digest": digest_hex(content)}
    try:
        entry = proof_entry(registry, alert_id)
        if entry is None:
            return result | {"status": "PENDING" if queued else "MISSING"}
        event_digest, digest, issuer = entry
        receipt = proof_receipt(chain, registry, audit_start, alert_id, entry)
        depth = chain.eth.block_number - receipt.blockNumber
        result.update(
            registry_digest=Web3.to_hex(digest),
            event_digest=Web3.to_hex(event_digest),
            issuer=issuer,
            anchor_tx_hash=Web3.to_hex(receipt.transactionHash),
            anchor_block=receipt.blockNumber,
            additional_confirmations=depth,
        )
        if depth < confirmations:
            return result | {"status": "PENDING"}
        if (
            result["file_digest"] != result["registry_digest"]
            or metadata.get("alert_id") != alert_id
            or not isinstance(metadata.get("event_id"), str)
            or event_identity(metadata["event_id"]) != result["event_digest"]
        ):
            return result | {"status": "MISMATCH"}
        return result | {
            "status": "VERIFIED",
            "event_id": metadata["event_id"],
            "original_tx_hash": metadata.get("tx_hash"),
            "chain_id": metadata.get("chain_id"),
            "original_block": metadata.get("block_number"),
        }
    except (
        RequestException,
        Web3Exception,
        ProofConflict,
        ProofObservationPending,
    ) as error:
        return result | {"status": "UNAVAILABLE", "reason": type(error).__name__}


def compare_files(original, modified):
    digest1, digest2 = (digest_hex(path.read_bytes()) for path in (original, modified))
    return {
        "original_digest": digest1,
        "modified_digest": digest2,
        "different_bits": (int(digest1, 16) ^ int(digest2, 16)).bit_count(),
        "total_bits": 256,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--alert-id")
    parser.add_argument("--confirmations", type=int, default=0)
    parser.add_argument(
        "--local-status",
        action="store_true",
        help="Consult the local queue for unmined alerts",
    )
    parser.add_argument(
        "--compare", type=Path, help="Also compare the two SHA-256 fingerprints"
    )
    args = parser.parse_args()
    if args.confirmations < 0:
        parser.error("--confirmations must be nonnegative")
    queued = False
    alert_id = args.alert_id
    if args.local_status:
        if alert_id is None:
            parser.error("--local-status requires --alert-id")
        with database() as db:
            queued = (
                db.execute(
                    """
                SELECT 1 FROM audit_proofs p JOIN alerts a USING (alert_id)
                WHERE alert_id=%s AND status IN ('PENDING','SUBMITTED','FAILED') AND retryable AND a.retracted_at IS NULL
            """,
                    (alert_id,),
                ).fetchone()
                is not None
            )
    try:
        web3 = connect()
        manifest, contracts = load_deployment(web3, identifier(settings()))
    except (RequestException, Web3Exception, RuntimeError) as error:
        result = {"status": "UNAVAILABLE", "reason": type(error).__name__}
    else:
        start = manifest["contracts"]["AuditRegistry"]["block_number"]
        result = verify_evidence(
            args.file,
            web3,
            contracts["AuditRegistry"],
            start,
            alert_id=alert_id,
            confirmations=args.confirmations,
            queued=queued,
        )
    if args.compare:
        result["comparison"] = compare_files(args.file, args.compare)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
