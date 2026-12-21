"""Generate unchanged Phase 4 behaviors for the independent improvement study."""

import argparse
import json
from pathlib import Path
from random import Random

from machine_learning.generate_dataset import CHAIN_ID, SOURCE, write_split
from machine_learning.train import checksum

PLANS = {
    "supervised": (12_000, 12, 31047),
    "validation": (4_000, 8, 81037),
    "test": (6_000, 10, 95063),
}


def create_split(output, split, *, frozen=None):
    if split == "test":
        if frozen is None:
            raise ValueError(
                "Freeze validation selection before generating the test split"
            )
        freeze = json.loads((frozen / "freeze.json").read_text())
        for name, digest in freeze.items():
            if checksum(frozen / name) != digest:
                raise ValueError("Validation artifacts changed after freezing")
    count, campaign_count, seed = PLANS[split]
    master = Random(seed)
    stats = write_split(
        output / split,
        [master.getrandbits(63) for _ in range(campaign_count)],
        count,
        True,
    )
    manifest = {
        "source": SOURCE,
        "synthetic_chain_id": CHAIN_ID,
        "split": split,
        "seed": seed,
        **stats,
    }
    (output / split / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=PLANS, required=True)
    parser.add_argument("--frozen", type=Path)
    args = parser.parse_args()
    manifest = create_split(args.output, args.split, frozen=args.frozen)
    print(
        json.dumps(
            {
                "split": args.split,
                "labels": manifest["labels"],
                "scenarios": manifest["scenarios"],
            }
        )
    )
