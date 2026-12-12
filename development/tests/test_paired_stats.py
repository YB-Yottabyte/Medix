"""A model only counts as better when the paired evidence says so.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_paired_stats.py -q
"""

from __future__ import annotations

import pytest

from development.evaluation.paired_stats import cluster_bootstrap_diff, compare, mcnemar_exact


def test_mcnemar_exact_known_values():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(10, 0) == pytest.approx(2 * 0.5**10)
    assert mcnemar_exact(5, 5) == 1.0
    assert mcnemar_exact(3, 7) == mcnemar_exact(7, 3)


def test_identical_systems_show_no_difference():
    a = [True, False] * 50
    r = compare(a, a)
    assert r.difference == 0 and r.p_value == 1.0 and r.verdict == "no clear difference"


def test_clear_gain_is_better():
    a = [False] * 60 + [True] * 40
    b = [True] * 100
    r = compare(a, b)
    assert r.only_b_right == 60 and r.only_a_right == 0
    assert r.ci_low > 0 and r.verdict == "better"


def test_clear_loss_is_worse():
    r = compare([True] * 100, [False] * 40 + [True] * 60)
    assert r.ci_high < 0 and r.verdict == "worse"


def test_small_gain_on_few_questions_is_not_called_better():
    # 3 gained, 1 lost out of 30: higher accuracy, but not enough evidence.
    a = [False, False, False, True] + [True] * 26
    b = [True, True, True, False] + [True] * 26
    assert compare(a, b).verdict == "no clear difference"


def test_clustered_interval_is_wider_than_per_question():
    # The same video asked 10 times with identical outcomes: clustering must widen the interval.
    a = [False] * 50 + [True] * 50
    b = [True] * 30 + [False] * 20 + [True] * 50
    clusters = [i // 10 for i in range(100)]
    lo_q, hi_q = cluster_bootstrap_diff(a, b)
    lo_v, hi_v = cluster_bootstrap_diff(a, b, clusters)
    assert hi_v - lo_v > hi_q - lo_q


def test_bootstrap_is_reproducible():
    a = [True, False, True, False, True] * 10
    b = [True, True, True, False, False] * 10
    assert cluster_bootstrap_diff(a, b, seed=1) == cluster_bootstrap_diff(a, b, seed=1)


def test_mismatched_lengths_are_rejected():
    with pytest.raises(ValueError):
        compare([True], [True, False])
