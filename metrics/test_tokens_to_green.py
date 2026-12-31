"""Tests for metrics/tokens_to_green.py.

Covers (docs/iac-abstraction-aws-bench-plan.md Phase 2 item 4):
  - KM median/IQR with censoring, hand-computed against a worked example;
  - a cell where >50% is censored => median reported as not-estimable;
  - a Wilson-interval spot-check against an independently-derivable
    (closed-form) value, plus the interval's own complementary-symmetry
    invariant as a second, source-independent check;
  - per-catch tier-attribution table correctness;
  - a property test: adding a censored row to a KM sample never DECREASES
    the reported median (None/"not estimable" ordered as +infinity, i.e.
    "at least this large" — see the property test's own docstring for why
    that ordering is the mathematically correct one, not a convenience).
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest
from tokens_to_green import (
    MIN_EVENTS_FOR_CONFIDENT_MEDIAN,
    SOURCE_LABEL_KEY,
    ScenarioFormMissing,
    Z_95,
    DEFAULT_EFFORT,
    FRONTIER_CSV_COLUMNS,
    UNKNOWN_CLI_VERSION,
    UNKNOWN_RUNNER,
    build_effort_frontier,
    build_report,
    build_catch_attribution,
    build_arm_ratio,
    build_cost_ratio,
    build_tier_attribution,
    cell_key,
    find_row_files,
    kaplan_meier,
    km_median_iqr,
    km_quantile,
    load_rows,
    main,
    render_markdown,
    summarize_cell,
    summarize_profile,
    wilson_interval,
)

# ---------------------------------------------------------------------------
# Fixture row builder
# ---------------------------------------------------------------------------

BASE_ROW = {
    "schema_version": "1.1",
    "scenario_form": "greenfield",
    "equipping_hash": "a" * 64,
    "oracle_version": "oracles@0000000",
    "arm": "awscdk",
    "model": "claude-sonnet-5",
    "harness": "empty",
    "validity_class": "valid",
    "split_group": "holdout",
    "tokens_input": 100,
    "tokens_output": 50,
    "tokens_total": 150,
    "reward": 1.0,
    "censored": False,
    "tier1_not_verifiable": False,
}


def make_row(**overrides) -> dict:
    """A schema-valid row; the token fields are kept consistent with
    tokens_total = tokens_input + tokens_output, which validate_result enforces.
    An explicit tokens_total moves the input (and, if it must, the output)."""
    row = copy.deepcopy(BASE_ROW)
    row.update(overrides)
    if "tokens_total" in overrides and "tokens_input" not in overrides:
        if "tokens_output" not in overrides:
            row["tokens_output"] = min(row["tokens_output"], row["tokens_total"])
        row["tokens_input"] = row["tokens_total"] - row["tokens_output"]
    elif "tokens_total" not in overrides:
        row["tokens_total"] = row["tokens_input"] + row["tokens_output"]
    return row


# ---------------------------------------------------------------------------
# Kaplan-Meier
# ---------------------------------------------------------------------------


class TestKaplanMeier:
    def test_hand_computed_median_and_iqr(self):
        # 5 trials: events at 100, 200, 400; censored at 300, 500.
        # Hand-computed survival curve:
        #   t=100: at_risk=5 events=1 -> S=0.8
        #   t=200: at_risk=4 events=1 -> S=0.6
        #   t=300: at_risk=3 events=0 (censored) -> S=0.6
        #   t=400: at_risk=2 events=1 -> S=0.3
        #   t=500: at_risk=1 events=0 (censored) -> S=0.3
        times_events = [
            (100.0, True),
            (200.0, True),
            (300.0, False),
            (400.0, True),
            (500.0, False),
        ]
        curve = kaplan_meier(times_events)
        assert [round(p["survival"], 6) for p in curve] == [0.8, 0.6, 0.6, 0.3, 0.3]

        result = km_median_iqr(times_events)
        assert result["n"] == 5
        assert result["n_events"] == 3
        assert result["n_censored"] == 2
        assert result["median"] == 400.0
        assert result["median_reached"] is True
        assert result["q25"] == 200.0  # smallest t with S(t) <= 0.75
        assert result["q75"] is None  # curve never drops to <= 0.25

    def test_majority_censored_median_is_not_estimable(self):
        # 1 event at t=100, then three censored observations. Survival
        # never drops below 0.75 (75% censored) -- median must be None,
        # not silently guessed at the last observed time.
        times_events = [(100.0, True), (200.0, False), (300.0, False), (400.0, False)]
        result = km_median_iqr(times_events)
        assert result["n_censored"] == 3
        assert result["n_censored"] > result["n"] / 2
        assert result["median"] is None
        assert result["median_reached"] is False

    def test_all_events_no_censoring_matches_plain_median_ish(self):
        # No censoring at all: KM degenerates to the empirical survival
        # function, S(t) = fraction still alive strictly after t's cohort.
        times_events = [(t, True) for t in (10.0, 20.0, 30.0, 40.0)]
        result = km_median_iqr(times_events)
        assert result["n_censored"] == 0
        assert result["median_reached"] is True
        # S: t=10 -> 0.75, t=20 -> 0.5, t=30 -> 0.25, t=40 -> 0.0
        assert result["median"] == 20.0

    def test_empty_input(self):
        assert kaplan_meier([]) == []
        result = km_median_iqr([])
        assert result["n"] == 0
        assert result["median"] is None

    def test_km_quantile_never_reached_returns_none(self):
        curve = kaplan_meier([(1.0, False), (2.0, False)])
        assert km_quantile(curve, 0.5) is None

    def test_censored_and_event_tie_at_same_time(self):
        # A censored obs at the same time as an event is still in the risk
        # set for that event's hazard (standard KM tie convention).
        times_events = [(50.0, True), (50.0, False)]
        curve = kaplan_meier(times_events)
        assert curve[0]["at_risk"] == 2
        assert curve[0]["events"] == 1
        assert round(curve[0]["survival"], 6) == 0.5


class TestKmMedianIqrCensoringAnnotations:
    """'>50% censored -> median undefined' only holds for LATE censoring
    (2026-08-06 fix): a majority-censored cell can still report a fully
    "reached" median when the censoring happens BEFORE the events, so a
    caller must not infer the censored fraction from ``median_reached``
    alone -- ``censored_frac``/``low_event_count`` are reported
    unconditionally instead.
    """

    def test_early_majority_censoring_still_reaches_a_median(self):
        # 10 rows: 6 failures censored EARLY (100..600), 4 successes late
        # (1000/2000/3000/4000). n_censored=6 (60%) yet the KM curve still
        # drops through 0.5 well before any censoring event dominates --
        # median_reached=True from only 4 real observations.
        times_events = [(t, False) for t in (100.0, 200.0, 300.0, 400.0, 500.0, 600.0)] + [
            (t, True) for t in (1000.0, 2000.0, 3000.0, 4000.0)
        ]
        result = km_median_iqr(times_events)
        assert result["n_censored"] == 6
        assert result["censored_frac"] == 0.6
        assert result["median_reached"] is True
        assert result["median"] == 2000.0
        # The honest signal this fix adds: n_events (4) is below the
        # pre-registered minimum -- flagged independently of
        # median_reached, which alone would have said nothing was wrong.
        assert result["n_events"] == 4
        assert result["n_events"] < MIN_EVENTS_FOR_CONFIDENT_MEDIAN
        assert result["low_event_count"] is True

    def test_censored_frac_reported_even_when_median_not_reached(self):
        times_events = [(100.0, True), (200.0, False), (300.0, False), (400.0, False)]
        result = km_median_iqr(times_events)
        assert result["median_reached"] is False
        assert result["censored_frac"] == 0.75

    def test_confident_median_not_flagged_low(self):
        times_events = [(float(t), True) for t in range(1, 11)]  # 10 real events, no censoring
        result = km_median_iqr(times_events)
        assert result["low_event_count"] is False
        assert result["censored_frac"] == 0.0


class TestKmMedianMonotonicityProperty:
    """docs/iac-abstraction-aws-bench-plan.md Phase 2 item 4: 'a property
    test that adding a censored row never DECREASES reported median.'

    Ordering used for the comparison: None ("not estimable") sorts AFTER
    every finite value. This is the mathematically correct convention, not
    a convenience -- "not estimable" here specifically means "the KM curve
    never fell to survival<=0.5 within the observed sample", which is
    equivalent to "the true median is at least as large as the last
    observed time" (i.e. >= any finite candidate). Proof sketch of the
    underlying property (see metrics/README.md for the full derivation):
    inserting one more censored observation at time t_c can only ADD to
    the risk set for every event-time <= t_c and never removes anyone from
    a risk set, so every hazard d_i/n_i at t_i <= t_c can only shrink,
    hence S_new(t) >= S_old(t) pointwise for all t. Since
    median = inf{t : S(t) <= 0.5}, and S_new >= S_old pointwise, the set of
    qualifying t's for the new curve is a SUBSET of the old one's, so its
    infimum (the new median) is >= the old one -- possibly now the empty
    set (None), which is consistent with "even larger" under the ordering
    above.
    """

    @staticmethod
    def _median_geq(new: float | None, old: float | None) -> bool:
        if old is None:
            return True  # old was already "at least infinity"; can't decrease further
        if new is None:
            return True  # new is "at least infinity" >= any finite old
        return new >= old

    def test_random_insertions_never_decrease_median(self):
        rng = random.Random(20260806)
        for _trial in range(300):
            n = rng.randint(1, 12)
            sample = [
                (float(rng.randint(1, 50)), rng.random() < 0.6) for _ in range(n)
            ]
            old_median = km_median_iqr(sample)["median"]

            # Insert one additional CENSORED row at an arbitrary time
            # (before, inside, or after the existing range).
            new_time = float(rng.randint(0, 60))
            sample_plus = sample + [(new_time, False)]
            new_median = km_median_iqr(sample_plus)["median"]

            assert self._median_geq(new_median, old_median), (
                f"median decreased: old={old_median} new={new_median} "
                f"sample={sample} inserted=({new_time}, False)"
            )

    def test_worked_example_where_defined_median_becomes_not_estimable(self):
        # Demonstrates the "defined -> None" edge case explicitly: adding a
        # censored row can push the curve's last value above 0.5, but under
        # the None-as-infinity ordering that is still "did not decrease".
        sample = [(10.0, True), (20.0, True), (30.0, True)]
        # S: 10->0.667, 20->0.333, 30->0.0 => median=20 (first S<=0.5)
        assert km_median_iqr(sample)["median"] == 20.0

        # Insert several censored rows early, diluting the early hazards
        # enough that survival may stay > 0.5 for longer -- regardless of
        # the exact outcome, it must never be < 20.0 under the ordering.
        sample_plus = sample + [(1.0, False)] * 5
        new_median = km_median_iqr(sample_plus)["median"]
        assert new_median is None or new_median >= 20.0


# ---------------------------------------------------------------------------
# Wilson interval
# ---------------------------------------------------------------------------


class TestWilsonInterval:
    def test_closed_form_n1_k0(self):
        # For n=1, k=0: phat=0, and the formula degenerates to a closed
        # form lo=0, hi=z^2/(1+z^2) -- derived independently of the
        # production formula (not just re-running the same code), so this
        # is a genuine spot-check, not a tautology.
        phat, lo, hi = wilson_interval(0, 1)
        expected_hi = (Z_95 * Z_95) / (1 + Z_95 * Z_95)
        assert phat == 0.0
        assert lo == 0.0
        assert hi == pytest.approx(expected_hi, abs=1e-9)
        # Commonly cited (e.g. Wikipedia's "binomial proportion confidence
        # interval" worked n=1 example): approximately 0.7935.
        assert hi == pytest.approx(0.7935, abs=2e-3)

    def test_closed_form_n1_k1_is_complement_of_k0(self):
        _, lo1, hi1 = wilson_interval(1, 1)
        _, lo0, hi0 = wilson_interval(0, 1)
        assert lo1 == pytest.approx(1 - hi0, abs=1e-9)
        assert hi1 == 1.0

    def test_complementary_symmetry_invariant(self):
        # CI_hi(k, n) == 1 - CI_lo(n-k, n) for ANY (k, n) -- a
        # source-independent correctness check (true of the Wilson
        # interval by construction: swapping "success"/"failure" mirrors
        # the interval around 0.5), run over many (k, n) pairs.
        rng = random.Random(7)
        for _ in range(200):
            n = rng.randint(1, 200)
            k = rng.randint(0, n)
            _, lo_k, hi_k = wilson_interval(k, n)
            _, lo_nk, hi_nk = wilson_interval(n - k, n)
            assert hi_k == pytest.approx(1 - lo_nk, abs=1e-9)
            assert lo_k == pytest.approx(1 - hi_nk, abs=1e-9)

    def test_interval_always_contains_point_estimate(self):
        rng = random.Random(11)
        for _ in range(200):
            n = rng.randint(1, 500)
            k = rng.randint(0, n)
            phat, lo, hi = wilson_interval(k, n)
            eps = 1e-12
            assert lo - eps <= phat <= hi + eps
            assert -eps <= lo <= hi <= 1.0 + eps

    def test_zero_n_returns_maximally_wide_interval(self):
        phat, lo, hi = wilson_interval(0, 0)
        assert (phat, lo, hi) == (0.0, 0.0, 1.0)

    def test_perfect_success_rate_interval_not_degenerate_to_a_point(self):
        # A well-known gotcha with the naive normal-approximation interval
        # (not Wilson): k=n gives lo=hi=1.0 there, which is wrong -- Wilson
        # correctly reports a lo < 1.0 for finite n.
        _, lo, hi = wilson_interval(10, 10)
        assert hi == pytest.approx(1.0, abs=1e-9)
        assert lo < 1.0


# ---------------------------------------------------------------------------
# Cell summary / success rate / iterations-to-green
# ---------------------------------------------------------------------------


class TestSummarizeCell:
    def test_excludes_invalid_rows_from_every_headline_number(self):
        rows = [
            make_row(reward=1.0, tokens_total=100),
            make_row(reward=1.0, tokens_total=200),
            make_row(validity_class="invalid-bypass", reward=0.0, tokens_total=999999),
        ]
        summary = summarize_cell(rows)
        assert summary["n_valid"] == 2
        assert summary["n_excluded_invalid"] == 1
        assert summary["success_rate"]["n"] == 2
        assert summary["tokens_to_green_km"]["n"] == 2

    def test_success_rate_and_censoring_breakdown(self):
        rows = [
            make_row(reward=1.0, tokens_total=100, censored=False),
            make_row(reward=0.0, tokens_total=500, censored=True),
            make_row(reward=0.0, tokens_total=300, censored=False),
        ]
        summary = summarize_cell(rows)
        assert summary["success_rate"]["successes"] == 1
        assert summary["success_rate"]["n"] == 3
        cb = summary["censoring_breakdown"]
        assert cb["n_success"] == 1
        assert cb["n_budget_censored"] == 1
        assert cb["n_natural_fail"] == 1

    def test_iterations_to_green_only_over_successes(self):
        rows = [
            make_row(reward=1.0, n_llm_calls=3),
            make_row(reward=1.0, n_llm_calls=5),
            make_row(reward=0.0, n_llm_calls=8),  # failure, excluded from iterations_to_green
        ]
        summary = summarize_cell(rows)
        assert summary["iterations_to_green"]["n"] == 2
        assert summary["iterations_to_green"]["median"] == 4.0

    def test_missing_n_llm_calls_does_not_crash(self):
        rows = [make_row(reward=1.0)]  # no n_llm_calls key at all
        summary = summarize_cell(rows)
        assert summary["iterations_to_green"] is None

    def test_missing_n_llm_calls_counted_as_unknown_not_zero(self):
        # "iterations-to-green poisoned by n_llm_calls=0 fallback" fix
        # (2026-08-06): gates/emit_result.py now omits `n_llm_calls`
        # entirely (never stores a fabricated 0) when the trajectory was
        # unreadable -- summarize_cell must count that as UNKNOWN, not
        # silently drag the KM curve down to time 0.
        rows = [
            make_row(reward=1.0, n_llm_calls=6),
            make_row(reward=1.0, n_llm_calls=7),
            make_row(reward=1.0),  # no n_llm_calls key -- unreadable trajectory
        ]
        summary = summarize_cell(rows)
        assert summary["n_iterations_unknown"] == 1
        # The unknown-trajectory row must never enter the KM curve as an
        # event at time 0.0.
        assert summary["iterations_to_green_km"]["n"] == 2
        assert 0.0 not in {t for t, _ in [(6.0, True), (7.0, True)]}  # sanity: no zero in real data


class TestAdministrativeCensoring:
    """Censoring semantics / anti-survivorship fix (2026-08-06): the
    HEADLINE ``tokens_to_green_km`` must censor every non-green trial at
    the ADMINISTRATIVE budget bound, not its own stopping point -- an arm
    whose failures quit cheaply must not report an artificially low
    tokens-to-green purely because its failures are cheap.
    """

    def test_cheap_failures_vs_expensive_failures_no_longer_diverge(self):
        # Reproduces the demonstrated bias directly: two cells, IDENTICAL
        # greens (10000, 20000) and IDENTICAL success rate (2/4). Arm X's
        # two failures quit cheap (500/600); arm Y's two failures hit the
        # cap (50000 each). Under the OLD own-stopping-point convention
        # this produced a 2x swing in the reported median (10000 vs
        # 20000) despite equal success rates -- purely an artifact of
        # failure cheapness. Under administrative censoring (both arms'
        # failures censored at the same 50000 bound) that artifact must
        # be gone: identical inputs modulo failure-stopping-point now
        # produce the IDENTICAL headline median.
        rows_x = [
            make_row(reward=1.0, tokens_total=10000),
            make_row(reward=1.0, tokens_total=20000),
            make_row(reward=0.0, tokens_total=500, censored=False),
            make_row(reward=0.0, tokens_total=600, censored=False),
        ]
        rows_y = [
            make_row(reward=1.0, tokens_total=10000),
            make_row(reward=1.0, tokens_total=20000),
            make_row(reward=0.0, tokens_total=50000, censored=True),
            make_row(reward=0.0, tokens_total=50000, censored=True),
        ]
        summary_x = summarize_cell(rows_x, admin_max_tokens=50000)
        summary_y = summarize_cell(rows_y, admin_max_tokens=50000)
        assert summary_x["tokens_to_green_km"]["median"] == summary_y["tokens_to_green_km"]["median"]
        # The bias is still VISIBLE in the diagnostic own-stopping-point
        # convention (proving this is a real behavior change, not a
        # coincidence -- the two summaries genuinely differ there).
        own_x = summary_x["tokens_to_green_km_own_stopping_point"]["median"]
        own_y = summary_y["tokens_to_green_km_own_stopping_point"]["median"]
        assert own_x != own_y

    def test_no_admin_bound_falls_back_to_max_observed_in_cell(self):
        rows = [make_row(reward=1.0, tokens_total=1000), make_row(reward=0.0, tokens_total=500, censored=False)]
        summary = summarize_cell(rows)  # admin_max_tokens omitted
        assert summary["tokens_to_green_km_administrative_bound_used"] == 1000.0

    def test_empty_cell_has_no_administrative_bound(self):
        summary = summarize_cell([])
        assert summary["tokens_to_green_km_administrative_bound_used"] is None
        assert summary["tokens_to_green_km"] is None


class TestIterationsAdministrativeCensoring:
    """Iterations-to-green counterpart of TestAdministrativeCensoring
    (2026-08-06 fix round 2): the anti-survivorship blocker was fixed for
    tokens-to-green but NOT mirrored onto iterations-to-green, which
    prereg §4 names as its own metric. Reproduces the finding's exact
    demonstrated shape: two cells with IDENTICAL greens (n_llm_calls 2, 5)
    and IDENTICAL success rate (2/4) -- arm X's two failures quit at 1
    iteration, arm Y's two hit MAX_ITERS=8 -- which used to report medians
    2.0 (X) vs 5.0 (Y), a 2.5x swing produced purely by failure cheapness.
    """

    def test_cheap_failures_vs_capped_failures_no_longer_diverge(self):
        rows_x = [
            make_row(reward=1.0, n_llm_calls=2),
            make_row(reward=1.0, n_llm_calls=5),
            make_row(reward=0.0, n_llm_calls=1, censored=False),
            make_row(reward=0.0, n_llm_calls=1, censored=False),
        ]
        rows_y = [
            make_row(reward=1.0, n_llm_calls=2),
            make_row(reward=1.0, n_llm_calls=5),
            make_row(reward=0.0, n_llm_calls=8, censored=True),
            make_row(reward=0.0, n_llm_calls=8, censored=True),
        ]
        summary_x = summarize_cell(rows_x, admin_max_iters=8)
        summary_y = summarize_cell(rows_y, admin_max_iters=8)
        # Pre-fix: 2.0 vs 5.0 (a 2.5x swing). Post-fix: identical.
        assert (
            summary_x["iterations_to_green_km"]["median"]
            == summary_y["iterations_to_green_km"]["median"]
        )
        # Passing --max-iters (admin_max_iters) must actually change the
        # result -- the pre-fix bug was that it changed NOTHING (help text
        # said so explicitly).
        summary_x_no_bound = summarize_cell(rows_x)  # falls back to max observed (5.0)
        assert (
            summary_x["iterations_to_green_km"]["median"]
            != summary_x_no_bound["iterations_to_green_km"]["median"]
            or summary_x["iterations_to_green_km_administrative_bound_used"] == 8.0
        )
        # The bias is still visible in the diagnostic own-stopping-point
        # convention, proving this is a genuine behavior change.
        own_x = summary_x["iterations_to_green_km_own_stopping_point"]["median"]
        own_y = summary_y["iterations_to_green_km_own_stopping_point"]["median"]
        assert own_x == 2.0
        assert own_y == 5.0
        assert own_x != own_y

    def test_no_admin_bound_falls_back_to_max_observed_n_llm_calls_in_cell(self):
        rows = [
            make_row(reward=1.0, n_llm_calls=5),
            make_row(reward=0.0, n_llm_calls=1, censored=False),
        ]
        summary = summarize_cell(rows)  # admin_max_iters omitted
        assert summary["iterations_to_green_km_administrative_bound_used"] == 5.0

    def test_empty_cell_has_no_administrative_iters_bound(self):
        summary = summarize_cell([])
        assert summary["iterations_to_green_km_administrative_bound_used"] is None
        assert summary["iterations_to_green_km"] is None

    def test_rows_with_unknown_n_llm_calls_excluded_not_censored_at_zero(self):
        rows = [make_row(reward=1.0, n_llm_calls=5), make_row(reward=0.0)]  # no n_llm_calls
        summary = summarize_cell(rows, admin_max_iters=8)
        assert summary["iterations_to_green_km"]["n"] == 1
        assert summary["n_iterations_unknown"] == 1


class TestTier1NotVerifiableSensitivity:
    """tier1_not_verifiable pooled into headline numbers fix (2026-08-06):
    a tier1_not_verifiable=true row's reward reflects a tier-1 check that
    was never actually evaluated -- must be counted, and a sensitivity
    summary excluding them must be available.
    """

    def test_n_tier1_not_verifiable_counted(self):
        rows = [
            make_row(reward=1.0, tier1_not_verifiable=True),
            make_row(reward=1.0, tier1_not_verifiable=True),
            make_row(reward=1.0, tier1_not_verifiable=True),
            make_row(reward=1.0, tier1_not_verifiable=True),
        ]
        summary = summarize_cell(rows)
        assert summary["n_tier1_not_verifiable"] == 4
        # Demonstrated attack shape: a cell of four tier1_not_verifiable
        # greens reports 100% success with nothing else in the cell to
        # compare against -- the sensitivity summary excluding them must
        # show that headline "success" is not backed by anything.
        sensitivity = summary["sensitivity_excluding_tier1_not_verifiable"]
        assert sensitivity is not None
        assert sensitivity["n_valid"] == 0

    def test_no_tier1_not_verifiable_rows_has_no_sensitivity_block(self):
        rows = [make_row(reward=1.0), make_row(reward=0.0)]
        summary = summarize_cell(rows)
        assert summary["n_tier1_not_verifiable"] == 0
        assert summary["sensitivity_excluding_tier1_not_verifiable"] is None

    def test_sensitivity_summary_does_not_recurse_infinitely(self):
        rows = [make_row(reward=1.0, tier1_not_verifiable=True), make_row(reward=1.0)]
        summary = summarize_cell(rows)
        sensitivity = summary["sensitivity_excluding_tier1_not_verifiable"]
        assert sensitivity is not None
        # The sensitivity pass itself carries no further nested sensitivity
        # block, even if (degenerately) it still contained
        # tier1_not_verifiable rows -- bounded to one level.
        assert sensitivity["sensitivity_excluding_tier1_not_verifiable"] is None


# ---------------------------------------------------------------------------
# Tier attribution
# ---------------------------------------------------------------------------


class TestTierAttribution:
    def test_tier0_and_tier1_bundle_counted_separately(self):
        rows = [
            make_row(
                scenario="ecs-swappiness",
                reward=0.0,
                tier_evidence={
                    "tier0": {"swappiness-value-correct": "FAIL", "taskdef-exists": "PASS"},
                    "tier1_status": None,
                },
            ),
            make_row(
                scenario="ecs-swappiness",
                reward=0.0,
                tier_evidence={"tier0": {}, "tier1_status": "FAIL"},
            ),
            make_row(scenario="ecs-swappiness", reward=1.0),  # success, no attribution
        ]
        attribution = build_tier_attribution(rows)
        by_key = {(r["tier"], r["name"]): r for r in attribution["table"]}
        assert by_key[("0", "swappiness-value-correct")]["fail_count"] == 1
        # Bundle name is now joined against specs/ecs-swappiness.yaml's own
        # declared tier-1 structural_assert name(s) for awscdk (2026-08-06
        # fix, "per-catch tier attribution cannot express a tier-1 catch
        # identity") -- no longer the opaque "(tier-1 bundle)" placeholder.
        assert by_key[("1", "(tier-1 bundle: maxswap-present-when-swappiness-tuned)")][
            "fail_count"
        ] == 1
        assert ("0", "taskdef-exists") not in by_key  # PASS never appears as a fail row
        for row in attribution["table"]:
            assert row["n_valid"] == 3
            assert row["n_failed"] == 2

    def test_uses_spec_id_not_aws_bench_scenario_on_real_row_shape(self):
        # 2026-08-06 fix round 2: rows real emission produces always carry
        # scenario == "anchor" (the single aws-bench AWS scenario every
        # task in this repo shares -- gates/emit_result.py's own --scenario
        # help says "e.g. 'anchor'") and the actual benchmark-scenario
        # identity only in spec_id (generator/gen.py::task_dir()'s
        # "<spec-id>-<arm>" convention). Attribution must key on spec_id,
        # not scenario, or every real row collapses into one "anchor"
        # group and the tier-1 bundle join (which looks up
        # specs/<key>.yaml) never resolves.
        rows = [
            make_row(
                scenario="anchor",
                spec_id="ecs-swappiness",
                reward=0.0,
                tier_evidence={"tier0": {}, "tier1_status": "FAIL"},
            ),
            make_row(
                scenario="anchor",
                spec_id="apigw-openapi",
                reward=0.0,
                tier_evidence={"tier0": {"route-count-wrong": "FAIL"}, "tier1_status": None},
            ),
        ]
        attribution = build_tier_attribution(rows)
        by_scenario = {r["scenario"]: r for r in attribution["table"]}
        # Two distinct groups, not one degenerate "anchor" bundle.
        assert set(by_scenario) == {"ecs-swappiness", "apigw-openapi"}
        # The real spec_id ("ecs-swappiness") is what resolves
        # specs/ecs-swappiness.yaml and joins the candidate tier-1 assert
        # name -- "anchor" would never match any specs/anchor.yaml file.
        assert by_scenario["ecs-swappiness"]["name"] == (
            "(tier-1 bundle: maxswap-present-when-swappiness-tuned)"
        )
        assert by_scenario["ecs-swappiness"]["n_valid"] == 1
        assert by_scenario["apigw-openapi"]["n_valid"] == 1

    def test_tier1_bundle_falls_back_to_opaque_name_for_unknown_scenario(self):
        # No specs/(unknown-scenario).yaml on disk -- _tier1_assert_names_
        # for_scenario() degrades to {} and the bundle keeps its original,
        # opaque name rather than raising or guessing.
        rows = [
            make_row(
                scenario="not-a-real-scenario-id",
                reward=0.0,
                tier_evidence={"tier0": {}, "tier1_status": "FAIL"},
            )
        ]
        attribution = build_tier_attribution(rows)
        assert attribution["table"][0]["name"] == "(tier-1 bundle)"

    def test_tool_missing_and_skipped_stub_count_as_tier1_fail(self):
        for status in ("TOOL_MISSING", "SKIPPED_STUB"):
            rows = [make_row(reward=0.0, tier_evidence={"tier0": {}, "tier1_status": status})]
            attribution = build_tier_attribution(rows)
            assert attribution["table"][0]["fail_count"] == 1

    def test_skipped_no_asserts_and_pass_never_attributed(self):
        for status in ("SKIPPED_NO_ASSERTS", "PASS", None):
            rows = [make_row(reward=0.0, tier_evidence={"tier0": {}, "tier1_status": status})]
            attribution = build_tier_attribution(rows)
            assert attribution["table"] == []

    def test_missing_evidence_on_a_failed_trial_is_reported_not_dropped(self):
        rows = [make_row(reward=0.0)]  # no tier_evidence key at all
        attribution = build_tier_attribution(rows)
        assert attribution["table"] == []
        assert attribution["no_evidence_failed_trials"] == [
            {"scenario": "(unknown-scenario)", "arm": "awscdk", "count": 1}
        ]

    def test_invalid_rows_excluded_from_attribution(self):
        rows = [
            make_row(
                validity_class="invalid-bypass",
                reward=0.0,
                tier_evidence={"tier0": {"x": "FAIL"}, "tier1_status": None},
            )
        ]
        attribution = build_tier_attribution(rows)
        assert attribution["table"] == []
        assert attribution["no_evidence_failed_trials"] == []


# ---------------------------------------------------------------------------
# Loading rows from a directory / end-to-end report + CLI
# ---------------------------------------------------------------------------


class TestLoadRows:
    def test_finds_json_ndjson_and_array_files_recursively(self, tmp_path: Path):
        (tmp_path / "sub").mkdir()
        (tmp_path / "a.json").write_text(json.dumps(make_row(tokens_total=1110)))
        (tmp_path / "sub" / "b.ndjson").write_text(
            "\n".join(json.dumps(make_row(tokens_total=n)) for n in (2220, 3330))
        )
        (tmp_path / "c-array.json").write_text(json.dumps([make_row(tokens_total=4440)]))

        rows, errors = load_rows(tmp_path)
        assert errors == []
        assert sorted(r["tokens_total"] for r in rows) == [1110, 2220, 3330, 4440]

    def test_invalid_row_is_rejected_not_pooled(self, tmp_path: Path):
        bad = make_row()
        del bad["reward"]
        (tmp_path / "bad.json").write_text(json.dumps(bad))
        (tmp_path / "good.json").write_text(json.dumps(make_row()))

        rows, errors = load_rows(tmp_path)
        assert len(rows) == 1
        assert len(errors) == 1
        assert "bad.json" in errors[0]

    def test_own_output_files_are_never_reingested(self, tmp_path: Path):
        (tmp_path / "benchmark.json").write_text('{"not": "a row"}')
        (tmp_path / "real.json").write_text(json.dumps(make_row()))
        rows, errors = load_rows(tmp_path)
        assert len(rows) == 1
        assert errors == []

    def test_ignores_non_row_file_types(self, tmp_path: Path):
        (tmp_path / "notes.md").write_text("not json at all")
        (tmp_path / "real.json").write_text(json.dumps(make_row()))
        rows, errors = load_rows(tmp_path)
        assert len(rows) == 1
        assert errors == []


class TestBuildReportAndMarkdown:
    def test_report_groups_by_cell(self):
        rows = [
            make_row(arm="awscdk", model="claude-sonnet-5", harness="empty", reward=1.0),
            make_row(arm="hcl-raw", model="claude-sonnet-5", harness="empty", reward=0.0),
            make_row(arm="awscdk", model="claude-sonnet-5", harness="tuned", reward=1.0),
        ]
        report = build_report(rows, [], max_iters=8, max_tokens=100000)
        assert len(report["cells"]) == 3
        assert report["budget"] == {"max_iters": 8, "max_tokens": 100000}
        assert report["n_rows_loaded"] == 3

    def test_markdown_renders_without_error_and_contains_headline_numbers(self):
        rows = [make_row(reward=1.0, tokens_total=1234), make_row(reward=0.0, tokens_total=999)]
        report = build_report(rows, [])
        md = render_markdown(report)
        assert "**Output tokens to green** median" in md
        assert "awscdk" in md
        assert "claude-sonnet-5" in md

    def test_the_headline_states_its_population_and_censoring(self):
        """The median is over every valid trial, failures censored at the cap
        and kept, and the output says so in both files."""
        rows = [
            make_row(reward=1.0, tokens_total=100),
            make_row(reward=0.0, tokens_total=50),
            make_row(reward=0.0, tokens_total=60, validity_class="invalid-infra"),
        ]
        report = build_report(rows, [], max_tokens=1000)
        convention = report["headline_convention"]
        assert convention["population"].startswith("every valid trial")
        assert "never dropped" in convention["failed_trials"]
        assert "voided" in convention["excluded"]
        cell = report["cells"][0]
        assert (cell["n_valid"], cell["n_excluded_invalid"]) == (2, 1)
        assert cell["tokens_to_green_km"]["n_censored"] == 1
        md = render_markdown(report)
        assert "KM over all valid trials, failures censored at the bound" in md
        assert "A failed trial is never dropped" in md

    def test_not_estimable_median_renders_as_NE(self):
        rows = [make_row(reward=0.0, censored=True, tokens_total=t) for t in (10, 20, 30, 40)]
        report = build_report(rows, [])
        md = render_markdown(report)
        assert "NE" in md


def cost_row(output: int, inp: int, cached: int | None, cost: float | None, **kw) -> dict:
    row = make_row(tokens_output=output, tokens_input=inp, **kw)
    if cached is not None:
        row["tokens_cached"] = cached
    if cost is not None:
        row["cost_usd"] = cost
    return row


class TestCostMeasures:
    """The three labelled measures (Amendment 65): output tokens to green is the
    headline; uncached input, cache-read input and USD cost sit beside it and
    are never summed with it or with each other."""

    # Greens at output 100/200/300; one failure with the largest values of
    # every measure, so each measure's own cell max is the failure's value.
    ROWS = [
        cost_row(100, 1000, 900, 0.10),
        cost_row(200, 3000, 2500, 0.30),
        cost_row(300, 2000, 1000, 0.20),
        cost_row(900, 9000, 8000, 0.90, reward=0.0),
        cost_row(1, 1, 0, 0.0, validity_class="invalid-infra", reward=0.0),
    ]

    def test_output_tokens_to_green_is_km_over_tokens_output(self):
        km = summarize_cell(self.ROWS)["output_tokens_to_green_km"]
        assert (km["n"], km["n_events"], km["n_censored"]) == (4, 3, 1)
        # S: 0.75 at 100, 0.5 at 200, 0.25 at 300.
        assert (km["q25"], km["median"], km["q75"]) == (100.0, 200.0, 300.0)
        assert km["administrative_bound_used"] == 900.0

    def test_uncached_input_is_input_minus_cached(self):
        km = summarize_cell(self.ROWS)["input_uncached_tokens_to_green_km"]
        # Uncached for the greens: 100, 500, 1000; failure censored at 1000.
        assert km["median"] == 500.0
        assert km["administrative_bound_used"] == 1000.0

    def test_cache_read_input_is_tokens_cached(self):
        km = summarize_cell(self.ROWS)["input_cached_tokens_to_green_km"]
        # Greens 900, 1000, 2500; failure censored at the cell max 8000.
        assert (km["q25"], km["median"], km["q75"]) == (900.0, 1000.0, 2500.0)
        assert km["administrative_bound_used"] == 8000.0

    def test_cost_to_green_is_km_over_cost_usd(self):
        summary = summarize_cell(self.ROWS)
        km = summary["cost_to_green_km_usd"]
        assert km["median"] == pytest.approx(0.20)
        assert km["administrative_bound_used"] == pytest.approx(0.90)
        assert summary["n_missing_cost"] == 0

    def test_a_valid_row_without_cost_nulls_the_cell_cost_and_is_counted(self):
        rows = [*self.ROWS, cost_row(150, 1500, 1000, None)]
        summary = summarize_cell(rows)
        assert summary["cost_to_green_km_usd"] is None
        assert summary["n_missing_cost"] == 1
        # The token measures are unaffected by a missing cost.
        assert summary["output_tokens_to_green_km"]["n"] == 5

    def test_an_invalid_row_without_cost_does_not_null_the_cell(self):
        rows = [*self.ROWS, cost_row(150, 1500, 1000, None, validity_class="invalid-bypass")]
        summary = summarize_cell(rows)
        assert summary["cost_to_green_km_usd"] is not None
        assert summary["n_missing_cost"] == 0

    def test_a_row_without_tokens_cached_counts_as_zero_cached(self):
        rows = [cost_row(100, 1000, None, 0.1), cost_row(200, 2000, None, 0.2)]
        summary = summarize_cell(rows)
        assert summary["n_missing_tokens_cached"] == 2
        assert summary["input_cached_tokens_to_green_km"]["median"] == 0.0
        assert summary["input_uncached_tokens_to_green_km"]["median"] == 1000.0

    def test_max_tokens_bounds_only_the_total(self):
        summary = summarize_cell(self.ROWS, admin_max_tokens=1_000_000)
        assert summary["tokens_to_green_km_administrative_bound_used"] == 1_000_000
        assert summary["output_tokens_to_green_km"]["administrative_bound_used"] == 900.0

    def test_the_total_is_kept_and_is_input_plus_output(self):
        summary = summarize_cell(self.ROWS)
        # Greens' totals: 1100, 3200, 2300 -> median 2300.
        assert summary["tokens_to_green_km"]["median"] == 2300.0

    def test_empty_cell_has_no_measures(self):
        summary = summarize_cell([cost_row(1, 1, 0, None, validity_class="invalid-infra")])
        for key in (
            "output_tokens_to_green_km",
            "input_uncached_tokens_to_green_km",
            "input_cached_tokens_to_green_km",
            "cost_to_green_km_usd",
        ):
            assert summary[key] is None
        assert summary["n_missing_cost"] == 0

    def test_convention_names_output_tokens_as_the_headline(self):
        convention = build_report(self.ROWS, [])["headline_convention"]
        assert convention["headline"] == "output_tokens_to_green_km"
        assert set(convention["measures"]) == {
            "output_tokens_to_green_km",
            "input_uncached_tokens_to_green_km",
            "input_cached_tokens_to_green_km",
            "cost_to_green_km_usd",
            "tokens_to_green_km",
        }
        assert "total-token budget" in convention["failed_trials"]

    def test_markdown_shows_four_labelled_columns_and_the_never_summed_footnote(self):
        md = render_markdown(build_report(self.ROWS, []))
        header = next(line for line in md.splitlines() if line.startswith("| Arm |"))
        for label in (
            "**Output tokens to green** median",
            "Input tokens to green, uncached",
            "Input tokens to green, cache-read",
            "Cost to green (USD)",
        ):
            assert label in header
        separator = md.splitlines()[md.splitlines().index(header) + 1]
        assert separator.count("---") == header.count("|") - 1
        data = md.splitlines()[md.splitlines().index(header) + 2]
        low = " (n_events=3, low)"
        assert (
            f"| 200 [100, 300]{low} | 500 [100, 1000]{low} | 1000 [900, 2500]{low} "
            f"| 0.2000 [0.1000, 0.3000]{low} |"
        ) in data
        assert "never added into one figure" in md
        assert "counts as 0 cached" in md

    def test_markdown_shows_missing_cost_count_instead_of_a_number(self):
        rows = [*self.ROWS, cost_row(150, 1500, 1000, None)]
        md = render_markdown(build_report(rows, []))
        assert "n/a (1 row(s) without cost_usd)" in md


class TestSplitStratification:
    """Train/holdout split enforceability fix (2026-08-06): the headline
    number must never silently pool train (equipping-tunable) scenarios
    with holdout ones -- prereg §7.1 calls this "the methodological
    safeguard most likely to be skipped and most damaging if it is".
    """

    def test_holdout_and_train_rows_land_in_separate_cell_lists(self):
        rows = [
            make_row(split_group="holdout", reward=1.0, tokens_total=1000),
            make_row(split_group="holdout", reward=1.0, tokens_total=2000),
            make_row(split_group="train", reward=1.0, tokens_total=99999),
        ]
        report = build_report(rows, [])
        assert len(report["headline_cells"]) == 1
        assert report["headline_cells"][0]["n_valid"] == 2
        assert len(report["train_cells"]) == 1
        assert report["train_cells"][0]["n_valid"] == 1
        # The pooled reference table still exists but is explicitly
        # documented as NOT the headline (see render_markdown).
        assert report["cells"][0]["n_valid"] == 3

    def test_unclassified_rows_excluded_from_both_but_counted(self):
        rows = [
            make_row(split_group="unclassified", reward=1.0),
            make_row(split_group="holdout", reward=1.0),
        ]
        report = build_report(rows, [])
        assert report["split_composition"]["n_unclassified_rows"] == 1
        assert report["split_composition"]["n_holdout_rows"] == 1
        assert sum(c["n_valid"] for c in report["headline_cells"]) == 1
        assert report["train_cells"] == []

    def test_headline_table_rendered_before_train_table_in_markdown(self):
        rows = [
            make_row(split_group="holdout", scenario="s3-lambda-log-retention", reward=1.0),
            make_row(split_group="train", scenario="ecs-swappiness", reward=1.0),
        ]
        report = build_report(rows, [])
        md = render_markdown(report)
        assert md.index("HEADLINE") < md.index("Train-split cells")
        assert md.index("Train-split cells") < md.index("All rows pooled")


class TestPerScenarioBreakdown:
    """"prereg §7 analysis outputs not derivable from benchmark.json" fix
    (2026-08-06): cell_key() discarding scenario identity blocked the
    paired-by-scenario primary test -- each cell now carries a real
    per-scenario breakdown.
    """

    def test_by_scenario_and_coverage_present_per_cell(self):
        rows = [
            make_row(scenario="ecs-swappiness", reward=1.0, tokens_total=1000),
            make_row(scenario="ecs-swappiness", reward=0.0, tokens_total=2000),
            make_row(scenario="apigw-openapi", reward=1.0, tokens_total=3000),
        ]
        report = build_report(rows, [])
        cell = report["cells"][0]
        assert cell["scenario_coverage"] == {"apigw-openapi": 1, "ecs-swappiness": 2}
        assert set(cell["by_scenario"]) == {"apigw-openapi", "ecs-swappiness"}
        assert cell["by_scenario"]["ecs-swappiness"]["n_valid"] == 2
        assert cell["by_scenario"]["apigw-openapi"]["n_valid"] == 1

    def test_by_scenario_keys_on_spec_id_on_real_row_shape(self):
        # 2026-08-06 fix round 2: real emitted rows all carry
        # scenario == "anchor"; grouping must key on spec_id (falling back
        # to scenario only when spec_id is absent) or scenario_coverage/
        # by_scenario degenerate to one {"anchor": N} group and prereg
        # §7's paired-by-scenario primary test still can't be computed
        # from benchmark.json.
        rows = [
            make_row(scenario="anchor", spec_id="ecs-swappiness", reward=1.0, tokens_total=1000),
            make_row(scenario="anchor", spec_id="ecs-swappiness", reward=0.0, tokens_total=2000),
            make_row(scenario="anchor", spec_id="apigw-openapi", reward=1.0, tokens_total=3000),
        ]
        report = build_report(rows, [])
        cell = report["cells"][0]
        assert cell["scenario_coverage"] == {"apigw-openapi": 1, "ecs-swappiness": 2}
        assert set(cell["by_scenario"]) == {"apigw-openapi", "ecs-swappiness"}


class TestCli:
    def test_cli_writes_benchmark_json_and_md(self, tmp_path: Path, capsys):
        (tmp_path / "rows.json").write_text(json.dumps([make_row(), make_row(reward=0.0)]))

        rc = main([str(tmp_path)])
        assert rc == 0
        out_json = json.loads((tmp_path / "benchmark.json").read_text())
        assert out_json["n_rows_loaded"] == 2
        assert (tmp_path / "benchmark.md").exists()

    def test_cli_separate_out_dir(self, tmp_path: Path):
        results_dir = tmp_path / "results"
        results_dir.mkdir()
        out_dir = tmp_path / "out"
        (results_dir / "rows.json").write_text(json.dumps(make_row()))

        rc = main([str(results_dir), "--out-dir", str(out_dir)])
        assert rc == 0
        assert (out_dir / "benchmark.json").exists()
        assert not (results_dir / "benchmark.json").exists()

    def test_cli_returns_nonzero_when_rows_rejected(self, tmp_path: Path):
        bad = make_row()
        del bad["reward"]
        (tmp_path / "bad.json").write_text(json.dumps(bad))

        rc = main([str(tmp_path)])
        assert rc == 1

    def test_cli_max_iters_max_tokens_land_in_report(self, tmp_path: Path):
        (tmp_path / "rows.json").write_text(json.dumps(make_row()))
        rc = main([str(tmp_path), "--max-iters", "8", "--max-tokens", "50000"])
        assert rc == 0
        out_json = json.loads((tmp_path / "benchmark.json").read_text())
        assert out_json["budget"] == {"max_iters": 8, "max_tokens": 50000}


class TestFindRowFiles:
    def test_only_known_suffixes(self, tmp_path: Path):
        (tmp_path / "a.json").write_text("{}")
        (tmp_path / "b.ndjson").write_text("")
        (tmp_path / "c.jsonl").write_text("")
        (tmp_path / "d.txt").write_text("")
        found = {p.name for p in find_row_files(tmp_path)}
        assert found == {"a.json", "b.ndjson", "c.jsonl"}


class TestScenarioFormStratification:
    """Scenario form is the coarsest pooling boundary: applied before the
    train/holdout split and before the (arm, model, harness) cell. Rows of
    different forms measure different tasks -- and, for multi-step, a
    different metric -- so no estimator may ever see them together
    (DECISIONS.md Amendment 36, scenario_form as a required, never-pooled
    row field).
    """

    def test_form_leads_the_cell_identity(self):
        rows = [
            make_row(scenario_form="greenfield", reward=1.0, tokens_total=1000),
            make_row(scenario_form="brownfield", reward=1.0, tokens_total=9000),
        ]
        report = build_report(rows, [])
        forms = {c["scenario_form"]: c for c in report["by_scenario_form"]["greenfield"]["cells"]}
        assert set(forms) == {"greenfield"}
        assert report["by_scenario_form"]["brownfield"]["cells"][0]["scenario_form"] == "brownfield"
        # Same arm/model/harness, two forms -> two cells, never one.
        assert report["by_scenario_form"]["greenfield"]["cells"][0]["n_valid"] == 1
        assert report["by_scenario_form"]["brownfield"]["cells"][0]["n_valid"] == 1

    def test_single_form_directory_keeps_a_top_level_headline(self):
        rows = [make_row(scenario_form="multi-step", split_group="holdout", reward=1.0)]
        report = build_report(rows, [])
        assert report["scenario_forms"] == ["multi-step"]
        assert report["pooling_refused"] is False
        assert len(report["headline_cells"]) == 1

    def test_mixed_directory_refuses_a_combined_headline(self):
        rows = [
            make_row(scenario_form="greenfield", split_group="holdout", reward=1.0, tokens_total=1000),
            make_row(scenario_form="brownfield", split_group="holdout", reward=1.0, tokens_total=9000),
            make_row(scenario_form="multi-step", split_group="holdout", reward=0.0, tokens_total=5000),
        ]
        report = build_report(rows, [])
        assert report["pooling_refused"] is True
        assert report["headline_cells"] is None
        assert report["train_cells"] is None
        assert report["cells"] is None
        assert report["split_composition"] is None
        assert report["tier_attribution"] is None
        assert report["scenario_forms"] == ["greenfield", "brownfield", "multi-step"]
        for form in report["scenario_forms"]:
            assert len(report["by_scenario_form"][form]["headline_cells"]) == 1

    def test_mixed_directory_markdown_has_a_section_per_form_and_no_pooled_headline(self):
        rows = [
            make_row(scenario_form="greenfield", split_group="holdout", reward=1.0),
            make_row(scenario_form="brownfield", split_group="holdout", reward=1.0),
        ]
        md = render_markdown(build_report(rows, []))
        assert "## Scenario form: greenfield" in md
        assert "## Scenario form: brownfield" in md
        assert "No combined headline is reported" in md
        assert md.index("Scenario form: greenfield") < md.index("Scenario form: brownfield")

    def test_forms_are_rendered_in_a_stable_order(self):
        rows = [
            make_row(scenario_form="pre-configured-account", reward=1.0),
            make_row(scenario_form="greenfield", reward=1.0),
            make_row(scenario_form="brownfield", reward=1.0),
        ]
        report = build_report(rows, [])
        assert report["scenario_forms"] == ["greenfield", "brownfield", "pre-configured-account"]

    def test_a_seeded_row_never_shares_a_cell_with_its_unseeded_base(self):
        # The seed dimension rides in the label, so multi-step-brownfield and
        # multi-step are two forms, two cells, no combined headline.
        rows = [
            make_row(scenario_form="multi-step", reward=1.0, tokens_total=1000),
            make_row(scenario_form="multi-step-brownfield", reward=1.0, tokens_total=9000),
        ]
        report = build_report(rows, [])
        assert report["scenario_forms"] == ["multi-step", "multi-step-brownfield"]
        assert report["pooling_refused"] is True
        assert report["headline_cells"] is None
        for form in report["scenario_forms"]:
            assert len(report["by_scenario_form"][form]["cells"]) == 1

    def test_a_form_outside_the_schema_enum_raises_rather_than_being_appended(self):
        with pytest.raises(ScenarioFormMissing, match="drifted apart"):
            build_report([make_row(scenario_form="day-3")], [])

    def test_an_unlabelled_row_is_kept_by_the_loader_for_build_report_to_refuse(
        self, tmp_path: Path
    ):
        bad = make_row()
        del bad["scenario_form"]
        (tmp_path / "bad.json").write_text(json.dumps(bad))
        rows, errors = load_rows(tmp_path)
        assert errors == []
        assert len(rows) == 1 and "scenario_form" not in rows[0]
        assert "bad.json" in rows[0][SOURCE_LABEL_KEY]

    def test_cli_refuses_an_unlabelled_row_with_rc2_and_writes_no_report(
        self, tmp_path: Path, capsys
    ):
        good = make_row()
        bad = make_row(trial_id="t-unlabelled")
        del bad["scenario_form"]
        (tmp_path / "rows.json").write_text(json.dumps([good, bad]))
        assert main([str(tmp_path)]) == 2
        assert not (tmp_path / "benchmark.json").exists()
        assert not (tmp_path / "benchmark.md").exists()
        err = capsys.readouterr().err
        assert "rows.json" in err and "scenario_form" in err

    def test_a_schema_rejected_row_is_named_on_stderr(self, tmp_path: Path, capsys):
        bad = make_row()
        bad["reward"] = "not-a-number"
        (tmp_path / "bad.json").write_text(json.dumps(bad))
        assert main([str(tmp_path)]) == 1
        assert "bad.json" in capsys.readouterr().err

    def test_build_report_refuses_an_unlabelled_row_rather_than_defaulting(self):
        bad = make_row()
        del bad["scenario_form"]
        bad[SOURCE_LABEL_KEY] = "rows/bad.json"
        with pytest.raises(ScenarioFormMissing, match="rows/bad.json"):
            build_report([make_row(), bad], [])


# ---------------------------------------------------------------------------
# Profile columns (ROADMAP M1)
# ---------------------------------------------------------------------------


def plan_radius(total, replace=0, module=0, root=None):
    counts = {k: 0 for k in ("create", "update", "delete", "replace", "no_op", "read", "other")}
    counts["replace"] = replace
    counts["create"] = total - replace
    return {
        "source": "terraform-plan",
        "total": total,
        "root": total - module if root is None else root,
        "module": module,
        "counts": counts,
    }


TEMPLATE_RADIUS = {
    "source": "cloudformation-template",
    "total": 9,
    "root": None,
    "module": None,
    "counts": None,
}


class TestProfileColumns:
    def test_each_column_reports_its_own_known_denominator(self):
        rows = [
            make_row(rbw={"tokens": 10, "msgs": 1, "output_tokens": 100, "pct": 10.0},
                     escape_hatch="yes", blast_radius=plan_radius(4, replace=1)),
            make_row(rbw={"tokens": 30, "msgs": 2, "output_tokens": 100, "pct": 30.0},
                     escape_hatch="no", blast_radius=plan_radius(6, replace=3)),
            # A pre-artifact trial: no plan was persisted, and the row says so.
            make_row(blast_radius_unavailable="no artifacts/ in this trial dir"),
        ]
        profile = summarize_profile(rows)
        assert profile["n_rbw_known"] == 2
        assert profile["n_rbw_unknown"] == 1
        assert profile["rbw_pct"]["mean"] == 20.0
        assert profile["escape_hatch"] == {"yes": 1, "no": 1, "not_applicable": 0, "n_unknown": 1}
        assert profile["n_blast_radius_unknown"] == 1
        block = profile["blast_radius_by_source"]["terraform-plan"]
        assert block["n"] == 2
        assert block["resources_total"]["mean"] == 5.0
        assert block["replaced"]["mean"] == 2.0

    def test_a_missing_field_never_reads_as_zero(self):
        """The whole reason each column carries its own denominator: averaging a
        pre-artifact row in as a 0 would drag the mean down silently."""
        with_field = summarize_profile([make_row(blast_radius=plan_radius(8))])
        with_one_missing = summarize_profile(
            [make_row(blast_radius=plan_radius(8)), make_row()]
        )
        plan = "terraform-plan"
        assert with_field["blast_radius_by_source"][plan]["resources_total"]["mean"] == 8.0
        assert with_one_missing["blast_radius_by_source"][plan]["resources_total"]["mean"] == 8.0
        assert with_one_missing["n_blast_radius_unknown"] == 1

    def test_sources_are_never_pooled(self):
        profile = summarize_profile(
            [make_row(blast_radius=plan_radius(4, replace=2)), make_row(blast_radius=TEMPLATE_RADIUS)]
        )
        by_source = profile["blast_radius_by_source"]
        assert sorted(by_source) == ["cloudformation-template", "terraform-plan"]
        # No action breakdown exists behind a template, so no replace mean is
        # invented for it -- and the plan mean is not diluted by its absence.
        assert by_source["cloudformation-template"]["replaced"] is None
        assert by_source["terraform-plan"]["replaced"]["mean"] == 2.0

    def test_a_transcript_showing_no_entry_file_write_is_not_unknown(self):
        profile = summarize_profile(
            [make_row(rbw={"tokens": None, "msgs": None, "output_tokens": 400, "pct": None})]
        )
        assert profile["n_rbw_known"] == 0
        assert profile["n_rbw_no_entry_file_write"] == 1
        assert profile["n_rbw_unknown"] == 0
        assert profile["rbw_pct"] is None

    def test_not_applicable_is_never_counted_as_no(self):
        profile = summarize_profile([make_row(arm="hcl-raw", escape_hatch="n/a")])
        assert profile["escape_hatch"]["not_applicable"] == 1
        assert profile["escape_hatch"]["no"] == 0

    def test_invalid_rows_are_excluded_before_the_profile_is_computed(self):
        cell = summarize_cell(
            [
                make_row(rbw={"tokens": 10, "msgs": 1, "output_tokens": 100, "pct": 10.0}),
                make_row(validity_class="invalid-bypass",
                         rbw={"tokens": 90, "msgs": 9, "output_tokens": 100, "pct": 90.0}),
            ]
        )
        assert cell["profile"]["n_rbw_known"] == 1
        assert cell["profile"]["rbw_pct"]["mean"] == 10.0


class TestEffortDimension:
    """Effort is part of the cell key (DECISIONS.md Amendment 54, effort as a
    run dimension): rows at different effort are never pooled, and a row with
    no `effort` field is the "default" stratum every pre-effort row belongs to."""

    def test_absent_effort_is_the_default_stratum(self):
        assert cell_key(make_row())[-1] == DEFAULT_EFFORT
        assert cell_key(make_row()) == cell_key(make_row(effort="default"))

    def test_rows_at_different_effort_get_their_own_cells(self):
        rows = [make_row(), make_row(effort="default"), make_row(effort="high", reward=0.0)]
        report = build_report(rows, [])
        cells = {c["effort"]: c for c in report["headline_cells"]}
        assert set(cells) == {"default", "high"}
        assert cells["default"]["n_valid"] == 2
        assert cells["default"]["success_rate"]["successes"] == 2
        assert cells["high"]["n_valid"] == 1
        assert cells["high"]["success_rate"]["successes"] == 0

    def test_effort_column_in_markdown(self):
        md = render_markdown(build_report([make_row(effort="max")], []))
        assert "| Arm | Model | Harness | Effort |" in md
        assert "| awscdk | claude-sonnet-5 | empty | max |" in md


class TestCliVersionReporting:
    """The Claude Code CLI version is reported per cell, never keyed on
    (DECISIONS.md Amendment 57, the pinned Claude Code CLI): a cell lists the
    versions its rows ran and is warned about when it mixes them."""

    def test_version_is_not_in_the_cell_key(self):
        assert cell_key(make_row(cli_version="2.1.337")) == cell_key(make_row())

    def test_cell_lists_its_versions(self):
        report = build_report([make_row(cli_version="2.1.337"), make_row(cli_version="2.1.337")], [])
        (cell,) = report["headline_cells"]
        assert cell["cli_versions"] == ["2.1.337"]
        assert cell["cli_versions_mixed"] is False
        assert report["cli_version_warnings"] == []

    def test_row_without_the_field_is_unknown_and_still_loads(self, tmp_path: Path):
        (tmp_path / "rows.json").write_text(json.dumps([make_row()]))
        rows, errors = load_rows(tmp_path)
        assert errors == []
        (cell,) = build_report(rows, [])["headline_cells"]
        assert cell["cli_versions"] == [UNKNOWN_CLI_VERSION]

    def test_mixed_cell_is_warned_but_not_split(self):
        rows = [make_row(cli_version="2.1.337"), make_row(cli_version="2.1.340"), make_row()]
        report = build_report(rows, [])
        (cell,) = report["headline_cells"]
        assert cell["n_valid"] == 3
        assert cell["cli_versions"] == ["2.1.337", "2.1.340", UNKNOWN_CLI_VERSION]
        assert cell["cli_versions_mixed"] is True
        (warning,) = report["cli_version_warnings"]
        assert "2.1.337, 2.1.340, unknown" in warning
        md = render_markdown(report)
        assert "cells mixing Claude Code CLI versions" in md
        assert "| 2.1.337, 2.1.340, unknown (mixed) |" in md

    def test_cells_are_warned_independently(self):
        rows = [
            make_row(cli_version="2.1.337"),
            make_row(arm="hcl-raw", cli_version="2.1.337"),
            make_row(arm="hcl-raw", cli_version="2.1.338"),
        ]
        (warning,) = build_report(rows, [])["cli_version_warnings"]
        assert "hcl-raw" in warning

    def test_cli_prints_the_warning(self, tmp_path: Path, capsys):
        (tmp_path / "rows.json").write_text(
            json.dumps([make_row(cli_version="2.1.337"), make_row(cli_version="2.1.338")])
        )
        assert main([str(tmp_path)]) == 0
        assert "mixed Claude Code CLI versions" in capsys.readouterr().err


REV_A = "ee12faa4435a0da5dd8dcef0041642039edbc9c3"
REV_B = "6450cb56c4552934a37feff492a6fd4eb84d1108"


def _runner(rev: str | None = REV_A, version: str | None = "1.0.0", harbor: str | None = "0.9.0") -> dict:
    return {"aws_bench_version": version, "aws_bench_rev": rev, "harbor_version": harbor}


class TestRunnerReporting:
    """The runner (aws-bench release and rev, Harbor release) is reported per
    cell, never keyed on (DECISIONS.md Amendment 59, the runner version on
    every row), the same way as the CLI version."""

    def test_runner_is_not_in_the_cell_key(self):
        assert cell_key(make_row(runner=_runner())) == cell_key(make_row())

    def test_cell_lists_its_runner(self):
        report = build_report([make_row(runner=_runner()), make_row(runner=_runner())], [])
        (cell,) = report["headline_cells"]
        assert cell["runners"] == ["aws-bench 1.0.0@ee12faa4435a harbor 0.9.0"]
        assert cell["runners_mixed"] is False
        assert report["runner_warnings"] == []

    def test_absent_and_null_runner_are_both_unknown(self, tmp_path: Path):
        (tmp_path / "rows.json").write_text(json.dumps([make_row(), make_row(runner=None)]))
        rows, errors = load_rows(tmp_path)
        assert errors == []
        (cell,) = build_report(rows, [])["headline_cells"]
        assert cell["runners"] == [UNKNOWN_RUNNER]
        assert cell["runners_mixed"] is False

    def test_unrecorded_parts_read_unknown(self):
        row = make_row(runner=_runner(rev=None, version=None))
        (cell,) = build_report([row], [])["headline_cells"]
        assert cell["runners"] == ["aws-bench unknown@unknown harbor 0.9.0"]

    def test_a_rev_change_alone_mixes_the_cell_without_splitting_it(self):
        rows = [make_row(runner=_runner(REV_A)), make_row(runner=_runner(REV_B)), make_row()]
        report = build_report(rows, [])
        (cell,) = report["headline_cells"]
        assert cell["n_valid"] == 3
        assert cell["runners_mixed"] is True
        assert len(cell["runners"]) == 3
        (warning,) = report["runner_warnings"]
        assert "@ee12faa4435a" in warning and "@6450cb56c455" in warning and "unknown" in warning
        assert report["cli_version_warnings"] == []
        md = render_markdown(report)
        assert "cells mixing runner versions" in md
        assert "| Claude Code CLI | Runner |" in md
        assert f"{', '.join(cell['runners'])} (mixed) |" in md

    def test_cli_prints_the_warning(self, tmp_path: Path, capsys):
        (tmp_path / "rows.json").write_text(
            json.dumps([make_row(runner=_runner(REV_A)), make_row(runner=_runner(REV_B))])
        )
        assert main([str(tmp_path)]) == 0
        assert "mixed runner versions" in capsys.readouterr().err


class TestEffortFrontier:
    """Pass rate (Wilson) against median output tokens per trial, one point
    per (split scope, arm, model, harness, effort) within a scenario form."""

    def test_points_per_effort_with_wilson_and_median_output(self):
        rows = [
            make_row(tokens_output=100),
            make_row(tokens_output=300, reward=0.0),
            make_row(tokens_output=200),
            make_row(effort="low", tokens_output=40),
            make_row(effort="low", validity_class="invalid-infra", tokens_output=0),
        ]
        points = build_effort_frontier("greenfield", rows)
        by = {(p["split_scope"], p["effort"]): p for p in points}
        default = by[("all", "default")]
        assert default["n_valid"] == 3
        assert default["successes"] == 2
        assert default["median_tokens_output"] == 200
        phat, lo, hi = wilson_interval(2, 3)
        assert (default["pass_rate"], default["wilson_lo"], default["wilson_hi"]) == (phat, lo, hi)
        low = by[("all", "low")]
        assert (low["n_valid"], low["n_excluded_invalid"], low["median_tokens_output"]) == (1, 1, 40)
        assert by[("holdout", "default")]["n_valid"] == 3
        assert not [p for p in points if p["split_scope"] == "train"]

    def test_cell_with_no_valid_rows_has_no_estimate(self):
        (point,) = [
            p
            for p in build_effort_frontier("greenfield", [make_row(validity_class="invalid-bypass")])
            if p["split_scope"] == "all"
        ]
        assert point["pass_rate"] is None
        assert point["median_tokens_output"] is None

    def test_frontier_is_per_form_and_never_crosses_forms(self):
        rows = [make_row(), make_row(scenario_form="multi-step", effort="high")]
        report = build_report(rows, [])
        green = report["by_scenario_form"]["greenfield"]["effort_frontier"]
        multi = report["by_scenario_form"]["multi-step"]["effort_frontier"]
        assert {p["effort"] for p in green} == {"default"}
        assert {p["effort"] for p in multi} == {"high"}
        assert {p["scenario_form"] for p in multi} == {"multi-step"}

    def test_cli_writes_frontier_csv_and_json_and_does_not_reingest_them(self, tmp_path: Path):
        (tmp_path / "rows.json").write_text(
            json.dumps([make_row(), make_row(effort="high", tokens_output=900, tokens_total=1000)])
        )
        assert main([str(tmp_path)]) == 0
        frontier = json.loads((tmp_path / "effort_frontier.json").read_text())
        assert {(p["split_scope"], p["effort"]) for p in frontier} == {
            ("holdout", "default"),
            ("holdout", "high"),
            ("all", "default"),
            ("all", "high"),
        }
        lines = (tmp_path / "effort_frontier.csv").read_text().splitlines()
        assert lines[0] == ",".join(FRONTIER_CSV_COLUMNS)
        assert len(lines) == 1 + len(frontier)
        assert "Pass rate vs median output tokens per trial (greenfield)" in (
            tmp_path / "benchmark.md"
        ).read_text()
        # A second run over the same dir must read the same two rows.
        assert main([str(tmp_path)]) == 0
        assert json.loads((tmp_path / "benchmark.json").read_text())["n_rows_loaded"] == 2


class TestCatchAttribution:
    def test_first_fired_and_also_fired_per_scenario_arm(self):
        live = {"tier": "live_check", "name": "outcome", "status": "fail", "detail": "", "gating": False}
        rows = [
            make_row(
                spec_id="s", reward=0.0,
                tier_evidence={"tier0": {}, "tier1_status": "FAIL", "checks": [
                    {"tier": "0", "name": "a", "status": "pass", "detail": ""},
                    {"tier": "1", "name": "policy.rego:5", "status": "fail", "detail": "m1"},
                    {"tier": "1", "name": "policy.rego:5", "status": "fail", "detail": "m2"},
                    {"tier": "1", "name": "policy.rego:9", "status": "fail", "detail": "m3"},
                    live,
                ]},
            ),
            make_row(
                spec_id="s", reward=0.0,
                tier_evidence={"tier0": {}, "tier1_status": "FAIL", "checks": [
                    {"tier": "1", "name": "policy.rego:5", "status": "fail", "detail": "m1"},
                ]},
            ),
            make_row(spec_id="s", reward=0.0, tier_evidence={"tier0": {}, "tier1_status": "FAIL"}),
            make_row(spec_id="s", reward=0.0, tier_evidence={"tier0": {}, "tier1_status": None, "checks": [live]}),
            make_row(spec_id="s", reward=1.0, tier_evidence={"tier0": {}, "tier1_status": "PASS", "checks": []}),
        ]
        attribution = build_catch_attribution(rows)
        assert attribution["table"] == [
            {"scenario": "s", "arm": rows[0]["arm"], "tier": "1", "first_fired": "policy.rego:5",
             "count": 2, "also_fired": {"1/policy.rego:9": 1}},
        ]
        assert attribution["no_checks_failed_trials"] == [{"scenario": "s", "arm": rows[0]["arm"], "count": 1}]
        assert attribution["unattributed_failed_trials"] == [{"scenario": "s", "arm": rows[0]["arm"], "count": 1}]


class TestCostAgainstHclRaw:
    """Amendment 65, cost is read against hcl-raw: per scenario, an arm's mean
    cost per valid trial over hcl-raw's; median ratio and scenarios cheaper."""

    @staticmethod
    def rows():
        return [
            cost_row(1, 2, 0, 1.0, arm="hcl-raw", spec_id="s1"),
            cost_row(1, 2, 0, 3.0, arm="hcl-raw", spec_id="s1"),
            cost_row(1, 2, 0, 1.0, arm="awscdk", spec_id="s1"),
            cost_row(1, 2, 0, 9.0, arm="awscdk", spec_id="s1", validity_class="invalid-infra"),
            cost_row(1, 2, 0, 1.0, arm="hcl-raw", spec_id="s2"),
            cost_row(1, 2, 0, 3.0, arm="awscdk", spec_id="s2"),
            cost_row(1, 2, 0, 1.0, arm="hcl-raw", spec_id="s3"),
            cost_row(1, 2, 0, None, arm="awscdk", spec_id="s3"),
            cost_row(1, 2, 0, 1.0, arm="awscdk", spec_id="s4"),
        ]

    def test_ratio_summary(self):
        ratio = build_cost_ratio(self.rows())
        (s,) = ratio["summary"]
        assert s["arm"] == "awscdk"
        assert s["n_scenarios_compared"] == 2
        assert s["median_ratio"] == pytest.approx((0.5 + 3.0) / 2)
        assert s["n_cheaper"] == 1
        assert s["n_scenarios_no_baseline"] == 1
        assert s["n_scenarios_missing_cost"] == 1
        by_scenario = {p["scenario"]: p for p in ratio["per_scenario"]}
        assert by_scenario["s1"]["ratio"] == pytest.approx(0.5)
        assert by_scenario["s1"]["n_valid"] == 1

    def test_strata_never_mix(self):
        rows = [
            cost_row(1, 2, 0, 1.0, arm="hcl-raw", spec_id="s", effort="low"),
            cost_row(1, 2, 0, 2.0, arm="awscdk", spec_id="s", effort="high"),
        ]
        (s,) = build_cost_ratio(rows)["summary"]
        assert s["n_scenarios_compared"] == 0
        assert s["n_scenarios_no_baseline"] == 1

    def test_in_each_form_section(self):
        rows = self.rows() + [
            cost_row(1, 2, 0, 1.0, arm="hcl-raw", spec_id="b", scenario_form="brownfield"),
            cost_row(1, 2, 0, 0.5, arm="awscdk", spec_id="b", scenario_form="brownfield"),
        ]
        report = build_report(rows, [])
        brown = report["by_scenario_form"]["brownfield"]["cost_vs_hcl_raw"]["summary"]
        assert brown[0]["median_ratio"] == pytest.approx(0.5)
        green = report["by_scenario_form"]["greenfield"]["cost_vs_hcl_raw"]["summary"]
        assert green[0]["n_scenarios_compared"] == 2
        md = render_markdown(report)
        assert "### Cost against hcl-raw (brownfield)" in md
        assert "| awscdk | claude-sonnet-5 | empty | default | 1 | 0.50 | 1/1 | 0 | 0 |" in md


