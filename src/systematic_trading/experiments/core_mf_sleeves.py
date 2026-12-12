"""Phase 3 Round 3: 58-ETF Core-Satellite + Unlevered Managed Futures & Defensive Factor Sleeves.

Extends the audited ETF research engine across SUPPORTED_58_ETF_POOL:
- Managed Futures (1x unlevered): DBMF, KMLM, CTA (with point-in-time pre-2020 haven fallback).
- Defensive/Quality Equity Factors: USMV, QUAL alongside SPY.
- Zero leverage, 100% long-only, residual cash swept cleanly into BIL/SGOV.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np
import pandas as pd

from systematic_trading.experiments.alpha_sleeves import (
    CANARY_ANCHORS,
    OFFENSIVE_CLUSTERS,
    _bil_index,
    _bil_window_return,
    _macro_bucket,
    _score_13612w_excess,
    cluster_of,
)
from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.signals import register_signal

MANAGED_FUTURES_ETFS: tuple[str, ...] = ("DBMF", "KMLM", "CTA")
CORE_EQUITY_FACTOR_ETFS: tuple[str, ...] = ("USMV", "QUAL", "SPY")
PRE_MF_FALLBACK_HAVENS: tuple[str, ...] = ("IEF", "TLT", "TIP", "GLD")
MF_DEFENSIVE_HAVENS: tuple[str, ...] = (
    "DBMF",
    "KMLM",
    "CTA",
    "GLD",
    "DBC",
    "XLE",
    "IEF",
    "TLT",
    "TIP",
    "SHY",
    "XLP",
    "XLU",
    "USMV",
)


def _count_bad_canaries(
    panel: GovernedPanel,
    close: np.ndarray,
    bil_idx: int | None,
    canary_indices: list[int],
    ref: int,
    t: int,
) -> tuple[int, int]:
    """Count admitted canary anchors whose 13612W excess return over BIL is non-positive."""
    n_bad = 0
    active = 0
    for cj in canary_indices:
        if not panel.admitted_at_close[t, cj]:
            continue
        sc = _score_13612w_excess(close, bil_idx, ref, cj)
        if sc is None:
            continue
        active += 1
        if sc <= 0.0:
            n_bad += 1
    return n_bad, active


def _allocate_mf_or_fallback(
    panel: GovernedPanel,
    weights: np.ndarray,
    t: int,
    ref: int,
    bil_idx: int | None,
    *,
    budget: float,
    lookback: int = 126,
) -> None:
    """Allocate `budget` across admitted 1x Managed Futures ETFs, or top-2 positive-excess havens pre-2020."""
    if budget <= 1e-12:
        return
    mf_indices = [
        panel.symbol_index[s]
        for s in MANAGED_FUTURES_ETFS
        if s in panel.symbol_index and panel.admitted_at_close[t, panel.symbol_index[s]]
    ]
    if mf_indices:
        per_mf = budget / len(mf_indices)
        for j in mf_indices:
            weights[t, j] += per_mf
        return

    close = panel.adj_close
    bil_ret = _bil_window_return(close, bil_idx, ref, lookback)
    fallback_scored: list[tuple[int, float]] = []
    for sym in PRE_MF_FALLBACK_HAVENS:
        j = panel.symbol_index.get(sym)
        if j is None or not panel.admitted_at_close[t, j] or ref < lookback:
            continue
        c_ref = float(close[ref, j])
        c_past = float(close[ref - lookback, j])
        if math.isfinite(c_ref) and math.isfinite(c_past) and c_ref > 0.0 and c_past > 0.0:
            ex_ret = ((c_ref / c_past) - 1.0) - bil_ret
            if ex_ret > 0.0:
                fallback_scored.append((j, ex_ret))
    fallback_scored.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
    chosen = fallback_scored[:2]
    if chosen:
        # Fixed 2-slot fallback budget so a single failing haven sweeps cleanly to BIL.
        slot_w = budget / 2.0
        for j, _ in chosen:
            weights[t, j] += slot_w


def _score_excess_momentum_pool(
    panel: GovernedPanel,
    close: np.ndarray,
    vol: np.ndarray,
    bil_idx: int | None,
    t: int,
    ref: int,
    *,
    eligible_mask: np.ndarray,
    lookbacks: tuple[int, ...],
    vol_power: float,
) -> list[tuple[int, float, float]]:
    """Score eligible risky assets by annualized excess return over BIL / vol^vol_power."""
    bil_rets = {lb: _bil_window_return(close, bil_idx, ref, lb) for lb in lookbacks}
    eligible = np.flatnonzero(panel.admitted_at_close[t] & eligible_mask)
    scored: list[tuple[int, float, float]] = []
    for j in eligible:
        v_ann = float(vol[t, j])
        c_ref = float(close[ref, j])
        if not (math.isfinite(v_ann) and math.isfinite(c_ref) and c_ref > 0.0):
            continue
        terms: list[float] = []
        for lb in lookbacks:
            c_past = float(close[ref - lb, j])
            if not (math.isfinite(c_past) and c_past > 0.0):
                terms = []
                break
            terms.append((((c_ref / c_past) - 1.0) - bil_rets[lb]) * (252.0 / lb))
        if not terms:
            continue
        mean_ex = float(sum(terms) / len(terms))
        if mean_ex > 0.0:
            scored.append((int(j), mean_ex / (v_ann ** vol_power), v_ann))
    return scored


def _select_with_hysteresis_and_cluster_cap(
    scored: list[tuple[int, float, float]],
    symbols: tuple[str, ...],
    held_set: set[int],
    *,
    top_k: int,
    buffer_slots: int,
    max_per_cluster: int,
) -> list[tuple[int, float, float]]:
    """Rank-hysteresis selection keeping incumbents within `top_k + buffer_slots` and capping clusters."""
    scored.sort(key=lambda item: (-item[1], symbols[item[0]]))
    buffer_pool = scored[: top_k + max(0, buffer_slots)]
    chosen: list[tuple[int, float, float]] = []
    counts: dict[str, int] = {}

    for item in buffer_pool:
        j = item[0]
        if j not in held_set:
            continue
        cl = cluster_of(symbols[j])
        if counts.get(cl, 0) >= max_per_cluster:
            continue
        chosen.append(item)
        counts[cl] = counts.get(cl, 0) + 1
        if len(chosen) >= top_k:
            return chosen

    chosen_ids = {item[0] for item in chosen}
    for item in scored:
        j = item[0]
        if j in chosen_ids:
            continue
        cl = cluster_of(symbols[j])
        if counts.get(cl, 0) >= max_per_cluster:
            continue
        chosen.append(item)
        chosen_ids.add(j)
        counts[cl] = counts.get(cl, 0) + 1
        if len(chosen) >= top_k:
            break
    return chosen


@register_signal("core_satellite_mf_v1")
def _signal_core_satellite_mf_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Permanent Defensive/Quality Core + 1x Managed Futures/Gold Crisis Alpha + Hysteresis Satellite."""
    core_equity_weight = float(params.get("core_equity_weight", 0.50))
    gold_weight = float(params.get("gold_weight", 0.10))
    mf_weight = float(params.get("mf_weight", 0.20))
    satellite_weight = float(params.get("satellite_weight", 0.20))
    core_stress_cut = float(params.get("core_stress_cut", 0.65))
    sat_top_k = int(params.get("sat_top_k", 4))
    sat_buffer_slots = int(params.get("sat_buffer_slots", 4))
    sat_max_per_cluster = int(params.get("sat_max_per_cluster", 2))
    sat_vol_power = float(params.get("sat_vol_power", 0.35))
    lookbacks = tuple(int(v) for v in params.get("sat_lookbacks", (126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    vol_floor = float(params.get("vol_floor", 0.06))
    gate_gold = bool(params.get("gate_gold", False))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    core_indices_all = [panel.symbol_index[s] for s in CORE_EQUITY_FACTOR_ETFS if s in panel.symbol_index]
    gld_idx = panel.symbol_index.get("GLD")
    canary_indices = [panel.symbol_index[s] for s in CANARY_ANCHORS if s in panel.symbol_index]

    close = panel.adj_close
    sma200 = pd.DataFrame(close).rolling(200, min_periods=200).mean().to_numpy(dtype=np.float64)
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    bil_idx = _bil_index(panel, sweep_symbols)

    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    start_t = max(252, max(lookbacks)) + skip_sessions
    held_sat: set[int] = set()

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref < 252:
            continue

        # 1. Core equity pillar (USMV + QUAL + SPY), trimmed smoothly only under broad >=3 canary stress.
        n_bad, active_canaries = _count_bad_canaries(panel, close, bil_idx, canary_indices, ref, t)
        stress_scale = core_stress_cut if (active_canaries >= 3 and n_bad >= 3) else 1.0
        admitted_core = [j for j in core_indices_all if panel.admitted_at_close[t, j]]
        if admitted_core and core_equity_weight > 0.0:
            per_core = (core_equity_weight * stress_scale) / len(admitted_core)
            for j in admitted_core:
                weights[t, j] += per_core

        # 2. Crisis-alpha pillar: permanent Gold + Managed Futures (point-in-time fallback pre-2020).
        if gold_weight > 0.0 and gld_idx is not None and panel.admitted_at_close[t, gld_idx]:
            if not gate_gold or (
                math.isfinite(float(sma200[ref, gld_idx])) and float(close[ref, gld_idx]) > float(sma200[ref, gld_idx])
            ):
                weights[t, gld_idx] += gold_weight
        _allocate_mf_or_fallback(panel, weights, t, ref, bil_idx, budget=mf_weight, lookback=126)

        # 3. Hysteresis multi-asset tactical satellite across full pool.
        if satellite_weight > 0.0:
            scored_sat = _score_excess_momentum_pool(
                panel,
                close,
                vol,
                bil_idx,
                t,
                ref,
                eligible_mask=risky_mask,
                lookbacks=lookbacks,
                vol_power=sat_vol_power,
            )
            if not scored_sat:
                held_sat = set()
                continue
            chosen_sat = _select_with_hysteresis_and_cluster_cap(
                scored_sat,
                panel.symbols,
                held_sat,
                top_k=sat_top_k,
                buffer_slots=sat_buffer_slots,
                max_per_cluster=sat_max_per_cluster,
            )
            held_sat = {item[0] for item in chosen_sat}
            if chosen_sat:
                inv_w = [1.0 / (item[2] ** sat_vol_power) for item in chosen_sat]
                denom = sum(inv_w)
                fill_frac = min(1.0, len(chosen_sat) / max(1, sat_top_k))
                for (j, _, _), w_raw in zip(chosen_sat, inv_w):
                    weights[t, j] += satellite_weight * fill_frac * (w_raw / denom)

    return weights


@register_signal("canary_mf_dual_momentum_v1")
def _signal_canary_mf_dual_momentum_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """58-ETF Canary Dual Momentum with 1x Managed Futures havens, rank hysteresis, and SPY vol throttle."""
    lookbacks = tuple(int(v) for v in params.get("lookbacks", (63, 126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    top_k = int(params.get("top_k", 5))
    buffer_slots = int(params.get("buffer_slots", 4))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    vol_power = float(params.get("vol_power", 0.35))
    defensive_top_k = int(params.get("defensive_top_k", 3))
    defensive_schedule = tuple(float(v) for v in params.get("defensive_schedule", (0.0, 0.25, 0.65, 1.0, 1.0)))
    spy_vol_cap = float(params.get("spy_vol_cap", 0.20))
    min_throttle = float(params.get("min_throttle", 0.50))
    vol_floor = float(params.get("vol_floor", 0.06))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    offensive_clusters = OFFENSIVE_CLUSTERS | {"managed_futures"}
    offensive_mask = np.array(
        [cluster_of(sym) in offensive_clusters and sym not in sweep_symbols for sym in panel.symbols],
        dtype=bool,
    )
    defensive_indices = [panel.symbol_index[s] for s in MF_DEFENSIVE_HAVENS if s in panel.symbol_index]
    canary_indices = [panel.symbol_index[s] for s in CANARY_ANCHORS if s in panel.symbol_index]
    spy_idx = panel.symbol_index.get("SPY")

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    bil_idx = _bil_index(panel, sweep_symbols)

    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    start_t = max(252, max(lookbacks)) + skip_sessions
    held_off: set[int] = set()

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref < 252:
            continue

        n_bad, active_canaries = _count_bad_canaries(panel, close, bil_idx, canary_indices, ref, t)
        if active_canaries == 0:
            defensive_share = 0.0
        else:
            sched_idx = min(n_bad, len(defensive_schedule) - 1)
            defensive_share = max(0.0, min(1.0, defensive_schedule[sched_idx]))
        offensive_share = 1.0 - defensive_share

        throttle = 1.0
        if spy_idx is not None and spy_vol_cap > 0.0:
            v20 = float(panel.rolling_vol_20[t, spy_idx])
            if math.isfinite(v20) and v20 > spy_vol_cap:
                throttle = max(min_throttle, spy_vol_cap / v20)

        if offensive_share > 1e-9:
            scored_off = _score_excess_momentum_pool(
                panel,
                close,
                vol,
                bil_idx,
                t,
                ref,
                eligible_mask=offensive_mask,
                lookbacks=lookbacks,
                vol_power=vol_power,
            )
            chosen_off = _select_with_hysteresis_and_cluster_cap(
                scored_off,
                panel.symbols,
                held_off,
                top_k=top_k,
                buffer_slots=buffer_slots,
                max_per_cluster=max_per_cluster,
            )
            held_off = {item[0] for item in chosen_off}
            if chosen_off:
                inv_damped = [1.0 / (item[2] ** vol_power) for item in chosen_off]
                denom = sum(inv_damped)
                fill_frac = min(1.0, len(chosen_off) / max(1, top_k))
                for (j, _, _), w_raw in zip(chosen_off, inv_damped):
                    weights[t, j] += throttle * offensive_share * fill_frac * (w_raw / denom)
        else:
            held_off = set()

        if defensive_share > 1e-9:
            scored_def: list[tuple[int, float]] = []
            for dj in defensive_indices:
                if not (panel.admitted_at_close[t, dj] and risky_mask[dj]):
                    continue
                sc = _score_13612w_excess(close, bil_idx, ref, dj)
                if sc is not None and sc > 0.0:
                    scored_def.append((dj, sc))
            scored_def.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
            chosen_def = scored_def[:defensive_top_k]
            if chosen_def:
                slot_w = (throttle * defensive_share) / max(1, defensive_top_k)
                for dj, _ in chosen_def:
                    weights[t, dj] += slot_w

    return weights


@register_signal("risk_balanced_mf_all_weather_v1")
def _signal_risk_balanced_mf_all_weather_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """6-pillar macro All-Weather GTAA trend with always-on 1x Managed Futures & metal vol guard."""
    budgets: dict[str, float] = {
        "us_equities": float(params.get("budget_us_equities", 0.35)),
        "intl_equities": float(params.get("budget_intl_equities", 0.15)),
        "precious_metals": float(params.get("budget_precious_metals", 0.10)),
        "commodities": float(params.get("budget_commodities", 0.05)),
        "fixed_income_credit": float(params.get("budget_fixed_income_credit", 0.15)),
    }
    slots_per_bucket: dict[str, int] = {
        "us_equities": int(params.get("slots_us_equities", 2)),
        "intl_equities": int(params.get("slots_intl_equities", 2)),
        "precious_metals": int(params.get("slots_precious_metals", 1)),
        "commodities": int(params.get("slots_commodities", 1)),
        "fixed_income_credit": int(params.get("slots_fixed_income_credit", 2)),
    }
    mf_budget = float(params.get("budget_managed_futures", 0.20))
    sma_window = int(params.get("sma_window", 200))
    skip_sessions = int(params.get("skip_sessions", 5))
    max_metal_vol = float(params.get("max_metal_vol", 0.25))
    redistribute_frac = float(params.get("redistribute_frac", 0.0))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    close = panel.adj_close
    sma = pd.DataFrame(close).rolling(sma_window, min_periods=sma_window).mean().to_numpy(dtype=np.float64)
    bil_idx = _bil_index(panel, sweep_symbols)

    bucket_members: dict[str, list[int]] = {k: [] for k in budgets}
    for j, sym in enumerate(panel.symbols):
        if sym in sweep_symbols:
            continue
        b = _macro_bucket(sym)
        if b in bucket_members:
            bucket_members[b].append(j)

    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    start_t = max(252, sma_window) + skip_sessions

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref < 252:
            continue
        bil_126 = _bil_window_return(close, bil_idx, ref, 126)
        bil_252 = _bil_window_return(close, bil_idx, ref, 252)

        # Dedicated Managed Futures pillar (point-in-time fallback to positive-trend havens pre-2020).
        _allocate_mf_or_fallback(panel, weights, t, ref, bil_idx, budget=mf_budget, lookback=126)

        active_allocs: dict[str, list[tuple[int, float]]] = {}
        unused_budget = 0.0

        for bucket, b_weight in budgets.items():
            if b_weight <= 0.0:
                continue
            scored: list[tuple[int, float]] = []
            for j in bucket_members[bucket]:
                if not panel.admitted_at_close[t, j]:
                    continue
                if bucket == "precious_metals" and max_metal_vol > 0.0:
                    v63 = float(panel.rolling_vol_63[t, j])
                    if not (math.isfinite(v63) and v63 <= max_metal_vol):
                        continue
                c_ref = float(close[ref, j])
                c_126 = float(close[ref - 126, j])
                c_252 = float(close[ref - 252, j])
                s_ref = float(sma[ref, j])
                if not (
                    math.isfinite(c_ref)
                    and math.isfinite(c_126)
                    and math.isfinite(c_252)
                    and math.isfinite(s_ref)
                    and c_ref > 0.0
                    and c_126 > 0.0
                    and c_252 > 0.0
                ):
                    continue
                trend_score = 0.5 * (((c_ref / c_126) - 1.0) - bil_126) + 0.5 * (((c_ref / c_252) - 1.0) - bil_252)
                if c_ref > s_ref and trend_score > 0.0:
                    scored.append((j, trend_score))

            scored.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
            chosen = scored[: max(1, slots_per_bucket[bucket])]
            if not chosen:
                unused_budget += b_weight
                continue
            per_asset = b_weight / len(chosen)
            active_allocs[bucket] = [(j, per_asset) for j, _ in chosen]

        if not active_allocs:
            continue

        active_total = sum(sum(w for _, w in pairs) for pairs in active_allocs.values())
        scale = 1.0
        if redistribute_frac > 0.0 and unused_budget > 0.0 and active_total > 0.0:
            scale = (active_total + redistribute_frac * unused_budget) / active_total
        for pairs in active_allocs.values():
            for j, w in pairs:
                weights[t, j] += w * scale

    return weights


@register_signal("core_mf_ensemble_v1")
def _signal_core_mf_ensemble_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Fixed-weight 58-ETF ensemble blending Core-Satellite-MF, Canary-MF, and All-Weather-MF."""
    w_core = float(params.get("w_core_sat", 0.45))
    w_canary = float(params.get("w_canary_mf", 0.30))
    w_aw = float(params.get("w_aw_mf", 0.25))
    total = w_core + w_canary + w_aw
    if total <= 0.0:
        raise ValueError("Ensemble weights must sum to a positive value.")
    w_core /= total
    w_canary /= total
    w_aw /= total

    m1 = _signal_core_satellite_mf_v1(panel, dict(params.get("core_sat_params", {})), sweep_symbols)
    m2 = _signal_canary_mf_dual_momentum_v1(panel, dict(params.get("canary_mf_params", {})), sweep_symbols)
    m3 = _signal_risk_balanced_mf_all_weather_v1(panel, dict(params.get("aw_mf_params", {})), sweep_symbols)

    def _cap(mat: np.ndarray) -> np.ndarray:
        row_sum = mat.sum(axis=1, keepdims=True)
        scale = np.where(row_sum > 1.0, 1.0 / np.where(row_sum > 1.0, row_sum, 1.0), 1.0)
        return mat * scale

    return w_core * _cap(m1) + w_canary * _cap(m2) + w_aw * _cap(m3)
