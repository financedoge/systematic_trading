"""Numerical, availability, and state-separation invariants for budget research."""
import importlib.util
from pathlib import Path

import numpy as np
import pytest


_SPEC = importlib.util.spec_from_file_location(
    "sota_budget_core", Path(__file__).resolve().parents[1] / "scripts/sota_budget_core.py")
core = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(core)


def prices():
    # Two series with exact opposite mean-centered covariance and different vol.
    grid = np.arange(63)
    returns = np.column_stack((.01 * np.sin(grid), .02 * np.cos(grid), .03 * np.sin(grid)))
    return np.vstack((np.ones(3), np.cumprod(1 + returns, axis=0))) * 100


def test_parent_preserves_full_final_weights_without_reweighting():
    weights = np.array([.40, .35, .23, 0.])
    actual, diagnostics = core.allocate(weights, [], "parent")
    np.testing.assert_array_equal(actual, weights)
    actual[0] = 0
    assert weights[0] == .4  # Independent return, no caller mutation.
    assert diagnostics["risk_contributions"] is None


def test_erc_uses_correlations_and_reports_capped_risk_imbalance():
    parent = [.33, .33, .32]
    actual, diagnostics = core.allocate(parent, prices(), "erc")
    assert actual.sum() == pytest.approx(.98)
    assert actual.max() <= .45 + 1e-12
    assert diagnostics["cap_binding"]
    assert diagnostics["maximum_rc_error"] > 1e-4
    assert diagnostics["minimum_covariance_eigenvalue"] > 0
    assert sum(diagnostics["risk_contributions"]) == pytest.approx(1.)
    uncapped, diagnostic_uncapped = core.allocate(parent, prices(), "erc", cap=1.)
    assert diagnostic_uncapped["maximum_rc_error"] < 1e-9
    inverse = 1 / np.std(prices()[1:] / prices()[:-1] - 1, axis=0, ddof=1)
    inverse *= .98 / inverse.sum()
    assert not np.allclose(uncapped, inverse, atol=1e-3)


def test_erc_never_adds_unselected_asset_and_preserves_gross():
    history = prices()
    history[:, 1] = np.nan  # An unselected asset cannot alter the selected covariance.
    actual, diagnostics = core.allocate([.3, 0., .4], history, "erc")
    assert actual[1] == 0
    assert actual.sum() == pytest.approx(.7)
    assert diagnostics["selected"] == [0, 2]


def test_constant_and_duplicate_series_are_stabilized():
    constant = np.full((64, 3), 100.)
    actual, diagnostic = core.allocate([.3, .3, .3], constant, "erc")
    np.testing.assert_allclose(actual, [.3, .3, .3])
    assert diagnostic["minimum_covariance_eigenvalue"] > 0
    duplicate = np.repeat(prices()[:, :1], 3, axis=1)
    actual, diagnostic = core.allocate([.3, .3, .3], duplicate, "erc")
    np.testing.assert_allclose(actual, [.3, .3, .3], atol=1e-9)


def test_only_declared_63_return_window_enters_covariance():
    history = prices()
    prefixed = np.vstack((np.full((10, 3), 1e6), history))
    direct, _ = core.allocate([.3, .3, .3], history, "erc")
    extended, _ = core.allocate([.3, .3, .3], prefixed, "erc")
    np.testing.assert_array_equal(direct, extended)
    with pytest.raises(ValueError, match="64"):
        core.allocate([.3, .3, .3], history[1:], "erc")
    history[-1, 0] = np.nan
    with pytest.raises(ValueError, match="imputation"):
        core.allocate([.3, .3, .3], history, "erc")


def test_cash_only_and_single_name_edges():
    cash, diagnostics = core.allocate([0., 0.], [], "erc")
    np.testing.assert_array_equal(cash, [0., 0.])
    assert diagnostics["gross"] == 0
    single, diagnostic = core.allocate([.4, 0., 0.], prices(), "erc")
    np.testing.assert_array_equal(single, [.4, 0., 0.])
    assert diagnostic["risk_contributions"] == [1.]


def test_shadow_drifts_cash_and_exited_assets_without_actual_fee_input():
    budget = np.array([.4, .4, .2])
    # The first asset is exited in the actual ledger. Its shadow still earns 10%.
    expected = np.array([.44, .4, .2]) / 1.04
    np.testing.assert_allclose(core.drift_budget(budget, [.10, 0.]), expected)
    np.testing.assert_array_equal(budget, [.4, .4, .2])
    np.testing.assert_array_equal(core.drift_budget([0., 0., 1.], [.5, -.5]), [0., 0., 1.])