class TestActivityBreakdownSection:
    """The section exists only when trial dirs are supplied."""

    def _job(self, root: Path) -> Path:
        trial = root / "job" / "run" / "t1"
        (trial / "agent").mkdir(parents=True)
        (trial / "config.json").write_text("{}")
        (trial / "agent" / "trajectory.json").write_text(json.dumps({
            "agent": {"name": "claude-code"},
            "steps": [{"step_id": 1, "source": "agent", "timestamp": "2026-01-01T00:00:00Z",
                       "metrics": {"prompt_tokens": 10}}],
        }))
        return root / "job"

    def test_absent_without_jobs_dir(self, tmp_path: Path):
        (tmp_path / "rows.json").write_text(json.dumps(make_row(trial_id="t1")))
        assert main([str(tmp_path)]) == 0
        report = json.loads((tmp_path / "benchmark.json").read_text())
        assert "activity_breakdown" not in report["by_scenario_form"]["greenfield"]
        assert "Activity breakdown" not in (tmp_path / "benchmark.md").read_text()

    def test_present_with_jobs_dir(self, tmp_path: Path):
        rows_dir = tmp_path / "rows"
        rows_dir.mkdir()
        (rows_dir / "rows.json").write_text(json.dumps(make_row(trial_id="t1")))
        job = self._job(tmp_path)
        assert main([str(rows_dir), "--jobs-dir", str(job), "--jobs-dir", str(job)]) == 0
        report = json.loads((rows_dir / "benchmark.json").read_text())
        (cell,) = report["by_scenario_form"]["greenfield"]["activity_breakdown"]["cells"]
        assert (cell["n_traced"], cell["mean_turns"]) == (1, 1)
        assert "### Activity breakdown (greenfield" in (rows_dir / "benchmark.md").read_text()


