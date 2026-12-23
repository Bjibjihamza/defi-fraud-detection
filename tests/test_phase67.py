"""Infrastructure topology, service states and failing dependencies. Isolated: no network, no database."""

import copy
import json
import re
import threading
import time
from http.client import HTTPConnection
from datetime import UTC, datetime
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import uvicorn
from psycopg import OperationalError

from backend import api, infrastructure, topology

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 23, tzinfo=UTC)
SERVICES = {
    "anvil", "api", "audit-worker", "collector", "dashboard", "enricher", "kafka", "ml-worker",
    "postgres", "sentinel", "session-producer", "simulation-runner",
}  # fmt: skip


def request(method, path):
    """Serve the real application on the loopback of this isolated container."""
    server = uvicorn.Server(uvicorn.Config(api.app, port=8067, log_level="error"))
    thread = threading.Thread(target=server.run)
    connection = HTTPConnection("127.0.0.1", 8067, timeout=5)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        connection.request(method, path)
        reply = connection.getresponse()
        return reply.status, reply.headers, reply.read().decode()
    finally:
        connection.close()
        server.should_exit = True
        thread.join()


def observed(ok=True, error=None):
    return {"ok": ok, "observed_at": NOW, "last_success_at": None, "elapsed_ms": 1.0, "error": error}


def healthy():
    group = {"state": "STABLE", "members": 1, "lag": 0}
    values = {
        "sentinel": True, "dashboard": True,
        "anvil": {"deployment_verified": True},
        "kafka": {
            "topics": [{"stream": name, "partitions": [{"has_leader": True}]} for name in topology.TOPICS],
            "groups": [{"service": name} | group for name in topology.MONITORED_GROUPS],
        },
        "postgres": {"workers": {name: {"held": True, "age": 0.2, "last_activity": NOW} for name in topology.ROLES}},
    }  # fmt: skip
    return values, {name: observed() for name in values}


class TopologyTest(TestCase):
    def test_matches_the_deployment(self):
        facts = infrastructure.deployment()
        running = {name for name, item in facts["services"].items() if item["kind"] == "SERVICE"}
        self.assertEqual(running, SERVICES)
        self.assertEqual(running, set(topology.NODES) & set(facts["services"]))
        self.assertEqual({n for n, i in facts["services"].items() if i["kind"] == "JOB"}, {"stream-init", "phase5-init", "phase6-init"})
        self.assertEqual(set(topology.TOPICS), {n for n, i in topology.NODES.items() if i["kind"] == "TOPIC"})
        for item in topology.NODES.values():
            self.assertIn(item["parent"], {None, "kafka", "anvil"})

    def test_connections_are_implemented_and_possible(self):
        facts = infrastructure.deployment()["services"]
        self.assertEqual(len({edge["id"] for edge in topology.EDGES}), len(topology.EDGES))

        def container(name):
            return topology.NODES[name]["parent"] or name

        for edge in topology.EDGES:
            with self.subTest(edge["id"]):
                self.assertTrue((ROOT / edge["code"]).is_file(), edge["code"])
                ends = [container(edge["source"]), container(edge["target"])]
                if edge["kind"] == "FILE":
                    service = next(name for name in ends if name in facts)
                    folder = "data/evidence" if "evidence-files" in ends else "data/simulations"
                    self.assertTrue(any(m["source"].startswith(folder) for m in facts[service]["mounts"]))
                else:  # Two containers can only talk on a shared network.
                    self.assertTrue(set(facts[ends[0]]["networks"]) & set(facts[ends[1]]["networks"]))

    def test_consumer_groups_and_lock_names_match_the_workers(self):
        code = {
            "collector": "ingestion/blockchain_collector.py", "session-producer": "ingestion/session_producer.py",
            "enricher": "processing/enricher.py", "ml-worker": "processing/realtime_inference.py",
            "audit-worker": "audit/worker.py", "simulation-runner": "backend/simulations.py",
        }  # fmt: skip
        for service, role in topology.ROLES.items():
            text = "".join(p.read_text() for p in [ROOT / code[service]] if p.exists()) or "".join(
                p.read_text() for folder in ("ingestion", "processing", "audit", "backend") for p in (ROOT / folder).glob("*.py")
            )
            self.assertRegex(text, rf'lock_role\(\w+, "{role}"\)', service)
        consumers = "".join(p.read_text() for folder in ("processing", "audit") for p in (ROOT / folder).glob("*.py"))
        for group, _ in topology.MONITORED_GROUPS.values():
            self.assertIn(f'"{group}"', consumers)

    def test_response_holds_no_environment_or_command(self):
        with patch.object(infrastructure, "deployment_path", lambda _: Path("/missing.json")):
            status, headers, text = request("GET", "/infrastructure/topology")
        self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
        body = json.loads(text)
        self.assertIsNone(body["contracts"])  # Without a manifest: unavailable, not invented.
        for name, item in body["containers"].items():
            self.assertEqual(
                set(item), {"kind", "image", "networks", "ports", "mounts", "restart", "starts_after", "health_check"}, name
            )
        self.assertNotRegex(text, re.compile("docker.sock|password|secret|private_key|mnemonic|environment", re.I))
        self.assertTrue(all(p["host"] == "127.0.0.1" for c in body["containers"].values() for p in c["ports"]))

    def test_routes_are_read_only(self):
        for path in ("topology", "status", "performance"):
            for method in ("POST", "DELETE"):
                self.assertEqual(request(method, f"/infrastructure/{path}")[0], 405)

    def test_graph_draws_exactly_this_topology(self):
        text = (ROOT / "frontend/src/features/infrastructure/layout.ts").read_text()
        drawn = [set(re.findall(r"'([\w.-]+>[\w.-]+)':", part)) for part in text.split("export const narrow")]
        for name, part in zip(("wide", "narrow"), drawn, strict=True):
            self.assertEqual(part, {edge["id"] for edge in topology.EDGES}, name)
        places = re.findall(r"places: \{(.*?)\n  \},", text, re.S)[-2:]
        for part in places:
            self.assertEqual({a or b for a, b in re.findall(r"(?:'([\w.-]+)'|(\w+)): place\(", part)}, set(topology.NODES))


