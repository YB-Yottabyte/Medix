"""Source gate with a finite-sample guarantee, and calibration of the selector's confidence (paper A27).

Confidence = the learned selector's top probability (train is out of fold). The gate answers iff
confidence >= tau. We pick tau on train with Learn-then-Test (Angelopoulos et al., 2021) and fixed-sequence
testing: thresholds are tested from strict to loose (train coverage 5%, 6%, ..., 100%); for each, the null
"wrong-video rate among answered > alpha" is rejected when the exact binomial p-value P(Bin(n, alpha) <= k)
is <= delta. tau is the loosest threshold reached before the first non-rejection. With probability >= 1-delta
over the calibration questions, the wrong-video rate among answered questions is <= alpha. Validation is
untouched and shows realized coverage and accuracy.

Calibration: ECE (10 equal-mass bins) of the top probability, raw and after isotonic recalibration fit on
train out of fold; reliability plot fig10_reliability.

    uv run --no-sync --with matplotlib --with scipy --with scikit-learn python -m development.evaluation.gate_guarantee \
        --selector development/evaluation/results/selector_v2 --out development/paper/chil2027/figures
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.stats import beta, binom

HAND_PICKED = 0.9909


def read(path: Path) -> tuple[np.ndarray, np.ndarray]:
    conf, right = [], []
    for line in path.open():
        r = json.loads(line)
        top = max(r["candidates"], key=lambda c: c["selector_prob"])
        conf.append(top["selector_prob"])
        right.append(r["selector_pick"] == r["gold_video_id"])
    return np.asarray(conf), np.asarray(right, dtype=float)


def clopper_pearson(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    a = (1 - level) / 2
    lo = beta.ppf(a, k, n - k + 1) if k > 0 else 0.0
    hi = beta.ppf(1 - a, k + 1, n - k) if k < n else 1.0
    return float(lo), float(hi)


def ltt_threshold(conf: np.ndarray, right: np.ndarray, alpha: float, delta: float) -> float | None:
    chosen = None
    for cov in np.arange(0.05, 1.0001, 0.01):
        tau = float(np.quantile(conf, 1 - cov))
        answered = conf >= tau
        n, k = int(answered.sum()), int((1 - right[answered]).sum())
        if binom.cdf(k, n, alpha) > delta:
            break
        chosen = tau
    return chosen


def at(conf: np.ndarray, right: np.ndarray, tau: float) -> dict:
    answered = conf >= tau
    n, k = int(answered.sum()), int(right[answered].sum())
    lo, hi = clopper_pearson(k, n)
    return {
        "answered": n,
        "coverage": round(100 * n / len(conf), 1),
        "accuracy": round(100 * k / max(n, 1), 1),
        "accuracy_ci95": [round(100 * lo, 1), round(100 * hi, 1)],
    }


def ece(conf: np.ndarray, right: np.ndarray, bins: int = 10) -> tuple[float, list]:
    order = np.argsort(conf)
    total, points = 0.0, []
    for chunk in np.array_split(order, bins):
        c, r = conf[chunk].mean(), right[chunk].mean()
        total += len(chunk) / len(conf) * abs(c - r)
        points.append((float(c), float(r), len(chunk)))
    return round(100 * total, 1), points


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--selector", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--delta", type=float, default=0.1)
    a = p.parse_args()
    tr_c, tr_r = read(a.selector / "train.top5.jsonl")
    va_c, va_r = read(a.selector / "val.top5.jsonl")

    out = {
        "delta": a.delta,
        "hand_picked": {
            "tau": HAND_PICKED,
            "train": at(tr_c, tr_r, HAND_PICKED),
            "val": at(va_c, va_r, HAND_PICKED),
        },
        "guaranteed": {},
    }
    for alpha in (0.10, 0.15, 0.20):
        tau = ltt_threshold(tr_c, tr_r, alpha, a.delta)
        out["guaranteed"][f"alpha={alpha:.2f}"] = (
            {"tau": tau, "train": at(tr_c, tr_r, tau), "val": at(va_c, va_r, tau)}
            if tau is not None
            else None
        )

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.isotonic import IsotonicRegression

    from development.evaluation.paper_figures import BLUE, GREY, INK, ORANGE, save, style

    iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(tr_c, tr_r)
    raw_tr, pts_tr = ece(tr_c, tr_r)
    raw_va, pts_va = ece(va_c, va_r, bins=5)
    iso_va, pts_iso = ece(iso.predict(va_c), va_r, bins=5)
    out["ece"] = {
        "train_raw": raw_tr,
        "val_raw_5bins": raw_va,
        "val_isotonic_5bins": iso_va,
        "mean_conf_train": round(100 * tr_c.mean(), 1),
        "acc_train": round(100 * tr_r.mean(), 1),
    }
    out["reliability"] = {"train_raw": pts_tr, "val_raw": pts_va, "val_isotonic": pts_iso}

    style()
    fig, ax = plt.subplots(figsize=(3.3, 2.6))
    ax.plot([0, 1], [0, 1], color=GREY, linewidth=0.7, linestyle="--", zorder=1)
    for pts, color, marker, label in (
        (pts_tr, ORANGE, "s", f"Train, raw (ECE {raw_tr})"),
        (pts_va, BLUE, "o", f"Val, raw (ECE {raw_va})"),
        (pts_iso, INK, "^", f"Val, isotonic (ECE {iso_va})"),
    ):
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        ax.plot(
            xs,
            ys,
            marker=marker,
            color=color,
            linewidth=1.2,
            markersize=4.5,
            markeredgecolor="white",
            markeredgewidth=0.6,
            label=label,
        )
    ax.set_xlabel("Selector confidence (top probability)")
    ax.set_ylabel("Share right (reference video)")
    ax.set_xlim(0, 1.02)
    ax.set_ylim(0, 1.02)
    ax.legend(loc="upper left", fontsize=6.5, frameon=False)
    fig.tight_layout()
    save(fig, a.out, "fig10_reliability")
    res = Path("development/evaluation/results/gate_guarantee")
    res.mkdir(parents=True, exist_ok=True)
    (res / "gate_guarantee.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "reliability"}, indent=1))


if __name__ == "__main__":
    main()