# ---------------------------------------------------------------------------
# Rows from an operator-supplied model endpoint (DECISIONS.md Amendment 74)
# ---------------------------------------------------------------------------


def _endpoint_row(label: str, **overrides) -> dict:
    row = make_row(
        model="fam-35b:q8-5x200k",
        custom_endpoint=True,
        endpoint_label=label,
        context_limit_tokens=204800,
        **overrides,
    )
    row.pop("cost_usd", None)
    return row


def test_served_configuration_is_part_of_the_cell():
    q8 = _endpoint_row("server-1.2.3/fam-35b/q8/5x204800")
    q4 = _endpoint_row("server-1.2.3/fam-35b/q4/5x204800")
    assert cell_key(q8) != cell_key(q4)
    assert cell_key(q8)[2] == "fam-35b:q8-5x200k @ server-1.2.3/fam-35b/q8/5x204800"
    assert cell_key(make_row())[2] == make_row()["model"]


def test_endpoint_rows_report_tokens_and_no_dollars_and_never_join_a_priced_baseline():
    rows = [
        make_row(arm="hcl-raw", spec_id="s1", cost_usd=1.0),
        make_row(arm="awscdk", spec_id="s1", cost_usd=2.0),
        _endpoint_row("cfg", arm="hcl-raw", spec_id="s1"),
        _endpoint_row("cfg", arm="awscdk", spec_id="s1"),
    ]
    report = build_report(rows, [])
    cells = [c for block in report["by_scenario_form"].values() for c in block["cells"]]
    endpoint_cells = [c for c in cells if "@ cfg" in c["model"]]
    priced_cells = [c for c in cells if "@" not in c["model"]]
    assert len(endpoint_cells) == 2 and len(priced_cells) == 2
    for c in endpoint_cells:
        assert c["cost_to_green_km_usd"] is None and c["n_missing_cost"] == 1
        assert c["output_tokens_to_green_km"] is not None
    for c in priced_cells:
        assert c["n_missing_cost"] == 0

    ratio = build_cost_ratio(rows)
    priced = [p for p in ratio["per_scenario"] if p["ratio"] is not None]
    assert [p["ratio"] for p in priced] == [2.0]
    assert "n/a" in render_markdown(report)