class StateTest(TestCase):
    def states(self, change=lambda values, sources: None):
        values, sources = healthy()
        change(values, sources)
        return infrastructure.assess(copy.deepcopy(values), sources)

    def test_all_healthy(self):
        found = self.states()
        self.assertEqual(set(found), SERVICES)
        self.assertEqual({item["state"] for item in found.values()}, {"HEALTHY"})
        self.assertTrue(all(item["reason"] and item["basis"] for item in found.values()))
        for name in topology.ROLES:  # A held lock shows a living process, not complete health.
            self.assertTrue(found[name]["basis"].startswith("Process liveness"), name)

    def test_database_failure_leaves_workers_unknown(self):
        def change(values, sources):
            values["postgres"], sources["postgres"] = None, observed(False, "Not reachable")

        found = self.states(change)
        self.assertEqual(found["postgres"]["state"], "UNAVAILABLE")
        self.assertEqual({found[name]["state"] for name in topology.ROLES}, {"UNKNOWN"})
        self.assertEqual({found[name]["state"] for name in ("api", "kafka", "anvil", "sentinel")}, {"HEALTHY"})

    def test_broker_failure_degrades_only_its_consumers(self):
        def change(values, sources):
            values["kafka"], sources["kafka"] = None, observed(False, "Not reachable")

        found = self.states(change)
        self.assertEqual(found["kafka"]["state"], "UNAVAILABLE")
        self.assertEqual({found[name]["state"] for name in topology.MONITORED_GROUPS}, {"DEGRADED"})
        self.assertEqual({found[name]["state"] for name in ("collector", "session-producer", "simulation-runner")}, {"HEALTHY"})

    def test_worker_states(self):
        for change, expected in (
            ({"held": False, "age": None, "last_activity": None}, "UNAVAILABLE"),
            ({"age": 44.9}, "HEALTHY"),
            ({"age": 45.0}, "STALE"),
        ):
            with self.subTest(change):
                found = self.states(lambda values, _, c=change: values["postgres"]["workers"]["ml-worker"].update(c))
                self.assertEqual(found["ml-worker"]["state"], expected)
                self.assertEqual(found["enricher"]["state"], "HEALTHY")

    def test_consumer_group_states(self):
        for change, expected in (({"state": "EMPTY", "members": 0}, "DEGRADED"), ({"state": "PREPARING_REBALANCING"}, "DEGRADED"), ({"state": None, "members": None}, "UNKNOWN")):
            with self.subTest(change):
                found = self.states(lambda values, _, c=change: values["kafka"]["groups"][0].update(c))
                self.assertEqual(found["enricher"]["state"], expected)

    def test_topic_chain_and_page_states(self):
        found = self.states(lambda values, _: values["kafka"]["topics"].pop())
        self.assertEqual(found["kafka"]["state"], "DEGRADED")
        self.assertIn("alerts.critical", found["kafka"]["reason"])
        found = self.states(lambda values, _: values["anvil"].update(deployment_verified=False))
        self.assertEqual(found["anvil"]["state"], "DEGRADED")

        def wrong_chain(values, sources):
            values["anvil"], sources["anvil"] = None, observed(False, "Unexpected answer")
            values["sentinel"], sources["sentinel"] = None, observed(False, "Not reachable")

        found = self.states(wrong_chain)
        self.assertEqual((found["anvil"]["state"], found["sentinel"]["state"]), ("DEGRADED", "UNAVAILABLE"))


