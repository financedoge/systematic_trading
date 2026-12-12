"""Excess-over-RF performance metrics, guardrails, and paired bootstrap tests."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.simulator import SimulationResult
from systematic_trading.experiments.spec import SelectionGuardrailsSpec

TRADING_DAYS_PER_YEAR = 252.0


def _annualized_cagr(returns: np.ndarray) -> float:
    n = len(returns)
    if n == 0:
        return 0.0
    wealth = float(np.prod(1.0 + returns))
    if wealth <= 0.0:
        return -1.0
    years = max(n / TRADING_DAYS_PER_YEAR, 1.0 / TRADING_DAYS_PER_YEAR)
    return float(wealth ** (1.0 / years) - 1.0)


def _max_drawdown_magnitude(returns: np.ndarray) -> float:
    if len(returns) == 0:
        return 0.0
    wealth = np.cumprod(1.0 + returns)
    peak = np.maximum.accumulate(np.insert(wealth, 0, 1.0))[1:]
    drawdowns = 1.0 - (wealth / np.maximum(peak, 1e-12))
    return float(max(0.0, np.max(drawdowns)))


def _excess_sharpe_from_arrays(returns: np.ndarray, rf: np.ndarray) -> float:
    if len(returns) < 2:
        return 0.0
    excess = returns - rf
    if float(np.max(np.abs(excess))) < 1e-12:
        return 0.0
    std = float(np.std(excess, ddof=1))
    if std <= 1e-12:
        return 0.0
    return float((np.mean(excess) / std) * math.sqrt(TRADING_DAYS_PER_YEAR))


def _excess_sortino_from_arrays(returns: np.ndarray, rf: np.ndarray) -> float:
    if len(returns) < 2:
        return 0.0
    excess = returns - rf
    if float(np.max(np.abs(excess))) < 1e-12:
        return 0.0
    downside = excess[excess < 0.0]
    if len(downside) == 0:
        return float((np.mean(excess) / 1e-6) * math.sqrt(TRADING_DAYS_PER_YEAR)) if np.mean(excess) > 0 else 0.0
    downside_dev = math.sqrt(float(np.mean(downside * downside)))
    if downside_dev <= 1e-12:
        return 0.0
    return float((np.mean(excess) / downside_dev) * math.sqrt(TRADING_DAYS_PER_YEAR))


def risk_free_slice(
    panel: GovernedPanel,
    *,
    sweep_symbol: str,
    fallback_sweep_symbol: str | None = None,
    start_idx: int,
    end_idx: int,
) -> np.ndarray:
    """Extract causal daily risk-free ETF returns (falling back via fallback_sweep_symbol, then 0.0)."""
    rf_idx = panel.symbol_index.get(sweep_symbol)
    horizon = end_idx - start_idx + 1
    out = np.full(horizon, np.nan, dtype=np.float64)
    if rf_idx is not None:
        out = panel.daily_returns[start_idx : end_idx + 1, rf_idx].astype(np.float64, copy=True)
    if fallback_sweep_symbol:
        fb_idx = panel.symbol_index.get(fallback_sweep_symbol)
        if fb_idx is not None:
            fb_raw = panel.daily_returns[start_idx : end_idx + 1, fb_idx]
            out = np.where(np.isfinite(out), out, fb_raw)
    return np.where(np.isfinite(out), out, 0.0)


def compute_performance_metrics(
    sim: SimulationResult,
    rf_returns: np.ndarray,
    *,
    panel: GovernedPanel,
    sweep_symbols: frozenset[str] = frozenset({"BIL", "SGOV"}),
) -> dict[str, Any]:
    """Compute honest excess-over-RF performance and allocation diagnostics."""
    returns = np.asarray(sim.daily_returns, dtype=np.float64)
    rf = np.where(np.isfinite(rf_returns), rf_returns, 0.0)
    if len(returns) != len(rf):
        raise ValueError("Simulation returns and rf_returns must have equal length.")

    n = len(returns)
    excess_sharpe = _excess_sharpe_from_arrays(returns, rf)
    raw_sharpe = _excess_sharpe_from_arrays(returns, np.zeros_like(returns))
    excess_sortino = _excess_sortino_from_arrays(returns, rf)
    cagr = _annualized_cagr(returns)
    rf_cagr = _annualized_cagr(rf)
    excess_cagr = cagr - rf_cagr
    ann_vol = float(np.std(returns, ddof=1) * math.sqrt(TRADING_DAYS_PER_YEAR)) if n >= 2 else 0.0
    max_dd = _max_drawdown_magnitude(returns)
    calmar = (cagr / max_dd) if max_dd > 1e-9 else 0.0

    years = max(n / TRADING_DAYS_PER_YEAR, 1.0 / TRADING_DAYS_PER_YEAR)
    annual_turnover = float(np.sum(sim.daily_turnover) / years)
    annual_cost_bps = float(np.sum(sim.daily_cost_bps) / years)

    sweep_mask = np.array([sym in sweep_symbols for sym in panel.symbols], dtype=bool)
    avg_sweep_weight = float(np.mean(sim.held_weights[:, sweep_mask].sum(axis=1))) if sweep_mask.any() else 0.0
    avg_risky_weight = float(np.mean(sim.held_weights[:, ~sweep_mask].sum(axis=1))) if (~sweep_mask).any() else 0.0
    avg_idle_cash_weight = float(np.mean(np.maximum(0.0, 1.0 - sim.held_weights.sum(axis=1))))

    return {
        "sessions": n,
        "excess_sharpe": excess_sharpe,
        "raw_sharpe_zero_rf": raw_sharpe,
        "excess_sortino": excess_sortino,
        "cagr": cagr,
        "rf_cagr": rf_cagr,
        "excess_cagr": excess_cagr,
        "annual_vol": ann_vol,
        "max_drawdown": max_dd,
        "calmar": calmar,
        "annual_one_way_turnover": annual_turnover,
        "annual_cost_drag_bps": annual_cost_bps,
        "execution_count": int(sim.execution_count),
        "total_cost_usd": float(sim.total_cost_usd),
        "avg_risky_weight": avg_risky_weight,
        "avg_sweep_weight": avg_sweep_weight,
        "avg_idle_cash_weight": avg_idle_cash_weight,
        "final_nav_usd": float(sim.nav_usd[-1]) if n else 0.0,
        "min_cash_usd": float(sim.min_cash_usd),
    }


def paired_block_bootstrap(
    cand_ret: np.ndarray,
    ctrl_ret: np.ndarray,
    rf_ret: np.ndarray,
    *,
    block_size: int = 20,
    draws: int = 1000,
    seed: int = 20261208,
) -> dict[str, Any]:
    """Paired circular block bootstrap on excess-over-RF Sharpe and annualized return diffs."""
    n = len(cand_ret)
    if n != len(ctrl_ret) or n != len(rf_ret):
        raise ValueError("Bootstrap return arrays must align in length.")
    if n < 2:
        return {
            "excess_sharpe_diff": 0.0,
            "excess_sharpe_diff_ci95": [0.0, 0.0],
            "annual_return_diff": 0.0,
            "annual_return_diff_ci95": [0.0, 0.0],
            "p_value_one_sided": 1.0,
        }

    rf = np.where(np.isfinite(rf_ret), rf_ret, 0.0)
    cand_ex = cand_ret - rf
    ctrl_ex = ctrl_ret - rf
    point_sr_diff = _excess_sharpe_from_arrays(cand_ret, rf) - _excess_sharpe_from_arrays(ctrl_ret, rf)
    point_ret_diff = float(np.mean(cand_ex - ctrl_ex) * TRADING_DAYS_PER_YEAR)

    rng = np.random.default_rng(seed)
    n_blocks = int(math.ceil(n / block_size))
    offsets = np.arange(block_size)
    sr_diffs = np.zeros(draws, dtype=np.float64)
    ret_diffs = np.zeros(draws, dtype=np.float64)

    for b in range(draws):
        starts = rng.integers(0, n, size=n_blocks)
        idx = ((starts[:, None] + offsets) % n).ravel()[:n]
        c_s = cand_ex[idx]
        b_s = ctrl_ex[idx]
        c_std = float(np.std(c_s, ddof=1))
        b_std = float(np.std(b_s, ddof=1))
        c_sr = (float(np.mean(c_s)) / c_std * math.sqrt(TRADING_DAYS_PER_YEAR)) if (c_std > 1e-12 and float(np.max(np.abs(c_s))) >= 1e-12) else 0.0
        b_sr = (float(np.mean(b_s)) / b_std * math.sqrt(TRADING_DAYS_PER_YEAR)) if (b_std > 1e-12 and float(np.max(np.abs(b_s))) >= 1e-12) else 0.0
        sr_diffs[b] = c_sr - b_sr
        ret_diffs[b] = float(np.mean(c_s - b_s) * TRADING_DAYS_PER_YEAR)

    p_val = float(np.mean(sr_diffs <= 0.0))
    return {
        "excess_sharpe_diff": point_sr_diff,
        "excess_sharpe_diff_ci95": [float(np.quantile(sr_diffs, 0.025)), float(np.quantile(sr_diffs, 0.975))],
        "annual_return_diff": point_ret_diff,
        "annual_return_diff_ci95": [float(np.quantile(ret_diffs, 0.025)), float(np.quantile(ret_diffs, 0.975))],
        "p_value_one_sided": p_val,
    }


def select_candidate_on_training(
    cell_metrics: Mapping[str, Mapping[str, Any]],
    guardrails: SelectionGuardrailsSpec,
) -> tuple[str, bool, list[str]]:
    """Pick the cell maximizing excess_sharpe subject to excess-CAGR, drawdown, and turnover guards."""
    if not cell_metrics:
        raise ValueError("cell_metrics cannot be empty.")

    passing: list[tuple[str, Mapping[str, Any]]] = []
    for name, m in cell_metrics.items():
        if float(m["excess_sharpe"]) < guardrails.min_excess_sharpe:
            continue
        if float(m["excess_cagr"]) < guardrails.min_excess_cagr:
            continue
        if float(m["max_drawdown"]) > guardrails.max_drawdown:
            continue
        if guardrails.max_annual_turnover is not None and float(m["annual_one_way_turnover"]) > guardrails.max_annual_turnover:
            continue
        passing.append((name, m))

    if passing:
        best_name, _ = max(
            passing,
            key=lambda item: (float(item[1]["excess_sharpe"]), -float(item[1]["annual_one_way_turnover"]), item[0]),
        )
        return best_name, True, [name for name, _ in passing]

    # Deterministic fallback: least bad drawdown-adjusted excess Sharpe if no cell meets all floors.
    best_name, _ = max(
        cell_metrics.items(),
        key=lambda item: (
            -max(0.0, float(item[1]["max_drawdown"]) - guardrails.max_drawdown),
            float(item[1]["excess_sharpe"]),
            -float(item[1]["annual_one_way_turnover"]),
            item[0],
        ),
    )
    return best_name, False, []


def format_pct(value: float | None) -> str:
    if value is None or not math.isfinite(value):
        return "n/a"
    return f"{value * 100.0:.2f}%"


def format_num(value: float | None, digits: int = 3) -> str:
    if value is None or not math.isfinite(value):
        return "n/a"
    return f"{value:.{digits}f}"


def compute_window_metric_summary(
    returns: Sequence[float],
    rf_returns: Sequence[float],
) -> dict[str, float]:
    r_arr = np.asarray(returns, dtype=np.float64)
    rf_arr = np.where(np.isfinite(rf_returns), np.asarray(rf_returns, dtype=np.float64), 0.0)
    return {
        "excess_sharpe": _excess_sharpe_from_arrays(r_arr, rf_arr),
        "raw_sharpe_zero_rf": _excess_sharpe_from_arrays(r_arr, np.zeros_like(r_arr)),
        "cagr": _annualized_cagr(r_arr),
        "rf_cagr": _annualized_cagr(rf_arr),
        "excess_cagr": _annualized_cagr(r_arr) - _annualized_cagr(rf_arr),
        "max_drawdown": _max_drawdown_magnitude(r_arr),
    }
