"""Record the complete stored state and compare two recordings. Host Python, read-only.

  python3 -m tests.reconcile_phase68 record before.json
  python3 -m tests.reconcile_phase68 compare before.json after.json --demo demo.json

A recording holds a digest of every database row, every evidence file and the frozen model files.
compare fails if an earlier row or file changed or disappeared, or if anything was added that does
not belong to the operations listed in demo.json.
"""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from tests.reconcile_phase67 import PROJECT, api, kafka, run

# Rows here are only ever added. Every other table holds progress that moves on.
FIXED = {
    "transactions": "event_id", "enriched_transactions": "event_id",
    "predictions": "event_id || ':' || revision", "prediction_events": "event_id || ':' || revision",
    "alerts": "alert_id", "audit_proofs": "alert_id", "audit_attempts": "tx_hash",
    "sessions": "tx_hash", "loans": "loan_id::text", "simulation_runs": "run_id::text",
    "lab_steps": "run_id || ':' || position", "outbox": "seq::text", "collected_blocks": "block_number::text",
    "simulation_transactions": "run_id || ':' || position",
}
MODEL = (
    "data/ml/phase4-study/frozen/comparison.joblib",
    "data/ml/phase4-study/frozen/model.joblib",  # Loaded by the worker.
    "data/ml/phase4-model/model.joblib",
    "data/ml/phase6.6/report.json",
    "data/ml/phase6.6/explanations.json",
)


def sql(statement):
    return subprocess.run(
        ("docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on -c search_path=defi_stream",
         f"{PROJECT}-postgres-1", "sh", "-c", 'psql -XAt -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'),
        input=statement, check=True, capture_output=True, text=True).stdout.splitlines()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def record():
    rows = {table: dict(line.rsplit("|", 1) for line in sql(f"SELECT {key}, md5(t::text) FROM {table} t"))
            for table, key in FIXED.items()}
    counts = json.loads(sql("""SELECT json_build_object(
      'canonical', (SELECT count(*) FROM transactions t WHERE NOT EXISTS
        (SELECT 1 FROM orphaned_transactions o WHERE o.event_id=t.event_id AND o.revision=t.revision)),
      'severities', (SELECT json_object_agg(severity, n) FROM (SELECT severity, count(*) n FROM predictions WHERE retracted_at IS NULL GROUP BY 1) s),
      'proofs', (SELECT json_object_agg(status, n) FROM (SELECT status, count(*) n FROM audit_proofs GROUP BY 1) p),
      'orphaned', (SELECT count(*) FROM orphaned_transactions), 'retracted', (SELECT count(*) FROM prediction_retractions),
      'unsent', (SELECT count(*) FROM outbox WHERE sent_at IS NULL))""")[0])
    ends = dict(line.rsplit(":", 2)[::2] for line in kafka("kafka-get-offsets.sh").split() if not line.startswith("__"))
    groups = {}
    for line in kafka("kafka-consumer-groups.sh", "--describe", "--all-groups").splitlines():
        part = line.split()
        if len(part) > 5 and part[0] != "GROUP":
            groups[f"{part[0]} {part[1]}"] = {"committed": part[3], "end": part[4], "lag": part[5]}
    names = run("docker", "ps", "--filter", f"label=com.docker.compose.project={PROJECT}", "--format", "{{.Label \"com.docker.compose.service\"}} {{.Status}}")
    return {
        "rows": rows, "counts": counts, "kafka": {"ends": ends, "groups": groups},
        "health": {line.split()[0]: "(healthy)" in line for line in names.splitlines()},
        "states": {name: item["state"] for name, item in api("status")["services"].items()},
        "model": {path: digest(path) for path in MODEL},
        "evidence": {path.name: digest(path) for path in sorted(Path("data/evidence").iterdir()) if path.is_file()},
    }


