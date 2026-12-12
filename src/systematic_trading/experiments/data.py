"""Point-in-time governed ETF panel loader using audited histories only."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import pandas as pd

from systematic_trading.config import AppSettings
from systematic_trading.experiments.spec import CashSweepSpec, DataSpec
from systematic_trading.live.trading_calendar import is_us_trading_day
from systematic_trading.market_data.analytics_store import AnalyticsStore
from systematic_trading.research.governed_inputs import GovernedInputs


@dataclass(frozen=True)
class GovernedPanel:
    days: tuple[str, ...]
    day_index: dict[str, int]
    symbols: tuple[str, ...]
    symbol_index: dict[str, int]
    adj_open: np.ndarray
    adj_high: np.ndarray
    adj_low: np.ndarray
    adj_close: np.ndarray
    raw_open: np.ndarray
    raw_high: np.ndarray
    raw_low: np.ndarray
    raw_close: np.ndarray
    raw_volume: np.ndarray
    daily_returns: np.ndarray
    rolling_vol_20: np.ndarray
    rolling_vol_63: np.ndarray
    trailing_carry_256: np.ndarray
    overnight_returns: np.ndarray
    intraday_returns: np.ndarray
    adv_dollars_20: np.ndarray
    median_dollars_63: np.ndarray
    min_dollars_63: np.ndarray
    admitted_at_close: np.ndarray
    quarantined_symbols: frozenset[str]
    batch: str
    root: str
    used_files: dict[str, str]
    inventory: dict[str, dict[str, Any]]


def _has_governed_symbol(reader: GovernedInputs, symbol: str) -> bool:
    bar_rel = f"bars/{symbol}.jsonl.gz"
    audit_rel = f"audits/{symbol}.json"
    cursor: GovernedInputs | None = reader
    has_bar = False
    has_audit = False
    while cursor is not None:
        if bar_rel in cursor.manifest:
            has_bar = True
        if audit_rel in cursor.manifest:
            has_audit = True
        cursor = cursor.parent
    return has_bar and has_audit


def compute_causal_carry_and_session_returns(
    adj_open: np.ndarray,
    adj_close: np.ndarray,
    raw_close: np.ndarray,
    daily_returns: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute strictly causal trailing distribution carry and overnight/intraday returns.

    Cash-distribution yield is extracted from the ratio of adjusted to raw daily return:
    on ex-dividend sessions `(1 + r_adj) / (1 + r_raw) - 1 ≈ D / (P_{t-1} - D)`.
    Filtering `1e-5 < ratio < 0.15` captures ETF cash distributions while excluding
    forward splits (ratio >= 0.25) and reverse splits (ratio < 0).
    """
    n_days, n_syms = adj_close.shape
    raw_ret = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    valid_raw = (
        np.isfinite(raw_close[1:])
        & np.isfinite(raw_close[:-1])
        & (raw_close[1:] > 0.0)
        & (raw_close[:-1] > 0.0)
    )
    raw_ret[1:] = np.where(
        valid_raw,
        (raw_close[1:] / np.where(valid_raw, raw_close[:-1], 1.0)) - 1.0,
        np.nan,
    )

    valid_dist = np.isfinite(daily_returns) & np.isfinite(raw_ret) & ((1.0 + raw_ret) > 0.0)
    denom = np.where(valid_dist, 1.0 + raw_ret, 1.0)
    dist_ratio = np.where(valid_dist, ((1.0 + np.where(valid_dist, daily_returns, 0.0)) / denom) - 1.0, np.nan)
    daily_div = np.where(
        valid_dist,
        np.where((dist_ratio > 1e-5) & (dist_ratio < 0.15), dist_ratio, 0.0),
        np.nan,
    )
    div_df = pd.DataFrame(daily_div)
    div_sum = div_df.rolling(256, min_periods=63).sum().to_numpy(dtype=np.float64)
    div_cnt = div_df.rolling(256, min_periods=63).count().to_numpy(dtype=np.float64)
    trailing_carry_256 = np.where(
        np.isfinite(div_sum) & (div_cnt >= 63.0),
        div_sum * (256.0 / np.maximum(div_cnt, 1.0)),
        np.nan,
    )

    overnight_returns = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    valid_on = (
        np.isfinite(adj_open[1:])
        & np.isfinite(adj_close[:-1])
        & (adj_open[1:] > 0.0)
        & (adj_close[:-1] > 0.0)
    )
    overnight_returns[1:] = np.where(
        valid_on,
        (adj_open[1:] / np.where(valid_on, adj_close[:-1], 1.0)) - 1.0,
        np.nan,
    )

    valid_id = (
        np.isfinite(adj_close)
        & np.isfinite(adj_open)
        & (adj_close > 0.0)
        & (adj_open > 0.0)
    )
    intraday_returns = np.where(
        valid_id,
        (adj_close / np.where(valid_id, adj_open, 1.0)) - 1.0,
        np.nan,
    )
    return trailing_carry_256, overnight_returns, intraday_returns


