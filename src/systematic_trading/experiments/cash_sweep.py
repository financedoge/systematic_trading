"""Long-only unlevered constraint projection and T-bill residual cash sweep."""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Sequence

import numpy as np

from systematic_trading.domain.portfolio import AllocationTarget
from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.spec import CashSweepSpec, MandateSpec


def apply_long_only_and_cash_sweep(
    raw_risky_weights: np.ndarray,
    panel: GovernedPanel,
    mandate: MandateSpec,
    sweep_spec: CashSweepSpec,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Enforce strictly long-only unlevered caps and sweep residual cash into BIL/SGOV."""
    expected_shape = (len(panel.days), len(panel.symbols))
    if raw_risky_weights.shape != expected_shape:
        raise ValueError(f"Expected weight shape {expected_shape}, got {raw_risky_weights.shape}.")

    weights = np.where(np.isfinite(raw_risky_weights), np.maximum(0.0, raw_risky_weights), 0.0).copy()
    weights[~panel.admitted_at_close] = 0.0

    sweep_indices: list[int] = []
    for sym in (sweep_spec.sweep_symbol, sweep_spec.fallback_sweep_symbol):
        if sym and sym in panel.symbol_index:
            idx = panel.symbol_index[sym]
            sweep_indices.append(idx)
            weights[:, idx] = 0.0

    weights = np.minimum(weights, float(mandate.max_single_risky_weight))
    max_investable = max(0.0, float(mandate.max_gross_exposure) - float(sweep_spec.cash_reserve))
    row_sums = weights.sum(axis=1)
    scale = np.where(row_sums > max_investable, max_investable / np.maximum(row_sums, 1e-12), 1.0)
    weights *= scale[:, None]

    primary_idx = panel.symbol_index.get(sweep_spec.sweep_symbol)
    fallback_idx = (
        panel.symbol_index.get(sweep_spec.fallback_sweep_symbol)
        if sweep_spec.fallback_sweep_symbol
        else None
    )

    primary_sessions = 0
    fallback_sessions = 0
    uninvested_sessions = 0

    if sweep_spec.enabled:
        residual = np.maximum(0.0, max_investable - weights.sum(axis=1))
        for t in range(expected_shape[0]):
            res = float(residual[t])
            if res <= 1e-12:
                continue
            if primary_idx is not None and bool(panel.admitted_at_close[t, primary_idx]):
                weights[t, primary_idx] = res
                primary_sessions += 1
            elif fallback_idx is not None and bool(panel.admitted_at_close[t, fallback_idx]):
                weights[t, fallback_idx] = res
                fallback_sessions += 1
            else:
                uninvested_sessions += 1

    diagnostics = {
        "sweep_enabled": sweep_spec.enabled,
        "sweep_symbol": sweep_spec.sweep_symbol,
        "fallback_sweep_symbol": sweep_spec.fallback_sweep_symbol,
        "max_investable": max_investable,
        "primary_sweep_sessions": primary_sessions,
        "fallback_sweep_sessions": fallback_sessions,
        "uninvested_sweep_sessions": uninvested_sessions,
        "max_gross_target": float(weights.sum(axis=1).max()) if expected_shape[0] else 0.0,
    }
    return weights, diagnostics


def targets_to_allocation_targets(
    weights_row: np.ndarray,
    symbols: Sequence[str],
    *,
    sleeve: str,
    sweep_symbols: frozenset[str] = frozenset({"BIL", "SGOV"}),
    min_weight: float = 1e-6,
) -> list[AllocationTarget]:
    """Convert a target weight vector into domain AllocationTarget objects for paper/live alignment."""
    targets: list[AllocationTarget] = []
    for symbol, raw_w in zip(symbols, weights_row):
        weight = float(raw_w)
        if not np.isfinite(weight) or weight < min_weight:
            continue
        rationale = (
            "Automatic T-bill residual cash sweep"
            if symbol in sweep_symbols
            else "Declarative long-only unlevered strategy target"
        )
        targets.append(
            AllocationTarget(
                symbol=str(symbol),
                sleeve=sleeve,
                target_weight=Decimal(f"{weight:.6f}"),
                rationale=rationale,
            )
        )
    return targets
