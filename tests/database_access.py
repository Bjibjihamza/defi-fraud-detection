"""The only place where tests may open a database connection.

database() from the services is writable and autocommits. A test that used it once changed
live history, so tests get one of two connections instead and both fail closed.
"""

import os
from unittest.mock import patch

from ingestion.runtime import database

DISPOSABLE = "sentinel-disposable"


class UnsafeDatabase(RuntimeError):
    pass


def read_only_database():
    """A connection whose transactions the server starts as read-only."""
    options = f"{os.environ.get('PGOPTIONS', '')} -c default_transaction_read_only=on"
    with patch.dict(os.environ, PGOPTIONS=options):
        connection = database()
    try:
        state = connection.execute("SHOW transaction_read_only").fetchone()
        if state["transaction_read_only"] != "on":
            raise UnsafeDatabase("The session is not read-only")
    except BaseException:
        connection.close()
        raise
    return connection


def disposable_database():
    """A writable connection, only to a server that was started as disposable.

    PostgreSQL accepts cluster_name at server start only. No client option, environment
    variable or SQL statement can make the active server pass this check.
    """
    with read_only_database() as probe:
        name = probe.execute("SHOW cluster_name").fetchone()["cluster_name"]
        server = probe.execute("SELECT pg_postmaster_start_time() AS started").fetchone()
    if name != DISPOSABLE:
        raise UnsafeDatabase("Refusing to write: this server is not marked disposable")
    connection = database()
    try:
        # The writable session must reach the server that was just checked.
        same = connection.execute(
            "SELECT current_setting('cluster_name') AS name,"
            " pg_postmaster_start_time() AS started"
        ).fetchone()
        if same != {"name": name, "started": server["started"]}:
            raise UnsafeDatabase("The database server changed during the check")
    except BaseException:
        connection.close()
        raise
    return connection
