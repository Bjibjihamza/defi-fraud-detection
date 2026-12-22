"""Use the deployment manifest and existing Web3 helpers for the local lab."""

from web3 import Web3

from ingestion.runtime import settings
from simulator.local_chain import RPC_URL, connect, identifier, load_deployment


class OperationRejected(ValueError):
    """An actionable, public-safe execution error."""


def lab_chain():
    web3 = connect(
        Web3.HTTPProvider(
            RPC_URL,
            request_kwargs={"timeout": 4},
            exception_retry_configuration=None,
        )
    )
    return web3, *load_deployment(web3, identifier(settings()))


def accounts(manifest):
    result = {
        Web3.to_checksum_address(address): (f"{role}-{index:02d}", role)
        for role, group in (("actor", "actors"), ("recipient", "usual_recipients"))
        for index, address in enumerate(manifest[group], 1)
    }
    reserved = {manifest["admin"], manifest["auditor"]} | {
        info["address"] for info in manifest["contracts"].values()
    }
    if len(result) != sum(
        len(manifest[key]) for key in ("actors", "usual_recipients")
    ) or set(result) & {Web3.to_checksum_address(address) for address in reserved}:
        raise RuntimeError("Invalid test wallet roster")
    return result


def validate_wallets(request, manifest):
    wallets = accounts(manifest)
    actor = Web3.to_checksum_address(request.actor)
    recipient = (
        Web3.to_checksum_address(request.recipient) if request.recipient else None
    )
    if wallets.get(actor, (None, None))[1] != "actor":
        raise OperationRejected("Select an enabled test wallet")
    if recipient is not None and recipient not in wallets:
        raise OperationRejected("Select a configured test recipient")
    return actor, recipient


def raw_amount(value, decimals):
    whole, _, fraction = value.partition(".")
    if len(fraction) > decimals:
        raise OperationRejected(f"Amount supports at most {decimals} decimal places")
    raw = int(whole + fraction.ljust(decimals, "0"))
    if not 0 < raw < 2**256:
        raise OperationRejected(
            "Amount must be positive and fit the token supply units"
        )
    return raw


def operation_call(web3, contracts, request, actor, recipient, amount):
    token, platform = contracts["DemoToken"], contracts["DeFiPlatform"]
    if web3.eth.get_balance(actor) == 0:
        raise OperationRejected("Test wallet has no ETH for gas")
    if request.operation == "LOAN_ISSUED":
        if amount > platform.functions.loanLimit().call():
            raise OperationRejected("Amount exceeds the platform loan limit")
        if amount > token.functions.balanceOf(platform.address).call():
            raise OperationRejected("The lending pool has insufficient DUSD")
        return platform.functions.requestLoan(amount)
    if request.operation == "LOAN_REPAID":
        loan_id = int(request.loan_id)
        if loan_id >= platform.functions.nextLoanId().call():
            raise OperationRejected("Loan does not exist")
        borrower, _, debt, _ = platform.functions.getLoan(loan_id).call()
        if borrower != actor:
            raise OperationRejected("The selected wallet is not the borrower")
        if not debt:
            raise OperationRejected("This loan has been repaid")
        if amount > debt:
            raise OperationRejected("Amount exceeds the outstanding loan balance")
    if amount > token.functions.balanceOf(actor).call():
        raise OperationRejected("Test wallet has insufficient DUSD")
    if amount > token.functions.allowance(actor, platform.address).call():
        raise OperationRejected("Test wallet has insufficient DUSD allowance")
    if request.operation == "PAYMENT":
        return platform.functions.pay(recipient, amount)
    return platform.functions.repay(loan_id, amount)


def wallet_overview(web3, manifest, contracts):
    block = web3.eth.block_number
    token, platform = contracts["DemoToken"], contracts["DeFiPlatform"]
    return {
        "chain_id": manifest["chain_id"],
        "block_number": block,
        "token_decimals": token.functions.decimals().call(block_identifier=block),
        "token_symbol": token.functions.symbol().call(block_identifier=block),
        "loan_limit_raw": str(
            platform.functions.loanLimit().call(block_identifier=block)
        ),
        "pool_balance_raw": str(
            token.functions.balanceOf(platform.address).call(block_identifier=block)
        ),
        "wallets": [
            {
                "id": wallet_id,
                "address": address.lower(),
                "role": role,
                "token_balance_raw": str(
                    token.functions.balanceOf(address).call(block_identifier=block)
                ),
                "eth_balance_wei": str(web3.eth.get_balance(address, block)),
                "allowance_raw": str(
                    token.functions.allowance(address, platform.address).call(
                        block_identifier=block
                    )
                ),
            }
            for address, (wallet_id, role) in accounts(manifest).items()
        ],
        "contracts": [
            {"name": name, "address": contract.address.lower()}
            for name, contract in contracts.items()
        ],
    }


def active_loans(web3, manifest, contracts, address):
    block = web3.eth.block_number
    platform = contracts["DeFiPlatform"]
    first = manifest["contracts"]["DeFiPlatform"]["block_number"]
    # Query the contract itself, including new loans that the stream has yet to index.
    loans = []
    for start in range(first, block + 1, 2_000):
        for event in platform.events.LoanIssued.get_logs(
            from_block=start,
            to_block=min(start + 1_999, block),
            argument_filters={"actor": address},
        ):
            loan_id = event.args.loanId
            _, principal, debt, _ = platform.functions.getLoan(loan_id).call(
                block_identifier=block
            )
            if debt:
                loans.append(
                    {
                        "loan_id": str(loan_id),
                        "principal_raw": str(principal),
                        "outstanding_raw": str(debt),
                    }
                )
    return block, list(reversed(loans))
