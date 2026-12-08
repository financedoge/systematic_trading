"""Independent numerical-only validation of the versioned entropy refinement.

Uses synthetic exposure geometry and the saved pre-outcome failure. It never
reads prices/returns, constructs portfolio targets or computes performance.
"""
from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
import importlib
import json
from pathlib import Path

import numpy as np
import scipy
from scipy.optimize import linprog

import macro_budget_duration_core_v2 as original


ROOT = Path(__file__).resolve().parents[1]
STUDY = "seven-group-momentum-20261203-v1"
SEED = 20261203
GEOMETRIES = 120


def synthetic_geometry(rng):
    profiles = list(np.eye(7))
    for ids in ([0, 1], [4, 5, 6], [4, 6]):
        row = np.zeros(7)
        row[ids] = rng.dirichlet(np.ones(len(ids)))
        profiles.append(row)
    counts = rng.integers(1, 8, len(profiles))
    return np.repeat(np.array(profiles), counts, axis=0)


def original_attempt(matrix):
    try:
        return original.project_risk_budgets(matrix), None
    except ValueError as exc:
        if str(exc) != "Maximum entropy failed primal-dual/KKT certificate":
            raise
        traceback = exc.__traceback__
        while traceback.tb_next:
            traceback = traceback.tb_next
        state = traceback.tb_frame.f_locals
        if not Path(traceback.tb_frame.f_code.co_filename).samefile(original.__file__):
            raise ValueError("Unexpected failure source") from exc
        return None, dict(exception=str(exc), original_stationarity=state["stationarity"],
            original_entropy_gap=state["entropy_gap"], original_optimizer_success=state["optimizer_success"],
            original_optimizer_message=state["optimizer_message"],
            original_iterations=state["entropy_iterations"],
            projected_group_risk=np.asarray(state["target"]).tolist(),
            support=list(map(int, state["support"])),
            maximum_profile_mass=list(map(float, state["maximum_mass"])),
            profiles=np.asarray(state["profiles"]).tolist(),
            multiplicity=np.asarray(state["multiplicity"]).tolist(),
            pre_refinement_profile_mass=np.asarray(state["solution"]).tolist())


def independent_certificate(matrix, result, *, prove_support=False):
    """Rebuild profile entropy and an equality dual from returned asset budgets."""
    matrix = np.asarray(matrix, dtype=float)
    budgets = np.asarray(result["asset_budgets"], dtype=float)
    profiles, inverse, counts = np.unique(matrix, axis=0, return_inverse=True, return_counts=True)
    mass = np.bincount(inverse, weights=budgets, minlength=len(profiles))
    target = matrix.T@budgets
    available = np.any(matrix > 0, axis=0)
    desired = available/available.sum()
    full = np.vstack([np.ones(len(profiles)), profiles.T])
    rhs = np.r_[1., target]
    support = np.flatnonzero(mass > 0)
    face, p, multiplicity = full[:, support], mass[support], counts[support]
    gradient = np.log(p/multiplicity)+1
    multiplier = np.linalg.lstsq(face.T, -gradient, rcond=None)[0]
    stationarity = float(np.max(np.abs(gradient+face.T@multiplier)))
    primal = float(np.max(np.abs(full@mass-rhs)))
    negative_entropy = float(np.sum(p*np.log(p/multiplicity)))
    dual = -float(np.sum(multiplicity*np.exp(-1-face.T@multiplier)))-float(multiplier@rhs)
    gap = negative_entropy-dual
    projection_gradient = profiles@(target-desired)
    projection_gap = float(mass@projection_gradient-np.min(projection_gradient))
    uniformity = float(np.max(np.abs(budgets-mass[inverse]/counts[inverse])))
    if (np.any(budgets < 0) or primal > 1e-8 or stationarity > 1e-6
            or not -1e-9 <= gap <= 1e-8 or projection_gap > 1e-8 or uniformity > 1e-12):
        raise ValueError("Independent unchanged-tolerance entropy certificate failed")
    support_proof = None
    if prove_support:
        maxima = []
        for i in range(len(profiles)):
            objective = np.zeros(len(profiles))
            objective[i] = -1
            fit = linprog(objective, A_eq=full, b_eq=rhs, bounds=(0, 1), method="highs",
                options=dict(primal_feasibility_tolerance=1e-9, dual_feasibility_tolerance=1e-9))
            if not fit.success:
                raise ValueError("Independent support LP failed")
            maxima.append(float(fit.x[i]))
        supported = np.array(maxima) > 1e-12
        if not np.array_equal(supported, mass > 0):
            raise ValueError("Refinement changed LP-proven feasible support")
        support_proof = dict(maximum_profile_mass=maxima, supported_profiles=np.flatnonzero(supported).tolist())
    return dict(stationarity=stationarity, entropy_primal_dual_gap=gap,
        primal_residual=primal, projection_simplex_dual_gap=projection_gap,
        identical_profile_asset_uniformity_error=uniformity,
        asset_entropy=-negative_entropy, projected_group_risk=target.tolist(), support_proof=support_proof)


