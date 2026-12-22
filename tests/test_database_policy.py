"""Static checks: every test reaches PostgreSQL through tests/database_access.py."""

import ast
import re
import unittest
from pathlib import Path

TESTS = Path(__file__).parent
GATE = "database_access.py"
WRITES = re.compile(
    r"^\s*(INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|TRUNCATE|ALTER|DROP|CREATE)\b", re.I
)


def direct_connections(source):
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            names = {alias.name for alias in node.names}
            if node.module == "ingestion.runtime" and names & {"database", "*"}:
                found.append(node.lineno)
            if node.module == "psycopg" and names & {"connect", "Connection", "*"}:
                found.append(node.lineno)
            if node.module == "ingestion" and "runtime" in names:
                found.append(node.lineno)
        elif isinstance(node, ast.Import):
            if any(a.name in ("psycopg", "ingestion.runtime") for a in node.names):
                found.append(node.lineno)
    return found


class DatabasePolicyTest(unittest.TestCase):
    def test_only_the_gate_opens_connections(self):
        for path in TESTS.glob("*.py"):
            if path.name != GATE:
                with self.subTest(path.name):
                    self.assertEqual(direct_connections(path.read_text()), [])

    def test_the_check_detects_violations(self):
        for source in (
            "from ingestion.runtime import database",
            "from ingestion import runtime",
            "import psycopg",
            "from psycopg import connect",
        ):
            self.assertTrue(direct_connections(source), source)

    def test_sql_writes_require_the_disposable_connection(self):
        for path in TESTS.glob("*.py"):
            strings = [
                node.value
                for node in ast.walk(ast.parse(path.read_text()))
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            ]
            if path.name not in (GATE, "test_live_guard.py") and any(
                map(WRITES.search, strings)
            ):
                with self.subTest(path.name):
                    self.assertIn("disposable_database", path.read_text())
                    self.assertNotIn("read_only_database", path.read_text())

    def test_shell_suites_mark_their_own_server(self):
        for name in (
            "exercise_phase5.sh",
            "exercise_phase62_revert.sh",
            "exercise_phase63_db.sh",
        ):
            with self.subTest(name):
                self.assertIn("cluster_name=sentinel-disposable", (TESTS / name).read_text())


if __name__ == "__main__":
    unittest.main()
