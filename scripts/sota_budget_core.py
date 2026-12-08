"""Pure helpers for the finite SOTA budget experiment, outside runtime code.

All prices passed to ``allocate`` must already be cut off at the decision close.
This module has no price source, model fitting, account ledger or broker access.
Budget vectors used by drift/trigger functions include CASH as their last entry.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

import numpy as np

NUMERICAL_TOLERANCE = 1e-12
DEFENSIVE_SYMBOLS = frozenset({"IEF", "TLT", "GLD"})


def _vector(values: Sequence[float], *, full: bool = False) -> np.ndarray:
    result = np.asarray(values, dtype=float)
    if result.ndim != 1 or not len(result) or not np.isfinite(result).all():
        raise ValueError("A finite nonempty weight vector is required")
    if (result < 0).any() or result.sum() > 1 + NUMERICAL_TOLERANCE:
        raise ValueError("Long-only unlevered weights are required")
    if full and (len(result) < 2 or abs(result.sum() - 1) > NUMERICAL_TOLERANCE):
        raise ValueError("Full budget must include residual cash and sum to one")
    return result.copy()


def _risk_contributions(weights: np.ndarray, covariance: np.ndarray) -> np.ndarray:
    variance = float(weights @ covariance @ weights)
    if not np.isfinite(variance) or variance <= 0:
        raise ValueError("Positive finite portfolio variance required")
    return weights * (covariance @ weights) / variance


def _equal_risk(covariance: np.ndarray) -> tuple[np.ndarray, int]:
    """Positive-coordinate descent on x'C x/2 - sum(log(x))/n.

    Scaling the matrix is immaterial after normalizing the solution. The solver
    checks the actual risk fractions, not just optimizer termination status.
    """
    count = len(covariance)
    matrix = covariance / float(np.diag(covariance).mean())
    quota = 1 / count
    x = np.sqrt(quota / np.diag(matrix))
    for iteration in range(1, 10001):
        for index in range(count):
            diagonal = matrix[index, index]
            cross = float(matrix[index] @ x - diagonal * x[index])
            root = np.sqrt(cross * cross + 4 * diagonal * quota)
            # Avoid subtracting two nearly equal positive numbers.
            x[index] = 2 * quota / (root + cross) if cross >= 0 else (root - cross) / (2 * diagonal)
        weights = x / x.sum()
        if np.max(np.abs(_risk_contributions(weights, covariance) - quota)) < 1e-10:
            return weights, iteration
    raise ValueError("ERC coordinate descent failed the risk-contribution tolerance")


def _cap_proportional(relative: np.ndarray, gross: float, cap: float) -> np.ndarray:
    """Water-fill a positive relative allocation at fixed gross and name cap."""
    if gross > len(relative) * cap + NUMERICAL_TOLERANCE:
        raise ValueError("Parent gross exceeds selected-set cap capacity")
    result = np.zeros_like(relative)
    active = np.ones(len(relative), dtype=bool)
    remaining = gross
    while active.any():
        proposed = remaining * relative[active] / relative[active].sum()
        indexes = np.flatnonzero(active)
        bound = proposed > cap
        if not bound.any():
            result[indexes] = proposed
            break
        fixed = indexes[bound]
        result[fixed] = cap
        active[fixed] = False
        remaining = gross - result.sum()
    residual = gross - result.sum()
    if abs(residual) > NUMERICAL_TOLERANCE:
        raise ValueError("Capped allocation failed gross reconciliation")
    # Eliminate normal floating accumulation without exceeding a cap.
    for index in range(len(result)):
        if 0 <= result[index] + residual <= cap:
            result[index] += residual
            break
    return result


def allocate(
    parent_weights: Sequence[float],
    close_history: Sequence[Sequence[float]],
    method: str = "parent",
    cap: float = .45,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Return risky weights; preserve parent membership, gross, and target cap.

    ``parent`` is the exact final parent allocation, not an inferred inverse-vol
    proxy. ``erc`` replaces final sizing on that same positive membership. It
    uses the last 64 known closes (63 returns), sample demeaning, 252 annualizing,
    10% diagonal shrinkage and a 1e-10 annualized diagonal stabilizer. Caps use
    proportional redistribution; the result is *capped proportional ERC*, not
    exact equal risk when a cap binds. The returned residual makes that explicit.
    No historical missing-price fill or incomplete-window fallback is allowed.
    """
    parent = _vector(parent_weights)
    if method not in ("parent", "erc"):
        raise ValueError("Unregistered allocation method")
    if not np.isfinite(cap) or not 0 < cap <= 1:
        raise ValueError("Positive unlevered target cap required")
    if (parent > cap + NUMERICAL_TOLERANCE).any():
        raise ValueError("Parent violates declared final target cap")
    selected = np.flatnonzero(parent > 0)
    gross = float(parent.sum())
    diagnostics: dict[str, Any] = dict(
        method=method, gross=gross, selected=selected.tolist(), cap=cap,
        cap_binding=False, covariance_rows=0, solver_iterations=0,
        risk_contributions=None, maximum_rc_error=None,
    )
    if method == "parent" or not len(selected):
        return parent, diagnostics
    closes = np.asarray(close_history, dtype=float)
    if closes.ndim != 2 or closes.shape[1] != len(parent) or len(closes) < 64:
        raise ValueError("ERC requires at least 64 known closes on the aligned universe")
    selected_closes = closes[-64:, selected]
    if not np.isfinite(selected_closes).all() or (selected_closes <= 0).any():
        raise ValueError("Missing or nonpositive selected price; no imputation")
    returns = selected_closes[1:] / selected_closes[:-1] - 1
    demeaned = returns - returns.mean(axis=0)
    sample = (252 / 62) * demeaned.T @ demeaned
    covariance = .9 * sample + .1 * np.diag(np.diag(sample)) + 1e-10 * np.eye(len(selected))
    relative, iterations = _equal_risk(covariance)
    raw = relative * gross
    capped = _cap_proportional(relative, gross, cap)
    output = np.zeros_like(parent)
    output[selected] = capped
    contributions = _risk_contributions(capped, covariance)
    diagnostics.update(
        cap_binding=bool((raw > cap).any()), covariance_rows=63,
        solver_iterations=iterations, risk_contributions=contributions.tolist(),
        maximum_rc_error=float(np.max(np.abs(contributions - 1 / len(selected)))),
        uncapped_weights=raw.tolist(), minimum_covariance_eigenvalue=float(np.linalg.eigvalsh(covariance).min()),
        annualized_variance=float(capped @ covariance @ capped),
        sizing_contract="63-return covariance ERC then proportional name-cap redistribution",
    )
    return output, diagnostics


