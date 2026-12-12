"""Phase 3 orthogonal, low-parameter, causal unlevered long-only ETF alpha sleeves.

Every sleeve obeys the strict project mandate:
- 100% long-only, unlevered, gross risky exposure <= 1.0 (residual sweeps to BIL).
- Strictly causal at close of session t (no lookahead, no silent fill/splicing).
- Operates on the full supported 52-ETF audited pool with explicit macro cluster caps.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np
import pandas as pd

from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.signals import register_signal

ETF_CLUSTER_MAP: dict[str, str] = {
    # Cash sweep
    "BIL": "cash_sweep",
    # US Equities & Sectors (16)
    "SPY": "us_equities",
    "MDY": "us_equities",
    "IWM": "us_equities",
    "XLB": "us_equities",
    "XLC": "us_equities",
    "XLE": "us_equities",
    "XLI": "us_equities",
    "XLK": "us_equities",
    "XLP": "us_equities",
    "XLU": "us_equities",
    "XLV": "us_equities",
    "XLY": "us_equities",
    "SOXX": "us_equities",
    "IBB": "us_equities",
    "IAT": "us_equities",
    "ITA": "us_equities",
    # International Developed & EM Equities (13)
    "EFA": "intl_equities",
    "VGK": "intl_equities",
    "EWG": "intl_equities",
    "EWU": "intl_equities",
    "EWJ": "intl_equities",
    "EWA": "intl_equities",
    "EWC": "intl_equities",
    "EWH": "intl_equities",
    "EEM": "intl_equities",
    "EWT": "intl_equities",
    "EWY": "intl_equities",
    "INDA": "intl_equities",
    "MCHI": "intl_equities",
    # Sovereign Rates, Broad Bonds & Inflation (8)
    "SHY": "rates_inflation",
    "IEF": "rates_inflation",
    "TLT": "rates_inflation",
    "AGG": "rates_inflation",
    "MBB": "rates_inflation",
    "TIP": "rates_inflation",
    "IGOV": "rates_inflation",
    "IBND": "rates_inflation",
    # Corporate Credit & EM Debt (4)
    "LQD": "credit_em_debt",
    "HYG": "credit_em_debt",
    "EMB": "credit_em_debt",
    "LEMB": "credit_em_debt",
    # Precious Metals (3)
    "GLD": "precious_metals",
    "SLV": "precious_metals",
    "PPLT": "precious_metals",
    # Broad Commodities, Energy, Industrial Metals & Agriculture (7)
    "DBC": "commodities",
    "USO": "commodities",
    "DBB": "commodities",
    "CPER": "commodities",
    "DBA": "commodities",
    "CORN": "commodities",
    "WEAT": "commodities",
    # Orthogonal Phase 3 onboarded sleeves (Managed Futures, Defensive Equity Factors, T-Bill Sweep)
    "CTA": "managed_futures",
    "DBMF": "managed_futures",
    "KMLM": "managed_futures",
    "SGOV": "cash_sweep",
    "QUAL": "us_equities",
    "USMV": "us_equities",
}


def cluster_of(symbol: str) -> str:
    return ETF_CLUSTER_MAP.get(symbol.upper(), "other")


def _select_with_cluster_cap(
    scored: list[tuple[int, float, float]],
    symbols: tuple[str, ...],
    *,
    top_k: int,
    max_per_cluster: int,
) -> list[tuple[int, float, float]]:
    """Select up to top_k highest-scoring assets respecting a per-cluster concentration cap."""
    scored.sort(key=lambda item: (-item[1], symbols[item[0]]))
    chosen: list[tuple[int, float, float]] = []
    counts: dict[str, int] = {}
    for item in scored:
        j = item[0]
        cl = cluster_of(symbols[j])
        if counts.get(cl, 0) >= max_per_cluster:
            continue
        chosen.append(item)
        counts[cl] = counts.get(cl, 0) + 1
        if len(chosen) >= top_k:
            break
    return chosen


def _bil_index(panel: GovernedPanel, sweep_symbols: frozenset[str]) -> int | None:
    if "BIL" in panel.symbol_index:
        return panel.symbol_index["BIL"]
    for sym in sorted(sweep_symbols):
        if sym in panel.symbol_index:
            return panel.symbol_index[sym]
    return None


def _bil_window_return(close: np.ndarray, bil_idx: int | None, ref: int, lb: int) -> float:
    if bil_idx is None or ref - lb < 0:
        return 0.0
    c_now = float(close[ref, bil_idx])
    c_past = float(close[ref - lb, bil_idx])
    if math.isfinite(c_now) and math.isfinite(c_past) and c_now > 0.0 and c_past > 0.0:
        return (c_now / c_past) - 1.0
    return 0.0


def _spy_vol_throttle(
    panel: GovernedPanel,
    t: int,
    *,
    vol_ratio_trigger: float,
    abs_vol_trigger: float,
    stress_throttle: float,
) -> float:
    """Smooth macro stress throttle in [stress_throttle, 1.0] driven causally by SPY vol."""
    spy_idx = panel.symbol_index.get("SPY")
    if spy_idx is None:
        return 1.0
    v20 = float(panel.rolling_vol_20[t, spy_idx])
    v63 = float(panel.rolling_vol_63[t, spy_idx])
    if not (math.isfinite(v20) and math.isfinite(v63) and v63 > 0.0):
        return 1.0
    ratio = v20 / max(v63, 0.06)
    ratio_stress = max(0.0, min(1.0, (ratio - vol_ratio_trigger) / 0.50))
    abs_stress = max(0.0, min(1.0, (v20 - abs_vol_trigger) / 0.16))
    stress = max(ratio_stress, abs_stress)
    return 1.0 - stress * (1.0 - stress_throttle)


@register_signal("cluster_dual_tsmom_v1")
def _signal_cluster_dual_tsmom_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Cluster-capped excess-over-BIL multi-horizon TSMOM with inverse-vol sizing & vol throttle."""
    lookbacks = tuple(int(v) for v in params.get("lookbacks", (63, 126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    vol_floor = float(params.get("vol_floor", 0.04))
    top_k = int(params.get("top_k", 6))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    target_asset_vol = float(params.get("target_asset_vol", 0.13))
    min_excess_z = float(params.get("min_excess_z", 0.0))
    stress_throttle = float(params.get("stress_throttle", 0.70))
    vol_ratio_trigger = float(params.get("vol_ratio_trigger", 1.25))
    abs_vol_trigger = float(params.get("abs_vol_trigger", 0.24))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    bil_idx = _bil_index(panel, sweep_symbols)
    max_lb = max(lookbacks) + skip_sessions

    for t in range(max_lb, n_days):
        ref = t - skip_sessions
        if ref < 0:
            continue
        eligible = np.flatnonzero(panel.admitted_at_close[t] & risky_mask)
        if len(eligible) == 0:
            continue

        bil_rets = {lb: _bil_window_return(close, bil_idx, ref, lb) for lb in lookbacks}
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
                excess_ret = ((c_ref / c_past) - 1.0) - bil_rets[lb]
                z_terms.append(excess_ret / (v_ann * math.sqrt(lb / 252.0)))
            if not z_terms:
                continue
            mean_z = float(sum(z_terms) / len(z_terms))
            if mean_z > min_excess_z:
                scored.append((int(j), mean_z, v_ann))

        if not scored:
            continue
        chosen = _select_with_cluster_cap(
            scored,
            panel.symbols,
            top_k=top_k,
            max_per_cluster=max_per_cluster,
        )
        throttle = _spy_vol_throttle(
            panel,
            t,
            vol_ratio_trigger=vol_ratio_trigger,
            abs_vol_trigger=abs_vol_trigger,
            stress_throttle=stress_throttle,
        )
        slot_budget = throttle / max(1, top_k)
        for j, mean_z, v_ann in chosen:
            strength = min(1.0, max(0.25, mean_z))
            weights[t, j] = slot_budget * strength * (target_asset_vol / v_ann)

    return weights


@register_signal("cross_asset_carry_trend_v1")
def _signal_cross_asset_carry_trend_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Causal cash-distribution carry yield combined with positive trend confirmation."""
    trend_window = int(params.get("trend_window", 126))
    skip_sessions = int(params.get("skip_sessions", 5))
    min_carry = float(params.get("min_carry", 0.015))
    carry_hurdle_frac = float(params.get("carry_hurdle_frac", 0.50))
    trend_bonus_weight = float(params.get("trend_bonus_weight", 0.25))
    vol_floor = float(params.get("vol_floor", 0.04))
    top_k = int(params.get("top_k", 6))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    target_asset_vol = float(params.get("target_asset_vol", 0.10))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    carry = panel.trailing_carry_256
    bil_idx = _bil_index(panel, sweep_symbols)
    start_t = max(trend_window + skip_sessions, 63)

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref - trend_window < 0:
            continue
        eligible = np.flatnonzero(panel.admitted_at_close[t] & risky_mask)
        if len(eligible) == 0:
            continue

        bil_carry = 0.0
        if bil_idx is not None and math.isfinite(float(carry[t, bil_idx])):
            bil_carry = max(0.0, float(carry[t, bil_idx]))
        bil_ret = _bil_window_return(close, bil_idx, ref, trend_window)
        ann_factor = 252.0 / max(1, trend_window)

        scored: list[tuple[int, float, float]] = []
        for j in eligible:
            c_yield = float(carry[t, j])
            v_ann = float(vol[t, j])
            c_ref = float(close[ref, j])
            c_past = float(close[ref - trend_window, j])
            if not (
                math.isfinite(c_yield)
                and math.isfinite(v_ann)
                and math.isfinite(c_ref)
                and math.isfinite(c_past)
                and c_ref > 0.0
                and c_past > 0.0
            ):
                continue
            # Restrict to genuine cash-yielding assets so this sleeve stays orthogonal to zero-yield momentum.
            if c_yield < min_carry:
                continue
            trend_ret = (c_ref / c_past) - 1.0
            # Strict anti-yield-trap gate: reject assets in a negative total-return trend or deep excess drawdown.
            if trend_ret <= 0.0 or (trend_ret - bil_ret) < -0.02:
                continue

            carry_excess = c_yield - carry_hurdle_frac * bil_carry
            trend_ann_excess = (trend_ret - bil_ret) * ann_factor
            composite_yield = carry_excess + trend_bonus_weight * max(0.0, trend_ann_excess)
            if composite_yield <= 0.0:
                continue
            score = composite_yield / v_ann
            scored.append((int(j), score, v_ann))

        if not scored:
            continue
        chosen = _select_with_cluster_cap(
            scored,
            panel.symbols,
            top_k=top_k,
            max_per_cluster=max_per_cluster,
        )
        slot_budget = 1.0 / max(1, top_k)
        for j, score, v_ann in chosen:
            strength = min(1.0, max(0.35, score * 2.0))
            weights[t, j] = slot_budget * strength * (target_asset_vol / v_ann)

    return weights


@register_signal("structural_overnight_drift_v1")
def _signal_structural_overnight_drift_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Institutional overnight-vs-intraday return drift gated by causal excess-over-BIL confirmation."""
    window = int(params.get("window", 63))
    confirm_window = int(params.get("confirm_window", 126))
    skip_sessions = int(params.get("skip_sessions", 5))
    intraday_penalty = float(params.get("intraday_penalty", 0.50))
    vol_floor = float(params.get("vol_floor", 0.04))
    top_k = int(params.get("top_k", 6))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    target_asset_vol = float(params.get("target_asset_vol", 0.12))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)

    on_mean = pd.DataFrame(panel.overnight_returns).rolling(window, min_periods=window).mean().to_numpy(dtype=np.float64)
    id_mean = pd.DataFrame(panel.intraday_returns).rolling(window, min_periods=window).mean().to_numpy(dtype=np.float64)

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    bil_idx = _bil_index(panel, sweep_symbols)
    start_t = max(window, confirm_window + skip_sessions)

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref - confirm_window < 0:
            continue
        eligible = np.flatnonzero(panel.admitted_at_close[t] & risky_mask)
        if len(eligible) == 0:
            continue
        bil_ret = _bil_window_return(close, bil_idx, ref, confirm_window)

        scored: list[tuple[int, float, float]] = []
        for j in eligible:
            on_avg = float(on_mean[t, j])
            id_avg = float(id_mean[t, j])
            v_ann = float(vol[t, j])
            c_ref = float(close[ref, j])
            c_past = float(close[ref - confirm_window, j])
            if not (
                math.isfinite(on_avg)
                and math.isfinite(id_avg)
                and math.isfinite(v_ann)
                and math.isfinite(c_ref)
                and math.isfinite(c_past)
                and c_ref > 0.0
                and c_past > 0.0
            ):
                continue
            # Require positive overnight drift and positive medium-term excess return over BIL.
            if on_avg <= 0.0:
                continue
            confirm_excess = ((c_ref / c_past) - 1.0) - bil_ret
            if confirm_excess <= 0.0:
                continue
            spread_ann = (on_avg - intraday_penalty * id_avg) * 252.0
            if spread_ann <= 0.0:
                continue
            drift_z = spread_ann / v_ann
            scored.append((int(j), drift_z, v_ann))

        if not scored:
            continue
        chosen = _select_with_cluster_cap(
            scored,
            panel.symbols,
            top_k=top_k,
            max_per_cluster=max_per_cluster,
        )
        slot_budget = 1.0 / max(1, top_k)
        for j, drift_z, v_ann in chosen:
            strength = min(1.0, max(0.25, drift_z * 0.5))
            weights[t, j] = slot_budget * strength * (target_asset_vol / v_ann)

    return weights


@register_signal("multi_sleeve_core_satellite_v1")
def _signal_multi_sleeve_core_satellite_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Interpretable fixed-weight orthogonal ensemble blending TSMOM, Carry+Trend, and Overnight Drift."""
    w_tsmom = float(params.get("w_tsmom", 0.50))
    w_carry = float(params.get("w_carry", 0.30))
    w_overnight = float(params.get("w_overnight", 0.20))
    total_w = w_tsmom + w_carry + w_overnight
    if total_w <= 0.0:
        raise ValueError("Ensemble sleeve weights must sum to a positive value.")
    w_tsmom /= total_w
    w_carry /= total_w
    w_overnight /= total_w

    tsmom_params = dict(params.get("tsmom_params", {}))
    carry_params = dict(params.get("carry_params", {}))
    overnight_params = dict(params.get("overnight_params", {}))

    w1 = _signal_cluster_dual_tsmom_v1(panel, tsmom_params, sweep_symbols)
    w2 = _signal_cross_asset_carry_trend_v1(panel, carry_params, sweep_symbols)
    w3 = _signal_structural_overnight_drift_v1(panel, overnight_params, sweep_symbols)

    # Cap each sleeve individually to <= 1.0 before blending so one sleeve cannot crowd out the others.
    def _cap_gross(mat: np.ndarray) -> np.ndarray:
        row_sum = mat.sum(axis=1, keepdims=True)
        scale = np.where(row_sum > 1.0, 1.0 / np.where(row_sum > 1.0, row_sum, 1.0), 1.0)
        return mat * scale

    return w_tsmom * _cap_gross(w1) + w_carry * _cap_gross(w2) + w_overnight * _cap_gross(w3)


# ---------------------------------------------------------------------------
# Phase 3 Round 2: Unlevered Macro-Budgeted & Low-Turnover Alpha Sleeves
# Designed to resolve the two structural unlevered pathologies observed in Round 1:
#   1) Raw 1/vol_63 weighting letting 4%-vol bonds soak up 70% of unlevered capital.
#   2) Hard top_k=6 cross-sectional rank churn generating 5x-8x annual turnover.
# ---------------------------------------------------------------------------

CANARY_ANCHORS: tuple[str, ...] = ("SPY", "EFA", "EEM", "AGG")
DEFENSIVE_HAVENS: tuple[str, ...] = ("IEF", "TLT", "TIP", "SHY", "GLD", "DBC", "XLE", "XLP", "XLU")
OFFENSIVE_CLUSTERS: frozenset[str] = frozenset(
    {"us_equities", "intl_equities", "precious_metals", "commodities", "credit_em_debt"}
)


def _score_13612w_excess(
    close: np.ndarray,
    bil_idx: int | None,
    ref: int,
    j: int,
) -> float | None:
    """Weighted 1/3/6/12-month excess return over BIL (Keller 13612W convention)."""
    if ref < 252:
        return None
    c_ref = float(close[ref, j])
    if not (math.isfinite(c_ref) and c_ref > 0.0):
        return None
    horizons = ((21, 12.0), (63, 4.0), (126, 2.0), (252, 1.0))
    total = 0.0
    for lb, wt in horizons:
        c_past = float(close[ref - lb, j])
        if not (math.isfinite(c_past) and c_past > 0.0):
            return None
        bil_r = _bil_window_return(close, bil_idx, ref, lb)
        total += wt * (((c_ref / c_past) - 1.0) - bil_r)
    return total / 19.0


@register_signal("canary_dual_momentum_v1")
def _signal_canary_dual_momentum_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Canary-protected macro dual momentum with vol^alpha damping and defensive haven rotation."""
    lookbacks = tuple(int(v) for v in params.get("lookbacks", (63, 126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    top_k = int(params.get("top_k", 5))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    vol_power = float(params.get("vol_power", 0.35))
    defensive_top_k = int(params.get("defensive_top_k", 2))
    defensive_schedule = tuple(float(v) for v in params.get("defensive_schedule", (0.0, 0.25, 0.65, 1.0, 1.0)))
    vol_floor = float(params.get("vol_floor", 0.06))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    offensive_mask = np.array(
        [cluster_of(sym) in OFFENSIVE_CLUSTERS and sym not in sweep_symbols for sym in panel.symbols],
        dtype=bool,
    )
    defensive_indices = [panel.symbol_index[s] for s in DEFENSIVE_HAVENS if s in panel.symbol_index]
    canary_indices = [panel.symbol_index[s] for s in CANARY_ANCHORS if s in panel.symbol_index]

    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    bil_idx = _bil_index(panel, sweep_symbols)
    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    start_t = max(252, max(lookbacks)) + skip_sessions

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref < 252:
            continue

        # 1. Canary breadth check across canonical global equity + bond anchors.
        n_bad = 0
        active_canaries = 0
        for cj in canary_indices:
            sc = _score_13612w_excess(close, bil_idx, ref, cj)
            if sc is None:
                continue
            active_canaries += 1
            if sc <= 0.0:
                n_bad += 1
        if active_canaries == 0:
            defensive_share = 0.0
        else:
            sched_idx = min(n_bad, len(defensive_schedule) - 1)
            defensive_share = max(0.0, min(1.0, defensive_schedule[sched_idx]))
        offensive_share = 1.0 - defensive_share

        # 2. Offensive growth sleeve: damped-vol excess return over BIL with cluster caps.
        if offensive_share > 1e-9:
            bil_rets = {lb: _bil_window_return(close, bil_idx, ref, lb) for lb in lookbacks}
            eligible_off = np.flatnonzero(panel.admitted_at_close[t] & offensive_mask)
            scored_off: list[tuple[int, float, float]] = []
            for j in eligible_off:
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
                    ex_ann = (((c_ref / c_past) - 1.0) - bil_rets[lb]) * (252.0 / lb)
                    terms.append(ex_ann)
                if not terms:
                    continue
                mean_ex = float(sum(terms) / len(terms))
                if mean_ex > 0.0:
                    score = mean_ex / (v_ann ** vol_power)
                    scored_off.append((int(j), score, v_ann))
            chosen_off = _select_with_cluster_cap(
                scored_off,
                panel.symbols,
                top_k=top_k,
                max_per_cluster=max_per_cluster,
            )
            if chosen_off:
                inv_damped = [1.0 / (item[2] ** vol_power) for item in chosen_off]
                denom = sum(inv_damped)
                # Scale smoothly if fewer than top_k assets pass absolute momentum; residual sweeps to BIL.
                fill_frac = min(1.0, len(chosen_off) / max(1, top_k))
                for (j, _, _), w_raw in zip(chosen_off, inv_damped):
                    weights[t, j] += offensive_share * fill_frac * (w_raw / denom)

        # 3. Defensive sleeve: positive-excess havens only; failed havens sweep directly into BIL.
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
                slot_w = defensive_share / max(1, defensive_top_k)
                for dj, _ in chosen_def:
                    weights[t, dj] += slot_w

    return weights


def _macro_bucket(symbol: str) -> str:
    cl = cluster_of(symbol)
    if cl in {"rates_inflation", "credit_em_debt"}:
        return "fixed_income_credit"
    return cl


@register_signal("all_weather_cluster_trend_v1")
def _signal_all_weather_cluster_trend_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Permanent macro cluster-budgeted GTAA trend following with BIL sweep on broken clusters."""
    budgets: dict[str, float] = {
        "us_equities": float(params.get("budget_us_equities", 0.40)),
        "intl_equities": float(params.get("budget_intl_equities", 0.20)),
        "precious_metals": float(params.get("budget_precious_metals", 0.15)),
        "commodities": float(params.get("budget_commodities", 0.10)),
        "fixed_income_credit": float(params.get("budget_fixed_income_credit", 0.15)),
    }
    slots_per_bucket: dict[str, int] = {
        "us_equities": int(params.get("slots_us_equities", 2)),
        "intl_equities": int(params.get("slots_intl_equities", 2)),
        "precious_metals": int(params.get("slots_precious_metals", 1)),
        "commodities": int(params.get("slots_commodities", 1)),
        "fixed_income_credit": int(params.get("slots_fixed_income_credit", 2)),
    }
    sma_window = int(params.get("sma_window", 200))
    skip_sessions = int(params.get("skip_sessions", 5))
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

        active_allocs: dict[str, list[tuple[int, float]]] = {}
        unused_budget = 0.0

        for bucket, b_weight in budgets.items():
            if b_weight <= 0.0:
                continue
            scored: list[tuple[int, float]] = []
            for j in bucket_members[bucket]:
                if not panel.admitted_at_close[t, j]:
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
                ex_126 = ((c_ref / c_126) - 1.0) - bil_126
                ex_252 = ((c_ref / c_252) - 1.0) - bil_252
                trend_score = 0.5 * ex_126 + 0.5 * ex_252
                # Strict dual trend gate: above 200-session SMA AND positive excess return over BIL.
                if c_ref > s_ref and trend_score > 0.0:
                    scored.append((j, trend_score))
            scored.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
            k_slots = max(1, slots_per_bucket[bucket])
            chosen = scored[:k_slots]
            if not chosen:
                unused_budget += b_weight
                continue
            # If only 1 of 2 slots qualifies, allocate full bucket to the qualified leader (still <= 25% mandate cap).
            per_asset = b_weight / len(chosen)
            active_allocs[bucket] = [(j, per_asset) for j, _ in chosen]

        if not active_allocs:
            continue

        # Optional partial redistribution of unused budget to surviving uptrending clusters; remainder sweeps to BIL.
        active_total = sum(sum(w for _, w in pairs) for pairs in active_allocs.values())
        scale = 1.0
        if redistribute_frac > 0.0 and unused_budget > 0.0 and active_total > 0.0:
            scale = (active_total + redistribute_frac * unused_budget) / active_total

        for pairs in active_allocs.values():
            for j, w in pairs:
                weights[t, j] += w * scale

    return weights


@register_signal("damped_momentum_carry_v1")
def _signal_damped_momentum_carry_v1(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Vol-damped excess momentum + causal cash-yield tilt with strict rank hysteresis."""
    lookbacks = tuple(int(v) for v in params.get("lookbacks", (126, 252)))
    skip_sessions = int(params.get("skip_sessions", 5))
    top_k = int(params.get("top_k", 6))
    buffer_slots = int(params.get("buffer_slots", 5))
    max_per_cluster = int(params.get("max_per_cluster", 2))
    vol_power = float(params.get("vol_power", 0.50))
    carry_weight = float(params.get("carry_weight", 0.50))
    vol_floor = float(params.get("vol_floor", 0.06))

    n_days, n_syms = len(panel.days), len(panel.symbols)
    risky_mask = np.array([sym not in sweep_symbols for sym in panel.symbols], dtype=bool)
    close = panel.adj_close
    vol = np.maximum(panel.rolling_vol_63, vol_floor)
    carry = panel.trailing_carry_256
    bil_idx = _bil_index(panel, sweep_symbols)

    weights = np.zeros((n_days, n_syms), dtype=np.float64)
    start_t = max(lookbacks) + skip_sessions
    held_set: set[int] = set()

    for t in range(start_t, n_days):
        ref = t - skip_sessions
        if ref < max(lookbacks):
            continue
        eligible = np.flatnonzero(panel.admitted_at_close[t] & risky_mask)
        if len(eligible) == 0:
            held_set = set()
            continue

        bil_rets = {lb: _bil_window_return(close, bil_idx, ref, lb) for lb in lookbacks}
        bil_carry = 0.0
        if bil_idx is not None and math.isfinite(float(carry[t, bil_idx])):
            bil_carry = max(0.0, float(carry[t, bil_idx]))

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
            if mean_ex <= 0.0:
                continue
            c_yield = float(carry[t, j]) if math.isfinite(float(carry[t, j])) else 0.0
            carry_tilt = max(0.0, c_yield - 0.5 * bil_carry)
            score = (mean_ex + carry_weight * carry_tilt) / (v_ann ** vol_power)
            scored.append((int(j), score, v_ann))

        if not scored:
            held_set = set()
            continue

        scored.sort(key=lambda item: (-item[1], panel.symbols[item[0]]))
        # Rank hysteresis: retain existing positive-trend holdings inside top (top_k + buffer_slots).
        buffer_pool = scored[: top_k + buffer_slots]
        buffer_map = {item[0]: item for item in buffer_pool}

        chosen: list[tuple[int, float, float]] = []
        cluster_counts: dict[str, int] = {}

        # First keep incumbents still inside the hysteresis buffer (in score order).
        for item in buffer_pool:
            j = item[0]
            if j not in held_set:
                continue
            cl = cluster_of(panel.symbols[j])
            if cluster_counts.get(cl, 0) >= max_per_cluster:
                continue
            chosen.append(item)
            cluster_counts[cl] = cluster_counts.get(cl, 0) + 1
            if len(chosen) >= top_k:
                break

        # Fill remaining slots with highest-ranked new candidates respecting cluster cap.
        if len(chosen) < top_k:
            chosen_ids = {item[0] for item in chosen}
            for item in scored:
                j = item[0]
                if j in chosen_ids:
                    continue
                cl = cluster_of(panel.symbols[j])
                if cluster_counts.get(cl, 0) >= max_per_cluster:
                    continue
                chosen.append(item)
                chosen_ids.add(j)
                cluster_counts[cl] = cluster_counts.get(cl, 0) + 1
                if len(chosen) >= top_k:
                    break

        del buffer_map
        held_set = {item[0] for item in chosen}
        if not chosen:
            continue

        inv_damped = [1.0 / (item[2] ** vol_power) for item in chosen]
        denom = sum(inv_damped)
        fill_frac = min(1.0, len(chosen) / max(1, top_k))
        for (j, _, _), w_raw in zip(chosen, inv_damped):
            weights[t, j] = fill_frac * (w_raw / denom)

    return weights


@register_signal("macro_multi_sleeve_v2")
def _signal_macro_multi_sleeve_v2(
    panel: GovernedPanel,
    params: Mapping[str, Any],
    sweep_symbols: frozenset[str],
) -> np.ndarray:
    """Fixed-weight unlevered ensemble blending Canary Dual Momentum, All-Weather Trend, and Damped Mom+Carry."""
    w_canary = float(params.get("w_canary", 0.40))
    w_all_weather = float(params.get("w_all_weather", 0.35))
    w_damped = float(params.get("w_damped", 0.25))
    total = w_canary + w_all_weather + w_damped
    if total <= 0.0:
        raise ValueError("Ensemble weights must sum to a positive value.")
    w_canary /= total
    w_all_weather /= total
    w_damped /= total

    m1 = _signal_canary_dual_momentum_v1(panel, dict(params.get("canary_params", {})), sweep_symbols)
    m2 = _signal_all_weather_cluster_trend_v1(panel, dict(params.get("all_weather_params", {})), sweep_symbols)
    m3 = _signal_damped_momentum_carry_v1(panel, dict(params.get("damped_params", {})), sweep_symbols)

    def _cap(mat: np.ndarray) -> np.ndarray:
        row_sum = mat.sum(axis=1, keepdims=True)
        scale = np.where(row_sum > 1.0, 1.0 / np.where(row_sum > 1.0, row_sum, 1.0), 1.0)
        return mat * scale

    return w_canary * _cap(m1) + w_all_weather * _cap(m2) + w_damped * _cap(m3)
