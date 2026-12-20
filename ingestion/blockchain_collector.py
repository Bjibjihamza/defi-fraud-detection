"""Collect confirmed DeFi logs in order and stage them with their checkpoint."""

import os

from web3 import Web3
from web3.exceptions import BlockNotFound

from ingestion.runtime import (
    LOG,
    database,
    drain,
    enqueue,
    lock_role,
    pause,
    producer,
    running,
    settings,
    tick,
)
from ingestion.schemas import ONCHAIN, OnchainEvent, Rewind
from simulator.local_chain import connect, load_deployment, utc_timestamp

EVENTS = {
    "Payment": "PAYMENT",
    "LoanIssued": "LOAN_ISSUED",
    "LoanRepaid": "LOAN_REPAID",
}
BATCH_BLOCKS = 32


def rewind_if_needed(db, web3, scope, checkpoint, start):
    scanned = checkpoint["scanned_block"]
    if scanned < start:
        return False

    latest = db.execute(
        "SELECT block_hash FROM collected_blocks WHERE chain_id=%s AND contract_address=%s AND block_number=%s",
        (*scope, scanned),
    ).fetchone()["block_hash"]
    try:
        if latest == Web3.to_hex(web3.eth.get_block(scanned).hash):
            return False
    except BlockNotFound:
        pass

    ancestor = start - 1
    for block in db.execute(
        "SELECT block_number, block_hash FROM collected_blocks WHERE chain_id=%s AND contract_address=%s "
        "AND block_number<=%s ORDER BY block_number DESC",
        (*scope, scanned),
    ):
        try:
            current = web3.eth.get_block(block["block_number"])
        except BlockNotFound:
            continue
        if block["block_hash"] == Web3.to_hex(current.hash):
            ancestor = block["block_number"]
            break
    if ancestor == scanned:
        return False

    revision = checkpoint["revision"] + 1
    notice = Rewind(
        schema_version=1,
        kind="rewind",
        chain_id=scope[0],
        contract_address=scope[1],
        ancestor=ancestor,
        revision=revision,
    )
    with db.transaction():
        enqueue(
            db,
            f"rewind:{notice.key}:{revision}",
            ONCHAIN,
            notice.key,
            notice.model_dump(),
        )
        db.execute(
            "DELETE FROM collected_blocks WHERE chain_id=%s AND contract_address=%s AND block_number>%s",
            (*scope, ancestor),
        )
        db.execute(
            "UPDATE checkpoints SET scanned_block=%s, published_block=least(published_block,%s), revision=%s "
            "WHERE chain_id=%s AND contract_address=%s",
            (ancestor, ancestor, revision, *scope),
        )
    LOG.warning(
        "chain_rewind chain_id=%s ancestor=%s scanned=%s revision=%s",
        scope[0],
        ancestor,
        scanned,
        revision,
    )
    return True


def collect_batch(db, web3, contract, scope, checkpoint, start_block, confirmations):
    first = checkpoint["scanned_block"] + 1
    last = min(web3.eth.block_number - confirmations, first + BATCH_BLOCKS - 1)
    if last < first:
        return False

    headers = {number: web3.eth.get_block(number) for number in range(first, last + 1)}
    previous = None
    if first > start_block:
        previous = db.execute(
            "SELECT block_hash FROM collected_blocks WHERE chain_id=%s AND contract_address=%s AND block_number=%s",
            (*scope, first - 1),
        ).fetchone()["block_hash"]
    for header in headers.values():
        if previous is not None and previous != Web3.to_hex(header.parentHash):
            return False  # Chain changed during the scan. The next poll reconciles it.
        previous = Web3.to_hex(header.hash)

    decoders = {}
    for name in EVENTS:
        factory = getattr(contract.events, name)
        decoders[factory.topic] = factory()
    raw_logs = web3.eth.get_logs(
        {
            "address": contract.address,
            "fromBlock": first,
            "toBlock": last,
            "topics": [list(decoders)],
        }
    )
    ordered = sorted(
        raw_logs, key=lambda log: (log.blockNumber, log.transactionIndex, log.logIndex)
    )
    events = []
    for raw in ordered:
        header = headers[raw.blockNumber]
        if raw.blockHash != header.hash or raw.get("removed", False):
            return False
        log = decoders[Web3.to_hex(raw.topics[0])].process_log(raw)
        args = log.args
        events.append(
            OnchainEvent(
                schema_version=1,
                chain_id=scope[0],
                contract_address=scope[1],
                operation=EVENTS[log.event],
                tx_hash=Web3.to_hex(log.transactionHash),
                log_index=log.logIndex,
                tx_index=log.transactionIndex,
                block_number=log.blockNumber,
                block_hash=Web3.to_hex(log.blockHash),
                block_timestamp=utc_timestamp(header.timestamp),
                actor=args.actor,
                recipient=args.get("recipient"),
                amount_raw=str(args.amount),
                loan_id=args.get("loanId"),
                remaining_debt_raw=str(args.remainingDebt)
                if "remainingDebt" in args
                else None,
                revision=checkpoint["revision"],
            )
        )
    if web3.eth.get_block(last).hash != headers[last].hash:
        return False

    with db.transaction():
        for header in headers.values():
            db.execute(
                "INSERT INTO collected_blocks VALUES (%s,%s,%s,%s)",
                (*scope, header.number, Web3.to_hex(header.hash)),
            )
        for event in events:
            enqueue(
                db,
                f"onchain:{event.event_id}:{event.revision}",
                ONCHAIN,
                event.key,
                event.model_dump(),
            )
        db.execute(
            "UPDATE checkpoints SET scanned_block=%s WHERE chain_id=%s AND contract_address=%s",
            (last, *scope),
        )
    LOG.info(
        "blocks_staged first=%s last=%s events=%s revision=%s",
        first,
        last,
        len(events),
        checkpoint["revision"],
    )
    return True


def main():
    deployment_id = settings(worker=True)
    confirmations = int(os.environ.get("CHAIN_CONFIRMATIONS", "0"))
    if confirmations < 0:
        raise ValueError("CHAIN_CONFIRMATIONS must be nonnegative")
    web3 = connect()
    deployment, contracts = load_deployment(web3, deployment_id)
    contract = contracts["DeFiPlatform"]
    start = deployment["start_block"]
    scope = deployment["chain_id"], contract.address.lower()
    client = producer()
    with database() as db:
        lock_role(db, "collector")
        db.execute(
            "INSERT INTO checkpoints (chain_id, contract_address, scanned_block, published_block) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*scope, start - 1, start - 1),
        )
        while running():
            tick()
            if drain(db, client, ONCHAIN) == 64:
                continue
            if not running():
                break
            db.execute(
                "UPDATE checkpoints SET published_block=scanned_block WHERE chain_id=%s AND contract_address=%s "
                "AND published_block<>scanned_block",
                scope,
            )
            checkpoint = db.execute(
                "SELECT * FROM checkpoints WHERE chain_id=%s AND contract_address=%s",
                scope,
            ).fetchone()
            if rewind_if_needed(db, web3, scope, checkpoint, start):
                # A replaced deployment needs new campaign resources, even if addresses repeat.
                load_deployment(web3, deployment_id)
                continue
            if not collect_batch(
                db, web3, contract, scope, checkpoint, start, confirmations
            ):
                pause()


if __name__ == "__main__":
    main()
