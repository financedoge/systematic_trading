from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import validate_seven_group_entropy as review
import seven_group_momentum_projection_v2 as revised


def test_frozen_parent_stationarity_failure_is_retained():
    rng = np.random.default_rng(review.SEED)
    for _ in range(101):
        matrix = review.synthetic_geometry(rng)
    passed, failure = review.original_attempt(matrix)
    assert passed is None
    assert failure["original_stationarity"] > 1e-6
    assert failure["original_stationarity"] == pytest.approx(1.0392814391302352e-6, rel=.01)
    assert failure["original_optimizer_success"]


def test_randomized_refinement_keeps_parent_passes_and_original_thresholds():
    result = review.validate()
    assert result["status"] == "passed"
    assert result["synthetic_geometries"] == 120
    assert result["original_failures"] >= 1
    assert result["original_successful_budgets_bitwise_preserved"] + result["original_failures"] == 120
    for case in result["synthetic_failures"]:
        assert case["failure"]["original_stationarity"] > 1e-6
        assert case["proof"]["stationarity"] <= 1e-6
        assert case["proof"]["entropy_primal_dual_gap"] <= 1e-8
        assert case["projected_vector_change"] <= 1e-8


def test_independent_certificate_rejects_nonuniform_identical_assets():
    matrix = np.zeros((3, 7))
    matrix[:2, 0] = 1
    matrix[2, 1] = 1
    with pytest.raises(ValueError, match="Independent"):
        review.independent_certificate(matrix, dict(asset_budgets=np.array([.4, .1, .5])))


def test_independent_certificate_rejects_wrong_group_projection():
    matrix = np.eye(7)
    bad = np.full(7, .1)
    bad[0] = .4
    with pytest.raises(ValueError, match="Independent"):
        review.independent_certificate(matrix, dict(asset_budgets=bad))


def test_saved_2025_05_01_geometry_passes_without_changing_quota_or_support():
    profiles = np.array([
        [0, 0, 0, 0, 0, 0, 1],
        [0, 0, 0, 0, .023950517028459573, 0, .9760494829715404],
        [0, 0, 0, 0, 1, 0, 0],
        [0, 0, 0, .09748526151713642, .1212074687977665, .5661770250985054, .2151302445865916],
        [0, 0, 0, 1, 0, 0, 0],
        [0, 0, 1, 0, 0, 0, 0],
        [0, 1, 0, 0, 0, 0, 0],
        [.7077452799633106, .29225472003668934, 0, 0, 0, 0, 0],
        [1, 0, 0, 0, 0, 0, 0]])
    counts = np.array([1, 1, 1, 1, 2, 15, 1, 1, 3])
    case = review.check_geometry(np.repeat(profiles, counts, axis=0), revised, require_failure=True)
    assert case["failure"]["original_stationarity"] > 1e-6
    assert case["proof"]["stationarity"] < 1e-10
    assert abs(case["proof"]["entropy_primal_dual_gap"]) < 1e-12
    assert case["projected_vector_change"] < 1e-12
