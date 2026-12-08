"""Small synthetic tests for allocation, availability and completed response labels."""
from copy import deepcopy
from datetime import date, timedelta
import importlib.util
from pathlib import Path

import numpy as np
import pytest

SPEC = importlib.util.spec_from_file_location('macro_weather_portfolio',
    Path(__file__).resolve().parents[1]/'scripts/macro_weather_portfolio.py')
PORT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PORT)


def state(day, growth, inflation):
    return dict(decision=day, known_through=str(date.fromisoformat(day)-timedelta(days=1)),
        growth_score=growth, inflation_acceleration=inflation,
        growth_label=int(growth > 0), inflation_label=int(inflation > 0), state_ready=True)


def forecast(row, ready=True):
    return dict(decision=row['decision'], known_through=row['known_through'], ready=ready,
        model_hash='synthetic-only', probabilities=dict(zip(PORT.ZONES, [.4, .3, .2, .1], strict=True)) if ready else None)


def daily_inputs(count=165):
    # Deliberately synthetic business-day sessions: no real return evidence.
    days = np.busday_offset('2019-08-01', np.arange(count)).astype(str)
    symbols = np.array(['BIL', 'SPY', 'IEF', 'GLD', 'SLV', 'PPLT'])
    t = np.arange(count)[:, None]
    rates = np.array([.00005, .002, -.002, .001, .001, -.001])
    # Positive/negative momentum and imperfectly correlated finite covariance.
    increments = rates+.0002*np.sin(t*.8+np.arange(len(symbols)))
    close = 100*np.exp(np.cumsum(increments, axis=0))
    a = dict(symbols=symbols, days=days, open=close*.999, close=close,
        admitted_at_close=np.ones_like(close, dtype=bool))
    states = {day:state(day, .1, .02) for day in ('2019-12-02', '2020-01-02', '2020-02-03', '2020-03-02')}
    for day,row in states.items():
        row['known_through'] = str(np.busday_offset(day, -1))
    forecasts = {day:forecast(row, ready=day != '2020-02-03') for day,row in states.items()}
    features = {day:dict(known_through=row['known_through']) for day,row in states.items()}
    return a, {}, features, states, forecasts