def test_eligibility_is_not_daily_top_six_selection():
    observation = dict(eligible=["SPY", "QQQ", "TLT"], selected=["TLT"], fallback=False)
    np.testing.assert_array_equal(core.allowed_mask(["SPY", "QQQ", "TLT"], observation), [True, True, True])
    observation["fallback"] = True
    np.testing.assert_array_equal(core.allowed_mask(["SPY", "QQQ", "TLT"], observation), [False, False, True])
    observation["eligible"] = ["SPY"]
    np.testing.assert_array_equal(core.allowed_mask(["SPY", "QQQ", "TLT"], observation), [False, False, False])


def test_unavailable_eligibility_never_becomes_false_or_filled():
    with pytest.raises(ValueError, match="Complete"):
        core.allowed_mask(["SPY"], {"eligible": ["SPY"]})
    with pytest.raises(ValueError, match="universe"):
        core.allowed_mask(["SPY"], {"eligible": ["TLT"], "fallback": False})


def test_qis_momentum_gate_strict_zero_and_treasury_exemption():
    history = np.full((21, 5), 100.)
    history[-1] = [101., 100., 99., 98., 97.]
    symbols = ["SPY", "GLD", "HYG", "IEF", "TLT"]
    np.testing.assert_array_equal(core.momentum_mask(symbols, history), [True, False, False, True, True])
    np.testing.assert_array_equal(core.momentum_mask(symbols, history, ()), [True, False, False, False, False])
    with pytest.raises(ValueError, match="window"):
        core.momentum_mask(symbols, history[:-1])
    history[5, 3] = np.nan  # Exempt Treasury still requires supported data.
    with pytest.raises(ValueError, match="imputation"):
        core.momentum_mask(symbols, history)


def test_qis_momentum_matches_existing_time_series_provider():
    from datetime import date, timedelta
    from decimal import Decimal
    from types import SimpleNamespace
    from systematic_trading.signals.trend import TimeSeriesMomentumOverlay

    history = prices()[-21:]
    symbols = ["SPY", "GLD", "HYG"]
    dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(21)]
    context = SimpleNamespace(as_of=dates[-1] + timedelta(days=1), bars_by_symbol={
        s: [SimpleNamespace(trade_date=day, close=Decimal(str(history[i, j])))
            for i, day in enumerate(dates)] for j, s in enumerate(symbols)})
    provider = TimeSeriesMomentumOverlay(lookback_bars=20)
    expected = [provider._momentum(s, context) > 0 for s in symbols]
    np.testing.assert_array_equal(core.momentum_mask(symbols, history, ()), expected)


def test_dynamic_rebuild_includes_cash_uses_adopted_anchor_and_strict_threshold():
    monthly = {"2026-01-02", "2026-02-02"}
    anchor = np.array([.4, .3, .3])
    assert core.rebuild_due("2026-01-02", monthly, anchor, None)
    assert not core.rebuild_due("2026-01-05", monthly, [.45, .3, .25], anchor, .10)
    # The intermediate theoretical target was never adopted; cumulative movement
    # remains measured against .4, not against yesterday's .45.
    assert core.rebuild_due("2026-01-06", monthly, [.46, .3, .24], anchor, .10)
    assert not core.rebuild_due("2026-01-06", monthly, [.46, .3, .24], anchor, None)
    assert core.rebuild_due("2026-02-02", monthly, anchor, anchor, None)
    np.testing.assert_array_equal(anchor, [.4, .3, .3])


@pytest.mark.parametrize("bad", [[-.1, .3], [float("nan"), .3], [.7, .4]])
def test_invalid_weights_fail_closed(bad):
    with pytest.raises(ValueError):
        core.allocate(bad, [], "parent")


def test_invalid_full_budget_returns_or_threshold_fail_closed():
    with pytest.raises(ValueError, match="sum to one"):
        core.drift_budget([.3, .3, .3], [.1, .1])
    with pytest.raises(ValueError, match="returns"):
        core.drift_budget([.3, .3, .4], [-1., .1])
    with pytest.raises(ValueError, match="threshold"):
        core.rebuild_due("2026-01-02", [], [.3, .3, .4], None, 0)