def _consecutive_true(mask: np.ndarray, window: int) -> np.ndarray:
    counts = np.vstack([np.zeros((1, mask.shape[1]), dtype=np.int64), mask.astype(np.int64).cumsum(axis=0)])
    out = np.zeros_like(mask, dtype=bool)
    if window <= mask.shape[0]:
        out[window - 1 :] = (counts[window:] - counts[:-window]) == window
    return out


def _quarantined_from_recorder_config(path: Path | None) -> frozenset[str]:
    if path is None or not path.exists():
        return frozenset()
    payload = json.loads(path.read_text(encoding="utf-8"))
    quarantined = {
        str(item["symbol"]).strip().upper()
        for item in payload.get("funds", [])
        if isinstance(item, dict) and item.get("admission_hold") and item.get("symbol")
    }
    return frozenset(quarantined)


def _resolve_governed_source(data_spec: DataSpec, settings: AppSettings | None) -> tuple[Path, str]:
    if data_spec.governed_root and data_spec.governed_batch:
        return Path(data_spec.governed_root), data_spec.governed_batch
    resolved_settings = settings or AppSettings()
    analytics = AnalyticsStore.from_settings(resolved_settings)
    publication = analytics.latest("governance/catalog")
    if not publication:
        raise ValueError("No published governance/catalog batch found; run audit & publication before research.")
    provenance = json.loads(publication["provenance"])
    return Path(provenance["root"]), str(publication["version"])


