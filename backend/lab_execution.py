"""Controlled child process for Lab writes. The API only queues typed jobs."""

import logging
import subprocess
import sys
import time
from argparse import Namespace
from datetime import UTC, datetime
from uuid import UUID

from pydantic import TypeAdapter
from web3 import Web3
from web3.exceptions import ContractLogicError

from backend.lab_chain import (
    OperationRejected,
    accounts,
    lab_chain,
    operation_call,
    raw_amount,
    validate_wallets,
)
from backend.lab_schemas import Campaign, LabRequest
from ingestion.runtime import database, running, settings
from simulator.generator import simulate, write_session
from simulator.local_chain import (
    DATA_DIR,
    TransactionReverted,
    anvil_lock,
    transact,
    write_json,
)

LOG = logging.getLogger(__name__)


def failure_reason(error):
    if isinstance(error, OperationRejected):
        return str(error)
    if "insufficient funds" in str(error).lower():
        return "Test wallet has insufficient ETH for gas"
    if isinstance(error, TransactionReverted):
        return "The contract transaction reverted"
    if isinstance(error, ContractLogicError) or "revert" in str(error).lower():
        return "The contract rejected the operation during preflight"
    return "The operation could not be completed on local Anvil"


class Observer:
    def __init__(self, db, run_id):
        self.db = db
        self.run_id = run_id

    def begin(self, position, operation, actor, recipient, amount, loan_id):
        self.db.execute(
            """
            INSERT INTO lab_steps (run_id,position,operation,actor,recipient,amount_raw,loan_id,state)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'PREPARING')
        """,
            (
                self.run_id,
                position,
                operation,
                actor.lower(),
                recipient.lower() if recipient else None,
                amount,
                loan_id,
            ),
        )

    def submitted(self, position, tx_hash):
        self.db.execute(
            """
            UPDATE lab_steps SET state='SUBMITTED',tx_hash=%s,submitted_at=clock_timestamp()
            WHERE run_id=%s AND position=%s
        """,
            (tx_hash, self.run_id, position),
        )

    def receipt(self, position, receipt):
        self.db.execute(
            """
            UPDATE lab_steps SET state=%s,receipt_at=clock_timestamp(),block_number=%s,block_hash=%s
            WHERE run_id=%s AND position=%s
        """,
            (
                "MINED" if receipt.status else "FAILED",
                receipt.blockNumber,
                Web3.to_hex(receipt.blockHash),
                self.run_id,
                position,
            ),
        )

    def failure(self, position, error):
        self.db.execute(
            """
            UPDATE lab_steps SET error=%s,state=CASE
                WHEN receipt_at IS NOT NULL THEN state
                WHEN tx_hash IS NULL THEN 'FAILED'
                ELSE 'INCOMPLETE'
            END
            WHERE run_id=%s AND position=%s
        """,
            (failure_reason(error), self.run_id, position),
        )


def execute_manual(request, observer):
    with anvil_lock():
        web3, manifest, contracts = lab_chain()
        actor, recipient = validate_wallets(request, manifest)
        decimals = contracts["DemoToken"].functions.decimals().call()
        amount = raw_amount(request.amount, decimals)
        observer.begin(1, request.operation, actor, recipient, amount, request.loan_id)
        try:
            call = operation_call(web3, contracts, request, actor, recipient, amount)
            run_dir = DATA_DIR / "simulations" / f"lab-{observer.run_id}"
            run_dir.mkdir(parents=True, exist_ok=False)
            write_json(
                run_dir / "campaign.json",
                {
                    "deployment_id": settings(),
                    "run_id": run_dir.name,
                    "kind": "manual",
                },
            )
            timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            receipt = transact(
                web3,
                call,
                actor,
                on_submitted=lambda value: observer.submitted(1, value),
                on_receipt=lambda value: observer.receipt(1, value),
            )
            with (run_dir / "sessions.jsonl").open("x") as stream:
                # Same session envelope and producer as campaigns. No ground truth is written.
                device = accounts(manifest)[actor][0].replace("actor-", "device-", 1)
                write_session(
                    stream,
                    Web3.to_hex(receipt.transactionHash),
                    str(observer.run_id),
                    device,
                    timestamp,
                )
        except Exception as error:
            observer.failure(1, error)
            raise


def child(run_id, deployment):
    with database() as db:
        row = db.execute(
            "SELECT lab_request FROM simulation_runs WHERE run_id=%s AND status='RUNNING'",
            (run_id,),
        ).fetchone()
        if row is None or row["lab_request"] is None:
            return 1
        request = TypeAdapter(LabRequest).validate_python(row["lab_request"])
        observer = Observer(db, run_id)
        try:
            if isinstance(request, Campaign):
                simulate(
                    Namespace(
                        deployment_id=deployment,
                        run_id=f"lab-{run_id}",
                        seed=request.seed,
                        scenarios=request.scenarios,
                        count=request.count,
                    ),
                    observe=observer,
                    pace_percent=request.pace_percent,
                    delay_ms=request.delay_ms,
                )
            else:
                execute_manual(request, observer)
        except Exception as error:  # noqa: BLE001 - child boundary reports safe errors
            LOG.warning(
                "lab_run_failed run_id=%s error=%s", run_id, type(error).__name__
            )
            return 1
        return 0


def interrupt(db, run_id):
    db.execute(
        """
        UPDATE lab_steps SET state='INCOMPLETE',error='Execution stopped before a receipt was recorded'
        WHERE run_id=%s AND state IN ('PREPARING','SUBMITTED')
    """,
        (run_id,),
    )


def supervise(db, run, heartbeat, deployment):
    run_id = run["run_id"]
    command = [sys.executable, "-m", "backend.lab_execution", str(run_id), deployment]
    deadline = time.monotonic() + 180
    with subprocess.Popen(command, stdin=subprocess.DEVNULL) as process:
        try:
            while process.poll() is None and running() and time.monotonic() < deadline:
                heartbeat(db)
                time.sleep(0.25)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if process.returncode == 0:
            return None
    interrupt(db, run_id)
    failure = db.execute(
        "SELECT error FROM lab_steps WHERE run_id=%s AND error IS NOT NULL ORDER BY position DESC LIMIT 1",
        (run_id,),
    ).fetchone()
    return (
        failure["error"] if failure else "Execution stopped before the plan completed"
    )


if __name__ == "__main__":
    sys.exit(child(UUID(sys.argv[1]), sys.argv[2]))
