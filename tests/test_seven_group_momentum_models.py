from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import seven_group_momentum_models as models


def sessions(start="2010-01-04", stop="2021-01-04"):
    return np.arange(start, stop, dtype="datetime64[D]")[
        np.is_busday(np.arange(start, stop, dtype="datetime64[D]"))].astype(str)


def panel(n=600):
    days = sessions()[:n]
    symbols = np.array(["A", "B", "C", "D", "BIL"])
    t = np.arange(n)[:, None]
    phase = np.arange(5)[None, :]
    close = 100*np.exp(.0002*t + .04*np.sin(t/57+phase)+.015*np.sin(t/19+phase*.7))
    close[:, -1] = 100*np.exp(.00005*t[:, 0])
    exposures = np.zeros((n, 5, 7))
    exposures[:, :2, 0] = 1
    exposures[:, 2:4, 1] = 1
    exposures[:, 4, 0] = 1
    return dict(days=days, symbols=symbols, close=close, open=close*.999,
        admitted_at_close=np.ones((n, 5), dtype=bool), mapping_ready=np.ones((n, 5), dtype=bool),
        exposures=exposures)


def synthetic_rows(n=2700):
    """Synthetic ranks/labels with no historical research input or portfolio."""
    days = sessions()[:n]
    symbols = np.array(["A", "B", "C", "D", "BIL"])
    exposures = np.zeros((n, 5, 7))
    exposures[:, :2, 0] = 1
    exposures[:, 2:4, 1] = 1
    ready = exposures > 0
    ranked = np.full((n, 5, 7, 5), np.nan)
    for t in range(n):
        signs = np.where(np.sin(t/31+np.arange(5)*1.1) >= 0, 1., -1.)
        ranked[t, 0, 0] = -.5*signs
        ranked[t, 1, 0] = .5*signs
        ranked[t, 2, 1] = -.5*signs[::-1]
        ranked[t, 3, 1] = .5*signs[::-1]
    origins = models.monthly_origins(days)
    values = np.zeros((len(origins), 5))
    for j, t in enumerate(origins):
        values[j, :2] = ranked[t, :2, 0] @ np.array([.01, .02, -.01, .005, -.02]) + .003
        values[j, 2:4] = ranked[t, 2:4, 1] @ np.array([-.01, .01, .02, .005, .01]) - .002
    labels = dict(origins=origins, start_indices=origins+1, end_indices=origins+22,
        values=values, ready=np.ones(values.shape, dtype=bool))
    features = dict(days=days, symbols=symbols, exposures=exposures, ready=ready,
        ranked=ranked, centered=ranked.copy(), origins=origins)
    return features, labels


def test_five_factor_endpoints_and_reversal_identity():
    close = (100+np.arange(300, dtype=float)**1.2)[:, None]
    values, ready = models.raw_factors(close)
    t = 299
    expected = [close[t, 0]/close[t-k, 0]-1 for k in (21, 63, 126)]
    expected += [close[t-21, 0]/close[t-252, 0]-1,
                 close[t, 0]/close[t-21, 0]-close[t, 0]/close[t-252, 0]]
    np.testing.assert_allclose(values[t, 0], expected)
    assert ready[t, 0].all()
    assert values[t, 0, 4] == pytest.approx(-(1+values[t, 0, 0])*values[t, 0, 3])
    assert not ready[251, 0].all() and ready[252, 0].all()


def test_missing_internal_close_is_not_endpoint_spliced():
    close = np.full((510, 1), 100.)
    close[251] = np.nan
    values, ready = models.raw_factors(close)
    assert not ready[503].all() and np.isnan(values[503, 0, 3:]).all()
    assert ready[504].all()
    close[400] = 0
    assert not models.raw_factors(close)[1][-1].all()


def test_average_ties_centered_range_and_singleton():
    np.testing.assert_array_equal(models.centered_ranks([2, 1, 2, 4]), [0, -.5, 0, .5])
    np.testing.assert_array_equal(models.centered_ranks([4, 4]), [0, 0])
    np.testing.assert_array_equal(models.centered_ranks([4]), [0])
    with pytest.raises(ValueError):
        models.centered_ranks([np.nan])


def test_group_features_respect_mapping_admission_and_cash_exclusion():
    p = panel()
    p["admitted_at_close"][-1, 1] = False
    p["mapping_ready"][-1, 2] = False
    p["exposures"][-1, 2] = 0
    f = models.build_features(p)
    assert not f["ready"][:, -1].any()
    assert not f["ready"][-1, [1, 2]].any()
    assert f["ready"][-1, 0, 0]
    np.testing.assert_array_equal(f["ranked"][-1, 0, 0], np.zeros(5))
    assert not f["ready"][:252].any()


def test_mixed_group_ranks_are_not_collapsed_to_one_asset_score():
    p = panel()
    p["exposures"][:, 1] = 0
    p["exposures"][:, 1, :2] = [.5, .5]
    f = models.build_features(p)
    assert f["ready"][-1, 1, :2].all()
    assert np.any(f["ranked"][-1, 1, 0] != f["ranked"][-1, 1, 1])
    for g in range(2):
        ids = np.flatnonzero(f["ready"][-1, :, g])
        w = p["exposures"][-1, ids, g]
        np.testing.assert_allclose(w @ f["centered"][-1, ids, g], np.zeros(5), atol=1e-15)


