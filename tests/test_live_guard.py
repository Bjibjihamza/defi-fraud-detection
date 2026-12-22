"""Prove on the active server that tests cannot obtain a writable connection.

Run with tests/verify_live.sh api test_live_guard. The one attempted write is an empty
temporary table inside a read-only session, so it could not change data even if accepted.
"""

import os
import unittest
from unittest.mock import patch

from psycopg import errors

from tests.database_access import (
    DISPOSABLE,
    UnsafeDatabase,
    disposable_database,
    read_only_database,
)


class LiveGuardTest(unittest.TestCase):
    def test_active_server_is_refused(self):
        with self.assertRaises(UnsafeDatabase):
            disposable_database()

    def test_client_settings_cannot_fake_the_marker(self):
        with (
            patch.dict(os.environ, PGOPTIONS=f"-c cluster_name={DISPOSABLE}"),
            self.assertRaises(Exception) as refused,
        ):
            disposable_database()
        self.assertIn("cannot be changed", str(refused.exception))

    def test_verification_sessions_reject_writes(self):
        with read_only_database() as db:
            with self.assertRaises(errors.ReadOnlySqlTransaction):
                db.execute("CREATE TABLE guard_probe ()")


if __name__ == "__main__":
    unittest.main()
