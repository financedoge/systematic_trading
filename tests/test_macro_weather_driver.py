"""Frozen target timing, delayed whole-unit sizing and independent contribution audit."""
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import research_macro_weather as driver
from run_range_breakout import Replay


def test_strict_trigger_includes_residual_cash():
    days = ['2019-12-31','2020-01-02','2020-01-03','2020-01-06']
    weights = np.array([[.4],[.45],[.450001],[.46]])
    indices, events = driver.adoption_indices(weights, days, '2020-01-02', '0.10')
    assert indices == [0,2]
    assert events[-1]['distance'] == pytest.approx(.100002)
    assert driver.adoption_indices(weights, days, '2020-01-02', 'monthly')[0] == [0]


def test_anchor_is_last_adopted_target_not_yesterdays_target():
    days = ['2019-12-31','2020-01-02','2020-01-03','2020-01-06','2020-01-07']
    weights = np.array([[.4],[.43],[.46],[.48],[.50]])
    indices, _ = driver.adoption_indices(weights, days, '2020-01-02', '0.10')
    assert indices == [0,2]  # Small successive moves accumulate against .40, then .46.


def test_monthly_rebuild_remains_mandatory_and_resets_anchor():
    days = ['2020-01-29','2020-01-30','2020-01-31','2020-02-03','2020-02-04']
    weights = np.array([[.4],[.41],[.42],[.46],[.47]])
    indices, events = driver.adoption_indices(weights, days, '2020-01-30', '0.10')
    assert indices == [0,2]
    assert events[1]['monthly'] is True
    assert events[1]['signal_session'] == '2020-02-03'


def delayed_fixture():
    days = np.array(['2019-12-31','2020-01-02','2020-01-03','2020-01-06'])
    arrays = dict(days=days, symbols=np.array(['SPY']),
                  open=np.array([[100.],[102.],[110.],[109.]]),
                  close=np.array([[100.],[105.],[112.],[111.]]),
                  urth_open=np.full(4,50.),urth_close=np.full(4,50.))
    recipe = dict(universeMembers=[dict(symbol=s,name=s,asset_class='etf',exchange='NYSE',
                                       quote_currency='USD',country='US') for s in ('SPY','URTH')])
    replay = Replay(arrays,recipe,'2020-01-02')
    weights = np.array([[.4,0.],[.1,0.],[.1,0.],[.1,0.]])
    events = [dict(index=0,known_through='2019-12-31',signal_session='2020-01-02',monthly=True,distance=None)]
    return replay,weights,events


def test_delayed_execution_keeps_target_but_sizes_at_previous_execution_close():
    replay,weights,events = delayed_fixture()
    compact,economic,_ = replay.run(weights,[0],5,1,detailed=True)
    fills = economic['fills']
    assert len(fills) == 1
    assert fills[0]['date'] == '2020-01-03'
    assert fills[0]['quantity'] == int(D(400_000)/D(105))
    assert fills[0]['quantity'] != int(D(400_000)/D(100))
    result = driver.result_audit(compact,economic,weights,[0],events,replay,1)
    schedule = result['schedule']['2020-01-03']
    assert schedule['known_through'] == '2019-12-31'
    assert schedule['reference_session'] == '2020-01-02'
    assert schedule['targets'] == [dict(symbol='SPY',target_weight='0.4')]
    assert result['paths'][0]['contribution'] == [0.,0.]
    assert sum(sum(row['contribution']) for row in result['paths']) == pytest.approx(
        result['paths'][-1]['nav']-1_000_000,abs=.000001)
    assert result['audit'][-1]['quantities'] == {'SPY':fills[0]['quantity']}
    corrupted = deepcopy(economic)
    corrupted['nav'][-1]['cash'] = str(D(corrupted['nav'][-1]['cash'])+D('.01'))
    with pytest.raises(ValueError,match='cash/quantity audit'):
        driver.result_audit(compact,corrupted,weights,[0],events,replay,1)


def test_terminal_signal_is_recorded_pending_without_fake_fill():
    replay,weights,events = delayed_fixture()
    indices = [0,3]
    events.append(dict(index=3,known_through='2020-01-06',signal_session='2020-01-07',monthly=False,distance=.6))
    compact,economic,_ = replay.run(weights,indices,5,1,detailed=True)
    result = driver.result_audit(compact,economic,weights,indices,events,replay,1)
    assert len(result['pending']) == 1
    assert result['pending'][0]['known_through'] == '2020-01-06'
    assert len(result['fills']) == 1


def test_timing_selection_requires_same_arm_stress_guards():
    surface = {}
    for timing,sharpes in [('monthly',(1.,1.,1.)),('0.10',(1.10,1.01,1.01)),('0.20',(1.20,1.1,.99))]:
        surface['macro__'+timing] = {scenario:dict(windows=dict(calibration=dict(
            sharpe=sharpe,cagr=.06,max_drawdown=.1,annual_turnover=5.)))
            for scenario,sharpe in zip(('5-0','10-0','5-1'),sharpes,strict=True)}
    assert driver.select_timing(surface,'macro')['selected'] == 'macro__0.10'
    surface['macro__0.10']['5-0']['windows']['calibration']['sharpe'] = 1.04
    assert driver.select_timing(surface,'macro')['selected'] == 'macro__monthly'