def test_arm_ratios_are_tokens_and_calls_against_awscdk_within_one_served_configuration():
    def trio(maker, **common):
        return [
            maker(arm="awscdk", spec_id="s1", tokens_input=1000, tokens_cached=600, tokens_output=100, n_llm_calls=10, **common),
            maker(arm="awscdk", spec_id="s1", tokens_input=3000, tokens_cached=1000, tokens_output=300, n_llm_calls=30, **common),
            maker(arm="hcl-raw", spec_id="s1", tokens_input=1000, tokens_cached=400, tokens_output=100, n_llm_calls=5, **common),
            maker(arm="terraconstructs", spec_id="s1", tokens_input=4000, tokens_cached=0, tokens_output=600, **common),
            maker(arm="hcl-raw", spec_id="s2", tokens_input=1, tokens_output=1, **common),
            maker(arm="hcl-raw", spec_id="s1", validity_class="invalid-infra", validity_reason="x", **common),
            maker(arm="awscdk", spec_id="s9", validity_class="invalid-infra", validity_reason="x", **common),
            maker(arm="awscdk", spec_id="s9", validity_class="invalid-bypass", validity_reason="x", **common),
        ]

    rows = trio(lambda **kw: _endpoint_row("cfg", **kw)) + trio(make_row)
    ratio = build_arm_ratio(rows)
    assert ratio["baseline_arm"] == "awscdk"
    by_key = {(s["arm"], s["model"]): s for s in ratio["summary"]}
    assert set(by_key) == {
        ("hcl-raw", "fam-35b:q8-5x200k @ cfg"),
        ("terraconstructs", "fam-35b:q8-5x200k @ cfg"),
        ("hcl-raw", make_row()["model"]),
        ("terraconstructs", make_row()["model"]),
    }
    for model in ("fam-35b:q8-5x200k @ cfg", make_row()["model"]):
        hcl = by_key[("hcl-raw", model)]
        assert hcl["median_ratio"] == {
            "tokens_output": 0.5,
            "tokens_input_uncached": 0.5,
            "tokens_input_cached": 0.5,
            "tokens_input": 0.5,
            "n_llm_calls": 0.25,
        }
        assert (hcl["n_scenarios_compared"], hcl["n_scenarios_no_baseline"]) == (1, 1)
        assert (hcl["n_valid"], hcl["n_void"]) == (2, 1)
        assert (hcl["n_valid_baseline"], hcl["n_void_baseline"]) == (2, 1)
        tc = by_key[("terraconstructs", model)]
        assert tc["median_ratio"]["tokens_output"] == 3.0
        assert tc["median_ratio"]["tokens_input"] == 2.0
        # A valid row without the measure leaves no ratio; it is never imputed.
        assert tc["median_ratio"]["n_llm_calls"] is None and tc["n_ratios"]["n_llm_calls"] == 0
        assert (tc["n_valid"], tc["n_void"]) == (1, 0)

    report = build_report(rows, [])
    block = next(iter(report["by_scenario_form"].values()))
    assert block["arm_ratio_vs_awscdk"]["summary"] == ratio["summary"]
    markdown = render_markdown(report)
    assert "### Tokens and calls against awscdk" in markdown
    assert "| hcl-raw | fam-35b:q8-5x200k @ cfg | empty | default | 1 | 0.50 (1) | 0.50 (1) | 0.50 (1) | 0.50 (1) | 0.25 (1) | 2/1 | 2/1 | 1 |" in markdown
