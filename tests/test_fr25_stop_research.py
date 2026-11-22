"""Economic/path regressions for the finite stop study; no production mutations."""
from decimal import Decimal as D
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import research_fr25_stops as st
from systematic_trading.backtest.accounting import FxConverter
from systematic_trading.research.momentum_replay import usd_instruments


def fixture():
    obj = st.Study.__new__(st.Study)
    obj.days = pd.bdate_range('2020-01-02', periods=12).strftime('%Y-%m-%d').tolist()
    obj.symbols = ['SPY','GLD','IEF','TLT','EWY']
    close = np.full((12,5), 100.)
    close[2:,0] = 90.
    opens = close.copy()
    opens[2,0] = 100.
    opens[3,0] = 75.  # Full overnight gap, never pretend a fill at the 95 stop.
    obj.a = dict(days=np.array(obj.days),close=close,open=opens)
    obj.prices = {f:[{s:D(str(obj.a[f][i,j])) for j,s in enumerate(obj.symbols)} for i in range(12)]
                  for f in ('open','close')}
    obj.start = 1
    obj.converter = FxConverter({'USD':D(1)})
    obj.members = {s:usd_instruments()[s] for s in obj.symbols}
    obj.levels = {'monthly':np.full(close.shape,np.nan),'fixed-0.05':np.full(close.shape,.05)}
    obj.monthly = {obj.days[1]:{}, obj.days[8]:{}}
    obj.tape = {obj.days[i]:dict(known_through=obj.days[i-1], weights={'SPY':'.4','GLD':'.2'},
                selection={'eligible':['SPY','GLD','EWY','IEF','TLT']}) for i in range(1,12)}
    obj.tape['2020-01-20'] = dict(obj.tape[obj.days[-1]],known_through=obj.days[-1])
    return obj


def test_gap_fill_fresh_rank_quarantine_and_untouched_shares():
    s = fixture(); r = s.run('fixed-0.05')
    exits = [f for f in r['fills'] if f['reason']=='stop']
    assert exits[0]['date']==s.days[3]
    assert next(f for f in exits if f['symbol']=='SPY')['price']=='75.0'
    assert next(f for f in exits if f['quantity']>0)['symbol']=='EWY'
    assert not any(f['symbol']=='GLD' for f in exits)
    assert 'SPY' in r['audit'][2]['excluded']
    assert 'SPY' not in r['audit'][7]['excluded']
    assert not any(f['symbol']=='SPY' and f['quantity']>0 and s.days[3]<=f['date']<s.days[8] for f in r['fills'])


def test_delay_changes_fill_not_decision_ranking():
    s = fixture(); r = s.run('fixed-0.05',delay=1)
    e = next(x for x in r['events'] if x['kind']=='stop')
    f = next(x for x in r['fills'] if x['reason']=='stop')
    assert e['date']==s.days[2] and f['date']==s.days[4]


def test_cash_ablation_and_monthly_control():
    s = fixture()
    cash = s.run('fixed-0.05',cash_exit=True)
    assert not any(f['quantity']>0 and f['reason']=='stop' for f in cash['fills'])
    monthly = s.run('monthly')
    assert all(e['kind']=='monthly' for e in monthly['events'])


def test_future_prices_do_not_change_past_fills():
    a,b=fixture(),fixture()
    b.prices['close'][9]['SPY']=D(1)
    ar,br=a.run('fixed-0.05'),b.run('fixed-0.05')
    assert [f for f in ar['fills'] if f['date']<a.days[9]]==[f for f in br['fills'] if f['date']<a.days[9]]


def test_stop_ratchet_never_loosens_on_continuing_holding():
    s=fixture();s.levels['fixed-0.05'][3:,1]=.25
    r=s.run('fixed-0.05')
    levels=[x['stops']['GLD'] for x in r['audit']]
    assert levels==sorted(levels)


def test_missing_adaptive_data_fails():
    s=fixture();s.levels['fixed-0.05'][1,0]=np.nan
    with pytest.raises(ValueError,match='Insufficient'):
        s.run('fixed-0.05')


def test_thresholds_are_prefix_causal_and_require_full_five_years():
    x=np.exp(np.cumsum(np.random.default_rng(42).normal(0,.01,(1400,2)),axis=0))*100
    y=x.copy();y[1350:]*=2
    a,b=st.thresholds(x),st.thresholds(y)
    for key in a:
        np.testing.assert_allclose(a[key][:1350],b[key][:1350],equal_nan=True)
    assert np.isnan(a['adaptive-1260-1'][:1279]).all()
    assert np.isfinite(a['adaptive-1260-1'][1279:]).all()


def test_equality_triggers_and_final_event_stays_pending():
    s=fixture();s.prices['close'][2]['SPY']=D(95)
    r=s.run('fixed-0.05')
    assert next(e for e in r['events'] if e['kind']=='stop')['date']==s.days[2]
    s=fixture();s.prices['close'][-1]['GLD']=D(80)
    r=s.run('fixed-0.05')
    assert r['pending']['kind']=='stop' and r['pending']['due']==len(s.days)


def test_same_close_exits_cannot_replace_one_another():
    s=fixture();s.prices['close'][2]['GLD']=D(90)
    r=s.run('fixed-0.05')
    event=next(e for e in r['events'] if e['kind']=='stop')
    assert event['stopped']==['GLD','SPY']
    assert all(new not in ['GLD','SPY'] for _,new,_ in event['replacements'])
    assert len({new for _,new,_ in event['replacements'] if new})==2


def test_month_boundary_hit_takes_precedence_over_monthly_target():
    s=fixture();s.prices['close'][7]['GLD']=D(80)
    r=s.run('fixed-0.05')
    event=next(e for e in r['events'] if e['date']==s.days[7])
    assert 'GLD' in event['excluded']
    assert not any(f['date']==s.days[8] and f['symbol']=='GLD' and f['quantity']>0 for f in r['fills'])


def test_pending_exit_survives_month_boundary_during_delay():
    s=fixture();s.prices['close'][6]['GLD']=D(80)
    r=s.run('fixed-0.05',delay=1)
    event=next(e for e in r['events'] if e['date']==s.days[7])
    assert 'GLD' in event['excluded']
    assert any(f['date']==s.days[8] and f['symbol']=='GLD' and f['quantity']<0 for f in r['fills'])


def test_selector_requires_neighbor_and_stress_support():
    base=dict(sharpe=1.,cagr=.1,max_drawdown=.15,annual_turnover=5.)
    good=dict(sharpe=1.1,cagr=.11,max_drawdown=.14,annual_turnover=7.)
    def cases(x):return {s:dict(x) for s in ('5-0','10-0','5-1')}
    surface={'monthly':cases(base),'fixed-0.03':cases(good),'fixed-0.05':cases(base)}
    assert st.select(['fixed-0.03','fixed-0.05'],surface)['selected']=='monthly'
    surface['fixed-0.05']=cases(good)
    assert st.select(['fixed-0.03','fixed-0.05'],surface)['selected']=='fixed-0.03'
    surface['fixed-0.03']['5-1']['cagr']=.08
    assert st.select(['fixed-0.03','fixed-0.05'],surface)['selected']=='monthly'