def load_governed_panel(
    data_spec: DataSpec,
    cash_sweep: CashSweepSpec,
    *,
    settings: AppSettings | None = None,
    repo_root: Path | None = None,
    duplicate_groups: Mapping[str, tuple[str, int]] | None = None,
) -> GovernedPanel:
    """Load an audited, pinned point-in-time USD ETF panel without silent fill or splicing."""
    root, batch = _resolve_governed_source(data_spec, settings)
    reader = GovernedInputs(root, batch)

    symbols = list(data_spec.universe_symbols)
    for sweep_sym in (cash_sweep.sweep_symbol, cash_sweep.fallback_sweep_symbol):
        if sweep_sym and sweep_sym not in symbols and _has_governed_symbol(reader, sweep_sym):
            symbols.append(sweep_sym)

    rec_path: Path | None = None
    if data_spec.recorder_config_path:
        raw_rec = Path(data_spec.recorder_config_path)
        rec_path = raw_rec if raw_rec.is_absolute() else (repo_root or Path.cwd()) / raw_rec
    quarantined = _quarantined_from_recorder_config(rec_path)

    days: list[str] = []
    cursor = data_spec.start_date
    while cursor <= data_spec.end_date:
        if is_us_trading_day(cursor):
            days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    if len(days) < 2:
        raise ValueError("At least two US trading sessions are required in [start_date, end_date].")

    day_index = {d: idx for idx, d in enumerate(days)}
    sym_tuple = tuple(symbols)
    sym_index = {s: idx for idx, s in enumerate(sym_tuple)}
    n_days, n_syms = len(days), len(sym_tuple)

    arrays: dict[str, np.ndarray] = {
        key: np.full((n_days, n_syms), np.nan, dtype=np.float64)
        for key in (
            "adj_open",
            "adj_high",
            "adj_low",
            "adj_close",
            "raw_open",
            "raw_high",
            "raw_low",
            "raw_close",
            "raw_volume",
        )
    }
    start_str = days[0]
    end_str = days[-1]
    inventory: dict[str, dict[str, Any]] = {}

    for j, symbol in enumerate(sym_tuple):
        audit = reader.audit(symbol)
        if audit.get("status") not in {"audited", "audited_with_limitations"}:
            raise ValueError(f"Unsupported published audit status for {symbol}: {audit.get('status')!r}")
        rows = reader.rows(symbol, start_str, end_str)
        for row in rows:
            t = day_index.get(row["trade_date"])
            if t is None:
                continue
            for field in ("open", "high", "low", "close"):
                adj_val = row.get(f"adjusted_{field}")
                if adj_val is not None:
                    arrays[f"adj_{field}"][t, j] = float(adj_val)
                raw_val = row.get(f"raw_{field}")
                if raw_val is not None:
                    arrays[f"raw_{field}"][t, j] = float(raw_val)
            raw_vol = row.get("raw_volume")
            if raw_vol is None:
                raw_vol = row.get("source_volume")
            if raw_vol is not None:
                arrays["raw_volume"][t, j] = float(raw_vol)
        inventory[symbol] = {
            "audit_status": audit.get("status"),
            "rows": len(rows),
            "first_date": rows[0]["trade_date"] if rows else None,
            "last_date": rows[-1]["trade_date"] if rows else None,
            "quarantined": symbol in quarantined,
        }

    adj_close = arrays["adj_close"]
    daily_returns = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    valid_ret = (
        np.isfinite(adj_close[1:])
        & np.isfinite(adj_close[:-1])
        & (adj_close[1:] > 0.0)
        & (adj_close[:-1] > 0.0)
    )
    daily_returns[1:] = np.where(valid_ret, (adj_close[1:] / np.where(valid_ret, adj_close[:-1], 1.0)) - 1.0, np.nan)

    ret_df = pd.DataFrame(daily_returns)
    rolling_vol_20 = ret_df.rolling(20, min_periods=20).std(ddof=1).to_numpy(dtype=np.float64) * math.sqrt(252.0)
    rolling_vol_63 = ret_df.rolling(63, min_periods=63).std(ddof=1).to_numpy(dtype=np.float64) * math.sqrt(252.0)

    raw_close = arrays["raw_close"]
    raw_volume = arrays["raw_volume"]
    trailing_carry_256, overnight_returns, intraday_returns = compute_causal_carry_and_session_returns(
        arrays["adj_open"],
        adj_close,
        raw_close,
        daily_returns,
    )
    dollar_vol = np.where(
        np.isfinite(raw_close) & np.isfinite(raw_volume) & (raw_close > 0.0) & (raw_volume > 0.0),
        raw_close * raw_volume,
        np.nan,
    )
    dv_df = pd.DataFrame(dollar_vol)
    adv_dollars_20 = dv_df.rolling(20, min_periods=20).mean().to_numpy(dtype=np.float64)
    median_dollars_63 = dv_df.rolling(63, min_periods=63).median().to_numpy(dtype=np.float64)
    min_dollars_63 = dv_df.rolling(63, min_periods=63).min().to_numpy(dtype=np.float64)

    adj_ok = (
        np.isfinite(arrays["adj_open"])
        & (arrays["adj_open"] > 0.0)
        & np.isfinite(arrays["adj_high"])
        & (arrays["adj_high"] > 0.0)
        & np.isfinite(arrays["adj_low"])
        & (arrays["adj_low"] > 0.0)
        & np.isfinite(adj_close)
        & (adj_close > 0.0)
    )
    raw_ok = np.isfinite(raw_close) & (raw_close > 0.0) & np.isfinite(raw_volume) & (raw_volume > 0.0)

    complete_adj = _consecutive_true(adj_ok, data_spec.min_adjusted_history_sessions)
    complete_raw = _consecutive_true(raw_ok, data_spec.min_raw_activity_sessions)

    eligible = (
        complete_adj
        & complete_raw
        & (median_dollars_63 >= data_spec.min_median_dollar_volume_63d)
        & (min_dollars_63 >= data_spec.min_daily_dollar_volume_63d)
    )
    for q_sym in quarantined:
        idx = sym_index.get(q_sym)
        if idx is not None:
            eligible[:, idx] = False

    if duplicate_groups:
        admitted = np.zeros_like(eligible, dtype=bool)
        for t in range(n_days):
            grouped: dict[str, list[int]] = {}
            for j in np.flatnonzero(eligible[t]):
                sym = sym_tuple[j]
                if sym in duplicate_groups:
                    grp_id, _ = duplicate_groups[sym]
                    grouped.setdefault(grp_id, []).append(int(j))
                else:
                    admitted[t, j] = True
            for members in grouped.values():
                winner = min(
                    members,
                    key=lambda k: (-float(median_dollars_63[t, k]), duplicate_groups[sym_tuple[k]][1]),
                )
                admitted[t, winner] = True
    else:
        admitted = eligible

    return GovernedPanel(
        days=tuple(days),
        day_index=day_index,
        symbols=sym_tuple,
        symbol_index=sym_index,
        adj_open=arrays["adj_open"],
        adj_high=arrays["adj_high"],
        adj_low=arrays["adj_low"],
        adj_close=adj_close,
        raw_open=arrays["raw_open"],
        raw_high=arrays["raw_high"],
        raw_low=arrays["raw_low"],
        raw_close=raw_close,
        raw_volume=raw_volume,
        daily_returns=daily_returns,
        rolling_vol_20=rolling_vol_20,
        rolling_vol_63=rolling_vol_63,
        trailing_carry_256=trailing_carry_256,
        overnight_returns=overnight_returns,
        intraday_returns=intraday_returns,
        adv_dollars_20=adv_dollars_20,
        median_dollars_63=median_dollars_63,
        min_dollars_63=min_dollars_63,
        admitted_at_close=admitted,
        quarantined_symbols=quarantined,
        batch=batch,
        root=str(root),
        used_files=dict(reader.used),
        inventory=inventory,
    )
