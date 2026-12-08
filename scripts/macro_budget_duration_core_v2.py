"""Pure allocation math; no input acquisition, real fits, replay or writes.

Group attribution is a declared allocation convention, not an estimate of seven
independent economic factors. Fractional rows must be qualified upstream; this
module never silently normalizes partial holdings or invents missing exposures.
"""
from __future__ import annotations

import numpy as np
from scipy.linalg import qr
from scipy.optimize import linprog, minimize

from macro_weather_portfolio import covariance, risk_contributions, weighted_erc


VERSION = 'macro-budget-duration-core-v2'
GROUPS = ('rate', 'credit', 'equity', 'precious_metals_inflation_linked',
          'industrial_commodities', 'energy_commodities', 'food_commodities')
CONTRACT = dict(version=VERSION, status='reviewed', groups=GROUPS,
    projection='Euclidean projection of equal available-group risk quotas onto the convex hull of qualified exposure rows.',
    tie_break='Maximum asset-budget entropy at the projected group vector; identical rows share budget equally.',
    covariance='Reused 63 completed returns, 252 annualization, 10% diagonal shrinkage and 1e-10 ridge.',
    risk_allocation='Weighted ERC with projected nonnegative asset risk budgets; numerical zeros are excluded.',
    missing_groups='Reserve nominal capital 1/7 per absent group before .98 gross scale; risky RC renormalizes over present groups.',
    caps='Final per-ETF .45 cap retains excess cash; report actual post-cap group RC and errors.',
    duration='Separate bond-only cap on stress100bp_norm=100*sum(abs(USD-reported tenor DV01))/NAV; '
             'a noncancelling sensitivity magnitude, not a directional parallel-loss forecast.',
    missing_duration='Positive bond targets without qualified duration park in cash; separate availability-only control.',
    duration_cap='Protocol pins2% primary and1.5%/3% diagnostics; no outcome-selected cap.',
    numerical_amendment='LP maximum-mass support witnesses and relative-interior entropy start; '
                        'fixed projected vector and full-asset entropy objective unchanged.',
    monitoring='Mapping readiness/source ages/identity/coverage, duration monetary-unit gaps, '
               'projection and actual group-RC errors, cap/missing cash, theoretical/adopted/held sensitivity norms.',
    factor_claim='Fractional attribution A.T@assetRC is a mandate budget convention, not independent factor decomposition.')


def _exposures(value):
    matrix = np.asarray(value, dtype=float)
    if (matrix.ndim != 2 or matrix.shape[1] != len(GROUPS)
            or not np.isfinite(matrix).all() or np.any(matrix < 0)
            or np.any(np.abs(matrix.sum(axis=1)-1) > 1e-10)):
        raise ValueError('Qualified finite nonnegative seven-group rows must already sum to one')
    return matrix


def _hull_projection(profiles, desired):
    """Active-face minimum-distance projection with a simplex dual-gap proof."""
    n = len(profiles)
    p = np.zeros(n)
    p[np.argmin(np.sum((profiles-desired)**2, axis=1))] = 1.
    active = list(np.flatnonzero(p))
    for iteration in range(1, 2001):
        gradient = profiles@(profiles.T@p-desired)
        vertex = int(np.argmin(gradient))
        if p@gradient-gradient[vertex] <= 1e-11:
            return p, iteration
        if vertex in active:
            raise ValueError('Projection face is stationary but simplex dual gap is positive')
        active.append(vertex)
        for _ in range(n+1):
            points = profiles[active]
            affine = np.zeros(n)
            if len(active) == 1:
                affine[active[0]] = 1.
            else:
                coefficients = np.linalg.lstsq((points[1:]-points[0]).T,
                    desired-points[0], rcond=1e-12)[0]
                affine[active] = np.r_[1-coefficients.sum(), coefficients]
            if np.min(affine[active]) >= -1e-12:
                p = np.maximum(affine, 0.)
                p /= p.sum()
                active = [i for i in active if p[i] > 1e-12]
                break
            declining = [i for i in active if affine[i] < 0]
            step = min(p[i]/(p[i]-affine[i]) for i in declining)
            p += step*(affine-p)
            p[np.abs(p) <= 1e-12] = 0.
            active = [i for i in active if p[i] > 0]
        else:
            raise ValueError('Projection active-face loop did not converge')
    raise ValueError('Projection did not meet the global simplex dual-gap tolerance')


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
        optimizer_message=optimizer_message)


