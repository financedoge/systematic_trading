"""Pluggable causal long-only ETF signal family registry."""
from __future__ import annotations

import math
from typing import Any, Callable, Mapping

import numpy as np

from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.spec import SignalCandidateSpec

SignalBuilder = Callable[[GovernedPanel, Mapping[str, Any], frozenset[str]], np.ndarray]

SIGNAL_REGISTRY: dict[str, SignalBuilder] = {}


def register_signal(family: str) -> Callable[[SignalBuilder], SignalBuilder]:
    def _decorator(fn: SignalBuilder) -> SignalBuilder:
        SIGNAL_REGISTRY[family] = fn
        return fn

    return _decorator


def compute_raw_risky_weights(
    panel: GovernedPanel,
    candidate: SignalCandidateSpec,
    *,
    sweep_symbols: frozenset[str] = frozenset({"BIL", "SGOV"}),
) -> np.ndarray:
    """Dispatch candidate.family to its strictly causal signal generator."""
    builder = SIGNAL_REGISTRY.get(candidate.family)
    if builder is None:
        raise ValueError(
            f"Unknown signal family {candidate.family!r}. Registered families: {sorted(SIGNAL_REGISTRY)}"
        )
    weights = builder(panel, candidate.params, sweep_symbols)
    expected = (len(panel.days), len(panel.symbols))
    if weights.shape != expected:
        raise ValueError(f"Signal {candidate.name!r} returned shape {weights.shape}; expected {expected}.")
    return weights


@register_signal("bil_cash")
def _signal_bil_cash(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    del params, sweep_symbols
    return np.zeros((len(panel.days), len(panel.symbols)), dtype=np.float64)


@register_signal("spy_buy_and_hold")
def _signal_spy_bh(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    del sweep_symbols
    symbol = str(params.get("symbol", "SPY")).upper()
    weights = np.zeros((len(panel.days), len(panel.symbols)), dtype=np.float64)
    idx = panel.symbol_index.get(symbol)
    if idx is not None:
        weights[panel.admitted_at_close[:, idx], idx] = 1.0
    return weights


@register_signal("sixty_forty_spy_ief")
def _signal_sixty_forty(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    del sweep_symbols
    eq_sym = str(params.get("equity_symbol", "SPY")).upper()
    bd_sym = str(params.get("bond_symbol", "IEF")).upper()
    eq_w = float(params.get("equity_weight", 0.60))
    bd_w = float(params.get("bond_weight", 0.40))
    weights = np.zeros((len(panel.days), len(panel.symbols)), dtype=np.float64)
    eq_idx = panel.symbol_index.get(eq_sym)
    bd_idx = panel.symbol_index.get(bd_sym)
    if eq_idx is not None:
        weights[panel.admitted_at_close[:, eq_idx], eq_idx] = eq_w
    if bd_idx is not None:
        weights[panel.admitted_at_close[:, bd_idx], bd_idx] = bd_w
    return weights


@register_signal("equal_weight_pool")
def _signal_equal_weight_pool(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    del params
    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    for t in range(n_days):
        active = panel.admitted_at_close[t] & risky_mask
        count = int(np.sum(active))
        if count > 0:
            weights[t, active] = 1.0 / count
    return weights


@register_signal("vol_scaled_tsmom_v1")
def _signal_vol_scaled_tsmom_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Multi-horizon vol-normalized TSMOM with inverse-vol sizing and natural BIL shrinkage."""
    lookbacks = tuple(int(v) for v in params.get("lookbacks", (63, 126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    vol_floor = float(params.get("vol_floor", 0.04))
    top_k = int(params.get("top_k", 8))
    target_asset_vol = float(params.get("target_asset_vol", 0.14))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    max_lb = max(lookbacks) + skip_sessions

    for t in range(max_lb, n_days):
        ref = t - skip_sessions
        if ref < 0:
            continue
        eligible = np.flatnonzero(panel.admitted_at_close[t] & risky_mask)
        if len(eligible) == 0:
            continue

        scored: list[tuple[int, float, float]] = []
        for j in eligible:
            v_ann = float(vol[t, j])
            c_ref = float(close[ref, j])
            if not (math.isfinite(v_ann) and math.isfinite(c_ref) and c_ref > 0.0):
                continue
            z_terms: list[float] = []
            for lb in lookbacks:
                c_past = float(close[ref - lb, j])
                if not (math.isfinite(c_past) and c_past > 0.0):
                    z_terms = []
                    break
                ret = (c_ref / c_past) - 1.0
                z_terms.append(ret / (v_ann * math.sqrt(lb / 252.0)))
            if not z_terms:
                continue
            mean_z = float(sum(z_terms) / len(z_terms))
            if mean_z > 0.0:
                scored.append((int(j), mean_z, v_ann))

        if not scored:
            continue
        scored.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
        chosen = scored[:top_k]

        # Continuous strength scaling bounded by [0.25, 1.0] * target_asset_vol / (top_k * v_ann).
        # When few assets have positive trend, total risky weight shrinks and residual sweeps into BIL.
        slot_budget = 1.0 / max(1, top_k)
        for j, mean_z, v_ann in chosen:
            strength = min(1.0, max(0.25, mean_z))
            weights[t, j] = slot_budget * strength * (target_asset_vol / v_ann)

    return weights


from systematic_trading.experiments import alpha_sleeves as _alpha_sleeves  # noqa: F401,E402
from systematic_trading.experiments import core_mf_sleeves as _core_mf_sleeves  # noqa: F401,E402
