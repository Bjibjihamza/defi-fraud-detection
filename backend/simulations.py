"""Run one durable local simulation at a time with a fixed executable and bounded plan."""

import logging
import secrets
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from backend.store import simulation
from ingestion.runtime import database, lock_role, running, schema, settings
from ingestion.schemas import Session
from simulator.local_chain import DATA_DIR, identifier

LOG = logging.getLogger(__name__)
MIGRATIONS = tuple(Path("database/migrations").glob("00[34]_*.sql"))
COUNT = 3
TIMEOUT = 180
RUNNER_STATUS = """
    SELECT last_seen > clock_timestamp() - interval '12 seconds' AS healthy
    FROM simulation_runner WHERE singleton
"""


class Busy(Exception):
    pass


class RunnerUnavailable(Exception):
    pass


def initialize():
    with database() as db, db.transaction():
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"{schema()}:migration",)
        )
        for migration in sorted(MIGRATIONS):
            if not db.execute(
                "SELECT 1 FROM schema_migrations WHERE version=%s", (migration.name,)
            ).fetchone():
                db.execute(migration.read_text(), prepare=False)
                db.execute(
                    "INSERT INTO schema_migrations VALUES (%s)", (migration.name,)
                )


def heartbeat(db):
    db.execute("""
        INSERT INTO simulation_runner VALUES (true,clock_timestamp())
        ON CONFLICT (singleton) DO UPDATE SET last_seen=excluded.last_seen
    """)
    Path("/tmp/simulation-heartbeat").touch()


def launch(db, scenario):
    health = db.execute(RUNNER_STATUS).fetchone()
    if not health or not health["healthy"]:
        raise RunnerUnavailable
    run_id = uuid4()
    row = db.execute(
        """
        INSERT INTO simulation_runs (run_id,scenario,seed,count,planned_transactions,status)
        VALUES (%s,%s,%s,%s,%s,'QUEUED') ON CONFLICT DO NOTHING RETURNING run_id
        """,
        (
            run_id,
            scenario,
            secrets.randbelow(2**31),
            COUNT,
            COUNT * (3 if scenario == "S5" else 1),
        ),
    ).fetchone()
    if row is None:
        raise Busy
    return simulation(db, run_id)


def record_progress(db, run):
    path = DATA_DIR / "simulations" / f"dashboard-{run['run_id']}" / "sessions.jsonl"
    if not path.is_file():
        return 0
    # The simulator appends one validated JSON record per successful on-chain receipt.
    # Ignore a trailing incomplete line while the subprocess still has the file open.
    with path.open("rb") as stream, db.transaction():
        count = 0
        for position, line in enumerate(stream, 1):
            if not line.endswith(b"\n"):
                break
            if position > run["planned_transactions"]:
                raise ValueError("Simulator exceeded its predefined plan")
            session = Session.model_validate_json(line)
            db.execute(
                """
                INSERT INTO simulation_transactions (run_id,position,tx_hash)
                VALUES (%s,%s,%s) ON CONFLICT (run_id,position) DO NOTHING
                """,
                (run["run_id"], position, session.tx_hash),
            )
            count = position
        return count


def finish(db, run, error):
    db.execute(
        """
        UPDATE simulation_runs SET status=%s,finished_at=clock_timestamp(),error=%s
        WHERE run_id=%s AND status='RUNNING'
        """,
        ("FAILED" if error else "SUCCEEDED", error, run["run_id"]),
    )


def execute(db, deployment, run):
    if run["lab_request"] is not None:
        from backend.lab_execution import supervise

        finish(db, run, supervise(db, run, heartbeat, deployment))
        return
    command = [
        sys.executable,
        "-m",
        "simulator.generator",
        "--deployment-id",
        deployment,
        "--run-id",
        f"dashboard-{run['run_id']}",
        "--seed",
        str(run["seed"]),
        "--count",
        str(run["count"]),
        "--scenarios",
        run["scenario"],
    ]
    deadline = time.monotonic() + TIMEOUT
    error = None
    with subprocess.Popen(command, stdin=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None:
                if not running() or time.monotonic() >= deadline:
                    error = (
                        "Runner stopped" if not running() else "Simulation timed out"
                    )
                    break
                heartbeat(db)
                record_progress(db, run)
                time.sleep(0.25)
        except (OSError, ValueError) as problem:
            LOG.error(
                "simulation_progress_failed run_id=%s error=%s",
                run["run_id"],
                type(problem).__name__,
            )
            error = "Simulation receipt log could not be read"
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        try:
            count = record_progress(db, run)
        except (OSError, ValueError) as problem:
            LOG.error(
                "simulation_progress_failed run_id=%s error=%s",
                run["run_id"],
                type(problem).__name__,
            )
            error = "Simulation receipt log could not be read"
        else:
            if error is None and (
                child.returncode != 0 or count != run["planned_transactions"]
            ):
                error = "Simulator failed or stopped before all receipts were recorded"
    finish(db, run, error)


def worker():
    deployment = identifier(settings(worker=True))
    with database() as db:
        lock_role(db, "simulation-runner")
        # A prior process may have sent transactions. Reconcile its recorded receipts
        # and preserve them. Restarting the same action plan could send new transactions.
        interrupted = db.execute(
            "SELECT * FROM simulation_runs WHERE status='RUNNING'"
        ).fetchall()
        for run in interrupted:
            if run["lab_request"] is not None:
                from backend.lab_execution import interrupt

                interrupt(db, run["run_id"])
                finish(
                    db,
                    run,
                    "Runner interrupted; the submitted operation will not be replayed",
                )
                continue
            try:
                record_progress(db, run)
            except (OSError, ValueError) as problem:
                LOG.error(
                    "simulation_progress_failed run_id=%s error=%s",
                    run["run_id"],
                    type(problem).__name__,
                )
            finish(db, run, "Runner restarted before the simulation finished")
        while running():
            heartbeat(db)
            run = db.execute(
                """
                UPDATE simulation_runs SET status='RUNNING',started_at=clock_timestamp()
                WHERE run_id=(SELECT run_id FROM simulation_runs WHERE status='QUEUED'
                              ORDER BY created_at,run_id LIMIT 1)
                RETURNING *
                """
            ).fetchone()
            if run:
                LOG.info(
                    "simulation_started run_id=%s scenario=%s",
                    run["run_id"],
                    run["scenario"],
                )
                execute(db, deployment, run)
            else:
                time.sleep(1)


if __name__ == "__main__":
    if sys.argv[1:] == ["init"]:
        initialize()
    elif not sys.argv[1:]:
        worker()
    else:
        sys.exit("Use init or start without arguments")
