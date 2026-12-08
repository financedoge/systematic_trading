from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from report_seven_group_momentum_models import aggregate_forecast_errors, latest_rank_rows, summarize_fits, summarize_walkforward
from seven_group_momentum_models import FACTORS, GROUPS, RECIPES, RIDGE_LAMBDAS


def row(origin, end, *, recipe="rank_r21", learned=False, fallback=False, n=3):
    return dict(origin=origin, label_known_through=end, recipe=recipe, group="rate",
        members=["A", "B", "C"][:n], member_count=n, learned=learned, fallback=fallback,
        rank_ic=.5 if n >= 3 else None, paired_ordering=1. if n == 2 else None,
        prediction_mse=.02 if learned else None, null_mse=.03)


def test_training_summary_requires_label_matured_within_training():
    rows = [row("2022-11-30", "2022-12-30"), row("2022-12-30", "2023-02-02")]
    summary = summarize_walkforward(rows)
    assert summary["training"]["rank_r21"]["rate"]["informative_origins"] == 1
    assert summary["training"]["rank_r21"]["rate"]["rank_ic"] == .5
    assert summary["evaluation"]["rank_r21"]["rate"]["informative_origins"] == 0


def test_two_member_ordering_and_fallback_mse_are_separate():
    rows = [row("2023-01-31", "2023-03-03", recipe="ridge_l01", fallback=True, n=2),
            row("2023-02-28", "2023-03-31", recipe="ridge_l01", learned=True)]
    result = summarize_walkforward(rows)["evaluation"]["ridge_l01"]["rate"]
    assert result["paired_origins"] == 1 and result["rank_ic_origins"] == 1
    assert result["fallback_origins"] == 1 and result["learned_origins"] == 1
    assert result["learned_mse"] == pytest.approx(.02)
    assert result["group_label_rows"] == 5 and result["unique_etf_origins"] == 5


def test_fit_summary_does_not_replace_last_training_model_with_later_fit():
    monthly = {
        "2022-10-31": {name: dict(ready=False) for name in RIDGE_LAMBDAS},
        "2022-11-30": {name: dict(ready=True, normal_equation_residual=1e-15,
            effective_coefficient_change_l2=.01) for name in RIDGE_LAMBDAS},
        "2023-01-31": {name: dict(ready=True, normal_equation_residual=1e-14,
            effective_coefficient_change_l2=.03) for name in RIDGE_LAMBDAS}}
    result = summarize_fits(monthly)["ridge_l001"]
    assert result["first_ready_close"] == "2022-11-30"
    assert result["last_training_fit"]["day"] == "2022-11-30"
    assert result["latest_fit"]["day"] == "2023-01-31"
    assert result["ready_monthly_fits"] == 2 and result["unready_monthly_fits"] == 1


def test_first_replay_snapshot_preserves_group_counts_separately_from_pooled_minimum():
    def fitted(total, energy, industrial, food):
        return dict(ready=True, normal_equation_residual=1e-15, effective_coefficient_change_l2=None,
            training_dates=total, group_distinct_dates=dict(energy_commodities=energy,
                industrial_commodities=industrial, food_commodities=food))
    monthly = {
        "2019-12-31": {name: fitted(57, 5, 2, 2) for name in RIDGE_LAMBDAS},
        "2022-12-30": {name: fitted(57, 41, 38, 38) for name in RIDGE_LAMBDAS},
        "2026-11-30": {name: fitted(57, 57, 57, 57) for name in RIDGE_LAMBDAS}}
    result = summarize_fits(monthly)["ridge_l001"]
    first = result["first_replay_fit"]
    assert first["day"] == "2019-12-31" and first["fit"]["training_dates"] == 57
    assert first["fit"]["group_distinct_dates"] == dict(energy_commodities=5,
        industrial_commodities=2, food_commodities=2)
    assert result["last_training_fit"]["day"] == "2022-12-30"
    assert result["latest_fit"]["day"] == "2026-11-30"


def test_latest_export_covers_full_pool_and_distinguishes_group_win_from_union():
    names = ["MIX", "R1", "R2", "C1", "C2", "BIL"]
    exposures = np.zeros((6, 7))
    exposures[0, :2] = [.5, .5]
    exposures[[1, 2, 5], 0] = 1
    exposures[[3, 4], 1] = 1
    ready = exposures > 0
    ready[-1] = False
    values = np.full((6, 7), np.nan)
    values[:3, 0] = [10, 9, 8]
    values[[0, 3, 4], 1] = [-10, 10, 9]
    scores = {name: values.copy() for name in RECIPES}
    latest = [dict(symbol=symbol, day="2026-11-30", raw_features={f: .1 for f in FACTORS},
        ridge_fit_close="2026-11-30", ridge_ready={name: True for name in RIDGE_LAMBDAS},
        groups={g: dict(ranks=[0]*5 if ready[j, k] else None) for k, g in enumerate(GROUPS) if exposures[j, k] > 0})
        for j, symbol in enumerate(names)]
    selection = dict(families=dict(rank=dict(selected="rank_mean5_top2__monthly"),
        linear=dict(selected="ridge_l01_top_half__monthly")))
    surface = dict(models={"rank_mean5_top2": dict(score="rank_mean5", width="top2"),
        "ridge_l01_top_half": dict(score="ridge_l01", width="top_half")})
    rows = latest_rank_rows(latest, names, exposures, np.ones(6, bool), np.ones(6, bool),
        scores, ready, selection, surface)
    assert len(rows) == 42 and {r["symbol"] for r in rows} == set(names)
    mixed_credit = next(r for r in rows if r["symbol"] == "MIX" and r["group"] == "credit")
    assert not mixed_credit["rank_group_winner"]
    assert mixed_credit["rank_whole_etf_union"] and mixed_credit["rank_carried_exposure"]
    assert all(not r["score_ready"] and r["cash_reference"] for r in rows if r["symbol"] == "BIL")


def test_forecast_error_uses_equal_dates_then_equal_groups_without_fallback():
    rows = [row("2023-01-31", "2023-03-03", recipe="ridge_l1", learned=True),
            row("2023-01-31", "2023-03-03", recipe="ridge_l1", learned=True),
            row("2023-02-28", "2023-03-31", recipe="ridge_l1", learned=True),
            row("2023-03-31", "2023-05-02", recipe="ridge_l1", fallback=True),
            row("2026-11-30", "2026-12-31", recipe="ridge_l1", learned=True)]
    rows[1]["group"] = "equity"
    rows[0]["prediction_mse"], rows[1]["prediction_mse"], rows[2]["prediction_mse"] = .01, .03, .06
    result = aggregate_forecast_errors(rows)["evaluation"]["ridge_l1"]
    assert result["distinct_origins"] == 2 and result["informative_group_origins"] == 3
    assert result["fallback_group_origins_excluded"] == 1
    assert result["equal_date_group_mse"] == pytest.approx(.04)
    assert result["equal_date_group_zero_forecast_mse"] == pytest.approx(.03)
    assert result["relative_zero_forecast_r_squared"] == pytest.approx(-1/3)


def test_forecast_error_rejects_duplicate_origin_group_records():
    item = row("2023-01-31", "2023-03-03", recipe="ridge_l1", learned=True)
    with pytest.raises(ValueError, match="Duplicate"):
        aggregate_forecast_errors([item, dict(item)])
