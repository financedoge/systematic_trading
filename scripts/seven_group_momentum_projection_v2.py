"""Versioned positive-face entropy polish; immutable parent objective/certificates.

Original successful SLSQP solutions remain bitwise unchanged. Only an original
KKT/primal-dual certificate failure invokes nullspace Newton, preserving the
fixed LP support and projected group vector. No strategy thresholds change.
"""
from __future__ import annotations
import numpy as np
from scipy.linalg import null_space, qr
from scipy.optimize import linprog, minimize
from macro_budget_duration_core_v2 import _exposures, _hull_projection

VERSION = 'seven-group-momentum-projection-v2'
CONTRACT = dict(version=VERSION,
    scope='Numerical repair only after original entropy certificate failure.',
    invariants='Unchanged feasible-support LPs, projected group vector, profile multiplicity, entropy objective and acceptance certificates.',
    successful_parent='No polishing or numerical modification when original certificate passes.',
    algorithm='Positive-face nullspace Newton with fraction-to-boundary and Armijo descent.',
    derivative='True log(p/count)+1 on strictly positive supported face; no clipping in polish.',
    certificates=dict(stationarity=1e-6, minimum_dual_gap=-1e-9, maximum_dual_gap=1e-8, primal_equality=1e-8))


def polish_entropy(initial, equalities, rhs, counts):
    """Improve entropy stationarity without moving off the fixed feasible face."""
    p = np.asarray(initial, dtype=float).copy()
    E, rhs, counts = np.asarray(equalities), np.asarray(rhs), np.asarray(counts)
    if np.any(p <= 0) or np.max(np.abs(E@p-rhs)) > 1e-8:
        raise ValueError('Newton requires the original positive feasible solution')
    basis = null_space(E)
    if basis.shape[1] == 0:
        return p, 0
    for iteration in range(101):
        gradient = np.log(p/counts)+1
        reduced_gradient = basis.T@gradient
        if np.max(np.abs(reduced_gradient)) <= 1e-11:
            return p, iteration
        if iteration == 100:
            raise ValueError('Entropy Newton did not converge')
        hessian = basis.T@(basis/p[:, None])
        reduced_step = np.linalg.solve(hessian, -reduced_gradient)
        step = basis@reduced_step
        slope = float(reduced_gradient@reduced_step)
        if not np.isfinite(step).all() or slope >= 0:
            raise ValueError('Entropy Newton failed positive curvature/descent')
        declining = step < 0
        alpha = min(1., .99*float(np.min(-p[declining]/step[declining]))) if declining.any() else 1.
        for _ in range(80):
            delta = alpha*step
            trial = p+delta
            if np.all(trial > 0):
                x = delta/p
                # Stable entropy change: slope + KL curvature remainder.
                # The Taylor branch avoids cancellation of tiny log1p terms.
                tiny = np.abs(x) < 1e-4
                remainder = np.empty_like(x)
                remainder[tiny] = x[tiny]**2*(.5+x[tiny]*(-1/6+x[tiny]*(1/12+x[tiny]*(-1/20+x[tiny]/30))))
                remainder[~tiny] = (1+x[~tiny])*np.log1p(x[~tiny])-x[~tiny]
                change = alpha*slope+float(p@remainder)
                if change <= 1e-4*alpha*slope:
                    p = trial
                    break
            alpha *= .5
        else:
            raise ValueError('Entropy Newton Armijo line search failed')
        if np.max(np.abs(E@p-rhs)) > 1e-8:
            raise ValueError('Entropy Newton moved off the fixed feasible face')
    raise AssertionError('Unreachable')


