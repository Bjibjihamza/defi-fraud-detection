"""Evaluate the frozen models on independent campaigns and write metrics and plots."""

import argparse
import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    precision_recall_curve,
)

from machine_learning.model import feature_matrix, raw_scores, risk_scores
from machine_learning.predict import load_artifact
from machine_learning.train import MODELS, checksum, records_and_labels

DISPLAY_NAMES = {
    "isolation_forest": "Isolation Forest",
    "statistical_rule": "Statistical rules",
}


def fraction(numerator, denominator):
    return float(numerator / denominator) if denominator else None


def metrics(labels, scores, cutoff):
    detected = (
        scores >= cutoff if cutoff is not None else np.zeros(len(labels), dtype=bool)
    )
    matrix = confusion_matrix(labels, detected, labels=[0, 1])
    tn, fp, fn, tp = map(int, matrix.ravel())
    return {
        "count": len(labels),
        "normal": tn + fp,
        "anomalous": tp + fn,
        "precision": fraction(tp, tp + fp),
        "recall": fraction(tp, tp + fn),
        "f1": fraction(2 * tp, 2 * tp + fp + fn),
        "pr_auc_average_precision": float(average_precision_score(labels, scores))
        if tn + fp and tp + fn
        else None,
        "false_positive_rate": fraction(fp, fp + tn),
        "flag_rate": fraction(tp + fp, len(labels)),
        "confusion_matrix": matrix.tolist(),
    }


def write_plots(directory, labels, scores, results):
    fig, ax = plt.subplots(figsize=(7.2, 4.8), layout="constrained")
    ax.axhline(
        labels.mean(), color="#777777", linestyle="--", label="Positive class fraction"
    )
    for name, color in zip(MODELS, ("#146d72", "#bc6220"), strict=True):
        precision, recall, _ = precision_recall_curve(labels, scores[name])
        average_precision = results[name]["elevated"]["pr_auc_average_precision"]
        ax.step(
            recall,
            precision,
            where="post",
            color=color,
            linewidth=2,
            label=f"{DISPLAY_NAMES[name]} (AP {average_precision:.3f})",
        )
    ax.set(
        xlabel="Recall",
        ylabel="Precision",
        title="Independent synthetic test campaigns",
        xlim=(0, 1),
        ylim=(0, 1.02),
    )
    ax.legend(loc="upper right")
    fig.savefig(directory / "precision_recall.png", dpi=170)
    plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(8.7, 4.4), layout="constrained")
    maximum = max(
        max(max(row) for row in results[name]["elevated"]["confusion_matrix"])
        for name in MODELS
    )
    for ax, name in zip(axes, MODELS, strict=True):
        matrix = results[name]["elevated"]["confusion_matrix"]
        image = ax.imshow(matrix, vmin=0, vmax=maximum, cmap="Blues")
        for row in range(2):
            for col in range(2):
                cell = matrix[row][col]
                ax.text(
                    col,
                    row,
                    f"{cell:,}",
                    ha="center",
                    va="center",
                    color="white" if cell > maximum / 2 else "#172234",
                )
        ax.set(
            xticks=[0, 1],
            yticks=[0, 1],
            xticklabels=["Normal", "Flagged"],
            yticklabels=["Normal", "Anomalous"],
            xlabel="Predicted",
            ylabel="Synthetic label",
            title=DISPLAY_NAMES[name],
        )
    fig.colorbar(image, ax=axes, shrink=0.8, label="Transactions")
    fig.suptitle("Confusion matrices at frozen elevated thresholds")
    fig.savefig(directory / "confusion_matrices.png", dpi=170)
    plt.close(fig)


def evaluate(artifact_path, dataset, output):
    artifact = load_artifact(artifact_path)
    metadata = artifact["metadata"]
    records, truth = records_and_labels(dataset / "test")
    provenance = metadata["fit_provenance"]
    test_hash = checksum(dataset / "test" / "enriched.jsonl")
    test_campaigns = {record["contract_address"] for record in records}
    if test_campaigns.intersection(provenance["campaign_addresses"]) or test_hash in (
        provenance["training_sha256"],
        provenance["validation_sha256"],
    ):
        raise ValueError("Test records overlap fitted or calibration campaigns")
    label_values = np.array([item["label"] for item in truth])
    if set(label_values) != {0, 1}:
        raise ValueError("Test split must contain both classes")
    matrix = feature_matrix(records)
    grouped = {
        "scenario": np.array([item["scenario"] for item in truth]),
        "operation": np.array([record["operation"] for record in records]),
        "campaign": np.array([record["contract_address"] for record in records]),
    }
    scores = {}
    results = {}
    for name in MODELS:
        thresholds = metadata["thresholds"][name]
        scores[name] = risk_scores(
            raw_scores(artifact, name, matrix), thresholds["scale"]
        )
        results[name] = {
            "thresholds": {key: thresholds[key] for key in ("elevated", "critical")},
            "elevated": metrics(label_values, scores[name], thresholds["elevated"]),
            "critical": metrics(label_values, scores[name], thresholds["critical"]),
        }
        for grouping, values in grouped.items():
            groups = {}
            for value in sorted(set(values)):
                matching = values == value
                groups[str(value)] = metrics(
                    label_values[matching],
                    scores[name][matching],
                    thresholds["elevated"],
                )
            results[name][f"by_{grouping}"] = groups
    output.mkdir(parents=True, exist_ok=False)
    report = {
        "model_version": metadata["model_version"],
        "artifact_sha256": checksum(artifact_path),
        "test_sha256": test_hash,
        "test_labels_sha256": checksum(dataset / "test" / "ground_truth.jsonl"),
        "test_campaigns": len(test_campaigns),
        "count": len(records),
        "anomalous": int(label_values.sum()),
        "models": results,
    }
    (output / "metrics.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    write_plots(output, label_values, scores, results)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = evaluate(args.artifact, args.dataset, args.output)
    print(
        json.dumps(
            {name: model["elevated"] for name, model in result["models"].items()},
            indent=2,
        )
    )
