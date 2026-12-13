"""Core-Satellite + Managed Futures (58-ETF) governed runtime strategy."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from systematic_trading.backtest.accounting import quantize_money
from systematic_trading.backtest.engine import BacktestResult, DailyBacktestEngine
from systematic_trading.domain.enums import AssetClass, Currency, Exchange, OrderSide
from systematic_trading.domain.market import Instrument, PriceBar
from systematic_trading.domain.portfolio import AllocationTarget, CashBalance
from systematic_trading.live.trading_calendar import is_us_trading_day, latest_completed_us_session
from systematic_trading.market_data.analytics_store import digest, encode
from systematic_trading.research.core_mf_signals import (
    SUPPORTED_58_ETF_POOL,
    CoreMfPanel,
    apply_long_only_and_cash_sweep,
    consecutive_true,
    core_mf_ensemble_v1,
)
from systematic_trading.research.etf_universe import MULTI_ASSET_ETF_UNIVERSE, RESEARCH_SECTOR_ETFS
from systematic_trading.research.governed_inputs import GovernedInputs
from systematic_trading.research.strategy_catalog import OverlaySpec, StrategyDefinition
from systematic_trading.signals.base import SignalContext

KEY = "phase3_r3_core_mf_ensemble_v1"
NAME = "Core-Satellite + Managed Futures · 58-ETF Ensemble"
SLEEVE_NAME = "core-mf-ensemble-58"
UNIVERSE_KEY = "core_mf_58_v1"
OVERLAY_KIND = "core_mf_ensemble_58"
SIGNAL_ASSET_ID = "core-mf-ensemble-58-signals-v1"
PROSPECTIVE_START = "2025-06-02"
SWEEP_SYMBOLS: frozenset[str] = frozenset({"BIL", "SGOV"})

FROZEN_PARAMS: dict[str, str] = {
    "version": "core-mf-ensemble-58-v1",
    "family": "core_mf_ensemble_v1",
    "wCoreSat": "0.50",
    "wCanaryMf": "0.25",
    "wAwMf": "0.25",
    "maxSingleRiskyWeight": "0.25",
    "cashReserve": "0.01",
    "sweepSymbol": "BIL",
    "fallbackSweepSymbol": "SGOV",
    "minAdjustedHistorySessions": "253",
    "minRawActivitySessions": "63",
    "minMedianDollarVolume63d": "5000000",
    "minDailyDollarVolume63d": "500000",
}

# Static verified Instrument definitions for the 44 pool symbols outside MULTI_ASSET_ETF_UNIVERSE / RESEARCH_SECTOR_ETFS.
# Instrument.exchange reflects supported Exchange enum values (NYSE/NASDAQ), while primary_exchange holds ARCA/BATS/NASDAQ.
_EXTRA_ETF_SPECS: dict[str, tuple[str, Exchange, str, str | None]] = {
    "AGG": ("iShares Core U.S. Aggregate Bond ETF", Exchange.NYSE, "US bonds", None),
    "BIL": ("State Street SPDR Bloomberg 1-3 Month T-Bill ETF", Exchange.NYSE, "US Treasury bills", None),
    "CORN": ("Teucrium Corn Fund ETV", Exchange.NYSE, "Commodity agriculture", None),
    "CPER": ("United States Copper Index Fund ETV", Exchange.NYSE, "Commodity metals", None),
    "CTA": ("Simplify Managed Futures Strategy ETF", Exchange.NYSE, "Managed futures", None),
    "DBA": ("Invesco DB Agriculture Fund", Exchange.NYSE, "Commodity agriculture", None),
    "DBB": ("Invesco DB Base Metals Fund", Exchange.NYSE, "Commodity metals", None),
    "DBMF": ("iMGP DBi Managed Futures Strategy ETF", Exchange.NYSE, "Managed futures", None),
    "EEM": ("iShares MSCI Emerging Markets ETF", Exchange.NYSE, "Emerging markets", None),
    "EFA": ("iShares MSCI EAFE ETF", Exchange.NYSE, "Global developed equity", None),
    "EMB": ("iShares J.P. Morgan USD Emerging Markets Bond ETF", Exchange.NASDAQ, "Emerging market bonds", None),
    "EWA": ("iShares MSCI Australia ETF", Exchange.NYSE, "Australia", None),
    "EWC": ("iShares MSCI Canada ETF", Exchange.NYSE, "Canada", None),
    "EWG": ("iShares MSCI Germany ETF", Exchange.NYSE, "Germany", None),
    "EWT": ("iShares MSCI Taiwan ETF", Exchange.NYSE, "Taiwan", None),
    "EWU": ("iShares MSCI United Kingdom ETF", Exchange.NYSE, "United Kingdom", None),
    "IAT": ("iShares U.S. Regional Banks ETF", Exchange.NYSE, "US", "Financials"),
    "IBB": ("iShares Biotechnology ETF", Exchange.NASDAQ, "US", "Health Care"),
    "IBND": ("State Street SPDR Bloomberg International Corporate Bond ETF", Exchange.NYSE, "Global bonds", None),
    "IGOV": ("iShares International Treasury Bond ETF", Exchange.NASDAQ, "Global bonds", None),
    "INDA": ("iShares MSCI India ETF", Exchange.NYSE, "India", None),
    "ITA": ("iShares U.S. Aerospace & Defense ETF", Exchange.NYSE, "US", "Industrials"),
    "IWM": ("iShares Russell 2000 ETF", Exchange.NYSE, "US small-cap equity", None),
    "KMLM": ("KraneShares Mount Lucas Managed Futures Index Strategy ETF", Exchange.NYSE, "Managed futures", None),
    "LEMB": ("iShares J.P. Morgan EM Local Currency Bond ETF", Exchange.NYSE, "Emerging market bonds", None),
    "MBB": ("iShares MBS ETF", Exchange.NASDAQ, "US mortgage bonds", None),
    "MDY": ("State Street SPDR S&P MIDCAP 400 ETF Trust", Exchange.NYSE, "US mid-cap equity", None),
    "PPLT": ("abrdn Physical Platinum Shares ETF", Exchange.NYSE, "Commodity precious metals", None),
    "QUAL": ("iShares MSCI USA Quality Factor ETF", Exchange.NYSE, "US quality equity", None),
    "SGOV": ("iShares 0-3 Month Treasury Bond ETF", Exchange.NYSE, "US Treasury bills", None),
    "SHY": ("iShares 1-3 Year Treasury Bond ETF", Exchange.NASDAQ, "US bonds", None),
    "SLV": ("iShares Silver Trust", Exchange.NYSE, "Commodity precious metals", None),
    "SOXX": ("iShares Semiconductor ETF", Exchange.NASDAQ, "US", "Technology"),
    "TIP": ("iShares TIPS Bond ETF", Exchange.NYSE, "US inflation bonds", None),
    "USMV": ("iShares MSCI USA Min Vol Factor ETF", Exchange.NYSE, "US min-vol equity", None),
    "USO": ("United States Oil Fund, LP", Exchange.NYSE, "Commodity energy", None),
    "WEAT": ("Teucrium Wheat Fund ETV", Exchange.NYSE, "Commodity agriculture", None),
    "XLC": ("State Street Communication Services Select Sector SPDR ETF", Exchange.NYSE, "US", "Communication Services"),
    "XLI": ("State Street Industrial Select Sector SPDR ETF", Exchange.NYSE, "US", "Industrials"),
    "XLK": ("State Street Technology Select Sector SPDR ETF", Exchange.NYSE, "US", "Technology"),
    "XLP": ("State Street Consumer Staples Select Sector SPDR ETF", Exchange.NYSE, "US", "Consumer Staples"),
    "XLU": ("State Street Utilities Select Sector SPDR ETF", Exchange.NYSE, "US", "Utilities"),
    "XLV": ("State Street Health Care Select Sector SPDR ETF", Exchange.NYSE, "US", "Health Care"),
    "XLY": ("State Street Consumer Discretionary Select Sector SPDR ETF", Exchange.NYSE, "US", "Consumer Discretionary"),
}


def universe_instruments() -> dict[str, Instrument]:
    """Return byte-identical Instrument instances across the full 58-ETF pool."""
    instruments: dict[str, Instrument] = {}
    for symbol in SUPPORTED_58_ETF_POOL:
        if symbol in MULTI_ASSET_ETF_UNIVERSE:
            instruments[symbol] = MULTI_ASSET_ETF_UNIVERSE[symbol]
        elif symbol in RESEARCH_SECTOR_ETFS:
            instruments[symbol] = RESEARCH_SECTOR_ETFS[symbol]
        else:
            name, exchange, country, sector = _EXTRA_ETF_SPECS[symbol]
            instruments[symbol] = Instrument(
                symbol=symbol,
                name=name,
                asset_class=AssetClass.ETF,
                exchange=exchange,
                quote_currency=Currency.USD,
                country=country,
                sector=sector,
            )
    return instruments


def definition() -> StrategyDefinition:
    """Return the governed static StrategyDefinition for the 58-ETF ensemble."""
    instruments = universe_instruments()
    return StrategyDefinition(
        key=KEY,
        name=NAME,
        sleeve_name=SLEEVE_NAME,
        state="tracked",
        description=(
            "Unlevered, long-only 58-ETF monthly ensemble (50% Core-Satellite-MF + 25% Canary-MF "
            "+ 25% All-Weather-MF) with 25% single-risky-ETF cap, causal BIL/SGOV T-bill sweep, "
            "and 1% residual cash reserve."
        ),
        promoted_on="2026-12-12",
        universe_key=UNIVERSE_KEY,
        scheduler="static_monthly",
        overlays=(OverlaySpec(OVERLAY_KIND, dict(FROZEN_PARAMS)),),
        universe_members=tuple(inst.model_dump(mode="json") for inst in instruments.values()),
    )


def _quarantined_symbols(repo_root: Path | None = None) -> frozenset[str]:
    root = repo_root or Path(__file__).resolve().parents[3]
    rec_path = root / "config" / "research-etf-recorders.json"
    if not rec_path.exists():
        return frozenset()
    payload = json.loads(rec_path.read_text(encoding="utf-8"))
    return frozenset(
        str(item["symbol"]).strip().upper()
        for item in payload.get("funds", [])
        if isinstance(item, dict) and item.get("admission_hold") and item.get("symbol")
    )


def _bar_day_str(bar: Any) -> str:
    if isinstance(bar, dict):
        return str(bar["trade_date"])
    return bar.trade_date.isoformat()


def _extract_bar_ohlcv(bar: Any) -> tuple[float, float, float, float, float]:
    if isinstance(bar, dict):
        return (
            float(bar["open"]),
            float(bar["high"]),
            float(bar["low"]),
            float(bar["close"]),
            float(bar.get("volume", 0.0)),
        )
    return (
        float(bar.open),
        float(bar.high),
        float(bar.low),
        float(bar.close),
        float(bar.volume),
    )


def build_panel_from_rows(
    adjusted_bars_by_symbol: Mapping[str, Sequence[Any]],
    raw_bars_by_symbol: Mapping[str, Sequence[Any]],
    *,
    symbols: Sequence[str] = SUPPORTED_58_ETF_POOL,
    quarantined: frozenset[str] = frozenset(),
    batch: str = "runtime",
    root: str = "runtime",
    used_files: Mapping[str, Any] | None = None,
    min_adjusted_history_sessions: int = int(FROZEN_PARAMS["minAdjustedHistorySessions"]),
    min_raw_activity_sessions: int = int(FROZEN_PARAMS["minRawActivitySessions"]),
    min_median_dollar_volume_63d: float = float(FROZEN_PARAMS["minMedianDollarVolume63d"]),
    min_daily_dollar_volume_63d: float = float(FROZEN_PARAMS["minDailyDollarVolume63d"]),
) -> CoreMfPanel:
    """Build a causal CoreMfPanel directly from audited adjusted and raw bar sequences."""
    sym_tuple = tuple(symbols)
    all_days_set: set[str] = set()
    for sym in sym_tuple:
        for bar in adjusted_bars_by_symbol.get(sym, ()):
            all_days_set.add(_bar_day_str(bar))
        for bar in raw_bars_by_symbol.get(sym, ()):
            all_days_set.add(_bar_day_str(bar))

    if not all_days_set:
        raise ValueError("Core-MF strategy requires completed audited sessions.")

    first_day = date.fromisoformat(min(all_days_set))
    last_day = date.fromisoformat(max(all_days_set))
    days_list: list[str] = []
    cursor = first_day
    while cursor <= last_day:
        if is_us_trading_day(cursor):
            days_list.append(cursor.isoformat())
        cursor += timedelta(days=1)
    if len(days_list) < 2:
        raise ValueError("Core-MF strategy requires at least two US trading sessions.")

    days = tuple(days_list)
    day_index = {d: idx for idx, d in enumerate(days)}
    sym_index = {s: idx for idx, s in enumerate(sym_tuple)}
    n_days, n_syms = len(days), len(sym_tuple)

    adj_open = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    adj_high = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    adj_low = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    adj_close = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    raw_open = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    raw_high = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    raw_low = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    raw_close = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    raw_volume = np.full((n_days, n_syms), np.nan, dtype=np.float64)

    for j, sym in enumerate(sym_tuple):
        for bar in adjusted_bars_by_symbol.get(sym, ()):
            t = day_index.get(_bar_day_str(bar))
            if t is None:
                continue
            o, h, l, c, _ = _extract_bar_ohlcv(bar)
            adj_open[t, j] = o
            adj_high[t, j] = h
            adj_low[t, j] = l
            adj_close[t, j] = c
        for bar in raw_bars_by_symbol.get(sym, ()):
            t = day_index.get(_bar_day_str(bar))
            if t is None:
                continue
            o, h, l, c, v = _extract_bar_ohlcv(bar)
            raw_open[t, j] = o
            raw_high[t, j] = h
            raw_low[t, j] = l
            raw_close[t, j] = c
            raw_volume[t, j] = v

    daily_returns = np.full((n_days, n_syms), np.nan, dtype=np.float64)
    valid_ret = (
        np.isfinite(adj_close[1:])
        & np.isfinite(adj_close[:-1])
        & (adj_close[1:] > 0.0)
        & (adj_close[:-1] > 0.0)
    )
    daily_returns[1:] = np.where(valid_ret, (adj_close[1:] / np.where(valid_ret, adj_close[:-1], 1.0)) - 1.0, np.nan)

    ret_df = pd.DataFrame(daily_returns)
    rolling_vol_20 = ret_df.rolling(20, min_periods=20).std(ddof=1).to_numpy(dtype=np.float64) * np.sqrt(252.0)
    rolling_vol_63 = ret_df.rolling(63, min_periods=63).std(ddof=1).to_numpy(dtype=np.float64) * np.sqrt(252.0)

    dollar_vol = np.where(
        np.isfinite(raw_close) & np.isfinite(raw_volume) & (raw_close > 0.0) & (raw_volume > 0.0),
        raw_close * raw_volume,
        np.nan,
    )
    dv_df = pd.DataFrame(dollar_vol)
    median_dollars_63 = dv_df.rolling(63, min_periods=63).median().to_numpy(dtype=np.float64)
    min_dollars_63 = dv_df.rolling(63, min_periods=63).min().to_numpy(dtype=np.float64)

    adj_ok = np.isfinite(adj_open) & (adj_open > 0.0) & np.isfinite(adj_high) & (adj_high > 0.0) & np.isfinite(adj_low) & (adj_low > 0.0) & np.isfinite(adj_close) & (adj_close > 0.0)
    raw_ok = np.isfinite(raw_close) & (raw_close > 0.0) & np.isfinite(raw_volume) & (raw_volume > 0.0)

    eligible = (
        consecutive_true(adj_ok, min_adjusted_history_sessions)
        & consecutive_true(raw_ok, min_raw_activity_sessions)
        & (median_dollars_63 >= min_median_dollar_volume_63d)
        & (min_dollars_63 >= min_daily_dollar_volume_63d)
    )
    for q_sym in quarantined:
        idx = sym_index.get(q_sym)
        if idx is not None:
            eligible[:, idx] = False

    return CoreMfPanel(
        days=days,
        day_index=day_index,
        symbols=sym_tuple,
        symbol_index=sym_index,
        adj_open=adj_open,
        adj_close=adj_close,
        daily_returns=daily_returns,
        rolling_vol_20=rolling_vol_20,
        rolling_vol_63=rolling_vol_63,
        admitted_at_close=eligible,
        quarantined_symbols=quarantined,
        batch=batch,
        root=root,
        used_files=dict(used_files or {}),
    )


def _compute_targets_matrix(panel: CoreMfPanel) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    params = {
        "w_core_sat": float(FROZEN_PARAMS["wCoreSat"]),
        "w_canary_mf": float(FROZEN_PARAMS["wCanaryMf"]),
        "w_aw_mf": float(FROZEN_PARAMS["wAwMf"]),
    }
    raw = core_mf_ensemble_v1(panel, params, SWEEP_SYMBOLS)
    projected, sweep_info = apply_long_only_and_cash_sweep(
        raw,
        panel,
        max_single_risky_weight=float(FROZEN_PARAMS["maxSingleRiskyWeight"]),
        max_gross_exposure=1.0,
        cash_reserve=float(FROZEN_PARAMS["cashReserve"]),
        sweep_symbol=FROZEN_PARAMS["sweepSymbol"],
        fallback_sweep_symbol=FROZEN_PARAMS["fallbackSweepSymbol"],
    )
    return raw, projected, sweep_info


class CoreMfEnsemble58Overlay:
    """TargetOverlay executing the governed 58-ETF Core-Satellite + Managed Futures ensemble."""

    name = OVERLAY_KIND

    def __init__(self, params: Mapping[str, str] | None = None, raw: Mapping[str, Sequence[PriceBar]] | None = None) -> None:
        self.params = dict(FROZEN_PARAMS if params is None else params)
        self.raw = raw

    def apply(self, targets: Sequence[AllocationTarget], context: SignalContext) -> list[AllocationTarget]:
        if self.raw is None:
            raise ValueError("CoreMfEnsemble58Overlay requires audited raw bars (overlay.raw).")

        filtered_raw = {
            symbol: tuple(bar for bar in bars if bar.trade_date < context.as_of)
            for symbol, bars in self.raw.items()
        }
        panel = build_panel_from_rows(
            context.bars_by_symbol,
            filtered_raw,
            symbols=tuple(SUPPORTED_58_ETF_POOL),
            quarantined=_quarantined_symbols(),
            min_adjusted_history_sessions=int(self.params["minAdjustedHistorySessions"]),
            min_raw_activity_sessions=int(self.params["minRawActivitySessions"]),
            min_median_dollar_volume_63d=float(self.params["minMedianDollarVolume63d"]),
            min_daily_dollar_volume_63d=float(self.params["minDailyDollarVolume63d"]),
        )
        _, projected, _ = _compute_targets_matrix(panel)
        last_row = projected[-1]

        out: list[AllocationTarget] = []
        seen_symbols: set[str] = set()
        default_sleeve = targets[0].sleeve if targets else SLEEVE_NAME
        for target in targets:
            seen_symbols.add(target.symbol)
            idx = panel.symbol_index.get(target.symbol)
            w = float(last_row[idx]) if idx is not None else 0.0
            dec_w = Decimal(f"{max(0.0, w):.8f}") if w > 1e-9 else Decimal("0")
            out.append(
                target.model_copy(
                    update={
                        "target_weight": dec_w,
                        "rationale": f"{NAME} (signal as of {panel.days[-1]}, causal BIL/SGOV cash sweep)",
                    }
                )
            )
        for j, sym in enumerate(panel.symbols):
            if sym in seen_symbols:
                continue
            w = float(last_row[j])
            if w > 1e-9:
                out.append(
                    AllocationTarget(
                        symbol=sym,
                        target_weight=Decimal(f"{w:.8f}"),
                        sleeve=default_sleeve,
                        rationale=f"{NAME} (signal as of {panel.days[-1]}, causal BIL/SGOV cash sweep)",
                    )
                )
        total_w = sum((t.target_weight for t in out), Decimal("0"))
        if total_w > Decimal("1"):
            scale = Decimal("1") / total_w
            out = [
                t.model_copy(update={"target_weight": (t.target_weight * scale).quantize(Decimal("0.00000001"))})
                for t in out
            ]
        return out


def _pos_float(value: Any) -> float | None:
    if value is None:
        return None
    fval = float(value)
    return fval if math.isfinite(fval) and fval > 0.0 else None


def load_inputs(settings: Any, analytics: Any, config: Mapping[str, Any] | None = None, *, reader: GovernedInputs | None = None) -> dict[str, Any]:
    """Load audited 58-ETF adjusted and raw histories from governed publication."""
    publication = analytics.latest("governance/catalog") if analytics is not None else None
    if not publication:
        raise ValueError("Core-MF 58 strategy requires published audited histories")

    calc = (config or {}).get("calculation", {})
    warmup_start = str(calc.get("warmup_start") or "2012-01-05")
    requested_end = str(calc.get("end_date") or latest_completed_us_session().isoformat())

    root = Path(json.loads(publication["provenance"])["root"])
    batch = str(publication["version"])
    reader = reader if reader is not None else GovernedInputs(root, batch)
    if reader.batch != batch:
        raise ValueError("Core-MF 58 governed batch mismatch")

    adjusted_bars: dict[str, list[dict[str, Any]]] = {}
    raw_bars: dict[str, list[dict[str, Any]]] = {}
    audits: dict[str, dict[str, Any]] = {}
    latest_by_symbol: dict[str, str] = {}

    for symbol in SUPPORTED_58_ETF_POOL:
        audit = reader.audit(symbol)
        if audit.get("status") not in {"audited", "audited_with_limitations"} or audit.get("symbol") != symbol:
            raise ValueError(f"Core-MF 58 unsupported audit: {symbol}")
        audits[symbol] = audit
        rows = [
            row
            for row in reader.rows(symbol, warmup_start, requested_end)
            if str(row.get("trade_date", "")) <= requested_end
        ]
        if rows and any(row.get("symbol") and row.get("symbol") != symbol for row in rows):
            raise ValueError(f"Core-MF 58 bar identity mismatch: {symbol}")
        adj_rows: list[dict[str, Any]] = []
        raw_rows: list[dict[str, Any]] = []
        for row in rows:
            day_str = str(row.get("trade_date", ""))
            adj_o = _pos_float(row.get("adjusted_open"))
            adj_h = _pos_float(row.get("adjusted_high"))
            adj_l = _pos_float(row.get("adjusted_low"))
            adj_c = _pos_float(row.get("adjusted_close"))
            raw_vol_val = row.get("raw_volume")
            if raw_vol_val is None:
                raw_vol_val = row.get("source_volume")
            vol_f = float(raw_vol_val) if raw_vol_val is not None else math.nan
            if adj_o is not None and adj_h is not None and adj_l is not None and adj_c is not None:
                adj_rows.append(
                    {
                        "trade_date": day_str,
                        "open": adj_o,
                        "high": adj_h,
                        "low": adj_l,
                        "close": adj_c,
                        "volume": int(vol_f) if math.isfinite(vol_f) and vol_f >= 0.0 else 0,
                    }
                )
            raw_c = _pos_float(row.get("raw_close"))
            if raw_c is not None and math.isfinite(vol_f) and vol_f > 0.0:
                raw_o = _pos_float(row.get("raw_open"))
                raw_h = _pos_float(row.get("raw_high"))
                raw_l = _pos_float(row.get("raw_low"))
                raw_rows.append(
                    {
                        "trade_date": day_str,
                        "open": raw_o if raw_o is not None else math.nan,
                        "high": raw_h if raw_h is not None else math.nan,
                        "low": raw_l if raw_l is not None else math.nan,
                        "close": raw_c,
                        "volume": float(vol_f),
                    }
                )
        adjusted_bars[symbol] = adj_rows
        raw_bars[symbol] = raw_rows
        if adj_rows:
            latest_by_symbol[symbol] = adj_rows[-1]["trade_date"]

    if len(latest_by_symbol) != len(SUPPORTED_58_ETF_POOL):
        missing = [s for s in SUPPORTED_58_ETF_POOL if s not in latest_by_symbol]
        raise ValueError(f"Core-MF 58 requires completed audited sessions for all symbols; missing: {missing[:5]}")
    common_end = min(latest_by_symbol.values())
    if len(set(latest_by_symbol.values())) > 1:
        adjusted_bars = {
            sym: [row for row in bars if row["trade_date"] <= common_end]
            for sym, bars in adjusted_bars.items()
        }
        raw_bars = {
            sym: [row for row in bars if row["trade_date"] <= common_end]
            for sym, bars in raw_bars.items()
        }

    provenance = {
        "batch": batch,
        "root": str(root),
        "model_version": FROZEN_PARAMS["version"],
        "signal_asset_id": SIGNAL_ASSET_ID,
        "warmup_start": warmup_start,
        "end_date": common_end,
        "latest_by_symbol": latest_by_symbol,
        "price_basis": "dividend_split_adjusted",
        "volume_basis": "audited_raw_volume",
        "files": dict(reader.used),
        "symbols": list(SUPPORTED_58_ETF_POOL),
        "pool_sha256": digest(encode(dict(pool=list(SUPPORTED_58_ETF_POOL), params=FROZEN_PARAMS))),
    }
    return {
        "adjusted_bars": adjusted_bars,
        "raw_bars": raw_bars,
        "audits": audits,
        "quarantined": _quarantined_symbols(),
        "provenance": provenance,
    }


def signal_history(inputs: Mapping[str, Any], *, cost_bp: float = 5.0) -> dict[str, Any]:
    """Compute causal point-in-time raw and cash-swept target weights across all 58 ETFs."""
    prov = inputs["provenance"]
    panel = build_panel_from_rows(
        inputs["adjusted_bars"],
        inputs["raw_bars"],
        symbols=SUPPORTED_58_ETF_POOL,
        quarantined=frozenset(inputs.get("quarantined", ())),
        batch=str(prov["batch"]),
        root=str(prov["root"]),
        used_files=prov.get("files"),
    )
    raw, projected, sweep_info = _compute_targets_matrix(panel)
    return {
        "panel": panel,
        "raw_weights": raw,
        "projected_weights": projected,
        "sweep_info": sweep_info,
        "days": list(panel.days),
        "symbols": list(panel.symbols),
        "cost_bp": float(cost_bp),
    }


def independent_ledger(
    result: BacktestResult,
    daily_prices: Mapping[date, Mapping[str, Decimal]],
    daily_execution_prices: Mapping[date, Mapping[str, Decimal]],
    *,
    initial_cash_usd: Decimal,
    cost_bp: Decimal,
) -> dict[str, Any]:
    """Reconstruct USD cash and whole-share positions independently from proposal orders."""
    cost_rate = max(Decimal(cost_bp) / Decimal("10000"), Decimal("0"))
    cash = quantize_money(Decimal(initial_cash_usd))
    units: dict[str, int] = {}
    proposals_by_date: dict[date, list[Any]] = {}
    for proposal in result.proposals:
        trade_day = proposal.intended_trade_date or proposal.as_of
        proposals_by_date.setdefault(trade_day, []).append(proposal)

    max_error = Decimal("0")
    discrepancies: list[str] = []

    for point in result.nav_series:
        day = point.trade_date
        exec_prices = daily_execution_prices.get(day, {})
        for proposal in proposals_by_date.get(day, ()):
            sells = [o for o in proposal.orders if o.side == OrderSide.SELL]
            buys = [o for o in proposal.orders if o.side == OrderSide.BUY]
            for order in sells:
                fill_px = Decimal(exec_prices.get(order.symbol, order.reference_price))
                notional = quantize_money(Decimal(order.quantity) * fill_px)
                fee = quantize_money(notional * cost_rate)
                held = units.get(order.symbol, 0) - order.quantity
                if held < 0:
                    discrepancies.append(f"{day.isoformat()} oversell {order.symbol}: {held}")
                units[order.symbol] = held
                if units[order.symbol] == 0:
                    units.pop(order.symbol, None)
                cash += notional - fee

            if buys:
                def _affordable(scale: Decimal) -> bool:
                    needed = Decimal("0")
                    for order in buys:
                        qty = int(Decimal(order.quantity) * scale)
                        if qty < 1:
                            continue
                        fill_px = Decimal(exec_prices.get(order.symbol, order.reference_price))
                        notional = quantize_money(Decimal(qty) * fill_px)
                        needed += notional + quantize_money(notional * cost_rate)
                    return needed <= cash

                buy_scale = Decimal("1")
                if not _affordable(buy_scale):
                    low, high = Decimal("0"), Decimal("1")
                    for _ in range(64):
                        mid = (low + high) / 2
                        if _affordable(mid):
                            low = mid
                        else:
                            high = mid
                    buy_scale = low
                for order in buys:
                    qty = int(Decimal(order.quantity) * buy_scale) if buy_scale < Decimal("1") else order.quantity
                    if qty < 1:
                        continue
                    fill_px = Decimal(exec_prices.get(order.symbol, order.reference_price))
                    notional = quantize_money(Decimal(qty) * fill_px)
                    fee = quantize_money(notional * cost_rate)
                    cash -= notional + fee
                    units[order.symbol] = units.get(order.symbol, 0) + qty

        close_map = daily_prices[day]
        holdings_val = sum((Decimal(qty) * Decimal(close_map[sym]) for sym, qty in units.items()), Decimal("0"))
        nav_est = quantize_money(cash + holdings_val)
        err = abs(nav_est - point.nav_cnh)
        if err > max_error:
            max_error = err
        if err > Decimal("0.05"):
            discrepancies.append(f"{day.isoformat()} nav mismatch: ledger={nav_est} engine={point.nav_cnh}")
        if cash < Decimal("-0.05"):
            discrepancies.append(f"{day.isoformat()} negative cash: {cash}")

    final_nav = quantize_money(
        cash
        + sum(
            (Decimal(qty) * Decimal(daily_prices[result.nav_series[-1].trade_date][sym]) for sym, qty in units.items()),
            Decimal("0"),
        )
    )
    if abs(final_nav - result.final_snapshot.nav_cnh) > Decimal("0.05"):
        discrepancies.append(
            f"final snapshot nav mismatch: ledger={final_nav} engine={result.final_snapshot.nav_cnh}"
        )

    return {
        "max_nav_error": float(max_error),
        "cash": float(cash),
        "final_nav": float(final_nav),
        "positions": len(units),
        "discrepancies": discrepancies,
    }


def replay(
    inputs: Mapping[str, Any],
    signal_data: Mapping[str, Any],
    *,
    start_date: str = "2016-01-04",
    initial_cash_usd: float = 1_000_000.0,
    cost_bp: float = 5.0,
) -> dict[str, Any]:
    """Replay the monthly fixed 58-ETF strategy through DailyBacktestEngine in USD."""
    panel: CoreMfPanel = signal_data["panel"]
    projected: np.ndarray = signal_data["projected_weights"]
    instruments = universe_instruments()

    parsed_days = [date.fromisoformat(d) for d in panel.days]
    start_parsed = date.fromisoformat(start_date)
    start_candidates = [idx for idx, d in enumerate(parsed_days) if d >= start_parsed and idx >= 254]
    if not start_candidates:
        raise ValueError(f"Core-MF 58 has no replay sessions on or after {start_date} after 253-bar warmup.")
    start_idx = start_candidates[0]

    replay_indices = list(range(start_idx, len(panel.days)))
    replay_dates = [parsed_days[t] for t in replay_indices]

    daily_prices: dict[date, dict[str, Decimal]] = {}
    daily_rebalance_prices: dict[date, dict[str, Decimal]] = {}
    daily_execution_prices: dict[date, dict[str, Decimal]] = {}
    daily_fx_to_cnh: dict[date, dict[Currency, Decimal]] = {}
    decision_dates_by_trade_date: dict[date, date] = {}
    target_schedule: dict[date, list[AllocationTarget]] = {}
    market_prices: dict[str, dict[str, float]] = {sym: {} for sym in panel.symbols}
    adoptions: list[dict[str, Any]] = []

    for t in range(start_idx - 1, len(panel.days)):
        d_obj = parsed_days[t]
        d_str = panel.days[t]
        c_map: dict[str, Decimal] = {}
        o_map: dict[str, Decimal] = {}
        for j, sym in enumerate(panel.symbols):
            c_val = float(panel.adj_close[t, j])
            o_val = float(panel.adj_open[t, j])
            if np.isfinite(c_val) and c_val > 0.0:
                c_dec = Decimal(f"{c_val:.6f}")
                c_map[sym] = c_dec
                if t >= start_idx:
                    market_prices[sym][d_str] = c_val
            if np.isfinite(o_val) and o_val > 0.0:
                o_map[sym] = Decimal(f"{o_val:.6f}")
        daily_fx_to_cnh[d_obj] = {Currency.CNH: Decimal("1"), Currency.USD: Decimal("1")}
        if t >= start_idx:
            daily_prices[d_obj] = c_map
            daily_execution_prices[d_obj] = o_map
            prev_day = parsed_days[t - 1]
            decision_dates_by_trade_date[d_obj] = prev_day
            # Rebalance valuation uses prior decision close strictly.
            prev_c_map: dict[str, Decimal] = {}
            for j, sym in enumerate(panel.symbols):
                pc = float(panel.adj_close[t - 1, j])
                if np.isfinite(pc) and pc > 0.0:
                    prev_c_map[sym] = Decimal(f"{pc:.6f}")
            daily_rebalance_prices[d_obj] = prev_c_map

            is_month_start = t == start_idx or (d_obj.year, d_obj.month) != (
                parsed_days[t - 1].year,
                parsed_days[t - 1].month,
            )
            if is_month_start:
                row = projected[t - 1]
                targets: list[AllocationTarget] = []
                weight_dict: dict[str, float] = {}
                for j, sym in enumerate(panel.symbols):
                    w = float(row[j])
                    if w > 1e-9:
                        if sym not in o_map or sym not in prev_c_map:
                            raise ValueError(f"Core-MF 58 missing executable price for target {sym} on {d_obj}")
                        targets.append(
                            AllocationTarget(
                                symbol=sym,
                                target_weight=Decimal(f"{w:.8f}"),
                                sleeve=SLEEVE_NAME,
                                rationale=f"Monthly fixed target from signal close {prev_day.isoformat()}",
                            )
                        )
                        weight_dict[sym] = w
                target_schedule[d_obj] = targets
                adoptions.append(
                    {
                        "trade_date": d_obj.isoformat(),
                        "decision_date": prev_day.isoformat(),
                        "weights": weight_dict,
                        "cash_reserve_weight": max(0.0, 1.0 - float(sum(weight_dict.values()))),
                    }
                )

    engine = DailyBacktestEngine()
    result: BacktestResult = engine.run(
        trade_dates=replay_dates,
        instruments=instruments,
        initial_cash=[CashBalance(currency=Currency.USD, amount=Decimal(f"{initial_cash_usd:.2f}"))],
        daily_prices=daily_prices,
        daily_fx_to_cnh=daily_fx_to_cnh,
        target_schedule=target_schedule,
        daily_rebalance_prices=daily_rebalance_prices,
        daily_execution_prices=daily_execution_prices,
        decision_dates_by_trade_date=decision_dates_by_trade_date,
        transaction_cost_bps=Decimal(str(cost_bp)),
        sleeve=SLEEVE_NAME,
    )

    ledger = independent_ledger(
        result,
        daily_prices,
        daily_execution_prices,
        initial_cash_usd=Decimal(f"{initial_cash_usd:.2f}"),
        cost_bp=Decimal(str(cost_bp)),
    )
    if ledger["discrepancies"]:
        raise ValueError(f"Core-MF 58 independent ledger reconciliation failed: {ledger['discrepancies'][:3]}")

    return {
        "result": result,
        "ledger": ledger,
        "replay_days": [d.isoformat() for d in replay_dates],
        "adoptions": adoptions,
        "market_prices": market_prices,
        "market_fx_rates": {d.isoformat(): 1.0 for d in replay_dates},
        "start_idx": start_idx,
    }


def diagram() -> list[dict[str, str]]:
    """Return complete SOTA-format decision flow diagram for Core-MF 58 Ensemble."""
    steps = [
        ("1. Audited 58-ETF Inputs", "Adjusted OHLC for returns & indicators + raw close x raw volume ($5M median 63d, $500K daily min, 253d/63d history)."),
        ("2. Sleeve 1 (50%): Core-Satellite-MF", "50% core defensive/quality equity + 25% tactical sectors + 25% Managed Futures (DBMF/KMLM/CTA or pre-2020 havens)."),
        ("3. Sleeve 2 (25%): Canary-MF", "SPY/EFA/EEM/AGG/DBC 13612W canary count switches between top equity/international & defensive/MF havens."),
        ("4. Sleeve 3 (25%): All-Weather-MF", "Volatility-balanced risk buckets across equities, bonds, commodities, gold, and Managed Futures Trend."),
        ("5. Portfolio Construction & Sweep", "Weighted 50/25/25 sum -> long-only, 25% max single risky ETF cap -> causal BIL/SGOV T-bill sweep -> 1% cash reserve."),
        ("6. Monthly Fixed Rebalance", "First US session of month executes prior-close signal at next-session open in USD (integer shares, zero leverage)."),
    ]
    height = len(steps) * 92 + 24
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 {height}" role="img" '
        f'aria-label="Core-Satellite + Managed Futures 58-ETF full decision flow">'
    ]
    for idx, (title, detail) in enumerate(steps):
        y = 16 + idx * 92
        parts.append(
            f'<rect x="24" y="{y}" width="932" height="68" rx="10" fill="#111827" stroke="#334155" stroke-width="1.5"/>'
            f'<text x="44" y="{y + 26}" fill="#f8fafc" font-size="14" font-weight="600" font-family="sans-serif">{title}</text>'
            f'<text x="44" y="{y + 49}" fill="#cbd5e1" font-size="12" font-family="sans-serif">{detail}</text>'
        )
        if idx + 1 < len(steps):
            parts.append(f'<line x1="490" y1="{y + 68}" x2="490" y2="{y + 92}" stroke="#64748b" stroke-width="2"/>')
    parts.append("</svg>")
    return [{"title": "Core-Satellite + Managed Futures (58-ETF) complete decision flow", "svg": "".join(parts)}]
