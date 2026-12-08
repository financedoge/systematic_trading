from pathlib import Path
import sys
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import macro_budget_duration_core_v2 as parent
import seven_group_momentum_projection_v2 as projection
import seven_group_momentum_portfolio as old_portfolio
import seven_group_momentum_portfolio_v2 as portfolio
import research_seven_group_momentum as old_driver
import research_seven_group_momentum_v2 as driver


def failure_geometry():
    profiles = np.array([
        [0,0,0,0,0,0,1],
        [0,0,0,0,.023950517028459573,0,.9760494829715404],
        [0,0,0,0,1,0,0],
        [0,0,0,.09748526151713642,.1212074687977665,.5661770250985054,.2151302445865916],
        [0,0,0,1,0,0,0], [0,0,1,0,0,0,0], [0,1,0,0,0,0,0],
        [.7077452799633106,.29225472003668934,0,0,0,0,0], [1,0,0,0,0,0,0]])
    return np.repeat(profiles, [1,1,1,1,2,15,1,1,3], axis=0)


def test_recorded_geometry_preserves_all_original_certificates():
    A = failure_geometry()
    with pytest.raises(ValueError, match='primal-dual/KKT'):
        parent.project_risk_budgets(A)
    result = projection.project_risk_budgets(A)
    assert result['original_entropy_stationarity_residual'] > 1e-6
    assert result['entropy_polish_iterations'] == 1
    assert result['entropy_stationarity_residual'] < 1e-10
    assert -1e-9 <= result['entropy_primal_dual_gap'] <= 1e-8
    assert len(result['supported_profiles']) == 9
    np.testing.assert_allclose(A.T@result['asset_budgets'], np.full(7,1/7), atol=1e-14)


def test_parent_success_and_selected_allocations_are_bitwise_unchanged():
    A = np.repeat(np.eye(7), [3,2,5,2,1,1,1], axis=0)
    old = parent.project_risk_budgets(A)
    new = projection.project_risk_budgets(A)
    np.testing.assert_array_equal(old['asset_budgets'], new['asset_budgets'])
    assert new['entropy_polish_iterations'] == 0
    returns = np.random.default_rng(19).normal(0,.01,(63,len(A)))
    selected = np.ones(len(A),bool)
    old_weights, _ = old_portfolio.allocate_selected(returns,A,selected,projection_cache=old_portfolio.ProjectionCache())
    new_weights, _ = portfolio.allocate_selected(returns,A,selected,projection_cache=portfolio.ProjectionCache())
    np.testing.assert_array_equal(old_weights,new_weights)


def test_amended_cache_is_permutation_consistent_and_reconciles_full_erc():
    A = failure_geometry()
    cache = portfolio.ProjectionCache()
    original = cache.project(A)
    order = np.random.default_rng(17).permutation(len(A))
    shuffled = cache.project(A[order])
    np.testing.assert_array_equal(shuffled['asset_budgets'],original['asset_budgets'][order])
    assert cache.misses == 1 and cache.hits == 1 and cache.polished_geometries == 1
    returns = np.random.default_rng(2).normal(0,.01,(63,len(A)))
    weights, audit = portfolio.allocate_selected(returns,A,np.ones(len(A),bool),projection_cache=cache)
    assert weights.sum() <= .98+1e-12 and weights.max() <= .45
    np.testing.assert_allclose(audit['uncapped_group_risk'],np.full(7,1/7),atol=1e-8)


def test_driver_reuses_frozen_surface_selection_and_score_verification():
    assert driver.SURFACE is old_driver.SURFACE
    assert driver.verify_scores is old_driver.verify_scores
    assert driver.select_family is old_driver.select_family
    assert driver.adoption_indices is old_driver.adoption_indices
    assert driver.IMPLEMENTATION_SEAL != old_driver.IMPLEMENTATION_SEAL
    assert driver.IMPLEMENTATION_SEAL.name == 'implementation-seal-v2.json'
    A = np.eye(7)[[0,1,2]]
    returns = np.random.default_rng(2).normal(0,.01,(63,3))
    baseline = np.array([.3,.2,.1]); ready=A>0
    scores = {name:np.where(ready,0.,np.nan) for name in driver.RECIPES}
    args = (['R','C','E'],A,np.ones(3,bool),np.ones(3,bool),returns,scores,ready,baseline)
    old,_ = old_driver.build_target_row(*args,projection_cache=old_portfolio.ProjectionCache())
    new,_ = driver.build_target_row(*args,projection_cache=portfolio.ProjectionCache())
    for model in driver.MODELS:
        np.testing.assert_array_equal(old[model],new[model])


def test_polish_rejects_nonpositive_or_infeasible_start():
    with pytest.raises(ValueError,match='positive feasible'):
        projection.polish_entropy(np.array([0.,1.]),np.ones((1,2)),np.ones(1),np.ones(2))
    with pytest.raises(ValueError,match='positive feasible'):
        projection.polish_entropy(np.array([.2,.2]),np.ones((1,2)),np.ones(1),np.ones(2))