def drift_budget(weights: Sequence[float], risky_returns: Sequence[float]) -> np.ndarray:
    """Drift the entire fee-free virtual book, including exited assets and cash.

    CASH is last and earns zero. No actual holding, exit mask or actual fee enters
    this calculation. The actual account remains a separately maintained ledger.
    """
    budget = _vector(weights, full=True)
    returns = np.asarray(risky_returns, dtype=float)
    if returns.shape != (len(budget) - 1,) or not np.isfinite(returns).all() or (returns <= -1).any():
        raise ValueError("Aligned finite risky returns greater than minus one required")
    grown = budget * np.append(1 + returns, 1.)
    return grown / grown.sum()


def allowed_mask(symbols: Sequence[str], observation: Mapping[str, Any]) -> np.ndarray:
    """Reuse FR25 eligibility/fallback, deliberately ignoring top-six ranks.

    Reentry still requires a positive *adopted budget*, enforced by the caller.
    This gate alone must never grant an unbudgeted name a holding.
    """
    if len(symbols) == 0 or len(set(symbols)) != len(symbols) or "CASH" in symbols:
        raise ValueError("Unique risky symbols required")
    eligible = observation.get("eligible")
    fallback = observation.get("fallback")
    if not isinstance(eligible, (list, tuple)) or type(fallback) is not bool:
        raise ValueError("Complete FR25 eligibility and fallback observation required")
    if len(set(eligible)) != len(eligible) or not set(eligible) <= set(symbols):
        raise ValueError("Eligibility universe differs from declared symbols")
    allowed = set(eligible)
    if fallback:
        allowed &= DEFENSIVE_SYMBOLS
    return np.array([symbol in allowed for symbol in symbols], dtype=bool)


def momentum_mask(
    symbols: Sequence[str],
    close_history: Sequence[Sequence[float]],
    exempt_symbols: Sequence[str] = ("IEF", "TLT"),
    lookback: int = 20,
) -> np.ndarray:
    """QIS section 5.2 gate, using the existing time-series momentum definition.

    Like TimeSeriesMomentumOverlay._momentum, M = last / lagged close - 1;
    only strictly positive M survives. This vector adapter adds explicit Treasury
    exemption and rejects incomplete windows rather than taking the overlay's
    neutral warm-up path. All closes must precede the intended fill session.
    An exemption affects exits only; it does not create a portfolio budget.
    """
    if len(symbols) == 0 or len(set(symbols)) != len(symbols) or "CASH" in symbols:
        raise ValueError("Unique risky symbols required")
    if type(lookback) is not int or lookback < 2:
        raise ValueError("Momentum lookback must be an integer of at least two")
    closes = np.asarray(close_history, dtype=float)
    if closes.ndim != 2 or closes.shape[1] != len(symbols) or len(closes) < lookback + 1:
        raise ValueError("Complete aligned momentum window required")
    window = closes[-lookback - 1:]
    if not np.isfinite(window).all() or (window <= 0).any():
        raise ValueError("Finite positive momentum prices required; no imputation")
    # Compare endpoints directly to avoid division rounding an exact tiny
    # positive return to zero. This is algebraically the same strict threshold.
    return (window[-1] > window[0]) | np.array([s in exempt_symbols for s in symbols])


def rebuild_due(
    day: str,
    monthly: Collection[str],
    latest_withcash: Sequence[float],
    anchor: Sequence[float] | None,
    threshold: float | None = None,
) -> bool:
    """Initial/monthly rebuild or strict target L1 threshold versus adoption.

    The caller passes the last *adopted, unmasked* allocation as anchor, never
    yesterday's target, the drifted virtual book or actual held weights. A 1e-12
    arithmetic tolerance avoids triggering on floating representations of exact
    threshold equality. The function does not mutate/adopt the anchor itself.
    """
    latest = _vector(latest_withcash, full=True)
    if threshold is not None and (not np.isfinite(threshold) or threshold <= 0):
        raise ValueError("Dynamic threshold must be positive and finite")
    if anchor is None:
        return True
    adopted = _vector(anchor, full=True)
    if latest.shape != adopted.shape:
        raise ValueError("Latest and adopted allocation dimensions differ")
    gap = float(np.abs(latest - adopted).sum())
    return day in monthly or (threshold is not None and gap > threshold + NUMERICAL_TOLERANCE)
