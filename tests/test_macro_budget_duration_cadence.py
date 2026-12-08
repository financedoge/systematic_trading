"""Calendar cadence changes adoption only, not the theoretical signal horizon."""
from datetime import date
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import research_macro_budget_duration as study
import research_macro_weather as parent
from systematic_trading.live.trading_calendar import next_us_trading_day


@pytest.mark.parametrize(('close', 'execution'), [
    ('2022-09-30', '2022-10-03'),
    ('2022-12-30', '2023-01-03'),
    ('2023-06-30', '2023-07-03'),
    ('2024-03-28', '2024-04-01'),
])
def test_quarterly_terminal_decision_uses_shifted_first_session(close, execution):
    assert str(next_us_trading_day(date.fromisoformat(close))) == execution
    assert study.scheduled_boundary(close, execution, 'quarterly')
    # Start earlier in the quarter: terminal row must still be kept as pending.
    preceding = str(np.datetime64(close)-np.timedelta64(1, 'D'))
    _, events = study.adoption_indices(np.full((2, 1), .4), [preceding, close], close, 'quarterly')
    assert events[-1]['known_through'] == close
    assert events[-1]['signal_session'] == execution
    assert events[-1]['calendar']


def test_monthly_control_matches_old_scheduler_and_quarterly_skips_month_boundary():
    days = ['2020-01-29', '2020-01-30', '2020-01-31', '2020-02-03', '2020-02-04']
    weights = np.full((len(days), 2), .3)
    monthly, _ = study.adoption_indices(weights, days, days[1], 'monthly')
    assert monthly == parent.adoption_indices(weights, days, days[1], 'monthly')[0] == [0, 2]
    assert study.adoption_indices(weights, days, days[1], 'quarterly')[0] == [0]


def test_strict_cash_inclusive_trigger_uses_last_adopted_anchor():
    days = ['2020-01-06', '2020-01-07', '2020-01-08', '2020-01-09', '2020-01-10']
    weights = np.array([.4, .45, .450001, .48, .50])[:, None]
    indices, events = study.adoption_indices(weights, days, days[1], 'quarterly_l1_0.10')
    assert indices == [0, 2]
    assert events[1]['distance'] == pytest.approx(.100002)
    weights[:, 0] = [.4, .43, .46, .48, .50]
    assert study.adoption_indices(weights, days, days[1], 'quarterly_l1_0.10')[0] == [0, 2]
    assert study.adoption_indices(weights, days, days[1], 'quarterly_l1_0.20')[0] == [0]


def test_quarterly_adoption_resets_dynamic_anchor():
    days = ['2024-03-27', '2024-03-28', '2024-04-01', '2024-04-02', '2024-04-03']
    weights = np.array([.4, .41, .45, .46, .47])[:, None]
    indices, events = study.adoption_indices(weights, days, days[1], 'quarterly_l1_0.10')
    assert indices == [0, 1, 4]
    assert events[1]['calendar'] and not events[1]['dynamic']
    assert events[2]['dynamic'] and not events[2]['calendar']


def test_cadence_never_rewrites_target_rows_or_extends_signal_horizon():
    days = ['2020-01-29', '2020-01-30', '2020-01-31', '2020-02-03', '2020-02-04']
    weights = np.array([[.2, .3], [.22, .31], [.25, .28], [.27, .30], [.3, .31]])
    original = weights.copy()
    for timing in study.TIMINGS:
        indices, events = study.adoption_indices(weights, days, days[1], timing)
        np.testing.assert_array_equal(weights, original)
        assert [event['known_through'] for event in events] == [days[i] for i in indices]
        assert all(event['signal_session'] == days[i+1] for i,event in zip(indices,events) if i+1 < len(days))
    assert 'no three-month' in study.CADENCE_CONTRACT['signal_horizon']


def test_invalid_levered_and_missing_warmup_inputs_are_rejected():
    days = ['2020-01-02', '2020-01-03']
    with pytest.raises(ValueError, match='prior-close'):
        study.adoption_indices(np.full((2, 1), .4), days, days[0], 'quarterly')
    with pytest.raises(ValueError, match='long-only'):
        study.adoption_indices(np.full((2, 1), 1.01), days, days[1], 'quarterly')


def test_training_timing_compares_quarterly_and_dynamic_against_monthly():
    def row(sharpe):
        return {'windows':{'calibration':dict(sharpe=sharpe, cagr=.07, max_drawdown=.1, annual_turnover=2)}}
    surface = {'model__'+timing:{case:row(1.0) for case in ('5-0', '10-0', '5-1')}
               for timing in study.TIMINGS}
    surface['model__quarterly']['5-0'] = row(1.1)
    surface['model__quarterly']['10-0'] = row(1.01)
    # Equality in one stress is insufficient even when primary qualifies.
    assert study.select_timing(surface, 'model')['selected'] == 'model__monthly'
    surface['model__quarterly']['5-1'] = row(1.01)
    assert study.select_timing(surface, 'model')['selected'] == 'model__quarterly'


def test_synthetic_target_integration_preserves_old_unmapped_risk_and_duration_controls():
    days = ['2019-09-20']
    while days[-1] < '2020-01-06':
        days.append(str(next_us_trading_day(date.fromisoformat(days[-1]))))
    n = len(days)
    rng = np.random.default_rng(17)
    prices = 100*np.cumprod(1+rng.normal(0, .005, (n, 4)), axis=0)
    a = dict(days=np.array(days), symbols=np.array(['SPY', 'TIP', 'AGG', 'BIL']), close=prices,
             admitted_at_close=np.ones((n, 4), dtype=bool))
    exposures = np.zeros((n, 4, 7))
    exposures[:, 0, 2], exposures[:, 1, 3], exposures[:, 3, 0] = 1., 1., 1.
    inputs = dict(exposures=exposures, mapping_ready=np.tile([True, True, False, True], (n, 1)),
        duration_norm=np.tile([np.nan, .3, np.nan, np.nan], (n, 1)),
        duration_ready=np.tile([False, True, False, False], (n, 1)),
        bond_mask=np.array([False, True, True, False]))
    old = np.zeros((n, 4))
    old[:, :3] = [.3, .2, .2]
    weights, audit = study.prepare_target_arrays(a, inputs, [{'day':day} for day in days], old)
    np.testing.assert_array_equal(weights['old_strategic'], old)
    np.testing.assert_array_equal(weights['availability_only'], weights['seven_sleeves'])
    assert np.all(weights['seven_sleeves'][:, 2] == 0)
    last = audit[-1]['models']
    assert last['old_strategic']['unmapped_capital'] == .2
    assert last['old_strategic']['group_risk_and_unmapped_total'] == pytest.approx(1)
    assert last['old_strategic']['unmapped_asset_risk'] != 0
    assert weights['duration_2pct'][-1, 0] == weights['seven_sleeves'][-1, 0]
    assert last['duration_2pct']['duration']['stress100bp_norm_after'] <= .02+1e-12
