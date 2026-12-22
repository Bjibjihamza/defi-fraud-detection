"""Inject a known contract precondition failure in a disposable local deployment."""

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from backend.lab_chain import lab_chain
from backend.lab_execution import Observer, execute_manual
from backend.lab_schemas import Manual
from simulator.local_chain import DATA_DIR, TransactionReverted
from tests.database_access import disposable_database


def check():
    _, manifest, _ = lab_chain()
    actor = manifest["actors"][0]
    with disposable_database() as db:
        db.execute("CREATE SCHEMA defi_lab_isolated")
        db.execute("SET search_path TO defi_lab_isolated")
        for migration in sorted(Path("database/migrations").glob("*.sql")):
            db.execute(migration.read_text(), prepare=False)
        run_id = uuid4()
        db.execute(
            """
            INSERT INTO simulation_runs (run_id,scenario,seed,count,planned_transactions,status,lab_request)
            VALUES (%s,'MANUAL',0,1,1,'RUNNING','{"kind":"manual"}')
        """,
            (run_id,),
        )
        request = Manual(
            kind="manual",
            operation="PAYMENT",
            actor=actor,
            recipient=manifest["usual_recipients"][0],
            amount="1",
        )

        class InvalidContractCall:
            def __init__(self, call):
                self.call = call

            def transact(self, options):
                # Supplying gas bypasses estimation so the real revert is mined.
                return self.call.transact(options | {"gas": 200_000})

        def invalid_call(_web3, contracts, _request, actor, _recipient, amount):
            return InvalidContractCall(
                contracts["DeFiPlatform"].functions.pay(actor, amount)
            )

        with patch("backend.lab_execution.operation_call", invalid_call):
            try:
                execute_manual(request, Observer(db, run_id))
            except TransactionReverted:
                pass
            else:
                raise AssertionError("The contract should have reverted")

        step = db.execute("SELECT * FROM lab_steps").fetchone()
        assert step["state"] == "FAILED" and step["tx_hash"] and step["receipt_at"]
        assert step["error"] == "The contract transaction reverted"
        web3, _, _ = lab_chain()
        assert web3.eth.get_transaction_receipt(step["tx_hash"]).status == 0
        assert not (
            DATA_DIR / "simulations" / f"lab-{run_id}" / "sessions.jsonl"
        ).exists()
        print("Mined revert recorded as FAILED:", step["tx_hash"])


if __name__ == "__main__":
    check()
