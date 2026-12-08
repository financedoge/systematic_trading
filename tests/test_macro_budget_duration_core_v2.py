"""Synthetic feasibility, covariance and duration-control checks only."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import macro_budget_duration_core_v2 as core


def test_feasible_mixed_profiles_have_maximum_entropy_and_uniform_identical_rows():
    exposure = np.zeros((3, 7))
    exposure[0, 0], exposure[1, 1], exposure[2, :2] = 1., 1., [.5, .5]
    result = core.project_risk_budgets(exposure)
    np.testing.assert_allclose(result['asset_budgets'], 1/3, atol=1e-7)
    np.testing.assert_allclose(result['projected_group_risk'][:2], [.5, .5], atol=1e-8)
    assert result['exact_group_quota_feasible']
    assert result['equality_rank'] == 2
    duplicated = np.vstack([exposure[0], exposure])
    answer = core.project_risk_budgets(duplicated)
    assert answer['asset_budgets'][0] == answer['asset_budgets'][1]
    permutation = [3, 1, 0, 2]
    permuted = core.project_risk_budgets(duplicated[permutation])
    np.testing.assert_allclose(permuted['asset_budgets'], answer['asset_budgets'][permutation], atol=1e-10)


def test_infeasible_group_quotas_report_projection_error_instead_of_claiming_exactness():
    exposure = np.zeros((2, 7))
    exposure[:, :2] = [[.9, .1], [.8, .2]]
    result = core.project_risk_budgets(exposure)
    assert not result['exact_group_quota_feasible']
    np.testing.assert_allclose(result['asset_budgets'], [0, 1], atol=1e-8)
    np.testing.assert_allclose(result['projected_group_risk'][:2], [.8, .2], atol=1e-8)
    np.testing.assert_allclose(result['projection_error'][:2], [.3, -.3], atol=1e-8)
    assert result['projection_dual_gap'] < 1e-8


def test_identical_only_rows_are_unique_uniform_asset_budgets():
    exposure = np.zeros((5, 7))
    exposure[:, :2] = [.7, .3]
    result = core.project_risk_budgets(exposure)
    np.testing.assert_array_equal(result['asset_budgets'], np.full(5, .2))
    assert result['profile_count'] == result['equality_rank'] == 1
    assert not result['exact_group_quota_feasible']


@pytest.mark.parametrize('seed', [5, 17, 29])
def test_redundant_pure_and_mixed_profiles_retain_exact_feasible_quotas(seed):
    mixed = np.random.default_rng(seed).dirichlet(np.ones(7), 4)
    exposure = np.vstack([np.eye(7), np.eye(7)[[2, 2, 2]], mixed])
    result = core.project_risk_budgets(exposure)
    np.testing.assert_allclose(result['projected_group_risk'], 1/7, atol=1e-10)
    assert result['exact_group_quota_feasible']
    assert result['equality_rank'] == 7
    np.testing.assert_allclose(result['asset_budgets'][[2, 7, 8, 9]], result['asset_budgets'][2], atol=1e-12)


@pytest.mark.parametrize('seed', [0, 1, 17])
def test_infeasible_sparse_and_boundary_hulls_pass_global_optimality_check(seed):
    for size, concentration in [(4, np.ones(7)), (10, np.r_[8., np.ones(6)])]:
        exposure = np.random.default_rng(seed).dirichlet(concentration, size)
        result = core.project_risk_budgets(exposure)
        assert result['projection_dual_gap'] <= 1e-8
        assert result['asset_budgets'].sum() == pytest.approx(1)
        assert np.min(result['asset_budgets']) >= 0
        np.testing.assert_allclose(exposure.T@result['asset_budgets'], result['projected_group_risk'], atol=1e-9)


def test_recorded_20200511_geometry_uses_only_feasible_support_and_certifies_entropy():
    import json
    path = Path(__file__).resolve().parents[1]/'research/macro-budget-duration-20261202-v1/target-attempt1-diagnosis.json'
    record = json.loads(path.read_text(encoding='utf8'))
    assert record['day'] == '2020-05-11'
    result = core.project_risk_budgets(record['matrix'])
    assert result['profile_count'] == 7
    assert result['supported_profiles'] == [1, 2, 3, 4, 5, 6]
    assert abs(result['maximum_profile_mass'][0]) <= 1e-12
    assert abs(result['entropy_primal_dual_gap']) < 1e-9
    assert result['entropy_stationarity_residual'] < 1e-6
    np.testing.assert_allclose(result['projected_group_risk'],
        [.152998458992094, .152998458992094, .152998458992094, .152998458992094,
         .062342121563462, .197826812221969, .127837230246193], atol=1e-8)


def test_full_covariance_erc_reconciles_projected_rc_and_missing_group_cash():
    rng = np.random.default_rng(11)
    returns = rng.normal(0, [.008, .012, .018, .025], (63, 4))
    exposure = np.zeros((4, 7))
    exposure[0, 0], exposure[1, 1], exposure[2, 2], exposure[3, :2] = 1., 1., 1., [.6, .4]
    weights, audit = core.allocate(returns, exposure, name_cap=1.)
    np.testing.assert_allclose(audit['achieved_group_risk'], audit['projection']['projected_group_risk'], atol=1e-8)
    assert weights.sum() == pytest.approx(.98*3/7)
    assert audit['reserved_missing_group_cash'] == pytest.approx(.98*4/7)
    assert audit['cash'] == pytest.approx(audit['base_cash']+audit['reserved_missing_group_cash'])
    capped, changed = core.allocate(returns, exposure, name_cap=.02)
    assert np.max(capped) <= .02
    assert changed['cap_cash'] > 0
    assert np.max(np.abs(changed['group_risk_error'])) > 1e-4
    assert changed['cash'] == pytest.approx(changed['base_cash']+changed['reserved_missing_group_cash']+changed['cap_cash'])


def test_empty_universe_is_cash_and_partial_exposures_are_never_normalized():
    weights, audit = core.allocate(np.empty((63, 0)), np.empty((0, 7)))
    assert len(weights) == 0 and audit['cash'] == 1
    with pytest.raises(ValueError, match='already sum to one'):
        core.project_risk_budgets(np.array([[.4, .4, 0, 0, 0, 0, 0]]))


def test_original_strategic_control_is_exact_copy_and_independent_of_new_construction():
    old = np.array([.123456789012345, .876543210987654])
    control = core.original_strategic_target(old)
    np.testing.assert_array_equal(control, old)
    control[0] = 0
    assert old[0] == .123456789012345


def test_duration_cap_only_scales_bonds_and_parks_removed_capital():
    base = np.array([.3, .2, .25, .1])
    bonds, ready = [True, True, False, True], [True, True, False, True]
    loss = [.10, .05, np.nan, .02]
    weights, audit = core.duration_overlay(base, bonds, loss, ready, cap=.02)
    assert audit['stress100bp_norm_before'] == pytest.approx(.042)
    assert audit['stress100bp_norm_after'] == pytest.approx(.02)
    np.testing.assert_allclose(weights[[0, 1, 3]]/base[[0, 1, 3]], .02/.042)
    assert weights[2] == base[2]
    assert audit['cash'] == pytest.approx(1-base.sum()+audit['cap_cash'])
    np.testing.assert_array_equal(audit['availability_only_weights'], base)


def test_availability_control_separates_missingness_from_cap_and_ignores_nonbond_nan():
    base = np.array([.3, .2, .25, .1])
    bonds, ready = [True, True, False, True], [True, False, False, True]
    loss = [.10, np.nan, np.nan, .02]
    availability, control = core.duration_overlay(base, bonds, loss, ready, cap=None)
    assert availability[1] == 0 and control['missing_duration_cash'] == .2
    assert control['cap_cash'] == 0
    actual, capped = core.duration_overlay(base, bonds, loss, ready, cap=.02)
    assert actual[1] == 0 and actual[2] == base[2]
    assert capped['missing_duration_cash'] == control['missing_duration_cash']
    assert capped['cap_cash'] == pytest.approx(availability.sum()-actual.sum())
    with pytest.raises(ValueError, match='nonnegative'):
        core.duration_overlay([.4], [True], [-.1], [True], cap=.02)