def allocate(returns, exposures, *, gross=.98, name_cap=.45):
    """Allocate one qualified close; callers map this admitted subset to52 names."""
    matrix = _exposures(exposures)
    history = np.asarray(returns, dtype=float)
    if history.shape != (63, len(matrix)) or not 0 < gross <= 1 or not 0 < name_cap <= 1:
        raise ValueError('Aligned63-return matrix and unlevered caps required')
    projection = project_risk_budgets(matrix)
    budgets = projection['asset_budgets']
    active = np.flatnonzero(budgets > 1e-12)
    weights, before_cap = np.zeros(len(matrix)), np.zeros(len(matrix))
    covariance_matrix = covariance(history) if len(matrix) else np.zeros((0, 0))
    iterations = 0
    available_count = int(projection['available'].sum())
    if len(active):
        relative, iterations = weighted_erc(covariance_matrix[np.ix_(active, active)], budgets[active])
        before_cap[active] = relative*gross*available_count/7
        weights = np.minimum(before_cap, name_cap)
    before_rc = risk_contributions(before_cap, covariance_matrix) if len(matrix) else np.array([])
    actual_rc = risk_contributions(weights, covariance_matrix) if len(matrix) else np.array([])
    group_rc = matrix.T@actual_rc
    expected_before = matrix.T@before_rc
    if len(active) and np.max(np.abs(expected_before-projection['projected_group_risk'])) > 1e-8:
        raise ValueError('Weighted ERC failed projected group-risk reconciliation')
    return weights, dict(projection=projection, covariance=covariance_matrix,
        weights_before_cap=before_cap, asset_risk_contributions=actual_rc,
        achieved_group_risk=group_rc, group_risk_error=group_rc-projection['desired_group_risk'],
        uncapped_group_risk=expected_before, nominal_equal_group_budget=np.full(7, 1/7),
        annualized_variance=float(weights@covariance_matrix@weights), erc_iterations=iterations,
        gross=float(weights.sum()), cash=float(1-weights.sum()), base_cash=1-gross,
        reserved_missing_group_cash=gross*(7-available_count)/7,
        cap_cash=float((before_cap-weights).sum()))


def original_strategic_target(saved_target):
    """Preserve the exact saved control, independent of new grouping or filters."""
    weights = np.asarray(saved_target, dtype=float)
    if weights.ndim != 1 or not np.isfinite(weights).all() or np.any(weights < 0) or weights.sum() > 1+1e-12:
        raise ValueError('Original unlevered control target is invalid')
    return weights.copy()


def duration_overlay(base_weights, bond_mask, stress100bp_norm, ready, *, cap):
    """Bond-only scaling; cap=None is the matched availability-only control."""
    base = np.asarray(base_weights, dtype=float)
    bonds = np.asarray(bond_mask, dtype=bool)
    losses = np.asarray(stress100bp_norm, dtype=float)
    valid = np.asarray(ready, dtype=bool)
    if (base.ndim != 1 or any(x.shape != base.shape for x in (bonds, losses, valid))
            or not np.isfinite(base).all() or np.any(base < 0) or base.sum() > 1+1e-12
            or (cap is not None and (not np.isfinite(cap) or not 0 <= cap <= 1))):
        raise ValueError('Aligned unlevered weights, sensitivity mask and explicit NAV-normalized cap required')
    relevant = bonds & valid
    if np.any(~np.isfinite(losses[relevant])) or np.any(losses[relevant] < 0):
        raise ValueError('Ready bond sensitivities must be finite nonnegative normalized magnitudes')
    missing = bonds & ~valid
    availability = base.copy()
    availability[missing] = 0.
    loss_before = float(availability[relevant]@losses[relevant])
    scale = min(1., cap/loss_before) if cap is not None and loss_before > 0 else 1.
    weights = availability.copy()
    weights[relevant] *= scale
    loss_after = float(weights[relevant]@losses[relevant])
    if (np.any(weights > base+1e-12) or not np.array_equal(weights[~bonds], base[~bonds])
            or (cap is not None and loss_after > cap+1e-12)):
        raise ValueError('Duration overlay violated bond-only reduction or cap')
    return weights, dict(cap=cap, scaling=scale, stress100bp_norm_before=loss_before,
        stress100bp_norm_after=loss_after, missing_duration_cash=float(base[missing].sum()),
        cap_cash=float((availability-weights).sum()), cash=float(1-weights.sum()),
        missing_positive_bond_indices=np.flatnonzero(missing & (base > 0)).tolist(),
        availability_only_weights=availability, nonbond_weights_preserved=True)
