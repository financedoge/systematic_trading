"""Report guards and hindsight diagnostics preserve the frozen selection rule."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import report_seven_group_momentum as report


def metrics(sharpe,cagr=.1,drawdown=.1,turnover=1.):
    return dict(sharpe=sharpe,cagr=cagr,max_drawdown=drawdown,annual_turnover=turnover)


def guard_surface():
    windows=('evaluation','early','later','2023','2024','2025','2026')
    base=metrics(.5)
    candidate=metrics(.5+.05,cagr=base['cagr']-.005,drawdown=base['max_drawdown']+.02)
    return {name:{case:dict(windows={window:deepcopy(row) for window in windows})
        for case in ('5-0','10-0','5-1')}
        for name,row in (('control',base),('candidate',candidate))}


def test_guard_boundaries_match_frozen_direct_metric_comparisons():
    result=report.paired_guards(guard_surface(),'candidate','control')
    assert result['passed']


def test_stress_requires_strict_sharpe_improvement():
    surface=guard_surface()
    surface['candidate']['10-0']['windows']['evaluation']['sharpe']=.5
    result=report.paired_guards(surface,'candidate','control')
    assert not result['passed'] and not result['cases']['10-0']['passed']


def test_single_guard_failure_is_not_hidden_by_another_period():
    surface=guard_surface()
    surface['candidate']['5-0']['windows']['evaluation']['max_drawdown']=.121
    assert not report.paired_guards(surface,'candidate','control')['passed']


def test_hindsight_winner_does_not_replace_training_choice(tmp_path,monkeypatch):
    monkeypatch.setattr(report.st,'OUT',tmp_path)
    monkeypatch.setattr(report.st,'write',lambda *_:None)
    monkeypatch.setattr(report,'write_csv',lambda *_:None)
    names=('unfiltered__monthly','rank_a__monthly','rank_b__monthly','ridge_a__monthly')
    protocol=dict(cells={name:dict(model=name.split('__')[0],timing='monthly') for name in names})
    calibration={name:{'5-0':dict(windows=dict(calibration=metrics(value)))} for name,value in zip(names,[.5,2.,1.,1.5],strict=True)}
    surface={name:{'5-0':dict(windows=dict(evaluation=metrics(value)))} for name,value in zip(names,[.5,.1,3.,.2],strict=True)}
    selected=dict(baseline=names[0],rank=names[1],linear=names[3]);frozen=deepcopy(selected)
    result=report.overfit_audit(protocol,calibration,surface,selected)
    assert selected==frozen
    assert result['families']['rank']['training_selected']['cell']==names[1]
    assert result['families']['rank']['hindsight_evaluation_winner']['cell']==names[2]
    assert result['families']['rank']['evaluation_sharpe_gap']==pytest.approx(2.9)


def test_rank_correlation_uses_average_ties_not_shared_lexical_order(tmp_path,monkeypatch):
    monkeypatch.setattr(report.st,'OUT',tmp_path)
    monkeypatch.setattr(report.st,'write',lambda *_:None)
    monkeypatch.setattr(report,'write_csv',lambda *_:None)
    names=('unfiltered__monthly','rank_a__monthly','rank_b__monthly','ridge_a__monthly')
    protocol=dict(cells={name:dict(model=name.split('__')[0],timing='monthly') for name in names})
    calibration={name:{'5-0':dict(windows=dict(calibration=metrics(value)))} for name,value in zip(names,[1.,1.,2.,2.],strict=True)}
    surface={name:{'5-0':dict(windows=dict(evaluation=metrics(value)))} for name,value in zip(names,[1.,2.,1.,2.],strict=True)}
    selected=dict(baseline=names[0],rank=names[1],linear=names[3])
    result=report.overfit_audit(protocol,calibration,surface,selected)
    assert result['train_later_rank_correlation']==pytest.approx(0.,abs=1e-15)


def test_held_risk_uses_current_close_readiness_while_target_remains_prior_close():
    days=['2019-12-31','2020-01-02','2020-01-03']
    data=SimpleNamespace(symbols=['A','BIL','URTH'],days=days,day_index={day:i for i,day in enumerate(days)})
    result=dict(paths=[dict(date=days[1])],audit=[dict(held_weights={'A':.25})],
        schedule={days[1]:dict(targets=[dict(symbol='A',target_weight=.3)])})
    exposure=np.zeros((3,2,7));exposure[0,0,0]=1
    qualified=dict(bond_mask=np.array([True,False]),duration_ready=np.array([[True,False],[False,False],[False,False]]),
        duration_norm=np.array([[.2,np.nan],[np.nan,np.nan],[np.nan,np.nan]]),exposures=exposure,
        mapping_ready=np.array([[True,False],[False,False],[False,False]]))
    tape=np.array([[.3,0],[.2,0],[.1,0]])
    audit=[dict(models=dict(model=dict(achieved_group_risk=np.zeros(7)))) for _ in days]
    row=report.states(data,result,'model',{'model':tape},qualified,dict(days=np.array(days)),audit)[0]
    np.testing.assert_array_equal(row['target'],[.3,0])
    assert row['known_held_rate_norm']==0 and row['missing_held_duration']==.25
    assert row['held_unmapped']==.25 and row['group_held'].sum()==0
    assert row['group_target'][0]==.3 and row['source_close']==days[0]