def project_risk_budgets(exposures):
    """Two convex stages, with explicit feasibility and equality-rank checks.

Optimizing profile mass with entropy sum(p*log(p/count)) is exactly maximum
entropy over all assets, followed by uniform division among identical rows.
It avoids redundant variables without favoring a ticker or a mixed-fund profile.
"""
    matrix = _exposures(exposures)
    count = len(matrix)
    available = np.any(matrix > 0, axis=0)
    desired = available.astype(float)/available.sum() if available.any() else np.zeros(7)
    if count == 0:
        return dict(asset_budgets=np.array([]), desired_group_risk=desired,
            projected_group_risk=np.zeros(7), projection_error=np.zeros(7), available=available,
            exact_group_quota_feasible=False, projection_iterations=0, entropy_iterations=0,
            equality_rank=0, profile_count=0, entropy=0., projection_dual_gap=0.)
    profiles, inverse, multiplicity = np.unique(matrix, axis=0, return_inverse=True, return_counts=True)
    n = len(profiles)
    gradient = lambda x: profiles@(profiles.T@x-desired)
    feasibility = linprog(np.zeros(n), A_eq=np.vstack([np.ones(n), profiles.T]),
        b_eq=np.r_[1., desired], bounds=(0., 1.), method='highs',
        options=dict(primal_feasibility_tolerance=1e-9, dual_feasibility_tolerance=1e-9))
    projection_iterations = 0
    if feasibility.success:
        p = feasibility.x
    elif feasibility.status == 2:
        p, projection_iterations = _hull_projection(profiles, desired)
    else:
        raise ValueError('Group quota feasibility solver failed: '+str(feasibility.message))
    if abs(p.sum()-1) > 1e-9 or np.min(p) < -1e-10:
        raise ValueError('Group projection left the simplex')
    p = np.maximum(p, 0.)
    p /= p.sum()
    dual_gap = float(p@gradient(p)-np.min(gradient(p)))
    if dual_gap > 1e-8:
        raise ValueError('Group projection failed simplex optimality check')
    target = desired.copy() if feasibility.success else profiles.T@p
    # Identify the feasible face before evaluating entropy derivatives. A basic
    # feasible LP solution is generally a vertex, even when entropy is maximized
    # in a higher-dimensional relative interior. Numerically forced zeros are
    # determined by maximum-mass LPs, never by a strategy allocation threshold.
    full_equalities = np.vstack([np.ones(n), profiles.T])
    full_rhs = np.r_[1., target]
    witnesses, support, maximum_mass = [], [], []
    for i in range(n):
        objective = np.zeros(n)
        objective[i] = -1.
        witness = linprog(objective, A_eq=full_equalities, b_eq=full_rhs,
            bounds=(0., 1.), method='highs',
            options=dict(primal_feasibility_tolerance=1e-9, dual_feasibility_tolerance=1e-9))
        if not witness.success or np.max(np.abs(full_equalities@witness.x-full_rhs)) > 1e-8:
            raise ValueError('Entropy feasible-support LP failed')
        maximum_mass.append(float(witness.x[i]))
        if witness.x[i] > 1e-12:
            support.append(i)
            witnesses.append(witness.x)
    if not support:
        raise ValueError('Entropy feasible support is empty')
    face = full_equalities[:, support]
    face_counts = multiplicity[support]
    interior = np.mean(witnesses, axis=0)[support]
    interior /= interior.sum()
    if np.min(interior) <= 0 or np.max(np.abs(face@interior-full_rhs)) > 1e-8:
        raise ValueError('Support witnesses did not produce a feasible relative-interior start')
    # Remove redundant equalities on the supported face, rather than globally.
    _, triangular, pivot = qr(face.T, pivoting=True, mode='economic')
    diagonal = np.abs(np.diag(triangular))
    rank = int(np.sum(diagonal > max(face.shape)*np.finfo(float).eps*diagonal.max()))
    chosen = pivot[:rank]
    equalities, rhs = face[chosen], full_rhs[chosen]
    def negative_entropy(x):
        positive = x > 0
        return float(np.sum(x[positive]*np.log(x[positive]/face_counts[positive])))
    def entropy_gradient(x):
        return np.log(np.maximum(x, 1e-15)/face_counts)+1
    entropy_iterations = 0
    solution = interior
    optimizer_success, optimizer_message = True, 'Unique feasible point on supported face'
    if rank < len(support):
        fit = minimize(negative_entropy, interior, jac=entropy_gradient, bounds=[(0., 1.)]*len(support),
            constraints=[dict(type='eq', fun=lambda x:equalities@x-rhs, jac=lambda x:equalities)],
            method='SLSQP', options=dict(ftol=1e-13, maxiter=3000))
        solution, entropy_iterations = fit.x, int(fit.nit)
        optimizer_success, optimizer_message = bool(fit.success), str(fit.message)
    if np.min(solution) <= 0 or np.max(np.abs(face@solution-full_rhs)) > 1e-8:
        raise ValueError('Entropy solution left its supported relative-interior face')
    # For f(p)=sum p*log(p/count), g(lambda)=-sum count*exp(-1-E.Tlambda)-lambda.d.
    # A feasible primal point and this unrestricted equality dual certify global
    # entropy optimality independently of the optimizer's status flag.
    multipliers = np.linalg.lstsq(equalities.T, -entropy_gradient(solution), rcond=None)[0]
    stationarity = float(np.max(np.abs(entropy_gradient(solution)+equalities.T@multipliers)))
    dual = -float(np.sum(face_counts*np.exp(-1-equalities.T@multipliers)))-float(multipliers@rhs)
    entropy_gap = float(negative_entropy(solution)-dual)
    original_stationarity, original_gap = stationarity, entropy_gap
    polish_iterations = 0
    if stationarity > 1e-6 or not -1e-9 <= entropy_gap <= 1e-8:
        solution, polish_iterations = polish_entropy(solution, equalities, rhs, face_counts)
        # On the positive face this is the true derivative, without clipping.
        actual_gradient = np.log(solution/face_counts)+1
        multipliers = np.linalg.lstsq(equalities.T, -actual_gradient, rcond=None)[0]
        stationarity = float(np.max(np.abs(actual_gradient+equalities.T@multipliers)))
        dual = -float(np.sum(face_counts*np.exp(-1-equalities.T@multipliers)))-float(multipliers@rhs)
        entropy_gap = float(negative_entropy(solution)-dual)
    if stationarity > 1e-6 or not -1e-9 <= entropy_gap <= 1e-8:
        raise ValueError('Maximum entropy failed primal-dual/KKT certificate')
    p = np.zeros(n)
    p[support] = solution
    if np.min(p) < -1e-10 or np.max(np.abs(full_equalities@p-full_rhs)) > 1e-8:
        raise ValueError('Entropy allocation changed the projected group-risk vector')
    p = np.maximum(p, 0.)
    p /= p.sum()
    budgets = p[inverse]/multiplicity[inverse]
    achieved = matrix.T@budgets
    if abs(budgets.sum()-1) > 1e-10 or np.max(np.abs(achieved-target)) > 1e-8:
        raise ValueError('Profile-to-asset expansion did not preserve risk quotas')
    return dict(asset_budgets=budgets, desired_group_risk=desired, projected_group_risk=achieved,
        projection_error=achieved-desired, available=available,
        exact_group_quota_feasible=bool(np.max(np.abs(target-desired)) < 1e-8),
        projection_iterations=projection_iterations, entropy_iterations=entropy_iterations,
        equality_rank=rank, profile_count=n, entropy=-negative_entropy(solution), projection_dual_gap=dual_gap,
        supported_profiles=support, maximum_profile_mass=maximum_mass, entropy_primal_dual_gap=entropy_gap,
        entropy_stationarity_residual=stationarity, optimizer_reported_success=optimizer_success,
        optimizer_message=optimizer_message, numerical_version=VERSION,
        entropy_polish_iterations=polish_iterations,
        original_entropy_stationarity_residual=original_stationarity,
        original_entropy_primal_dual_gap=original_gap)