def summary(data):
    risks = data["counts"]["severities"]
    return {
        "Canonical transactions": data["counts"]["canonical"], "Transaction rows": len(data["rows"]["transactions"]),
        "Enriched rows": len(data["rows"]["enriched_transactions"]), "Predictions": len(data["rows"]["predictions"]),
        **{key.title(): risks.get(key, 0) for key in ("NORMAL", "ELEVATED", "CRITICAL")},
        "Alerts": len(data["rows"]["alerts"]), "Proofs": json.dumps(data["counts"]["proofs"]),
        "Loans": len(data["rows"]["loans"]), "Runs": len(data["rows"]["simulation_runs"]),
        "Orphaned / retracted": f"{data['counts']['orphaned']} / {data['counts']['retracted']}",
        "Outbox unsent": data["counts"]["unsent"], "Evidence files": len(data["evidence"]),
        "Healthy containers": f"{sum(data['health'].values())} of {len(data['health'])}",
        **{f"End offset {name.split('.', 1)[-1]}": value for name, value in sorted(data["kafka"]["ends"].items())},
        **{f"Lag {name}": value["lag"] for name, value in sorted(data["kafka"]["groups"].items())},
    }


def compare(before, after, demo):
    first, last = summary(before), summary(after)
    for name in last:
        print(f"{name:58} {first.get(name)!s:>22} {last[name]!s:>22}")
    assert before["model"] == after["model"], "A frozen model or report file changed"
    steps = [step for item in demo["runs"] for step in item["steps"]]
    events = {f"{step['event_id']}:{step['revision']}" for step in steps}
    alerts = {step["alert"]["alert_id"] for step in steps if step["alert"]}
    critical = {step["alert"]["alert_id"] for step in steps if step["alert"] and step["alert"]["severity"] == "CRITICAL"}
    new = {}
    for table, old in before["rows"].items():
        current = after["rows"][table]
        changed = {key for key in old if current.get(key) != old[key]}
        assert not changed, (table, "changed or missing", changed)
        new[table] = current.keys() - old.keys()
    for table in ("transactions", "enriched_transactions"):
        assert new[table] == {step["event_id"] for step in steps}, (table, new[table])
    for table in ("predictions", "prediction_events"):
        assert new[table] == events, (table, new[table] ^ events)
    assert new["alerts"] == alerts and new["audit_proofs"] == critical, (new["alerts"], new["audit_proofs"])
    assert new["sessions"] == {step["tx_hash"] for step in steps} and len(new["lab_steps"]) == len(steps)
    assert new["simulation_runs"] == {item["run_id"] for item in demo["runs"]}
    assert new["loans"] == {step["loan_id"] for step in steps if step["operation"] == "LOAN_ISSUED"}
    old, current = before["evidence"], after["evidence"]
    assert all(current.get(name) == value for name, value in old.items()), "An evidence file changed"
    assert current.keys() - old.keys() == {f"{alert[2:]}.json" for alert in critical}
    growth = {name: int(value) - int(before["kafka"]["ends"][name]) for name, value in after["kafka"]["ends"].items()}
    assert sorted(growth.values()) == sorted([len(steps)] * 3 + [len(critical)]), growth
    assert all(value["lag"] == "0" for value in after["kafka"]["groups"].values()) and after["counts"]["unsent"] == 0
    assert before["kafka"]["groups"].keys() == after["kafka"]["groups"].keys(), "A consumer group was added"
    assert all(after["health"].values()) and set(after["states"].values()) == {"HEALTHY"}
    print(f"\n{sum(map(len, before['rows'].values()))} earlier rows and {len(old)} earlier evidence files are identical. "
          f"The additions are exactly {len(steps)} operations, {len(alerts)} alerts and {len(critical)} proofs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("record")
    write.add_argument("file", type=Path)
    check = commands.add_parser("compare")
    check.add_argument("before", type=Path)
    check.add_argument("after", type=Path)
    check.add_argument("--demo", type=Path, help="Report of the submitted operations. Without it nothing may be new.")
    args = parser.parse_args()
    if args.command == "record":
        data = record()
        args.file.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
        print(json.dumps(summary(data), indent=1))
    else:
        compare(*(json.loads(path.read_text()) for path in (args.before, args.after)),
                json.loads(args.demo.read_text()) if args.demo else {"runs": []})