def test_future_price_or_mapping_changes_do_not_change_feature_prefix():
    p = panel()
    before = models.build_features(p)
    p["close"][450:] *= np.exp(np.arange(150)[:, None]/100)
    p["mapping_ready"][450:, 0] = False
    p["exposures"][450:, 0] = 0
    after = models.build_features(p)
    for key in ("raw", "raw_ready", "ranked", "centered", "ready"):
        np.testing.assert_equal(before[key][:450], after[key][:450])


def test_monthly_fit_close_and_terminal_pending_month():
    days = np.array(["2020-01-29", "2020-01-30", "2020-01-31", "2020-02-03", "2020-02-04"])
    np.testing.assert_array_equal(models.monthly_origins(days), [2])
    np.testing.assert_array_equal(models.monthly_origins(days[:3]), [2])
    np.testing.assert_array_equal(models.monthly_origins(["2020-05-28", "2020-05-29"]), [1])


def test_label_uses_next_open_to_twenty_one_sessions_later_bil_excess():
    days = sessions()[:60]
    prices = np.column_stack([100+np.arange(60), 100+.1*np.arange(60)])
    labels = models.build_labels(prices, days, ["A", "BIL"], [5, 45])
    assert labels["start_indices"][0] == 6
    assert labels["end_indices"][0] == 27
    expected = prices[27, 0]/prices[6, 0]-prices[27, 1]/prices[6, 1]
    assert labels["values"][0, 0] == pytest.approx(expected)
    assert labels["values"][0, 1] == 0
    assert not labels["ready"][1].any()
    prices[10, 0] = np.nan
    assert not models.build_labels(prices, days, ["A", "BIL"], [5])["ready"][0, 0]
    prices[10, 1] = np.nan
    assert not models.build_labels(prices, days, ["A", "BIL"], [5])["ready"].any()


def test_post_maturity_embargo_exact_boundary():
    f, labels = synthetic_rows(1200)
    j = 30
    boundary = int(labels["end_indices"][j]+21)
    before = models.training_rows(f, labels, boundary-1)
    at = models.training_rows(f, labels, boundary)
    assert int(labels["origins"][j]) not in before["origin_indices"]
    assert int(labels["origins"][j]) in at["origin_indices"]
    assert max(at["label_end_indices"]) <= boundary-21


def test_training_window_does_not_extend_across_missing_months():
    f, labels = synthetic_rows()
    last = len(f["days"])-1
    cutoff = models.month_id(f["days"][last])-59
    labels["ready"][::2] = False
    rows = models.training_rows(f, labels, last)
    assert all(models.month_id(f["days"][t]) >= cutoff for t in rows["origin_indices"])
    assert len(rows["origin_indices"]) <= 30
    assert rows["window_first_month_id"] == cutoff


def test_minimum_counts_distinct_dates_not_expanded_group_rows():
    f, labels = synthetic_rows(1200)
    labels["ready"][23:] = False
    rows = models.training_rows(f, labels, len(f["days"])-1)
    assert rows["dates"] == 23 and len(rows["y"]) == 92
    assert not rows["ready"]
    labels["ready"][23] = True
    assert models.training_rows(f, labels, len(f["days"])-1)["ready"]


def test_missing_label_invalidates_whole_original_group_without_survivors():
    f, labels = synthetic_rows(1200)
    j = 15
    t = int(labels["origins"][j])
    labels["ready"][j, 0] = False
    rows = models.training_rows(f, labels, len(f["days"])-1)
    assert not any(origin == t and group == 0 for origin, _, group in rows["observations"])
    assert any(origin == t and group == 1 for origin, _, group in rows["observations"])
    assert any(r["reason"] == "incomplete_origin_group_labels" and r["origin_index"] == t
               for r in rows["excluded_origin_groups"])


def test_equal_origin_group_weights_and_fractional_member_weights():
    f, labels = synthetic_rows(1200)
    f["exposures"][:, 0, 0] = .25
    rows = models.training_rows(f, labels, len(f["days"])-1)
    obs = np.array(rows["observations"])
    assert rows["weights"].sum() == pytest.approx(1)
    for t in rows["origin_indices"]:
        assert rows["weights"][obs[:, 0] == t].sum() == pytest.approx(1/rows["dates"])
        for g in range(2):
            mask = (obs[:, 0] == t) & (obs[:, 2] == g)
            assert rows["weights"][mask].sum() == pytest.approx(.5/rows["dates"])
            w = rows["weights"][mask]
            np.testing.assert_allclose(w @ rows["x"][mask], np.zeros(40), atol=1e-15)
            assert w@rows["y"][mask] == pytest.approx(0, abs=1e-15)
    first = obs[:, 0] == rows["origin_indices"][0]
    weights = rows["weights"][first & (obs[:, 2] == 0)]
    assert weights[0]/weights[1] == pytest.approx(.25)


