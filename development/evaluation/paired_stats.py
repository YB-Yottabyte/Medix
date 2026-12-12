"""Paired comparison of two systems answered on the same questions: is B really better than A?

Both systems are scored per question as right (True) or wrong (False). We report
* the difference in accuracy (B - A),
* a 95% interval from a paired bootstrap that resamples whole videos (clusters), because questions
  about the same video are not independent,
* an exact two-sided McNemar p-value on the questions where the two systems disagree,
* a verdict: "better" / "worse" only when the interval excludes zero AND p < alpha, else "no clear difference".
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import comb

import numpy as np


@dataclass(frozen=True)
class PairedResult:
    n: int
    accuracy_a: float
    accuracy_b: float
    difference: float
    ci_low: float
    ci_high: float
    only_b_right: int
    only_a_right: int
    p_value: float
    verdict: str

    def as_dict(self) -> dict:
        return self.__dict__.copy()

    def line(self) -> str:
        return (
            f"{self.difference:+6.1%} [{self.ci_low:+.1%}, {self.ci_high:+.1%}]  "
            f"p={self.p_value:.3f}  ({self.only_b_right} gained, {self.only_a_right} lost)  {self.verdict}"
        )


def mcnemar_exact(only_b_right: int, only_a_right: int) -> float:
    """Two-sided exact McNemar test: binomial(n_disagree, 0.5) tail probability."""
    n = only_b_right + only_a_right
    if n == 0:
        return 1.0
    k = min(only_b_right, only_a_right)
    tail = sum(comb(n, i) for i in range(k + 1)) / 2**n
    return min(1.0, 2 * tail)


def cluster_bootstrap_diff(
    a, b, clusters=None, *, resamples: int = 5000, seed: int = 0
) -> tuple[float, float]:
    """95% percentile interval of mean(b) - mean(a), resampling clusters (default: each question)."""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    if clusters is None:
        clusters = range(len(a))
    groups = defaultdict(list)
    for i, c in enumerate(clusters):
        groups[c].append(i)
    members = list(groups.values())
    diff_sum = np.array([float((b[m] - a[m]).sum()) for m in members])
    sizes = np.array([len(m) for m in members], dtype=float)
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(members), size=(resamples, len(members)))
    stats = diff_sum[draws].sum(axis=1) / sizes[draws].sum(axis=1)
    low, high = np.percentile(stats, [2.5, 97.5])
    return float(low), float(high)


def compare(
    a, b, clusters=None, *, alpha: float = 0.05, resamples: int = 5000, seed: int = 0
) -> PairedResult:
    """Compare per-question correctness of baseline ``a`` with candidate ``b`` on the same questions."""
    a = [bool(x) for x in a]
    b = [bool(x) for x in b]
    if len(a) != len(b) or not a:
        raise ValueError("a and b must be non-empty and the same length")
    only_b = sum(y and not x for x, y in zip(a, b, strict=True))
    only_a = sum(x and not y for x, y in zip(a, b, strict=True))
    acc_a, acc_b = sum(a) / len(a), sum(b) / len(b)
    low, high = cluster_bootstrap_diff(a, b, clusters, resamples=resamples, seed=seed)
    p = mcnemar_exact(only_b, only_a)
    if p < alpha and low > 0:
        verdict = "better"
    elif p < alpha and high < 0:
        verdict = "worse"
    else:
        verdict = "no clear difference"
    return PairedResult(len(a), acc_a, acc_b, acc_b - acc_a, low, high, only_b, only_a, p, verdict)
