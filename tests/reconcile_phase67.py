"""Compare the infrastructure API with Docker and the Kafka and PostgreSQL tools. Host Python, read-only.

Usage: python3 -m tests.reconcile_phase67
The API cannot see Docker, so this script checks from outside what it claims. It only runs
docker inspect, and read commands inside the Kafka and PostgreSQL containers.
"""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen

PROJECT = "defi-fraud-detection"
KAFKA = ("docker", "exec", f"{PROJECT}-kafka-1", "/opt/kafka/bin/")


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def kafka(script, *arguments):
    return run(*KAFKA[:-1], KAFKA[-1] + script, "--bootstrap-server", "localhost:9092", *arguments)


def api(path):
    with urlopen(f"http://127.0.0.1:3000/api/infrastructure/{path}", timeout=15) as reply:
        return json.load(reply)


def containers(topology, status):
    names = run("docker", "ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}").split()
    found = {item["Config"]["Labels"]["com.docker.compose.service"]: item for item in json.loads(run("docker", "inspect", *names))}
    services = {name: item for name, item in topology["containers"].items() if item["kind"] == "SERVICE"}
    running = {name for name, item in found.items() if item["State"]["Running"]}
    assert running == set(services), running ^ set(services)
    older, unnamed = [], []
    for name, configured in services.items():
        actual = found[name]
        assert actual["State"]["Health"]["Status"] == "healthy" and status["services"][name]["state"] == "HEALTHY", name
        assert actual["Config"]["Image"] == configured["image"], name
        networks = {network.removeprefix(f"{PROJECT}_") for network in actual["NetworkSettings"]["Networks"]}
        assert networks == set(configured["networks"]), (name, networks)
        ports = {(binding["HostIp"], int(binding["HostPort"])) for value in (actual["HostConfig"]["PortBindings"] or {}).values() for binding in value}
        assert ports == {(port["host"], port["published"]) for port in configured["ports"]}, (name, ports)
        assert all(host == "127.0.0.1" for host, _ in ports)
        # An image can declare volumes of its own. Docker gives these a random name.
        mounts = {item["Destination"]: item for item in actual["Mounts"]}
        extra = [path for path, item in mounts.items() if re.fullmatch("[0-9a-f]{64}", item.get("Name", ""))]
        unnamed += [f"{name}:{path}" for path in extra]
        assert set(mounts) - set(extra) == {item["target"] for item in configured["mounts"]}, (name, mounts)
        assert all(mounts[item["target"]]["RW"] != item["read_only"] for item in configured["mounts"]), name
        assert not actual["HostConfig"]["Privileged"] and "docker.sock" not in json.dumps(actual["Mounts"]), name
        assert actual["HostConfig"]["NetworkMode"] != "host" and not actual["HostConfig"]["PidMode"], name
        current = run("docker", "image", "inspect", "-f", "{{.Id}}", configured["image"]).strip()
        if current != actual["Image"]:
            older.append(name)
    for name, configured in topology["networks"].items():
        actual = json.loads(run("docker", "network", "inspect", f"{PROJECT}_{name}"))[0]
        assert (actual["Driver"], actual["Internal"]) == (configured["driver"], configured["internal"]), name
    print(f"{len(services)} containers match in image name, networks, ports, mounts and health")
    print("Running an earlier build of their image tag:", ", ".join(older) or "none")
    print("Unnamed volumes that images declare themselves:", ", ".join(unnamed) or "none")


def offsets(status):
    with ThreadPoolExecutor(2) as pool:
        ends = pool.submit(kafka, "kafka-get-offsets.sh")
        groups = pool.submit(kafka, "kafka-consumer-groups.sh", "--describe", "--all-groups")
    expected = {}
    for line in ends.result().split():
        name, partition, offset = line.rsplit(":", 2)
        if not name.startswith("__"):
            expected[name, int(partition)] = int(offset)
    topics = status["kafka"]["topics"]
    assert expected == {(topic["name"], part["partition"]): part["end_offset"] for topic in topics for part in topic["partitions"]}
    lags = {(m[1], m[2], int(m[3])): (int(m[4]), int(m[5]), int(m[6])) for m in re.finditer(r"^(\S+) +(\S+) +(\d+) +(\d+) +(\d+) +(\d+) ", groups.result(), re.M)}
    found = {(g["group_id"], p["topic"], p["partition"]): (p["committed_offset"], p["end_offset"], p["lag"]) for g in status["kafka"]["groups"] for p in g["partitions"]}
    assert lags == found, (lags, found)
    print("Kafka tools agree on end offsets, committed offsets and lag:", {f"{key[0]}/{key[1]}": value for key, value in found.items()})


def records(status):
    names = list(status["database"]["records"])
    query = "SELECT " + ",".join(f"(SELECT count(*) FROM defi_stream.{name})" for name in names)
    line = run("docker", "exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on", f"{PROJECT}-postgres-1",
               "sh", "-c", 'psql -At -F, -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"', "sh", query)  # fmt: skip
    counts = dict(zip(names, map(int, line.strip().split(",")), strict=True))
    assert counts == status["database"]["records"], (counts, status["database"]["records"])
    print("psql agrees on record counts:", counts)


def main():
    topology, status = api("topology"), api("status")
    containers(topology, status)
    with ThreadPoolExecutor(2) as pool:
        for job in [pool.submit(offsets, status), pool.submit(records, status)]:
            job.result()
    print(run("python3", "infrastructure/describe_deployment.py", "--check").strip())


if __name__ == "__main__":
    main()
