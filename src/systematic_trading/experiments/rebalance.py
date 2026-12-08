"""Fixed-interval vs dynamic target-change rebalancing scheduler."""
from __future__ import annotations

from datetime import date
from typing import Any, Sequence

import numpy as np

from systematic_trading.experiments.spec import RebalanceCandidateSpec


def _calendar_boundary_flags(days: Sequence[str], mode: str, start_idx: int, end_idx: int) -> np.ndarray:
    n = len(days)
    flags = np.zeros(n, dtype=bool)
    parsed = [date.fromisoformat(d) for d in days[start_idx : end_idx + 1]]
    if not parsed:
        return flags

    if mode in {"monthly", "monthly_or_l1_drift"}:
        for k in range(len(parsed)):
            is_last = k == len(parsed) - 1 or (parsed[k].year, parsed[k].month) != (
                parsed[k + 1].year,
                parsed[k + 1].month,
            )
            if is_last:
                flags[start_idx + k] = True
    elif mode == "quarterly":
        for k in range(len(parsed)):
            q_cur = (parsed[k].year, (parsed[k].month - 1) // 3)
            is_last = k == len(parsed) - 1 or q_cur != (
                parsed[k + 1].year,
                (parsed[k + 1].month - 1) // 3,
            )
            if is_last:
                flags[start_idx + k] = True
    elif mode in {"weekly", "biweekly"}:
        weekly_indices: list[int] = []
        for k in range(len(parsed)):
            iso_cur = parsed[k].isocalendar()[:2]
            is_last = k == len(parsed) - 1 or iso_cur != parsed[k + 1].isocalendar()[:2]
            if is_last:
                weekly_indices.append(start_idx + k)
        step = 2 if mode == "biweekly" else 1
        for pos, idx in enumerate(weekly_indices):
            if pos % step == 0:
                flags[idx] = True
    return flags


def select_adoption_schedule(
    theoretical_weights: np.ndarray,
    days: Sequence[str],
    candidate: RebalanceCandidateSpec,
    *,
    start_idx: int = 0,
    end_idx: int | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Select causal decision indices using full portfolio vectors including cash."""
    n_days = len(days)
    resolved_end = n_days - 1 if end_idx is None else min(end_idx, n_days - 1)
    if resolved_end < start_idx:
        return np.zeros(0, dtype=int), []

    cash_col = np.maximum(0.0, 1.0 - theoretical_weights.sum(axis=1))
    full_targets = np.column_stack([theoretical_weights, cash_col])

    boundary_flags = _calendar_boundary_flags(days, candidate.mode, start_idx, resolved_end)
    adopted_indices: list[int] = []
    events: list[dict[str, Any]] = []

    last_adopted_full = np.zeros(full_targets.shape[1], dtype=np.float64)
    last_adopted_full[-1] = 1.0
    last_adopt_idx = -10_000

    for t in range(start_idx, resolved_end + 1):
        row = full_targets[t]
        if not adopted_indices:
            if theoretical_weights[t].sum() > 0.0:
                adopted_indices.append(t)
                last_adopted_full = row.copy()
                last_adopt_idx = t
                events.append(
                    {
                        "date": days[t],
                        "index": t,
                        "reason": "initial_adoption",
                        "l1_distance": float(0.5 * np.abs(row - last_adopted_full).sum()),
                    }
                )
            continue

        l1_change = float(0.5 * np.abs(row - last_adopted_full).sum())
        max_change = float(np.abs(row - last_adopted_full).max())
        elapsed = t - last_adopt_idx

        trigger_reason: str | None = None
        if candidate.mode in {"monthly", "weekly", "biweekly", "quarterly"}:
            if bool(boundary_flags[t]):
                trigger_reason = candidate.mode
        elif candidate.mode == "l1_drift":
            if elapsed >= candidate.min_sessions_between_trades and l1_change >= candidate.drift_threshold:
                trigger_reason = "l1_drift"
        elif candidate.mode == "max_asset_drift":
            if elapsed >= candidate.min_sessions_between_trades and max_change >= candidate.drift_threshold:
                trigger_reason = "max_asset_drift"
        elif candidate.mode == "monthly_or_l1_drift":
            if bool(boundary_flags[t]):
                trigger_reason = "monthly"
            elif elapsed >= candidate.min_sessions_between_trades and l1_change >= candidate.drift_threshold:
                trigger_reason = "l1_drift"

        if trigger_reason is not None:
            adopted_indices.append(t)
            last_adopted_full = row.copy()
            last_adopt_idx = t
            events.append(
                {
                    "date": days[t],
                    "index": t,
                    "reason": trigger_reason,
                    "l1_distance": l1_change,
                    "max_asset_diff": max_change,
                }
            )

    return np.asarray(adopted_indices, dtype=int), events
