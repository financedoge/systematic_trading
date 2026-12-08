from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import research_seven_group_momentum as driver


def test_finite_surface_is_explicit_and_duration_is_separate_diagnostic():
    surface=driver.compile_surface()
    assert len(surface['models'])==20 and len(surface['cells'])==80
    assert surface['evaluation_cases']==480 and surface['calibration_cases']==240
    assert not surface['duration_threshold_search'] and surface['paired_duration']['cases']==18
    assert surface['models']['unfiltered']['parent_model']=='seven_sleeves'
    assert surface['models']['score_available']['kind']=='availability_control'


def test_covariance_cannot_see_future_rows():
    close=np.arange(150,dtype=float).reshape(75,2)+100
    expected=driver.covariance_returns(close,65)
    close[66:]=1e12
    np.testing.assert_array_equal(driver.covariance_returns(close,65),expected)
    with pytest.raises(ValueError):driver.covariance_returns(close,62)


def test_common_ready_copies_exact_control_and_asserts_recipe_gaps():
    rng=np.random.default_rng(2);returns=rng.normal(0,.01,(63,3));A=np.eye(7)[[0,1,2]]
    baseline=np.array([.3,.2,.1]);ready=A>0
    scores={name:np.where(ready,0.,np.nan) for name in driver.RECIPES}
    result,audit=driver.build_target_row(['R','C','E'],A,np.ones(3,bool),np.ones(3,bool),returns,scores,ready,baseline,
        projection_cache=driver.portfolio.ProjectionCache())
    np.testing.assert_array_equal(result['unfiltered'],baseline)
    np.testing.assert_array_equal(result['score_available'],baseline)
    assert audit['score_available']['exact_control_copy']
    assert len(result)==20
    scores['rank_r21'][0,0]=np.nan
    with pytest.raises(ValueError,match='readiness differs'):
        driver.validate_common_scores(scores,ready)


def test_availability_control_drops_missing_score_without_changing_baseline():
    rng=np.random.default_rng(4);returns=rng.normal(0,.01,(63,3));A=np.eye(7)[[0,1,2]]
    baseline=np.array([.3,.2,.1]);ready=A>0;ready[0]=False
    scores={name:np.where(ready,0.,np.nan) for name in driver.RECIPES}
    result,audit=driver.build_target_row(['R','C','E'],A,np.ones(3,bool),np.ones(3,bool),returns,scores,ready,baseline,
        projection_cache=driver.portfolio.ProjectionCache())
    np.testing.assert_array_equal(result['unfiltered'],baseline)
    assert result['score_available'][0]==0 and not audit['score_available']['exact_control_copy']


def summary(sharpe,cagr=.1,drawdown=.1,turnover=1):
    return {'sharpe':sharpe,'cagr':cagr,'max_drawdown':drawdown,'annual_turnover':turnover}


def cases(primary,stress=None):
    return {key:{'windows':{'calibration':(primary if key=='5-0' else (stress or primary))}} for key in ('5-0','10-0','5-1')}


def test_family_selection_uses_same_cadence_and_preserves_unqualified_raw_best():
    name='rank_r21_top2__quarterly';other='rank_r63_top2__monthly'
    surface={'score_available__quarterly':cases(summary(1.)), 'score_available__monthly':cases(summary(2.)),
        name:cases(summary(1.06),summary(1.01)),other:cases(summary(2.03),summary(2.01))}
    selected=driver.select_family(surface,'rank')
    assert selected['selected']==name and selected['raw_best_training']==other
    assert selected['eligible_for_incremental_claim']
    surface[name]=cases(summary(1.06),summary(1.))
    selected=driver.select_family(surface,'rank')
    assert selected['selected']==other and not selected['eligible_for_incremental_claim']
    assert selected['operational_decision']=='retain baseline'


def test_family_tie_break_and_return_drawdown_guards():
    a='ridge_l001_top2__monthly';b='ridge_l01_top2__monthly';control='score_available__monthly'
    surface={control:cases(summary(1.)),a:cases(summary(1.2,turnover=2)),b:cases(summary(1.2,turnover=1))}
    assert driver.select_family(surface,'linear')['selected']==b
    surface[b]=cases(summary(1.2,cagr=.094))
    assert driver.select_family(surface,'linear')['selected']==a
    surface[a]=cases(summary(1.2,drawdown=.121))
    assert not driver.select_family(surface,'linear')['eligible_for_incremental_claim']


def test_paired_overrides_and_removed_winners_keep_original_adoption_dates(monkeypatch):
    days=np.array(['2019-12-31','2020-01-02','2020-01-03','2020-01-06'])
    target=np.array([[.2,.2],[.4,.2],[.1,.2],[.1,.2]])
    captured={}
    class Replay:
        def run(self,weights,indices,cost,delay,detailed):
            captured.update(weights=weights.copy(),indices=list(indices));return {},{},0
    monkeypatch.setattr(driver,'_WORKER',({'days':days,'symbols':np.array(['A','B'])},{'unfiltered':target},Replay()))
    monkeypatch.setattr(driver,'result_audit',lambda *args:{})
    expected=driver.adoption_indices(np.column_stack([target,np.zeros(len(days))]),days.tolist(),driver.START,'quarterly_l1_0.10')[0]
    driver.replay_case('unfiltered__quarterly_l1_0.10',5,0,override_tape=np.zeros_like(target))
    assert captured['indices']==expected and captured['weights'].sum()==0
    driver.replay_case('unfiltered__quarterly_l1_0.10',5,0,removed=('A',))
    assert captured['indices']==expected
    np.testing.assert_array_equal(captured['weights'][:,1],target[:,1])
    assert captured['weights'][:,0].sum()==0
