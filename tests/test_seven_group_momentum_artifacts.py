"""Independent checker must reject deliberately corrupted causal artifacts."""
from copy import deepcopy
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import seven_group_momentum_models as model
import validate_seven_group_momentum_artifacts as validator


@pytest.fixture(scope='module')
def artifacts():
    all_days=np.arange('2010-01-04','2015-01-01',dtype='datetime64[D]')
    days=all_days[np.is_busday(all_days)][:1100].astype(str)
    t=np.arange(len(days))[:,None];phase=np.arange(5)[None,:]
    close=100*np.exp(.0001*t+.04*np.sin(t/23+phase)+.02*np.sin(t/67+phase*.4))
    A=np.zeros((len(days),5,7));A[:,:2,0]=1;A[:,2:4,1]=1;A[:,4,0]=1
    # Mixed row tests the unequal exposure weights and repeated ETF-date rows.
    A[:,1,:2]=[.7,.3]
    panel=dict(days=days,symbols=np.array(['A','B','C','D','BIL']),close=close,open=close*.999,
        admitted_at_close=np.ones(close.shape,bool),mapping_ready=np.ones(close.shape,bool),exposures=A)
    result=model.prepare_scores(panel)
    scores=dict(days=days,symbols=panel['symbols'],features=result['features'],feature_ready=result['feature_ready'],feature_names=result['feature_names'],
        ready=result['ready'],**result['scores'],**{'ready_'+k:v for k,v in result['ridge_ready'].items()})
    audit={k:v for k,v in result.items() if k not in ('scores','days','symbols','features','feature_names','ready','ridge_ready')}
    return panel,scores,audit


def test_independent_reconstruction_passes_synthetic_provider_artifact(artifacts):
    panel,scores,audit=artifacts
    result=validator.inspect_scores(panel,scores,audit)
    assert result['qualified_fits']>0 and result['maximum_normal_equation_residual']<1e-10


def test_future_fitting_cutoff_is_rejected(artifacts):
    panel,scores,audit=artifacts;audit=deepcopy(audit)
    day=next(day for day,fits in audit['monthly'].items() if fits['ridge_l001']['ready'])
    audit['monthly'][day]['ridge_l001']['maturity_cutoff_index']+=1
    with pytest.raises(ValueError,match='embargo'):
        validator.inspect_scores(panel,scores,audit)


def test_corrupted_saved_coefficient_is_rejected_without_refitting(artifacts):
    panel,scores,audit=artifacts;audit=deepcopy(audit)
    day=next(day for day,fits in audit['monthly'].items() if fits['ridge_l001']['ready'])
    audit['monthly'][day]['ridge_l001']['coefficients'][0]+=.01
    with pytest.raises(ValueError,match='normal equations'):
        validator.inspect_scores(panel,scores,audit)


def test_changed_feature_endpoint_is_rejected(artifacts):
    panel,scores,audit=artifacts;scores=dict(scores,features=scores['features'].copy())
    scores['features'][-1,0,3]+=.001
    with pytest.raises(AssertionError):
        validator.inspect_scores(panel,scores,audit)


def test_missing_entire_origin_group_removes_all_members(artifacts):
    panel,_,_=artifacts;panel=dict(panel,open=panel['open'].copy())
    ref=validator.reference_features(panel)
    origin=next(t for t in ref['origins'] if t>500)
    panel['open'][origin+5,0]=np.nan
    rows=validator.reference_rows(panel,ref,1000)
    assert not any(o==origin and g==0 for o,_,g in rows['observations'])
    assert any(o==origin and g==1 for o,_,g in rows['observations'])
    assert rows['exclusions']['incomplete_origin_group_labels']>0


def test_independent_selection_ties_width_and_mixed_carry():
    symbols=np.array(['MIX','B','A','C'])
    A=np.zeros((4,7));A[:3,0]=1;A[0,:2]=[.5,.5];A[3,1]=1
    ready=A>0;score=np.zeros((4,7));score[0,0]=10;score[0,1]=-10;score[3,1]=10
    union,groups,lost,unready=validator._selected(symbols,A,score,ready,'top_half')
    assert groups['rate']['selected_symbols']==['MIX','A']
    assert groups['credit']['selected_symbols']==['C']
    assert union.tolist()==[True,False,True,True] and lost[0,1]
    assert not unready.any()