class ObserverTest(TestCase):
    """One dependency that fails or hangs must not hide the others."""

    def observer(self, **reads):
        values, _ = healthy()
        values["postgres"] |= {"facts": None, "stages": None}
        observer = infrastructure.Observer()
        self.addCleanup(observer.pool.shutdown, wait=False)
        for name, check in observer.checks.items():
            check.read = reads.get(name, lambda value=values[name]: value)
        return observer

    def test_failures_stay_separate_and_reveal_nothing(self):
        def refuse():
            raise OperationalError("connection to 10.0.0.5 failed for user app password=hunter2")

        found = self.observer(postgres=refuse).status()
        self.assertEqual(found["sources"]["postgres"]["error"], "Not reachable")
        self.assertIsNone(found["sources"]["postgres"]["last_success_at"])
        self.assertIsNone(found["database"])
        self.assertIsNone(found["stages"])
        self.assertTrue(found["sources"]["kafka"]["ok"])
        self.assertNotIn("hunter2", json.dumps(found, default=str))

    def test_hanging_check_is_bounded_and_not_repeated(self):
        release, calls = threading.Event(), []
        self.addCleanup(release.set)

        def hang():
            calls.append(1)
            release.wait(20)
            return {"deployment_verified": True}

        observer = self.observer(anvil=hang)
        with patch.object(infrastructure, "DEADLINE", 0.2), patch.object(infrastructure, "REUSE", 0):
            for _ in range(3):
                started = time.monotonic()
                found = observer.status()
                self.assertLess(time.monotonic() - started, 1)
                self.assertEqual(found["services"]["anvil"]["state"], "UNAVAILABLE")
                self.assertEqual(found["services"]["postgres"]["state"], "HEALTHY")
            self.assertEqual(len(calls), 1)
            release.set()
            time.sleep(0.1)
            self.assertEqual(observer.status()["services"]["anvil"]["state"], "HEALTHY")

    def test_last_healthy_time_survives_a_failure(self):
        working = [True]

        def page():
            if working[0]:
                return True
            raise OSError("refused")

        observer = self.observer(dashboard=page)
        with patch.object(infrastructure, "REUSE", 0):
            first = observer.status()["services"]["dashboard"]
            working[0] = False
            second = observer.status()
        self.assertEqual((first["state"], second["services"]["dashboard"]["state"]), ("HEALTHY", "UNAVAILABLE"))
        self.assertEqual(second["services"]["dashboard"]["last_healthy_at"], first["last_healthy_at"])
        self.assertEqual(second["sources"]["dashboard"]["last_success_at"], first["observed_at"])

    def test_viewers_share_one_set_of_checks(self):
        calls = []
        observer = self.observer(sentinel=lambda: calls.append(1) or True)
        threads = [threading.Thread(target=observer.status) for _ in range(8)]
        [thread.start() for thread in threads]
        [thread.join() for thread in threads]
        self.assertEqual(len(calls), 1)
