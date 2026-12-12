"""Offline scoring of a full run: temporal IoU, risk-coverage, and a selective-answering gate.

Reads RUN/results.jsonl, RUN/backend.jsonl and RUN/requests/<request_id>/response.json, plus the
MedVidQA gold labels. Sends no requests and calls no models.

    uv run --no-project --with numpy --with scikit-learn --with matplotlib \
        python development/evaluation/score_full_run.py ~/Downloads/medix-full-3010

Outputs go to RUN/scores/: summary.json, fill_tables.tex (rows for the paper's Tables 6 and 8),
risk_coverage.{pdf,png,svg} and per_question.csv.

The gate predicts "the selected video is the reference video" for answered questions. It is fitted
on train, its operating thresholds are chosen on validation, and test is scored once.
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
SPLITS = ("train", "val", "test")
FEATURES = (
    "confidence",
    "interval_seconds",
    "n_citations",
    "n_claims",
    "n_evidence_cues",
    "second_video",
    "llm_calls",
    "format_repair",
)


def load(run: Path):
    results = [json.loads(x) for x in (run / "results.jsonl").read_text().splitlines() if x.strip()]
    traces = {}
    for line in (run / "backend.jsonl").read_text().splitlines():
        if line.strip():
            trace = json.loads(line)
            traces[trace["request_id"]] = trace
    gold = {}
    for split in SPLITS:
        for row in json.loads((ROOT / "MedVidQA" / f"{split}.json").read_text()):
            gold[(split, str(row["sample_id"]))] = row
    missing = 0
    rows = []
    for result in results:
        target = gold[(result["split"], str(result["sample_id"]))]
        path = run / "requests" / result["request_id"] / "response.json"
        try:
            response = json.loads(path.read_text())
        except (OSError, ValueError):
            response, missing = {}, missing + 1
        spans = traces.get(result["request_id"], {}).get("spans", [])
        names = collections.Counter(s["name"] for s in spans)
        start, end = response.get("start_seconds"), response.get("end_seconds")
        row = {
            "split": result["split"],
            "sample_id": result["sample_id"],
            "outcome": result["outcome"],
            "selected": result.get("selected_video_id"),
            "gold": target["video_id"],
            "gold_start": target["answer_start_second"],
            "gold_end": target["answer_end_second"],
            "start": start,
            "end": end,
            "confidence": response.get("confidence"),
            "interval_seconds": (end - start) if start is not None and end is not None else None,
            "n_citations": len(response.get("citations") or []),
            "n_claims": len(response.get("claims") or []),
            "n_evidence_cues": len(response.get("evidence_context") or []),
            "second_video": int(names["evidence.alternative"] > 0),
            "llm_calls": names["model.voyager"],
            "format_repair": max(0, names["model.voyager"] - names["generation.structured"]),
        }
        row["correct"] = row["selected"] == row["gold"]
        row["iou"] = iou(row)
        rows.append(row)
    return rows, missing


def iou(row) -> float:
    if not row["correct"] or row["start"] is None or row["end"] is None:
        return 0.0
    overlap = max(0.0, min(row["end"], row["gold_end"]) - max(row["start"], row["gold_start"]))
    union = max(row["end"], row["gold_end"]) - min(row["start"], row["gold_start"])
    return overlap / union if union > 0 else 0.0


def iou_metrics(rows) -> dict:
    values = np.array([r["iou"] for r in rows])
    return {
        "n": len(rows),
        "mean_iou": float(values.mean()),
        **{f"iou_ge_{t}": float((values >= t).mean()) for t in (0.3, 0.5, 0.7)},
    }


def clustered_ci(rows, statistic, resamples=5000, seed=572):
    groups = collections.defaultdict(list)
    for row in rows:
        groups[row["gold"]].append(row)
    keys = list(groups)
    rng = random.Random(seed)
    values = sorted(
        statistic([r for k in rng.choices(keys, k=len(keys)) for r in groups[k]])
        for _ in range(resamples)
    )
    return values[int(0.025 * resamples)], values[int(0.975 * resamples) - 1]


# ---- selective answering


def feature_matrix(rows):
    def value(row, name):
        v = row[name]
        return float(v) if v is not None else np.nan

    return np.array([[value(r, f) for f in FEATURES] for r in rows], dtype=float)


def curve(rows, scores):
    """Risk-coverage over ALL questions; non-answered questions are never covered."""
    total = len(rows)
    answered = [
        (s, r["correct"]) for r, s in zip(rows, scores, strict=True) if r["outcome"] == "answered"
    ]
    answered.sort(key=lambda item: -item[0])
    coverage, risk, wva = [], [], []
    wrong = 0
    for k, (_score, correct) in enumerate(answered, 1):
        wrong += not correct
        coverage.append(k / total)
        risk.append(wrong / k)
        wva.append(wrong / total)
    aurc = float(np.mean(risk)) if risk else float("nan")
    return {"coverage": coverage, "risk": risk, "wva": wva, "aurc": aurc}


def apply_threshold(rows, scores, threshold):
    covered = [
        r
        for r, s in zip(rows, scores, strict=True)
        if r["outcome"] == "answered" and s >= threshold
    ]
    return {
        "coverage": len(covered) / len(rows),
        "wva": sum(not r["correct"] for r in covered) / len(rows),
        "risk_among_answered": (sum(not r["correct"] for r in covered) / len(covered))
        if covered
        else 0.0,
        "correct_answers": sum(r["correct"] for r in covered) / len(rows),
    }


def threshold_for_risk(rows, scores, max_risk):
    """Lowest threshold (largest coverage) whose risk among answered stays <= max_risk on these rows."""
    candidates = sorted(
        {s for r, s in zip(rows, scores, strict=True) if r["outcome"] == "answered"}, reverse=True
    )
    best = None
    for t in candidates:
        if apply_threshold(rows, scores, t)["risk_among_answered"] <= max_risk:
            best = t
    return best


def fit_gate(train_rows):
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import GroupKFold, cross_val_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    answered = [r for r in train_rows if r["outcome"] == "answered"]
    x, y = feature_matrix(answered), np.array([r["correct"] for r in answered], dtype=int)
    groups = [r["gold"] for r in answered]
    best, best_c = -np.inf, None
    for c in (0.01, 0.1, 1.0, 10.0):
        model = make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            LogisticRegression(C=c, max_iter=2000),
        )
        score = cross_val_score(
            model, x, y, groups=groups, cv=GroupKFold(n_splits=5), scoring="roc_auc"
        ).mean()
        if score > best:
            best, best_c = score, c
    model = make_pipeline(
        SimpleImputer(strategy="median"),
        StandardScaler(),
        LogisticRegression(C=best_c, max_iter=2000),
    ).fit(x, y)
    coefs = dict(zip(FEATURES, model[-1].coef_[0].round(3).tolist(), strict=True))
    return model, {"C": best_c, "cv_auroc": float(best), "coefficients_standardized": coefs}


def score_with(model, rows):
    if not rows:
        return np.array([])
    return model.predict_proba(feature_matrix(rows))[:, 1]


def confidence_scores(rows):
    return np.array([r["confidence"] if r["confidence"] is not None else -np.inf for r in rows])


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("run", type=Path)
    parser.add_argument(
        "--risk-targets",
        default="0.40,0.30,0.20",
        help="maximum risk among answered questions, chosen on validation",
    )
    args = parser.parse_args()
    run = args.run.expanduser().resolve()
    out = run / "scores"
    out.mkdir(exist_ok=True)
    rows, missing = load(run)
    if missing == len(rows):
        raise SystemExit(
            f"No response.json files under {run / 'requests'}; copy them from the cluster first."
        )
    by = {s: [r for r in rows if r["split"] == s] for s in SPLITS}
    test = by["test"]

    summary = {"missing_responses": missing, "iou": {}, "selective": {}}
    for split in SPLITS:
        summary["iou"][split] = iou_metrics(by[split])
    summary["iou"]["test"]["mean_iou_ci95"] = clustered_ci(
        test, lambda s: float(np.mean([r["iou"] for r in s]))
    )
    summary["iou"]["test"]["iou_ge_0.5_ci95"] = clustered_ci(
        test, lambda s: float(np.mean([r["iou"] >= 0.5 for r in s]))
    )
    correct_test = [r for r in test if r["correct"] and r["outcome"] == "answered"]
    summary["iou"]["test_correct_video_answered"] = (
        iou_metrics(correct_test) if correct_test else None
    )

    model, gate_info = fit_gate(by["train"])
    summary["gate_training"] = gate_info
    policies = {
        "joint_confidence": (confidence_scores(by["val"]), confidence_scores(test)),
        "learned_gate": (score_with(model, by["val"]), score_with(model, test)),
    }
    current = apply_threshold(test, np.ones(len(test)), 0.0)
    oracle = curve(test, np.array([1.0 if r["correct"] else 0.0 for r in test]))
    summary["selective"]["current_policy"] = {**current, "aurc": None}
    summary["selective"]["oracle_aurc"] = oracle["aurc"]
    curves = {}
    for name, (val_scores, test_scores) in policies.items():
        c = curve(test, test_scores)
        curves[name] = c
        entry = {"aurc": c["aurc"], "operating_points": []}
        for target in (float(t) for t in args.risk_targets.split(",")):
            threshold = threshold_for_risk(by["val"], val_scores, target)
            if threshold is None:
                entry["operating_points"].append({"max_val_risk": target, "threshold": None})
                continue
            point = apply_threshold(test, test_scores, threshold)
            idx = [i for i, r in enumerate(test)]
            point["wva_ci95"] = clustered_ci(
                [dict(r, _s=float(test_scores[i])) for i, r in zip(idx, test, strict=True)],
                lambda s, th=threshold: sum(
                    r["outcome"] == "answered" and r["_s"] >= th and not r["correct"] for r in s
                )
                / len(s),
            )
            entry["operating_points"].append(
                {"max_val_risk": target, "threshold": float(threshold), **point}
            )
        summary["selective"][name] = entry
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    with (out / "per_question.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "split",
                "sample_id",
                "outcome",
                "selected",
                "gold",
                "correct",
                "iou",
                *FEATURES,
            ],
        )
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r[k] for k in writer.fieldnames})

    pct = lambda v: f"{100 * v:.1f}"
    it = summary["iou"]["test"]
    lines = [
        "% Paste into Table 6 (tab:iou), end-to-end row:",
        f"End-to-end (current) & {pct(it['mean_iou'])} & {pct(it['iou_ge_0.3'])} & {pct(it['iou_ge_0.5'])}"
        f" & {pct(it['iou_ge_0.7'])} \\\\",
        "",
        "% Paste into Table 8 (tab:gate):",
    ]
    for name, label in (
        ("joint_confidence", "Joint confidence threshold"),
        ("learned_gate", "Learned gate (ours)"),
    ):
        points = [
            p
            for p in summary["selective"][name]["operating_points"]
            if p.get("threshold") is not None
        ]
        if points:
            p = points[0]
            lines.append(
                f"{label} & {pct(p['coverage'])} & {pct(p['wva'])} & "
                f"{summary['selective'][name]['aurc']:.3f} \\\\  % val max risk {p['max_val_risk']}"
            )
    lines.append(f"% Oracle AURC on test: {oracle['aurc']:.3f}")
    (out / "fill_tables.tex").write_text("\n".join(lines) + "\n")

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from development.evaluation.paper_figures import BLUE, CYAN, INK2, ORANGE, save, style

    style()
    fig, ax = plt.subplots(figsize=(3.4, 2.5))
    ax.plot(
        oracle["coverage"],
        oracle["wva"],
        color=INK2,
        linestyle=(0, (3, 2)),
        linewidth=1.0,
        label="Oracle",
    )
    for (name, label), color in zip(
        (("joint_confidence", "Joint confidence"), ("learned_gate", "Learned gate")),
        (CYAN, BLUE),
        strict=True,
    ):
        ax.plot(
            curves[name]["coverage"], curves[name]["wva"], color=color, linewidth=1.4, label=label
        )
    ax.plot(
        current["coverage"],
        current["wva"],
        "o",
        color=ORANGE,
        markersize=5,
        label="Current policy",
        zorder=3,
    )
    ax.set_xlabel("Coverage (share of questions answered)")
    ax.set_ylabel("Wrong-video answers (share of all)")
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, None)
    ax.legend(loc="upper left")
    save(fig, out, "risk_coverage")
    print(json.dumps({k: v for k, v in summary.items() if k != "gate_training"}, indent=2))
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
