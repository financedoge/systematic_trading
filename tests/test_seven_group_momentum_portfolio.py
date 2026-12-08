from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import seven_group_momentum_portfolio as portfolio
import macro_budget_duration_core_v2 as parent


def inputs(names):
    n=len(names);A=np.zeros((n,7));A[:,0]=1
    return A,np.zeros((n,7)),np.ones((n,7),dtype=bool),np.ones(n,dtype=bool),np.ones(n,dtype=bool)


def test_mixed_fund_keeps_whole_exposure_when_it_loses_other_group():
    names=['MIX','RATE1','RATE2','CREDIT1','CREDIT2'];A,scores,ready,admitted,mapped=inputs(names)
    A[0,:2]=[.5,.5];A[3:,:2]=[0,1]
    scores[:,0]=[10,9,8,0,0];scores[:,1]=[-10,0,0,10,9]
    selected,audit=portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')
    assert selected.tolist()==[True,True,False,True,True]
    assert audit['assets'][0]['won_groups']==['rate']
    assert audit['assets'][0]['carried_lost_groups']==['credit']
    assert audit['assets'][0]['exposures']=={'rate':.5,'credit':.5}
    assert audit['carried_lost_group_exposures']==1


def test_score_readiness_is_group_specific_and_union_carry_is_explicit():
    names=['MIX','RATE'];A,scores,ready,admitted,mapped=inputs(names);A[0,:2]=[.5,.5]
    ready[0,1]=False;scores[0,1]=np.nan
    selected,audit=portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')
    assert selected[0] and audit['assets'][0]['carried_unready_score_groups']==['credit']
    assert audit['groups']['credit']['candidate_count']==0
    assert audit['available_groups_after'][1]


def test_widths_ceiling_and_lexical_ties_are_order_invariant():
    names=['E','C','D','B','A'];args=inputs(names)
    selected,_=portfolio.select_union(names,*args,width='top2')
    assert {names[i] for i in np.flatnonzero(selected)}=={'A','B'}
    selected,_=portfolio.select_union(names,*args,width='top_half')
    assert {names[i] for i in np.flatnonzero(selected)}=={'A','B','C'}


def test_negative_scores_remain_cross_sectional_and_benchmarks_cannot_win():
    names=['A','B','BIL','URTH'];A,scores,ready,admitted,mapped=inputs(names)
    scores[:2]=-10;scores[2:]=100
    selected,audit=portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')
    assert selected.tolist()==[True,True,False,False]
    assert not audit['absolute_momentum_filter']


def test_no_ready_score_no_imputation_or_hidden_membership():
    names=['A','B'];A,scores,ready,admitted,mapped=inputs(names);ready[:]=False;scores[:]=np.nan
    selected,audit=portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')
    assert not selected.any() and audit['groups_lost_after_selection']==['rate']
    ready[0,0]=True
    with pytest.raises(ValueError,match='finite'):portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')


def test_mapping_failure_excludes_whole_etf_and_invalid_ready_mapping_rejected():
    names=['A','B'];A,scores,ready,admitted,mapped=inputs(names);A[0]=0;mapped[0]=False
    selected,_=portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2');assert selected.tolist()==[False,True]
    mapped[0]=True
    with pytest.raises(ValueError,match='sum to one'):portfolio.select_union(names,A,scores,ready,admitted,mapped,width='top2')


def test_allocation_matches_parent_for_selected_complete_rows_without_fractional_trade():
    rng=np.random.default_rng(12);history=rng.normal(0,.01,(63,4));A=np.eye(7)[[0,1,2,0]];A[3,:2]=[.4,.6];selected=np.array([True,True,False,True])
    expected,diag=parent.allocate(history[:,selected],A[selected])
    actual,audit=portfolio.allocate_selected(history,A,selected)
    np.testing.assert_array_equal(actual[selected],expected);assert actual[2]==0
    np.testing.assert_array_equal(audit['selected_exposures'],A[selected])
    np.testing.assert_allclose(audit['achieved_group_risk'],diag['achieved_group_risk'])


def test_empty_selection_is_cash_and_baseline_is_exact_copy():
    actual,audit=portfolio.allocate_selected(np.zeros((63,2)),np.zeros((2,7)),[False,False])
    assert actual.sum()==0 and audit['cash']==1
    original=np.array([.45,.3,.1]);copied=portfolio.original_unfiltered_target(original)
    np.testing.assert_array_equal(copied,original);copied[0]=0;assert original[0]==.45


def test_projection_cache_remaps_identities_preserves_counts_and_math():
    rng=np.random.default_rng(101)
    A=np.eye(7)[[2,0,1,0,2,1]];A[0]=np.array([.6,.4,0,0,0,0,0])
    history=rng.normal(0,.01,(63,len(A)));cache=portfolio.ProjectionCache(maximum_entries=2)
    expected,reference=parent.allocate(history,A)
    actual,audit=portfolio.allocate_selected(history,A,np.ones(len(A),bool),projection_cache=cache)
    np.testing.assert_allclose(actual,expected,rtol=0,atol=1e-14)
    permutation=np.array([4,2,1,5,0,3])
    shuffled,details=portfolio.allocate_selected(history[:,permutation],A[permutation],np.ones(len(A),bool),projection_cache=cache)
    expected_shuffled,_=parent.allocate(history[:,permutation],A[permutation])
    np.testing.assert_allclose(shuffled,expected_shuffled,rtol=0,atol=1e-14)
    np.testing.assert_allclose(details['projection']['asset_budgets'],reference['projection']['asset_budgets'][permutation])
    assert cache.hits==1 and cache.misses==1
    # Different multiplicity is a different entropy objective and cache key.
    cache.project(A[:-1]);assert cache.misses==2
    # Caller mutation cannot corrupt a subsequently reused cached certificate.
    details['projection']['asset_budgets'][:]=0
    assert cache.project(A)['asset_budgets'].sum()==pytest.approx(1)
