"""Write backend/deployment.json: the parts of the Compose files that the dashboard may show.

The API cannot see Docker, so it serves this reviewed extract. Variables are not interpolated
and environments are dropped, so no configured value or secret can reach the file.
Run on the host after a Compose change. --check fails if the file is out of date.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "backend" / "deployment.json"
PHASES = ("2", "3", "5", "6", "6.1")
PROFILES = ("local", "phase2", "phase3", "phase5", "phase6", "phase61")


def compose():
    files = ["docker-compose.yml"] + [f"infrastructure/compose.phase{n}.yml" for n in PHASES]
    command = ["docker", "compose", "--project-directory", str(ROOT)]
    command += [part for name in files for part in ("-f", str(ROOT / name))]
    command += [part for name in PROFILES for part in ("--profile", name)]
    command += ["config", "--no-interpolate", "--format", "json"]
    return json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)


def port(value):
    if isinstance(value, str):
        host, published, target = value.split(":")
        return {"host": host, "published": int(published), "target": int(target)}
    return {"host": value["host_ip"], "published": int(value["published"]), "target": value["target"]}


def mount(value):
    if isinstance(value, str):
        source, target, *mode = value.split(":")
        value = {"source": source, "target": target, "read_only": mode == ["ro"],
                 "type": "bind" if source.startswith(("/", ".")) else "volume"}  # fmt: skip
    source = value["source"]
    if value["type"] == "bind":
        source = str(Path(ROOT, source).resolve().relative_to(ROOT))
    return {
        "type": value["type"],
        "source": source,
        "target": value["target"],
        "read_only": bool(value.get("read_only")),
    }


def seconds(value):
    return int(value.removesuffix("s")) if value else None


def describe():
    config = compose()
    services = {}
    for name, item in sorted(config["services"].items()):
        check = item.get("healthcheck")
        # A job ends after its work. Phase 2 tools are started by hand and are not deployed.
        kind = "TOOL" if "phase2" in item.get("profiles", []) else "SERVICE" if check else "JOB"
        services[name] = {
            "kind": kind,
            "image": item.get("image"),
            "networks": sorted(item.get("networks", {})),
            "ports": [port(value) for value in item.get("ports", [])],
            "mounts": [mount(value) for value in item.get("volumes", [])],
            "restart": item.get("restart"),
            "starts_after": {
                key: value["condition"] for key, value in sorted(item.get("depends_on", {}).items())
            },
            "health_check": check and {
                "interval_seconds": seconds(check.get("interval")),
                "timeout_seconds": seconds(check.get("timeout")),
                "retries": check.get("retries"),
            },
        }
    return {
        "services": services,
        "networks": {
            name: {"driver": item.get("driver", "bridge"), "internal": bool(item.get("internal"))}
            for name, item in sorted(config["networks"].items())
            if name != "default"
        },
        "volumes": sorted(config["volumes"]),
    }


if __name__ == "__main__":
    text = json.dumps(describe(), indent=1) + "\n"
    if sys.argv[1:] == ["--check"]:
        if TARGET.read_text() != text:
            sys.exit("backend/deployment.json differs from the Compose files. Run this script again.")
        print("backend/deployment.json matches the Compose files")
    else:
        TARGET.write_text(text)
        print("Wrote", TARGET.relative_to(ROOT))