def test_partial_pooling_normal_equations_and_unseen_group_shrinkage():
    f, labels = synthetic_rows(1200)
    rows = models.training_rows(f, labels, len(f["days"])-1)
    fit = models.fit_ridge(rows, .001, f["days"])
    assert fit["ready"] and fit["normal_equation_residual"] < 1e-12
    beta = np.array(fit["coefficients"])
    x, y, w = rows["x"], rows["y"], rows["weights"]
    np.testing.assert_allclose(x.T@(w*(x@beta-y))+.001*beta, np.zeros(40), atol=1e-12)
    effective = np.array(fit["effective_group_coefficients"])
    assert np.linalg.norm(effective[0]-effective[1]) > .001
    np.testing.assert_allclose(effective[2:], np.tile(beta[:5], (5, 1)), atol=1e-14)
    assert fit["training_r_squared"] > .9
    assert fit["unique_etf_dates"] == rows["dates"]*4


def test_future_labels_and_exposures_cannot_change_earlier_fit():
    f, labels = synthetic_rows(1500)
    t = 1100
    before = models.fit_ridge(models.training_rows(f, labels, t), .01, f["days"])
    forbidden = labels["end_indices"] > t-21
    labels["values"][forbidden] = 10000
    labels["ready"][forbidden] = False
    f["exposures"][t+1:] = 0
    after = models.fit_ridge(models.training_rows(f, labels, t), .01, f["days"])
    assert before == after


def test_ridge_fallback_and_ready_singleton_neutral():
    f = models.build_features(panel())
    t = len(f["days"])-1
    fallback = models.predict_ridge(f, t, dict(ready=False))
    np.testing.assert_allclose(fallback[f["ready"][t]], f["ranked"][t][f["ready"][t]].mean(axis=1))
    f["ready"][t, 1, 0] = False
    f["centered"][t, 0, 0] = 0
    learned = models.predict_ridge(f, t, dict(ready=True, effective_group_coefficients=np.ones((7, 5))))
    assert learned[0, 0] == 0 and np.isnan(learned[1, 0])


def test_full_synthetic_provider_common_readiness_monthly_hold_and_latest_table():
    p = panel(1120)
    result = models.prepare_scores(p, input_identity="synthetic-only")
    assert tuple(result["scores"]) == models.RECIPES
    assert result["diagnostics"]["input_identity"] == "synthetic-only"
    for name, scores in result["scores"].items():
        np.testing.assert_array_equal(np.isfinite(scores), result["ready"])
        if name in models.RIDGE_LAMBDAS:
            mask = ~result["ridge_ready"][name]
            np.testing.assert_equal(scores[mask], result["scores"]["rank_mean5"][mask])
            assert result["ridge_ready"][name].any()
    monthly = set(result["monthly"])
    sources = result["diagnostics"]["model_known_through"]
    for t in range(1, len(p["days"])):
        if p["days"][t] not in monthly:
            assert sources[t] == sources[t-1]
    assert len(result["latest"]) == len(p["symbols"])
    assert set(result["latest"][0]["raw_features"]) == set(models.FACTORS)
    assert all(row["rank_ic"] is None for row in result["walkforward"])
    assert all(row["paired_ordering"] is not None for row in result["walkforward"])


def test_frozen_contract_rejects_unregistered_model_or_horizon():
    f, labels = synthetic_rows(1200)
    rows = models.training_rows(f, labels, 1199)
    with pytest.raises(ValueError):
        models.fit_ridge(rows, 1, f["days"])
    with pytest.raises(ValueError):
        models.training_rows(f, labels, 1199, months=120)
    with pytest.raises(ValueError):
        models.build_labels(np.ones((1200, 2)), f["days"], ["A", "BIL"], [22], horizon=20)


def test_complete_score_prefix_unchanged_by_future_prices():
    p = panel(1100)
    before = models.prepare_scores(p)
    cutoff = 1000
    p["close"][cutoff:] *= np.linspace(1, 4, 100)[:, None]
    p["open"][cutoff:] *= np.linspace(4, 1, 100)[:, None]
    after = models.prepare_scores(p)
    for name in models.RECIPES:
        np.testing.assert_equal(before["scores"][name][:cutoff], after["scores"][name][:cutoff])
    for day, fits in before["monthly"].items():
        if day < p["days"][cutoff]:
            assert fits == after["monthly"][day]


def test_ic_requires_three_members_and_training_group_counts_are_explicit():
    f, labels = synthetic_rows(1200)
    # Move all four synthetic assets into one group, preserving original ranks.
    f["ranked"][:, 2:4, 0] = f["ranked"][:, 2:4, 1]
    f["ready"][:, 2:4, 0] = True
    f["ready"][:, 2:4, 1] = False
    f["exposures"][:, 2:4, 0] = 1
    f["exposures"][:, 2:4, 1] = 0
    rows = models.training_rows(f, labels, 1199)
    fit = models.fit_ridge(rows, .01, f["days"])
    rates = fit["group_training_diagnostics"]["rate"]
    assert rates["rank_ic_dates"] == rows["dates"]
    assert rates["paired_dates"] == 0 and rates["rank_ic"] is not None
    assert fit["group_training_diagnostics"]["credit"]["dates"] == 0
