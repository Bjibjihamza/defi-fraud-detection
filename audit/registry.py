"""Read the existing AuditRegistry without signing or exporting any private key."""

from web3 import Web3
from web3.exceptions import BlockNotFound, ContractCustomError, TransactionNotFound

NOT_FOUND = Web3.to_hex(Web3.keccak(text="ProofNotFound(bytes32)")[:4])


class ProofConflict(RuntimeError):
    pass


class ProofObservationPending(RuntimeError):
    """Separate RPC reads did not yet agree on the canonical receipt."""


def proof_entry(registry, alert_id):
    """Only the registry's explicit missing-proof error is treated as absence."""
    try:
        return registry.functions.getProof(Web3.to_bytes(hexstr=alert_id)).call()
    except ContractCustomError as error:
        if isinstance(error.data, str) and error.data.startswith(NOT_FOUND):
            return None
        raise


def block_matches(web3, number, block_hash):
    try:
        return Web3.to_hex(web3.eth.get_block(number).hash) == block_hash
    except BlockNotFound:
        return False


def receipt_for(web3, tx_hash):
    try:
        return web3.eth.get_transaction_receipt(tx_hash)
    except TransactionNotFound:
        return None


def proof_receipt(web3, registry, from_block, alert_id, entry):
    event_id, digest, issuer = entry
    anchored = registry.events.ProofAnchored().get_logs(
        from_block=from_block,
        argument_filters={"alertId": Web3.to_bytes(hexstr=alert_id)},
    )
    if not anchored:
        raise ProofObservationPending("Registry entry is visible without its log")
    if len(anchored) != 1:
        raise ProofConflict(
            "Expected exactly one ProofAnchored event for the registry entry"
        )
    log = anchored[0]
    if (log.args.eventId, log.args.digest, log.args.issuer) != (
        event_id,
        digest,
        issuer,
    ):
        raise ProofConflict("Registry entry and log disagree")
    receipt = receipt_for(web3, log.transactionHash)
    if receipt is None or receipt.blockHash != log.blockHash:
        raise ProofObservationPending(
            "Registry log and receipt may span a chain change"
        )
    if (
        receipt.status != 1
        or receipt.to != registry.address
        or receipt["from"] != issuer
    ):
        raise ProofConflict("Registry log and transaction receipt disagree")
    if not block_matches(web3, receipt.blockNumber, Web3.to_hex(receipt.blockHash)):
        raise ProofObservationPending("Registry receipt is no longer canonical")
    return receipt
