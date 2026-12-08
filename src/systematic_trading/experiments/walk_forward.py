"""Causal multi-cycle walk-forward validation, fixed-vs-dynamic control, and cost/delay matrix."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from systematic_trading.experiments.cash_sweep import apply_long_only_and_cash_sweep
from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.metrics import (
    compute_performance_metrics,
    compute_window_metric_summary,
    risk_free_slice,
    select_candidate_on_training,
)
from systematic_trading.experiments.rebalance import select_adoption_schedule
from systematic_trading.experiments.signals import compute_raw_risky_weights
from systematic_trading.experiments.simulator import SimulationResult, simulate_portfolio
from systematic_trading.experiments.spec import (
    DYNAMIC_REBALANCE_MODES,
    ExperimentSpec,
    FIXED_REBALANCE_MODES,
    RebalanceCandidateSpec,
    WalkForwardSpec,
)

DEFAULT_ERAS: tuple[tuple[str, str, str], ...] = (
    ("2012_2019_pre_covid", "2012-01-01", "2019-12-31"),
    ("2020_2021_covid", "2020-01-01", "2021-12-31"),
    ("2022_rate_shock", "2022-01-01", "2022-12-31"),
    ("2023_2026_high_rates", "2023-01-01", "2026-12-31"),
)


@dataclass(frozen=True)
class WalkForwardFold:
    fold_index: int
    train_start: int
    train_end: int
    test_start: int
    test_end: int


def generate_walk_forward_folds(
    days: tuple[str, ...] | list[str],
    wf: WalkForwardSpec,
) -> tuple[list[WalkForwardFold], tuple[int, int] | None]:
    """Generate causal purged walk-forward folds and an optional untouched holdout slice."""
    n_days = len(days)
    holdout_range: tuple[int, int] | None = None
    dev_end = n_days - 1

    if wf.holdout_start is not None:
        holdout_str = wf.holdout_start.isoformat()
        holdout_indices = [idx for idx, d in enumerate(days) if d >= holdout_str]
        if holdout_indices:
            first_holdout = holdout_indices[0]
            dev_end = first_holdout - 1
            if n_days - first_holdout >= 21:
                holdout_range = (first_holdout, n_days - 1)

    folds: list[WalkForwardFold] = []
    test_start = wf.warmup_sessions + wf.min_train_sessions + wf.purge_sessions
    fold_idx = 0

    while test_start <= dev_end:
        remaining = dev_end - test_start + 1
        if remaining < 21 and folds:
            prev = folds[-1]
            folds[-1] = WalkForwardFold(
                fold_index=prev.fold_index,
                train_start=prev.train_start,
                train_end=prev.train_end,
                test_start=prev.test_start,
                test_end=dev_end,
            )
            break

        test_end = min(test_start + wf.test_sessions - 1, dev_end)
        if dev_end - test_end < 21 and dev_end > test_end:
            test_end = dev_end

        train_end = test_start - 1 - wf.purge_sessions
        if train_end < wf.warmup_sessions:
            break
        if wf.mode == "expanding":
            train_start = wf.warmup_sessions
        else:
            train_start = max(wf.warmup_sessions, train_end - wf.rolling_train_sessions + 1)

        if train_end - train_start + 1 < wf.min_train_sessions:
            test_start += wf.test_sessions
            continue

        folds.append(
            WalkForwardFold(
                fold_index=fold_idx,
                train_start=train_start,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
            )
        )
        fold_idx += 1
        test_start = test_end + 1

    if not folds:
        raise ValueError(
            f"No valid walk-forward folds generated for {n_days} sessions "
            f"(warmup={wf.warmup_sessions}, min_train={wf.min_train_sessions}, purge={wf.purge_sessions})."
        )
    return folds, holdout_range


def _sweep_symbols_from_spec(spec: ExperimentSpec) -> frozenset[str]:
    syms = {spec.cash_sweep.sweep_symbol}
    if spec.cash_sweep.fallback_sweep_symbol:
        syms.add(spec.cash_sweep.fallback_sweep_symbol)
    return frozenset(syms)


def _era_slices(
    days: tuple[str, ...],
    oos_start: int,
    oos_end: int,
) -> dict[str, tuple[int, int]]:
    eras: dict[str, tuple[int, int]] = {"oos": (oos_start, oos_end)}
    for name, start_s, end_s in DEFAULT_ERAS:
        indices = [
            idx
            for idx in range(oos_start, oos_end + 1)
            if start_s <= days[idx] <= end_s
        ]
        if len(indices) >= 21:
            eras[name] = (indices[0], indices[-1])
    return eras


def run_walk_forward(panel: GovernedPanel, spec: ExperimentSpec) -> dict[str, Any]:
    """Execute purged walk-forward selection, stitched OOS replay, ablations, and sensitivity grid."""
    sweep_symbols = _sweep_symbols_from_spec(spec)
    folds, holdout_range = generate_walk_forward_folds(panel.days, spec.walk_forward)

    projected_by_signal: dict[str, np.ndarray] = {}
    zero_cash_by_signal: dict[str, np.ndarray] = {}
    sweep_diagnostics: dict[str, dict[str, Any]] = {}

    zero_sweep_spec = spec.cash_sweep.model_copy(update={"enabled": False})
    for sig in spec.signal_candidates:
        raw = compute_raw_risky_weights(panel, sig, sweep_symbols=sweep_symbols)
        projected, sweep_diag = apply_long_only_and_cash_sweep(raw, panel, spec.mandate, spec.cash_sweep)
        projected_by_signal[sig.name] = projected
        sweep_diagnostics[sig.name] = sweep_diag
        if spec.cash_sweep.include_zero_cash_ablation:
            zero_w, _ = apply_long_only_and_cash_sweep(raw, panel, spec.mandate, zero_sweep_spec)
            zero_cash_by_signal[sig.name] = zero_w

    reb_by_name: dict[str, RebalanceCandidateSpec] = {c.name: c for c in spec.rebalance_candidates}
    fixed_controls = [c for c in spec.rebalance_candidates if c.mode in FIXED_REBALANCE_MODES]
    primary_fixed_control = fixed_controls[0] if fixed_controls else spec.rebalance_candidates[0]
    dynamic_candidates = [c for c in spec.rebalance_candidates if c.mode in DYNAMIC_REBALANCE_MODES]

    n_days, n_syms = len(panel.days), len(panel.symbols)
    stitched_weights = np.zeros((n_days, n_syms), dtype=np.float64)
    stitched_zero_cash_weights = np.zeros((n_days, n_syms), dtype=np.float64)
    stitched_adoptions: list[int] = []
    stitched_fixed_adoptions: list[int] = []
    fold_records: list[dict[str, Any]] = []

    for fold in folds:
        rf_train = risk_free_slice(
            panel,
            sweep_symbol=spec.cash_sweep.sweep_symbol,
            start_idx=fold.train_start,
            end_idx=fold.train_end,
        )
        cell_metrics: dict[str, dict[str, Any]] = {}
        cell_pairs: dict[str, tuple[str, str]] = {}

        for sig in spec.signal_candidates:
            theo = projected_by_signal[sig.name]
            for reb in spec.rebalance_candidates:
                cell_name = f"{sig.name}__{reb.name}"
                adoptions, _ = select_adoption_schedule(
                    theo,
                    panel.days,
                    reb,
                    start_idx=fold.train_start,
                    end_idx=fold.train_end,
                )
                sim = simulate_portfolio(
                    panel,
                    theo,
                    adoptions,
                    start_idx=fold.train_start,
                    end_idx=fold.train_end,
                    friction=spec.friction,
                    cost_multiplier=1.0,
                    execution_delay_sessions=spec.friction.execution_delays[0],
                )
                cell_metrics[cell_name] = compute_performance_metrics(
                    sim,
                    rf_train,
                    panel=panel,
                    sweep_symbols=sweep_symbols,
                )
                cell_pairs[cell_name] = (sig.name, reb.name)

        best_cell, guard_passed, passing_cells = select_candidate_on_training(
            cell_metrics,
            spec.walk_forward.guardrails,
        )
        sel_sig, sel_reb = cell_pairs[best_cell]
        sel_reb_spec = reb_by_name[sel_reb]

        stitched_weights[fold.test_start : fold.test_end + 1] = projected_by_signal[sel_sig][
            fold.test_start : fold.test_end + 1
        ]
        if spec.cash_sweep.include_zero_cash_ablation:
            stitched_zero_cash_weights[fold.test_start : fold.test_end + 1] = zero_cash_by_signal[sel_sig][
                fold.test_start : fold.test_end + 1
            ]

        fold_adoptions, _ = select_adoption_schedule(
            stitched_weights,
            panel.days,
            sel_reb_spec,
            start_idx=fold.test_start,
            end_idx=fold.test_end,
        )
        stitched_adoptions.extend(int(idx) for idx in fold_adoptions)

        fixed_adoptions, _ = select_adoption_schedule(
            stitched_weights,
            panel.days,
            primary_fixed_control,
            start_idx=fold.test_start,
            end_idx=fold.test_end,
        )
        stitched_fixed_adoptions.extend(int(idx) for idx in fixed_adoptions)

        # Evaluate single-fold OOS preview for transparency.
        rf_test = risk_free_slice(
            panel,
            sweep_symbol=spec.cash_sweep.sweep_symbol,
            start_idx=fold.test_start,
            end_idx=fold.test_end,
        )
        fold_test_sim = simulate_portfolio(
            panel,
            stitched_weights,
            fold_adoptions,
            start_idx=fold.test_start,
            end_idx=fold.test_end,
            friction=spec.friction,
            cost_multiplier=1.0,
            execution_delay_sessions=spec.friction.execution_delays[0],
        )
        fold_records.append(
            {
                "fold_index": fold.fold_index,
                "train_start": panel.days[fold.train_start],
                "train_end": panel.days[fold.train_end],
                "test_start": panel.days[fold.test_start],
                "test_end": panel.days[fold.test_end],
                "selected_cell": best_cell,
                "selected_signal": sel_sig,
                "selected_rebalance": sel_reb,
                "training_guardrails_passed": guard_passed,
                "passing_cells_count": len(passing_cells),
                "train_metrics": cell_metrics[best_cell],
                "fold_oos_metrics": compute_performance_metrics(
                    fold_test_sim,
                    rf_test,
                    panel=panel,
                    sweep_symbols=sweep_symbols,
                ),
            }
        )

    oos_start = folds[0].test_start
    oos_end = folds[-1].test_end
    rf_oos = risk_free_slice(
        panel,
        sweep_symbol=spec.cash_sweep.sweep_symbol,
        start_idx=oos_start,
        end_idx=oos_end,
    )
    adoptions_arr = np.asarray(sorted(set(stitched_adoptions)), dtype=int)
    fixed_adoptions_arr = np.asarray(sorted(set(stitched_fixed_adoptions)), dtype=int)

    base_delay = spec.friction.execution_delays[0]
    primary_sim: SimulationResult = simulate_portfolio(
        panel,
        stitched_weights,
        adoptions_arr,
        start_idx=oos_start,
        end_idx=oos_end,
        friction=spec.friction,
        cost_multiplier=1.0,
        execution_delay_sessions=base_delay,
    )
    primary_metrics = compute_performance_metrics(
        primary_sim,
        rf_oos,
        panel=panel,
        sweep_symbols=sweep_symbols,
    )

    fixed_sim = simulate_portfolio(
        panel,
        stitched_weights,
        fixed_adoptions_arr,
        start_idx=oos_start,
        end_idx=oos_end,
        friction=spec.friction,
        cost_multiplier=1.0,
        execution_delay_sessions=base_delay,
    )
    fixed_metrics = compute_performance_metrics(
        fixed_sim,
        rf_oos,
        panel=panel,
        sweep_symbols=sweep_symbols,
    )

    zero_cash_metrics: dict[str, Any] | None = None
    if spec.cash_sweep.enabled and spec.cash_sweep.include_zero_cash_ablation:
        zero_sim = simulate_portfolio(
            panel,
            stitched_zero_cash_weights,
            adoptions_arr,
            start_idx=oos_start,
            end_idx=oos_end,
            friction=spec.friction,
            cost_multiplier=1.0,
            execution_delay_sessions=base_delay,
        )
        zero_cash_metrics = compute_performance_metrics(
            zero_sim,
            rf_oos,
            panel=panel,
            sweep_symbols=sweep_symbols,
        )

    # Also compare all dynamic vs fixed rebalance candidates cleanly on the fold-selected signals.
    rebalance_comparison: dict[str, Any] = {
        "stitched_primary": primary_metrics,
        f"fixed_control_{primary_fixed_control.name}": fixed_metrics,
        "has_dynamic_candidates": bool(dynamic_candidates),
    }

    sensitivity: dict[str, dict[str, Any]] = {}
    for mult in spec.friction.cost_multipliers:
        for delay in spec.friction.execution_delays:
            key = f"{mult:g}x_delay{delay}"
            sim_s = simulate_portfolio(
                panel,
                stitched_weights,
                adoptions_arr,
                start_idx=oos_start,
                end_idx=oos_end,
                friction=spec.friction,
                cost_multiplier=mult,
                execution_delay_sessions=delay,
            )
            sensitivity[key] = compute_performance_metrics(
                sim_s,
                rf_oos,
                panel=panel,
                sweep_symbols=sweep_symbols,
            )

    era_slices = _era_slices(panel.days, oos_start, oos_end)
    era_metrics: dict[str, dict[str, float]] = {}
    for era_name, (e_start, e_end) in era_slices.items():
        if era_name == "oos":
            continue
        rel_start = e_start - oos_start
        rel_end = e_end - oos_start
        era_metrics[era_name] = {
            "start": panel.days[e_start],
            "end": panel.days[e_end],
            **compute_window_metric_summary(
                primary_sim.daily_returns[rel_start : rel_end + 1],
                rf_oos[rel_start : rel_end + 1],
            ),
        }

    holdout_summary: dict[str, Any] | None = None
    if holdout_range is not None:
        h_start, h_end = holdout_range
        last_fold = fold_records[-1]
        h_weights = projected_by_signal[last_fold["selected_signal"]]
        h_reb_spec = reb_by_name[last_fold["selected_rebalance"]]
        h_adoptions, _ = select_adoption_schedule(
            h_weights,
            panel.days,
            h_reb_spec,
            start_idx=h_start,
            end_idx=h_end,
        )
        rf_holdout = risk_free_slice(panel, sweep_symbol=spec.cash_sweep.sweep_symbol, start_idx=h_start, end_idx=h_end)
        h_sim = simulate_portfolio(
            panel,
            h_weights,
            h_adoptions,
            start_idx=h_start,
            end_idx=h_end,
            friction=spec.friction,
            cost_multiplier=1.0,
            execution_delay_sessions=base_delay,
        )
        holdout_summary = {
            "start": panel.days[h_start],
            "end": panel.days[h_end],
            "frozen_cell": last_fold["selected_cell"],
            "metrics": compute_performance_metrics(h_sim, rf_holdout, panel=panel, sweep_symbols=sweep_symbols),
        }

    return {
        "oos_start_idx": oos_start,
        "oos_end_idx": oos_end,
        "oos_start": panel.days[oos_start],
        "oos_end": panel.days[oos_end],
        "rf_oos": rf_oos,
        "stitched_weights": stitched_weights,
        "stitched_adoptions": adoptions_arr,
        "primary_sim": primary_sim,
        "primary_metrics": primary_metrics,
        "fixed_control_metrics": fixed_metrics,
        "fixed_control_name": primary_fixed_control.name,
        "rebalance_comparison": rebalance_comparison,
        "zero_cash_sweep_ablation": zero_cash_metrics,
        "sweep_diagnostics": sweep_diagnostics,
        "sensitivity": sensitivity,
        "era_slices": era_slices,
        "era_metrics": era_metrics,
        "holdout": holdout_summary,
        "folds": fold_records,
    }