def monthly_inputs(count=34):
    monthly = [str(date(2017+i//12, 1+i%12, 2)) for i in range(count)]
    days = sorted({str(date.fromisoformat(day)-timedelta(days=1)) for day in monthly} | set(monthly))
    levels = np.zeros((len(days), 3))
    for i,day in enumerate(days):
        m = (date.fromisoformat(day).year-2017)*12+date.fromisoformat(day).month-1
        levels[i] = [100*(1.001)**m, 100*np.exp(.006*m+.025*np.sin(.8*m)), 100*(1.01)**m]
    a = dict(symbols=np.array(['BIL', 'SPY', 'GLD']), days=np.array(days), open=levels,
        close=levels, admitted_at_close=np.ones_like(levels, dtype=bool))
    states = {day:state(day, float(np.sin(i*.7)), float(.02*np.cos(i*.6))) for i,day in enumerate(monthly)}
    forecasts = {day:forecast(row) for day,row in states.items()}
    return a, states, forecasts


def test_weighted_erc_matches_diagonal_closed_form_and_correlated_risk_fractions():
    matrix = np.diag([.01, .04, .09])
    quota = np.array([.2, .3, .5])
    weights, _ = PORT.weighted_erc(matrix, quota)
    expected = np.sqrt(quota/np.diag(matrix))
    assert weights == pytest.approx(expected/expected.sum(), abs=1e-10)
    matrix = np.array([[.04, -.008, .005], [-.008, .02, .003], [.005, .003, .03]])
    weights, _ = PORT.weighted_erc(matrix, quota)
    assert np.all(weights > 0)
    assert PORT.risk_contributions(weights, matrix) == pytest.approx(quota, abs=1e-10)
    with pytest.raises(ValueError):
        PORT.weighted_erc(matrix, [0, .5, .5])


def test_covariance_is_exact_phase1_definition_and_no_missing_fill():
    values = np.arange(126, dtype=float).reshape(63, 2)/10000
    centered = values-values.mean(axis=0)
    sample = (252/62)*centered.T@centered
    expected = .9*sample+.1*np.diag(np.diag(sample))+1e-10*np.eye(2)
    assert np.array_equal(PORT.covariance(values), expected)
    with pytest.raises(ValueError):
        PORT.covariance(values[:-1])
    values[10, 0] = np.nan
    with pytest.raises(ValueError):
        PORT.covariance(values)


def test_rank_quotas_ties_and_unready_are_neutral():
    scores = dict(zip(PORT.GROUP_NAMES, [0., 0., 1., 2., 3., 4., 5.], strict=True))
    result = PORT.rank_quotas(scores, ready=True)
    assert result['ranks']['equities'] == .5
    assert result['multipliers']['other_commodities'] == 1.25
    assert sum(result['quotas'].values()) == pytest.approx(1)
    for result in (PORT.rank_quotas(scores, ready=False),
            PORT.rank_quotas(dict.fromkeys(PORT.GROUP_NAMES, 3.), ready=True)):
        assert list(result['multipliers'].values()) == [1.]*7
        assert list(result['quotas'].values()) == pytest.approx([1/7]*7)


def test_response_uses_completed_next_zone_entry_admission_and_observed_cash():
    a, states, forecasts = monthly_inputs()
    decision = sorted(states)[30]
    # This decision's open is not known. An entry with failed prior-close
    # admission cannot enter the training set even if entry-day admission is true.
    excluded_entry = sorted(states)[5]
    row = list(a['days']).index(excluded_entry)
    a['admitted_at_close'][row-1, 1] = False
    result = PORT.conditional_response(a, states, forecasts, decision)
    response = result['symbols']['SPY']
    assert response['count'] == 28  # 29 completed intervals minus one admission.
    assert response['ready']
    assert response['last_end'] == sorted(states)[29]
    examples = [result['intervals'][i] for i in response['example_indices']]
    assert excluded_entry not in [row['entry'] for row in examples]
    assert all(row['end'] <= states[decision]['known_through'] for row in examples)
    assert all(row['zone'] == PORT._zone(states[row['end']]) for row in examples)
    expected = []
    for row in examples:
        i, j = list(a['days']).index(row['entry']), list(a['days']).index(row['end'])
        expected.append(a['open'][j, 1]/a['open'][i, 1]-a['open'][j, 0]/a['open'][i, 0])
    assert response['unconditional_mean'] == pytest.approx(np.mean(expected))
    assert response['ridge']['ready'] and response['ridge']['count'] == 28
    for zone in PORT.ZONES:
        values = [value for value,row in zip(expected, examples, strict=True) if row['zone'] == zone]
        assert response['shrunk_zone_means'][zone] == pytest.approx(
            (sum(values)+12*np.mean(expected))/(len(values)+12))
    expected_prediction = sum(forecasts[decision]['probabilities'][z]*response['shrunk_zone_means'][z] for z in PORT.ZONES)
    assert response['expected_excess_return'] == pytest.approx(expected_prediction)
    assert response['active_excess_return'] == pytest.approx(expected_prediction-np.mean(expected))


def test_response_never_bridges_missing_month_and_ridge_subset_is_visible():
    a, states, forecasts = monthly_inputs()
    decision = sorted(states)[31]
    first = sorted(states)[2]
    states[first]['growth_score'] = None
    result = PORT.conditional_response(a, states, forecasts, decision)
    assert result['symbols']['SPY']['ridge']['count'] == result['symbols']['SPY']['count']-2
    absent = sorted(states)[12]
    before, after = sorted(states)[11], sorted(states)[13]
    del states[absent]
    del forecasts[absent]
    result = PORT.conditional_response(a, states, forecasts, decision)
    assert result['skipped']['calendar_gap'] == 1
    assert (before, after) not in [(row['entry'], row['end']) for row in result['intervals']]


def test_future_response_perturbation_cannot_change_earlier_response():
    a, states, forecasts = monthly_inputs()
    decision = sorted(states)[28]
    expected = PORT.conditional_response(a, states, forecasts, decision)
    changed, changed_states = deepcopy(a), deepcopy(states)
    for i,day in enumerate(changed['days']):
        if day >= decision:
            changed['open'][i, 1] *= 1+i/100
    for day,row in changed_states.items():
        if day > decision:
            row['growth_score'] = 999.
            row['inflation_label'] = 1-row['inflation_label']
    actual = PORT.conditional_response(changed, changed_states, forecasts, decision)
    assert expected == actual


def test_missing_and_empty_groups_keep_cash_and_caps_do_not_redistribute():
    symbols = ['BIL', 'SPY', 'IEF']
    # Extreme covariance mismatch makes the first available group's allocation
    # exceed its name cap while a second group has a parked momentum allocation.
    group_data = {name:dict(admitted=[], selected=[], covariance_members=[],
        within_weights=[], covariance_weights=[], empty_reason='no_admitted_member')
        for name in PORT.GROUP_NAMES}
    group_data['equities'].update(admitted=['SPY'], selected=['SPY'],
        within_weights=[1.], empty_reason=None)
    group_data['nominal_sovereign'].update(admitted=['IEF'],
        covariance_members=['IEF'], covariance_weights=[1.], empty_reason='no_positive_momentum')
    geometry = dict(groups=group_data, available=['equities', 'nominal_sovereign'],
        covariance=np.diag([.01, .04]))
    quotas = dict.fromkeys(PORT.GROUP_NAMES, 1/7)
    weights, audit = PORT._allocate(geometry, quotas, symbols, [1, 2], np.diag([.01, .04]))
    assert weights[1] == pytest.approx(.98*(2/7)*(2/3))
    assert weights[2] == 0
    assert audit['parked_momentum_cash'] == pytest.approx(.98*(2/7)*(1/3))
    assert audit['reserved_missing_group_cash'] == pytest.approx(.98*5/7)
    assert audit['cash'] == pytest.approx(.02+audit['parked_momentum_cash']+audit['reserved_missing_group_cash'])
    # Seven available group baskets with almost all capital assigned to SPY.
    geometry['available'] = list(PORT.GROUP_NAMES)
    geometry['covariance'] = np.diag([1e-8]+[1.]*6)
    for name in PORT.GROUP_NAMES[2:]:
        group_data[name].update(admitted=['IEF'], empty_reason='no_positive_momentum')
    weights, audit = PORT._allocate(geometry, quotas, symbols, [1, 2], np.diag([.01, .04]))
    assert weights[1] == .45 and weights[2] == 0
    assert audit['cap_cash'] > .52
    assert audit['cash'] == pytest.approx(.55)


def test_daily_targets_carry_latest_unready_month_and_respect_admission():
    a, recipe, features, states, forecasts = daily_inputs()
    # GLD and SLV have nearly equal positive momentum; PPLT is negative.
    result = PORT.prepare_targets(a, recipe, features, states, forecasts)
    day = next(row for row in result['daily'] if row['signal_session'] == '2020-02-03')
    assert day['macro_source'] == '2020-02-03'
    assert not day['macro_forecast_ready'] and day['macro_probabilities'] is None
    assert day['macro_carry_age_days'] == 0
    assert np.array_equal(result['weights']['macro'][day['index']], result['weights']['momentum'][day['index']])
    groups = day['arms']['momentum']['groups']
    assert groups['nominal_sovereign']['selected'] == []
    assert groups['nominal_sovereign']['covariance_members'] == ['IEF']
    assert groups['nominal_sovereign']['parked_momentum_cash'] > 0
    assert set(groups['precious_metals']['selected']) == {'GLD', 'SLV'}
    assert 'PPLT' in day['arms']['strategic']['groups']['precious_metals']['selected']
    assert np.all(result['weights']['strategic'][:, 0] == 0)
    # Unsupported membership drops at that exact close, without changing the past.
    changed = deepcopy(a)
    changed['admitted_at_close'][day['index']:, 3] = False
    second = PORT.prepare_targets(changed, recipe, features, states, forecasts)
    for arm in result['weights']:
        assert np.array_equal(result['weights'][arm][:day['index']], second['weights'][arm][:day['index']])
        assert np.all(second['weights'][arm][day['index']:, 3] == 0)
    assert max(row['macro_source'] for row in result['daily'] if row['macro_source']
        and row['signal_session'] < '2020-03-02') == '2020-02-03'


def test_empty_admitted_universe_is_cash_with_explicit_reserve():
    a, recipe, features, states, forecasts = daily_inputs(130)
    a['admitted_at_close'][:] = False
    result = PORT.prepare_targets(a, recipe, features, states, forecasts)
    for arm in result['weights']:
        assert np.all(result['weights'][arm] == 0)
    for row in result['daily']:
        if row['ready']:
            for audit in row['arms'].values():
                assert audit['cash'] == 1.
                assert audit['reserved_missing_group_cash'] == pytest.approx(.98)
                assert audit['actual_risk_contributions'] == {}


def test_target_prefix_survives_future_price_state_changes_and_response_unready_is_neutral():
    a, recipe, features, states, forecasts = daily_inputs()
    expected = PORT.prepare_targets(a, recipe, features, states, forecasts)
    boundary = list(a['days']).index('2020-02-10')
    changed, changed_states = deepcopy(a), deepcopy(states)
    changed['close'][boundary+1:, 1:] *= np.exp(
        np.arange(len(a['days'])-boundary-1)[:, None]*.01)
    changed['open'][boundary+1:, 1:] *= 1.5
    for day,row in changed_states.items():
        if row['known_through'] > str(a['days'][boundary]):
            row['growth_score'] = 999.
            row['inflation_acceleration'] = -999.
            row['growth_label'], row['inflation_label'] = 1, 0
    actual = PORT.prepare_targets(changed, recipe, features, changed_states, forecasts)
    for arm in expected['weights']:
        assert np.array_equal(expected['weights'][arm][:boundary+1], actual['weights'][arm][:boundary+1])
    assert expected['daily'][:boundary+1] == actual['daily'][:boundary+1]
    ready = [row for row in expected['daily'] if row['ready'] and row['macro_forecast_ready']]
    assert ready
    for row in ready:
        responses = expected['monthly'][row['macro_source']]['response']['symbols']
        assert all(not model['ready'] for model in responses.values())
        assert np.array_equal(expected['weights']['macro'][row['index']],
            expected['weights']['momentum'][row['index']])
