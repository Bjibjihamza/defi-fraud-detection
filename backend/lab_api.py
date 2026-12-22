"""Local-only Transaction Lab REST resources."""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Response
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception

from backend import lab_schemas as lab
from backend import lab_store, simulations, store
from backend.lab_chain import (
    OperationRejected,
    accounts,
    active_loans,
    lab_chain,
    raw_amount,
    validate_wallets,
    wallet_overview,
)
from backend.schemas import Address, Page
from ingestion.runtime import database, settings
from simulator.local_chain import deployment_path, identifier

router = APIRouter(prefix="/lab", tags=["Transaction Lab"])
LOCAL_ORIGINS = {
    f"http://{host}:{port}"
    for host in ("127.0.0.1", "localhost")
    for port in (3000, 5173, 8000)
}
CHAIN_ERRORS = (RequestException, Web3Exception, OSError, RuntimeError, ValueError)


@router.get("/wallets", response_model=lab.Wallets)
def wallets():
    try:
        return wallet_overview(*lab_chain())
    except CHAIN_ERRORS as error:
        raise HTTPException(503, "Local blockchain data is unavailable") from error


@router.get("/wallets/{address}", response_model=lab.WalletDetail)
def wallet_detail(
    address: Address,
    limit: Annotated[int, Query(ge=1, le=30)] = 8,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
):
    try:
        web3, manifest, contracts = lab_chain()
        wallet = Web3.to_checksum_address(address)
        if wallet not in accounts(manifest):
            raise HTTPException(404, "Test wallet was not found")
        block, loans = active_loans(web3, manifest, contracts, wallet)
    except CHAIN_ERRORS as error:
        raise HTTPException(503, "Local blockchain data is unavailable") from error

    with store.snapshot() as db:
        history = store.page(
            db,
            store.TRANSACTIONS,
            ["canonical", "chain_id=%s", "(actor=%s OR recipient=%s)"],
            [manifest["chain_id"], wallet.lower(), wallet.lower()],
            "block_number DESC,tx_index DESC,log_index DESC,event_id",
            limit,
            offset,
        )
    return {
        "block_number": block,
        "loans": loans,
        "transactions": history.pop("items"),
    } | history


@router.post("/runs", status_code=202, response_model=lab.Run)
def launch(
    payload: lab.LabRequest,
    response: Response,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
    origin: Annotated[str | None, Header()] = None,
):
    if origin is not None and origin not in LOCAL_ORIGINS:
        raise HTTPException(
            403, "Only the local development interface may submit transactions"
        )
    with database() as db:
        if isinstance(payload, lab.Manual):
            try:
                manifest = json.loads(
                    deployment_path(identifier(settings())).read_text()
                )
                validate_wallets(payload, manifest)
                raw_amount(payload.amount, store.network(db)["token_decimals"])
            except OperationRejected as error:
                raise HTTPException(422, str(error)) from error
            except CHAIN_ERRORS as error:
                raise HTTPException(
                    503, "Local deployment configuration is unavailable"
                ) from error
        try:
            lab_store.enqueue(db, key, payload)
        except lab_store.KeyMismatch as error:
            raise HTTPException(
                409, "This submission key belongs to a different request"
            ) from error
        except simulations.Busy as error:
            raise HTTPException(
                409, "Another transaction or campaign is already queued or running"
            ) from error
        except lab_store.RateLimited as error:
            raise HTTPException(
                429,
                "Wait two seconds between accepted Lab submissions",
                headers={"Retry-After": "2"},
            ) from error
        except simulations.RunnerUnavailable as error:
            raise HTTPException(
                503, "The local transaction runner is unavailable"
            ) from error
    response.headers["Location"] = f"/lab/runs/{key}"
    with store.snapshot() as db:
        return lab_store.get_run(db, key)


@router.get("/runs", response_model=Page[lab.RunSummary])
def runs(
    limit: Annotated[int, Query(ge=1, le=30)] = 12,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
):
    with store.snapshot() as db:
        return store.page(
            db, lab_store.RUNS, [], [], "created_at DESC,run_id DESC", limit, offset
        )


@router.get("/runs/{run_id}", response_model=lab.Run)
def run_detail(run_id: UUID):
    with store.snapshot() as db:
        data = lab_store.get_run(db, run_id)
        if data is None:
            raise HTTPException(404, "Lab run was not found")
        return data
