"""Unified USD unlevered portfolio simulator with tiered ADV & impact friction."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np

from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.spec import FrictionSpec


@dataclass(frozen=True)
class SimulationResult:
    dates: tuple[str, ...]
    nav_usd: np.ndarray
    cash_usd: np.ndarray
    daily_returns: np.ndarray
    held_weights: np.ndarray
    theoretical_weights: np.ndarray
    adopted_weights: np.ndarray
    held_shares: np.ndarray
    daily_turnover: np.ndarray
    daily_cost_bps: np.ndarray
    asset_daily_net_contributions: np.ndarray
    fills: list[dict[str, Any]]
    execution_count: int
    total_cost_usd: float
    total_traded_notional_usd: float
    min_cash_usd: float


def _estimate_one_way_cost_rate(
    *,
    friction: FrictionSpec,
    adv_usd: float,
    ann_vol: float,
    order_notional_usd: float,
    cost_multiplier: float,
) -> tuple[float, float]:
    """Return (one_way_rate, bps) strictly from causal prior-session ADV and vol."""
    if friction.mode == "flat_bps":
        bps = friction.flat_cost_bps * cost_multiplier
        return bps / 10_000.0, bps

    if not math.isfinite(adv_usd) or adv_usd <= 0.0:
        base_bps = friction.tier3_half_spread_bps
        impact_bps = 0.0
    else:
        if adv_usd >= friction.tier1_adv_usd:
            base_bps = friction.tier1_half_spread_bps
        elif adv_usd >= friction.tier2_adv_usd:
            base_bps = friction.tier2_half_spread_bps
        else:
            base_bps = friction.tier3_half_spread_bps
        daily_vol = (ann_vol / math.sqrt(252.0)) if (math.isfinite(ann_vol) and ann_vol > 0.0) else 0.01
        raw_impact = 10_000.0 * friction.impact_coeff * daily_vol * math.sqrt(order_notional_usd / adv_usd)
        impact_bps = min(friction.max_impact_bps, raw_impact)

    total_bps = (base_bps + impact_bps) * cost_multiplier
    return total_bps / 10_000.0, total_bps


def simulate_portfolio(
    panel: GovernedPanel,
    theoretical_weights: np.ndarray,
    adoption_indices: np.ndarray,
    *,
    start_idx: int,
    end_idx: int,
    friction: FrictionSpec,
    cost_multiplier: float = 1.0,
    execution_delay_sessions: int = 1,
) -> SimulationResult:
    """Run causal USD cash-account simulation across [start_idx, end_idx]."""
    if end_idx < start_idx:
        raise ValueError("end_idx must be >= start_idx.")
    if execution_delay_sessions < 1:
        raise ValueError("execution_delay_sessions must be >= 1.")

    n_syms = len(panel.symbols)
    horizon = end_idx - start_idx + 1

    exec_decision_by_session: dict[int, int] = {}
    for q in adoption_indices:
        q_int = int(q)
        if q_int < start_idx or q_int > end_idx:
            continue
        exec_t = q_int + execution_delay_sessions
        if start_idx <= exec_t <= end_idx:
            prev_q = exec_decision_by_session.get(exec_t)
            if prev_q is None or q_int > prev_q:
                exec_decision_by_session[exec_t] = q_int

    initial_capital = float(friction.account_capital_usd)
    cash = initial_capital
    shares = np.zeros(n_syms, dtype=np.float64)
    current_adopted = np.zeros(n_syms, dtype=np.float64)

    nav_series = np.zeros(horizon, dtype=np.float64)
    cash_series = np.zeros(horizon, dtype=np.float64)
    daily_returns = np.zeros(horizon, dtype=np.float64)
    held_weights = np.zeros((horizon, n_syms), dtype=np.float64)
    theo_slice = theoretical_weights[start_idx : end_idx + 1].copy()
    adopted_slice = np.zeros((horizon, n_syms), dtype=np.float64)
    shares_slice = np.zeros((horizon, n_syms), dtype=np.float64)
    daily_turnover = np.zeros(horizon, dtype=np.float64)
    daily_cost_bps = np.zeros(horizon, dtype=np.float64)
    asset_contribs = np.zeros((horizon, n_syms), dtype=np.float64)

    fills: list[dict[str, Any]] = []
    execution_count = 0
    total_cost_usd = 0.0
    total_traded_notional_usd = 0.0
    min_cash = initial_capital
    prev_nav = initial_capital
    prev_closes = np.zeros(n_syms, dtype=np.float64)

    for step in range(horizon):
        t = start_idx + step
        open_prices = panel.adj_open[t]
        close_prices = panel.adj_close[t]
        day_str = panel.days[t]

        shares_before = shares.copy()
        asset_net_cash_flow = np.zeros(n_syms, dtype=np.float64)

        if t in exec_decision_by_session:
            q = exec_decision_by_session[t]
            target_w = theoretical_weights[q]
            current_adopted = target_w.copy()
            execution_count += 1

            held_mask = shares > 0.0
            if np.any(held_mask & (~np.isfinite(open_prices) | (open_prices <= 0.0))):
                bad = [panel.symbols[j] for j in np.flatnonzero(held_mask & (~np.isfinite(open_prices) | (open_prices <= 0.0)))]
                raise ValueError(f"Missing executable open price on {day_str} for held symbols: {bad}")

            open_equity = cash + float(np.sum(np.where(held_mask, shares * np.where(held_mask, open_prices, 0.0), 0.0)))
            desired_shares = np.zeros(n_syms, dtype=np.float64)
            for j in range(n_syms):
                w = float(target_w[j])
                px = float(open_prices[j])
                if w > 1e-9 and math.isfinite(px) and px > 0.0:
                    qty = (open_equity * w) / px
                    desired_shares[j] = math.floor(qty) if friction.integer_shares else qty

            deltas = desired_shares - shares
            ref_idx = max(0, t - 1)
            adv_row = panel.median_dollars_63[ref_idx]
            vol_row = panel.rolling_vol_20[ref_idx]

            sell_indices = [int(j) for j in np.flatnonzero(deltas < -1e-9)]
            buy_indices = [int(j) for j in np.flatnonzero(deltas > 1e-9)]

            step_traded_notional = 0.0
            step_cost_usd = 0.0

            # 1. Execute SELLS first to free cash.
            for j in sell_indices:
                qty_delta = float(deltas[j])  # negative
                px = float(open_prices[j])
                notional = abs(qty_delta) * px
                rate, bps = _estimate_one_way_cost_rate(
                    friction=friction,
                    adv_usd=float(adv_row[j]),
                    ann_vol=float(vol_row[j]),
                    order_notional_usd=notional,
                    cost_multiplier=cost_multiplier,
                )
                fee = notional * rate
                cash += notional - fee
                shares[j] += qty_delta
                if abs(shares[j]) < 1e-9:
                    shares[j] = 0.0
                asset_net_cash_flow[j] += notional - fee
                step_traded_notional += notional
                step_cost_usd += fee
                adv_val = float(adv_row[j])
                fills.append(
                    {
                        "date": day_str,
                        "decision_date": panel.days[q],
                        "symbol": panel.symbols[j],
                        "side": "SELL",
                        "quantity": qty_delta,
                        "price": px,
                        "notional_usd": notional,
                        "fee_usd": fee,
                        "cost_bps": bps,
                        "adv_participation": (notional / adv_val) if (math.isfinite(adv_val) and adv_val > 0.0) else None,
                    }
                )

            # 2. Check cash affordability for BUYs so unlevered cash never goes negative.
            if buy_indices:
                buy_plans: list[tuple[int, float, float, float, float, float]] = []
                total_buy_cash = 0.0
                for j in buy_indices:
                    qty_delta = float(deltas[j])
                    px = float(open_prices[j])
                    notional = qty_delta * px
                    rate, bps = _estimate_one_way_cost_rate(
                        friction=friction,
                        adv_usd=float(adv_row[j]),
                        ann_vol=float(vol_row[j]),
                        order_notional_usd=notional,
                        cost_multiplier=cost_multiplier,
                    )
                    required_cash = notional * (1.0 + rate)
                    total_buy_cash += required_cash
                    buy_plans.append((j, qty_delta, px, rate, bps, required_cash))

                scale = 1.0
                if total_buy_cash > cash and total_buy_cash > 0.0:
                    scale = max(0.0, (cash / total_buy_cash) * (1.0 - 1e-9))

                for j, qty_delta, px, rate, bps, _ in buy_plans:
                    adj_qty = qty_delta * scale
                    if friction.integer_shares:
                        adj_qty = float(math.floor(adj_qty))
                    while adj_qty > 0.0:
                        notional = adj_qty * px
                        rate_adj, bps_adj = _estimate_one_way_cost_rate(
                            friction=friction,
                            adv_usd=float(adv_row[j]),
                            ann_vol=float(vol_row[j]),
                            order_notional_usd=notional,
                            cost_multiplier=cost_multiplier,
                        )
                        fee = notional * rate_adj
                        if notional + fee <= cash + 1e-9:
                            cash = max(0.0, cash - (notional + fee))
                            shares[j] += adj_qty
                            asset_net_cash_flow[j] -= notional + fee
                            step_traded_notional += notional
                            step_cost_usd += fee
                            adv_val = float(adv_row[j])
                            fills.append(
                                {
                                    "date": day_str,
                                    "decision_date": panel.days[q],
                                    "symbol": panel.symbols[j],
                                    "side": "BUY",
                                    "quantity": adj_qty,
                                    "price": px,
                                    "notional_usd": notional,
                                    "fee_usd": fee,
                                    "cost_bps": bps_adj,
                                    "adv_participation": (notional / adv_val)
                                    if (math.isfinite(adv_val) and adv_val > 0.0)
                                    else None,
                                }
                            )
                            break
                        if friction.integer_shares:
                            adj_qty = min(adj_qty - 1.0, math.floor(cash / (px * (1.0 + rate_adj))))
                        else:
                            adj_qty = (cash / (px * (1.0 + rate_adj))) * (1.0 - 1e-9)
                            if adj_qty <= 1e-9:
                                break

            if open_equity > 0.0:
                daily_turnover[step] = 0.5 * step_traded_notional / open_equity
                daily_cost_bps[step] = 10_000.0 * step_cost_usd / open_equity
            total_traded_notional_usd += step_traded_notional
            total_cost_usd += step_cost_usd

        held_end = shares > 0.0
        if np.any(held_end & (~np.isfinite(close_prices) | (close_prices <= 0.0))):
            bad = [panel.symbols[j] for j in np.flatnonzero(held_end & (~np.isfinite(close_prices) | (close_prices <= 0.0)))]
            raise ValueError(f"Missing close mark on {day_str} for held symbols: {bad}")

        end_values = np.where(held_end, shares * np.where(held_end, close_prices, 0.0), 0.0)
        nav_t = cash + float(np.sum(end_values))
        if cash < -1e-6:
            raise AssertionError(f"Negative USD cash detected on {day_str}: {cash}")

        nav_series[step] = nav_t
        cash_series[step] = cash
        daily_returns[step] = (nav_t / prev_nav) - 1.0 if prev_nav > 0.0 else 0.0
        if nav_t > 0.0:
            held_weights[step] = end_values / nav_t
        adopted_slice[step] = current_adopted
        shares_slice[step] = shares.copy()

        start_values = np.where(shares_before > 0.0, shares_before * prev_closes, 0.0)
        asset_pnl = end_values - start_values + asset_net_cash_flow
        if prev_nav > 0.0:
            asset_contribs[step] = asset_pnl / prev_nav

        min_cash = min(min_cash, cash)
        prev_nav = nav_t
        prev_closes = np.where(np.isfinite(close_prices) & (close_prices > 0.0), close_prices, prev_closes)

    return SimulationResult(
        dates=panel.days[start_idx : end_idx + 1],
        nav_usd=nav_series,
        cash_usd=cash_series,
        daily_returns=daily_returns,
        held_weights=held_weights,
        theoretical_weights=theo_slice,
        adopted_weights=adopted_slice,
        held_shares=shares_slice,
        daily_turnover=daily_turnover,
        daily_cost_bps=daily_cost_bps,
        asset_daily_net_contributions=asset_contribs,
        fills=fills,
        execution_count=execution_count,
        total_cost_usd=total_cost_usd,
        total_traded_notional_usd=total_traded_notional_usd,
        min_cash_usd=min_cash,
    )