def check_geometry(matrix, revised, *, require_failure=False):
    old, failure = original_attempt(matrix)
    if require_failure and failure is None:
        raise ValueError("Saved pre-amendment geometry no longer reproduces original failure")
    result = revised.project_risk_budgets(matrix)
    proof = independent_certificate(matrix, result, prove_support=failure is not None)
    if old is not None:
        if not np.array_equal(result["asset_budgets"], old["asset_budgets"]):
            raise ValueError("Previously successful parent allocation changed")
        return dict(original_passed=True, bitwise_parent_budgets=True, proof=proof)
    change = float(np.max(np.abs(np.array(failure["projected_group_risk"])-proof["projected_group_risk"])))
    if change > 1e-8:
        raise ValueError("Numerical amendment changed the original projected group-risk target")
    return dict(original_passed=False, failure=failure, projected_vector_change=change,
        exposures=np.asarray(matrix).tolist(), proof=proof)


def validate(revised_name="seven_group_momentum_projection_v2", *, actual_path=None):
    revised = importlib.import_module(revised_name)
    rng = np.random.default_rng(SEED)
    failures, residuals = [], []
    parent_preserved = 0
    for trial in range(GEOMETRIES):
        case = check_geometry(synthetic_geometry(rng), revised)
        residuals.append(case["proof"])
        if case["original_passed"]:
            parent_preserved += 1
        else:
            failures.append(dict(trial=trial, **case))
    actual = None
    if actual_path is not None:
        actual_path = Path(actual_path)
        with np.load(actual_path, allow_pickle=False) as saved:
            if not {"exposures", "profiles", "counts"} <= set(saved.files):
                raise ValueError("Saved failure requires explicit exposures/profiles/counts keys")
            profiles, counts = np.unique(saved["exposures"], axis=0, return_counts=True)
            if not np.array_equal(profiles, saved["profiles"]) or not np.array_equal(counts, saved["counts"]):
                raise ValueError("Failure canonical profiles do not match original selected ETF exposures")
            actual = check_geometry(np.repeat(saved["profiles"], saved["counts"], axis=0), revised, require_failure=True)
        actual.update(path=str(actual_path.relative_to(ROOT)), sha256=sha256(actual_path.read_bytes()).hexdigest(),
            reconstruction="Exact saved canonical profiles repeated by saved multiplicity, as used by the sealed projection cache.")
    paths = [Path(original.__file__), Path(revised.__file__), Path(__file__)]
    return dict(status="passed", completed_at=datetime.now(UTC).isoformat(),
        randomized_seed=SEED, synthetic_geometries=GEOMETRIES,
        original_successful_budgets_bitwise_preserved=parent_preserved,
        original_failures=len(failures), synthetic_failures=failures, actual_failure=actual,
        maximum_revised_stationarity=max(row["stationarity"] for row in residuals),
        maximum_revised_primal_residual=max(row["primal_residual"] for row in residuals),
        unchanged_tolerances=dict(stationarity=1e-6, dual_gap_lower=-1e-9, dual_gap_upper=1e-8,
            equality_residual=1e-8, projection_dual_gap=1e-8, support_maximum_mass_threshold=1e-12),
        scope="Only exposure geometry; no prices, returns, target tapes or portfolio outcomes.",
        versions=dict(numpy=np.__version__, scipy=scipy.__version__),
        sources={str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in paths})


if __name__ == "__main__":
    failure = ROOT/"var/research"/STUDY/"diagnostics/projection-failure.npz"
    result = validate(actual_path=failure if failure.exists() else None)
    output = ROOT/"research"/STUDY/"independent-entropy-validation.json"
    output.write_text(json.dumps(result, indent=2, sort_keys=True, allow_nan=False)+"\n", encoding="utf8")
    print(json.dumps({key: result[key] for key in ("status", "synthetic_geometries", "original_failures",
        "original_successful_budgets_bitwise_preserved", "maximum_revised_stationarity")}, sort_keys=True))
