"""Benchmark controls, winner-withholding stress tests, and weakest-ETF inspection charts."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from systematic_trading.experiments.cash_sweep import apply_long_only_and_cash_sweep
from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.metrics import (
    compute_performance_metrics,
    paired_block_bootstrap,
)
from systematic_trading.experiments.rebalance import select_adoption_schedule
from systematic_trading.experiments.signals import compute_raw_risky_weights
from systematic_trading.experiments.simulator import SimulationResult, simulate_portfolio
from systematic_trading.experiments.spec import (
    ExperimentSpec,
    RebalanceCandidateSpec,
    SignalCandidateSpec,
)


def run_benchmark_controls(
    panel: GovernedPanel,
    spec: ExperimentSpec,
    primary_sim: SimulationResult,
    rf_oos: np.ndarray,
    *,
    oos_start: int,
    oos_end: int,
) -> dict[str, Any]:
    """Run matched net controls (BIL, SPY, 60/40, Equal-Weight Pool) with bootstrap CIs."""
    sweep_symbols = frozenset(
        s for s in (spec.cash_sweep.sweep_symbol, spec.cash_sweep.fallback_sweep_symbol) if s
    )
    delay = spec.friction.execution_delays[0]
    monthly = RebalanceCandidateSpec(name="ctrl_monthly", mode="monthly")

    control_specs: list[tuple[str, SignalCandidateSpec, RebalanceCandidateSpec]] = [
        ("bil_cash", SignalCandidateSpec(name="ctrl_bil", family="bil_cash"), monthly),
        ("spy_buy_hold", SignalCandidateSpec(name="ctrl_spy", family="spy_buy_and_hold"), monthly),
        ("sixty_forty_spy_ief", SignalCandidateSpec(name="ctrl_60_40", family="sixty_forty_spy_ief"), monthly),
        ("equal_weight_pool", SignalCandidateSpec(name="ctrl_ew", family="equal_weight_pool"), monthly),
    ]

    # Benchmark controls (e.g. 100% SPY, 60/40 SPY/IEF) must not be clipped by a strategy's
    # single-name diversification cap while preserving long-only, unlevered, non-leveraged rules.
    ctrl_mandate = spec.mandate.model_copy(update={"max_single_risky_weight": 1.0})

    results: dict[str, Any] = {}
    for label, sig, reb in control_specs:
        raw = compute_raw_risky_weights(panel, sig, sweep_symbols=sweep_symbols)
        projected, _ = apply_long_only_and_cash_sweep(raw, panel, ctrl_mandate, spec.cash_sweep)
        adoptions, _ = select_adoption_schedule(projected, panel.days, reb, start_idx=oos_start, end_idx=oos_end)
        sim = simulate_portfolio(
            panel,
            projected,
            adoptions,
            start_idx=oos_start,
            end_idx=oos_end,
            friction=spec.friction,
            cost_multiplier=1.0,
            execution_delay_sessions=delay,
        )
        metrics = compute_performance_metrics(sim, rf_oos, panel=panel, sweep_symbols=sweep_symbols)
        bootstrap = paired_block_bootstrap(primary_sim.daily_returns, sim.daily_returns, rf_oos)
        results[label] = {"metrics": metrics, "vs_primary_bootstrap": bootstrap}
    return results


def _attribution_rows(
    panel: GovernedPanel,
    sim: SimulationResult,
    *,
    rel_start: int,
    rel_end: int,
    sweep_symbols: frozenset[str],
) -> list[dict[str, Any]]:
    held_slice = sim.held_weights[rel_start : rel_end + 1]
    contrib_slice = sim.asset_daily_net_contributions[rel_start : rel_end + 1]
    rows: list[dict[str, Any]] = []

    start_global = panel.day_index[sim.dates[rel_start]]
    end_global = panel.day_index[sim.dates[rel_end]]

    for j, symbol in enumerate(panel.symbols):
        if symbol in sweep_symbols:
            continue
        invested_mask = held_slice[:, j] > 1e-6
        invested_sessions = int(np.sum(invested_mask))
        if invested_sessions == 0:
            continue
        ret_slice = panel.daily_returns[start_global : end_global + 1, j]
        valid_ret = np.where(invested_mask & np.isfinite(ret_slice), ret_slice, 0.0)
        invested_sleeve_return = float(np.prod(1.0 + valid_ret) - 1.0)
        rows.append(
            {
                "symbol": symbol,
                "invested_sessions": invested_sessions,
                "avg_held_weight": float(np.mean(held_slice[:, j])),
                "cumulative_net_contribution": float(np.sum(contrib_slice[:, j])),
                "invested_sleeve_return": invested_sleeve_return,
            }
        )
    rows.sort(key=lambda r: (r["cumulative_net_contribution"], r["invested_sleeve_return"], r["symbol"]), reverse=True)
    return rows


def run_winner_withholding(
    panel: GovernedPanel,
    spec: ExperimentSpec,
    stitched_weights: np.ndarray,
    stitched_adoptions: np.ndarray,
    primary_sim: SimulationResult,
    rf_oos: np.ndarray,
    *,
    oos_start: int,
    oos_end: int,
) -> dict[str, Any]:
    """Re-simulate with top-1 and top-3 OOS risky contributors removed (held in cash without refit)."""
    sweep_symbols = frozenset(
        s for s in (spec.cash_sweep.sweep_symbol, spec.cash_sweep.fallback_sweep_symbol) if s
    )
    attrib = _attribution_rows(
        panel,
        primary_sim,
        rel_start=0,
        rel_end=len(primary_sim.dates) - 1,
        sweep_symbols=sweep_symbols,
    )
    leaders = [r["symbol"] for r in attrib[:3]]
    delay = spec.friction.execution_delays[0]

    cases = {"withhold_top_1": leaders[:1], "withhold_top_3": leaders}
    output: dict[str, Any] = {
        "rule": "Unchanged other targets and adoption dates; removed weight held uninvested in cash without refitting or rescaling.",
        "top_contributors": attrib[:5],
        "cases": {},
    }
    for case_name, removed in cases.items():
        mod_weights = stitched_weights.copy()
        for sym in removed:
            idx = panel.symbol_index.get(sym)
            if idx is not None:
                mod_weights[:, idx] = 0.0
        sim_w = simulate_portfolio(
            panel,
            mod_weights,
            stitched_adoptions,
            start_idx=oos_start,
            end_idx=oos_end,
            friction=spec.friction,
            cost_multiplier=1.0,
            execution_delay_sessions=delay,
        )
        output["cases"][case_name] = {
            "removed": removed,
            "metrics": compute_performance_metrics(sim_w, rf_oos, panel=panel, sweep_symbols=sweep_symbols),
        }
    return output


def generate_weakest_etf_inspection(
    panel: GovernedPanel,
    primary_sim: SimulationResult,
    *,
    output_dir: Path,
    policy_name: str,
    eras: Mapping[str, tuple[int, int]],
    sweep_symbols: frozenset[str],
) -> dict[str, Any]:
    """Identify the weakest risky ETF per evaluation window and emit inspection charts + CSV/JSON."""
    output_dir.mkdir(parents=True, exist_ok=True)
    oos_offset = panel.day_index[primary_sim.dates[0]]
    criterion_desc = "lowest cumulative OOS net contribution in primary evaluation/cost/delay case, excluding cash/T-bill sweep references"
    summary_records: list[dict[str, Any]] = []

    for era_name, (g_start, g_end) in eras.items():
        rel_start = g_start - oos_offset
        rel_end = g_end - oos_offset
        attrib = _attribution_rows(
            panel,
            primary_sim,
            rel_start=rel_start,
            rel_end=rel_end,
            sweep_symbols=sweep_symbols,
        )
        if not attrib:
            continue
        weakest = min(
            attrib,
            key=lambda r: (r["cumulative_net_contribution"], r["invested_sleeve_return"], r["symbol"]),
        )
        sym = weakest["symbol"]
        j = panel.symbol_index[sym]
        win_dates = list(primary_sim.dates[rel_start : rel_end + 1])

        daily_rows: list[dict[str, Any]] = []
        for k, day_str in enumerate(win_dates):
            sim_idx = rel_start + k
            g_idx = panel.day_index[day_str]
            daily_rows.append(
                {
                    "date": day_str,
                    "adjusted_close": float(panel.adj_close[g_idx, j]),
                    "raw_volume": float(panel.raw_volume[g_idx, j])
                    if np.isfinite(panel.raw_volume[g_idx, j])
                    else 0.0,
                    "theoretical_weight": float(primary_sim.theoretical_weights[sim_idx, j]),
                    "adopted_weight": float(primary_sim.adopted_weights[sim_idx, j]),
                    "held_weight": float(primary_sim.held_weights[sim_idx, j]),
                    "held_shares": float(primary_sim.held_shares[sim_idx, j]),
                    "admitted": int(bool(panel.admitted_at_close[g_idx, j])),
                    "net_contribution": float(primary_sim.asset_daily_net_contributions[sim_idx, j]),
                }
            )

        fills = [
            f
            for f in primary_sim.fills
            if f["symbol"] == sym and win_dates[0] <= f["date"] <= win_dates[-1]
        ]
        trade_outcomes = {
            "fill_count": len(fills),
            "buys": sum(1 for f in fills if f["side"] == "BUY"),
            "sells": sum(1 for f in fills if f["side"] == "SELL"),
            "total_cost_usd": float(sum(f["fee_usd"] for f in fills)),
            "ending_shares": float(primary_sim.held_shares[rel_end, j]),
            "ending_price": daily_rows[-1]["adjusted_close"],
        }

        fig, axes = plt.subplots(
            5, 1, figsize=(13, 11), sharex=True, gridspec_kw={"height_ratios": [2.8, 1.0, 1.5, 0.9, 1.0]}
        )
        x = np.arange(len(daily_rows))
        date_to_x = {r["date"]: idx for idx, r in enumerate(daily_rows)}

        axes[0].plot(x, [r["adjusted_close"] for r in daily_rows], color="#264762", lw=1.1, label="Adjusted close (USD)")
        buy_fills = [f for f in fills if f["side"] == "BUY" and f["date"] in date_to_x]
        sell_fills = [f for f in fills if f["side"] == "SELL" and f["date"] in date_to_x]
        if buy_fills:
            axes[0].scatter(
                [date_to_x[f["date"]] for f in buy_fills],
                [f["price"] for f in buy_fills],
                marker="^",
                color="#168479",
                s=28,
                label="Buy",
                zorder=3,
            )
        if sell_fills:
            axes[0].scatter(
                [date_to_x[f["date"]] for f in sell_fills],
                [f["price"] for f in sell_fills],
                marker="v",
                color="#b64747",
                s=28,
                label="Sell",
                zorder=3,
            )
        axes[0].legend(fontsize=8)
        axes[0].set_ylabel("Adj Close ($)")

        axes[1].bar(x, [r["raw_volume"] / 1e6 for r in daily_rows], color="#a4b7c8", width=1.0)
        axes[1].set_ylabel("Vol (M)")

        axes[2].plot(x, [100.0 * r["theoretical_weight"] for r in daily_rows], label="Theoretical", lw=1.0)
        axes[2].plot(x, [100.0 * r["adopted_weight"] for r in daily_rows], label="Adopted", ls=":", lw=1.1)
        axes[2].plot(x, [100.0 * r["held_weight"] for r in daily_rows], label="Held", ls="--", lw=1.0)
        axes[2].legend(fontsize=8, ncol=3)
        axes[2].set_ylabel("Weight %")

        axes[3].step(x, [r["admitted"] for r in daily_rows], where="post", color="#446b5c", lw=1.0)
        axes[3].set_ylabel("Admitted")
        axes[3].set_ylim(-0.1, 1.1)

        axes[4].step(x, [r["held_shares"] for r in daily_rows], where="post", color="#264762", lw=1.0)
        axes[4].set_ylabel("Shares")
        tick_step = max(1, len(daily_rows) // 8)
        ticks = list(range(0, len(daily_rows), tick_step))
        axes[4].set_xticks(ticks)
        axes[4].set_xticklabels([daily_rows[idx]["date"] for idx in ticks], rotation=20, fontsize=8)

        for ax in axes:
            ax.grid(alpha=0.18)

        fig.suptitle(
            f"Weakest Risky ETF Inspection: {sym} | {era_name} | {policy_name}\n"
            f"Net Contrib: {weakest['cumulative_net_contribution']*100:.2f} pp | "
            f"Sleeve Return: {weakest['invested_sleeve_return']*100:.2f}% | Long-only unlevered",
            fontsize=10.5,
        )
        fig.tight_layout()
        chart_name = f"weakest_{era_name}.png"
        fig.savefig(output_dir / chart_name, dpi=140)
        plt.close(fig)

        json_name = f"weakest_{era_name}.json"
        csv_name = f"weakest_{era_name}.csv"
        (output_dir / json_name).write_text(
            json.dumps(
                {
                    "era": era_name,
                    "policy": policy_name,
                    "selection_criterion": criterion_desc,
                    "window": [win_dates[0], win_dates[-1]],
                    "weakest_etf": weakest,
                    "protection": "Long-only unlevered mandate cap + T-bill cash sweep; no intraday emergency stop overlay applied here.",
                    "trade_outcomes": trade_outcomes,
                    "fills": fills,
                    "daily": daily_rows,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        with (output_dir / csv_name).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(daily_rows[0].keys()))
            writer.writeheader()
            writer.writerows(daily_rows)

        summary_records.append(
            {
                "era": era_name,
                "chart_file": chart_name,
                "json_file": json_name,
                "csv_file": csv_name,
                "window": [win_dates[0], win_dates[-1]],
                **weakest,
                "trade_outcomes": trade_outcomes,
            }
        )

    summary_payload = {"selection_criterion": criterion_desc, "records": summary_records}
    (output_dir / "weakest_summary.json").write_text(
        json.dumps(summary_payload, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary_payload
