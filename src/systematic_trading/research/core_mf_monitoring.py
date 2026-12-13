"""Monitored-family calculation for the 58-ETF Core-Satellite + Managed Futures ensemble."""
from __future__ import annotations

from datetime import UTC, date, datetime
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from systematic_trading.backtest.reporting import build_backtest_report_data
from systematic_trading.live.trading_calendar import next_us_trading_day
from systematic_trading.market_data.analytics_store import encode
from systematic_trading.research import core_mf_strategy as c
from systematic_trading.research.core_mf_signals import risk_free_slice

SOURCE = "tracked-strategies/calculations"


def _compute_nav_stats(nav_values: Sequence[float]) -> dict[str, float]:
    arr = np.asarray(nav_values, dtype=np.float64)
    if len(arr) < 2 or arr[0] <= 0.0:
        return {"cumulative": 0.0, "cagr": 0.0, "volatility": 0.0, "sharpe": 0.0, "max_drawdown": 0.0, "calmar": 0.0}
    rets = (arr[1:] / arr[:-1]) - 1.0
    cumulative = float(arr[-1] / arr[0] - 1.0)
    years = max(len(rets) / 252.0, 1.0 / 252.0)
    cagr = float((arr[-1] / arr[0]) ** (1.0 / years) - 1.0)
    vol = float(np.std(rets, ddof=1) * math.sqrt(252.0)) if len(rets) > 1 else 0.0
    sharpe = float((np.mean(rets) / np.std(rets, ddof=1)) * math.sqrt(252.0)) if (len(rets) > 1 and np.std(rets, ddof=1) > 1e-12) else 0.0
    peak = np.maximum.accumulate(arr)
    dd = 1.0 - (arr / np.maximum(peak, 1e-12))
    max_dd = float(np.max(dd)) if len(dd) else 0.0
    calmar = float(cagr / max_dd) if max_dd > 1e-12 else 0.0
    return {
        "cumulative": cumulative,
        "cagr": cagr,
        "volatility": vol,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
        "calmar": calmar,
    }


def current_allocation(
    replay_data: Mapping[str, Any],
    signal_data: Mapping[str, Any],
    initial_cash: float,
) -> dict[str, Any]:
    """Build current held vs next-session target allocation summary in USD."""
    result = replay_data["result"]
    snapshot = result.final_snapshot
    end_point = result.nav_series[-1]
    nav = float(end_point.nav_cnh)
    cash = float(end_point.cash_cnh)
    replay_days: list[str] = replay_data["replay_days"]
    last_day = replay_days[-1]
    target_session = next_us_trading_day(date.fromisoformat(last_day)).isoformat()

    panel = signal_data["panel"]
    projected = signal_data["projected_weights"]
    latest_row = projected[-1]
    latest_map = {sym: float(latest_row[j]) for j, sym in enumerate(panel.symbols) if float(latest_row[j]) > 1e-9}

    adoptions = replay_data["adoptions"]
    adopted_map = dict(adoptions[-1]["weights"]) if adoptions else {}
    positions = {pos.symbol: pos for pos in snapshot.positions}

    holdings: list[dict[str, Any]] = []
    for sym in sorted(positions.keys() | latest_map.keys() | adopted_map.keys()):
        pos = positions.get(sym)
        qty = int(pos.quantity) if pos is not None else 0
        val = float(pos.quantity * pos.market_price) if pos is not None else 0.0
        holdings.append(
            {
                "symbol": sym,
                "quantity": qty,
                "value_cnh": val,
                "weight": (val / nav) if nav > 0.0 else 0.0,
                "target_weight": latest_map.get(sym, 0.0),
                "scheduled_weight": float(adopted_map.get(sym, 0.0)),
            }
        )
    holdings.sort(key=lambda row: (-row["weight"], -row["target_weight"], row["symbol"]))
    holdings.append(
        {
            "symbol": "Cash",
            "quantity": None,
            "value_cnh": cash,
            "weight": (cash / nav) if nav > 0.0 else 1.0,
            "target_weight": max(0.0, 1.0 - sum(latest_map.values())),
            "scheduled_weight": max(0.0, 1.0 - sum(float(v) for v in adopted_map.values())),
        }
    )

    return {
        "holdings": holdings,
        "targets": [{"symbol": s, "target_weight": w} for s, w in sorted(latest_map.items())],
        "valuation_date": last_day,
        "target_known_through": last_day,
        "target_session": target_session,
        "last_rebalance": adoptions[-1]["trade_date"] if adoptions else None,
        "next_rebalance": target_session if target_session[:7] != last_day[:7] else "First US session of next month",
        "next_action": "monthly fixed rebalance on first US session of month",
        "nav_cnh": nav,
        "cash_cnh": cash,
        "gross_exposure_cnh": float(snapshot.gross_exposure_cnh),
        "country_exposure_cnh": {k: float(v) for k, v in snapshot.country_exposure_cnh.items()},
        "currency_exposure_cnh": {"USD": nav},
        "initial_cash_cnh": float(initial_cash),
        "notes": (
            f"Unlevered 58-ETF monthly ensemble (USD accounting, whole-share next-open fills, causal BIL/SGOV sweep) "
            f"through {last_day}; prospective monitoring begins {c.PROSPECTIVE_START}."
        ),
    }


def _spy_benchmark_series(signal_data: Mapping[str, Any], replay_days: Sequence[str], start_idx: int, initial: float) -> list[dict[str, Any]]:
    panel = signal_data["panel"]
    spy_idx = panel.symbol_index["SPY"]
    spy_close = panel.adj_close[start_idx:, spy_idx]
    base = float(spy_close[0])
    return [
        {"trade_date": d, "nav_cnh": float(initial * (float(px) / base)) if np.isfinite(px) and base > 0 else float(initial)}
        for d, px in zip(replay_days, spy_close, strict=True)
    ]


def _rf_benchmark_series(rf_slice: np.ndarray, replay_days: Sequence[str], initial: float) -> list[dict[str, Any]]:
    nav = float(initial)
    series: list[dict[str, Any]] = []
    for idx, d in enumerate(replay_days):
        if idx > 0:
            r = float(rf_slice[idx])
            if math.isfinite(r):
                nav *= 1.0 + r
        series.append({"trade_date": d, "nav_cnh": nav})
    return series


def calculate(
    settings: Any,
    config: Mapping[str, Any],
    root: Path,
    inputs: Mapping[str, Any],
    peer_documents: Sequence[Mapping[str, Any]] = (),
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Mapping[str, Any]]:
    """Run app-native 58-ETF Core-MF Ensemble monitoring calculation and emit detail/report/asset artifacts."""
    del settings
    calc_cfg = config["calculation"]
    cost = float(calc_cfg["transaction_cost_bps"])
    initial = float(calc_cfg["initial_cash_cnh"])
    start_date = str(calc_cfg["start"])

    signal_data = c.signal_history(inputs, cost_bp=cost)
    replay_data = c.replay(inputs, signal_data, start_date=start_date, initial_cash_usd=initial, cost_bp=cost)

    result = replay_data["result"]
    days: list[str] = replay_data["replay_days"]
    nav_rows = [
        {
            "trade_date": point.trade_date.isoformat(),
            "nav_cnh": float(point.nav_cnh),
            "cash_cnh": float(point.cash_cnh),
            "gross_exposure_cnh": float(point.gross_exposure_cnh),
        }
        for point in result.nav_series
    ]
    current = current_allocation(replay_data, signal_data, initial)
    payload = json.loads(result.model_dump_json())

    folder = root / "core_mf_58"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "result.json").write_text(encode(payload), encoding="utf-8")
    (folder / "inputs.json").write_text(encode(inputs["provenance"]), encoding="utf-8")

    panel = signal_data["panel"]
    start_idx = int(replay_data["start_idx"])
    rf_arr = risk_free_slice(
        panel,
        sweep_symbol="SGOV",
        fallback_sweep_symbol="BIL",
        start_idx=start_idx,
        end_idx=len(panel.days) - 1,
    )
    rf_by_date = {d: float(r) for d, r in zip(days, rf_arr, strict=True)}
    bench = _spy_benchmark_series(signal_data, days, start_idx, initial)
    extra: list[dict[str, Any]] = [
        {
            "id": "rf_tbill",
            "name": "SGOV / BIL T-Bill Risk-Free Sweep",
            "nav_series": _rf_benchmark_series(rf_arr, days, initial),
        }
    ]
    for doc in peer_documents:
        if doc.get("point_key") == "detail/research_fr25_14_v1":
            peer = json.loads(doc["payload"])
            rows = {r["trade_date"]: r for r in peer.get("nav_series", [])}
            if all(d in rows for d in days) and peer.get("accounting_currency") == "USD":
                base = float(rows[days[0]]["nav_cnh"])
                if base > 0:
                    extra.append(
                        {
                            "id": "fr25",
                            "name": "FR25 · rebased matched USD dates",
                            "nav_series": [{"trade_date": d, "nav_cnh": float(rows[d]["nav_cnh"]) / base * initial} for d in days],
                        }
                    )

    report, warnings = build_backtest_report_data(
        result=payload,
        result_path=folder / "result.json",
        split_date=c.PROSPECTIVE_START,
        benchmark_nav_series=bench,
        benchmark_name="SPY · USD buy-and-hold",
        extra_benchmarks=extra,
        market_prices=replay_data["market_prices"],
        market_fx_rates=replay_data["market_fx_rates"],
        risk_free_returns_by_date=rf_by_date,
    )
    warnings = list(warnings) + [
        f"Unlevered, long-only 58-ETF monthly fixed ensemble (50% Core-Satellite-MF / 25% Canary-MF / 25% All-Weather-MF); "
        f"prospective holdout begins {c.PROSPECTIVE_START}.",
        "Whole-share next-session open execution on USD cash/positions with causal BIL/SGOV cash sweep and 1% cash reserve.",
        current["notes"],
    ]
    if len(set((inputs["provenance"].get("latest_by_symbol") or {}).values())) > 1:
        warnings.append(
            "Full-pool calculation ends at the last common complete session; later observations of individual ETFs are not substituted."
        )

    generation = config.get("monitoring_generations", {}).get(c.KEY, 0)
    computed_at = datetime.now(UTC).isoformat()
    monitoring = {
        "lifecycle": "monitored",
        "method": "app_core_mf_ensemble_58_usd_v1",
        "calculationOwner": "application",
        "computedAt": computed_at,
        "engine": "python",
        "priceThrough": days[-1],
        "artifactEndDate": days[-1],
        "monitoredThrough": days[-1],
        "revision": root.name,
        "generation": generation,
        "currentSignalAvailable": True,
        "prospectiveStart": c.PROSPECTIVE_START,
        "prospectiveObservations": sum(1 for d in days[1:] if d >= c.PROSPECTIVE_START),
    }

    report.update(
        title=c.NAME,
        accountingCurrency="USD",
        database="Published audited continuous histories",
        modelRegime="50% Core-Satellite-MF + 25% Canary-MF + 25% All-Weather-MF; 25% max single risky ETF; causal BIL/SGOV sweep",
        splitLabel="Holdout / prospective monitoring begins",
        sampleLabels={"in_sample": "Walk-forward research", "out_of_sample": "Holdout & prospective monitoring"},
        decisionDiagrams=c.diagram(),
        strategyDefinition=c.definition().to_dict(),
        monitoring=monitoring,
        currentAllocation=current,
        warnings=warnings,
    )

    stats = _compute_nav_stats([r["nav_cnh"] for r in nav_rows])
    detail = {
        "strategy_id": c.KEY,
        "name": c.NAME,
        "is_sota": False,
        "lifecycle": "monitored",
        "accounting_currency": "USD",
        "app_tracking": True,
        "current_signal_available": True,
        "monitoring_generation": generation,
        "report_available": True,
        "report_url": f"/api/v1/strategies/{c.KEY}/report",
        "artifact_path": str(folder.resolve()),
        "artifact_end_date": days[-1],
        "start_date": days[0],
        "end_date": days[-1],
        "observations": max(len(days) - 1, 0),
        "initial_nav_cnh": initial,
        "final_nav_cnh": current["nav_cnh"],
        "total_return": stats["cumulative"],
        "annualized_return": stats["cagr"],
        "annualized_volatility": stats["volatility"],
        "sharpe": stats["sharpe"],
        "max_drawdown": -stats["max_drawdown"],
        "calmar": stats["calmar"],
        "allocation": current["holdings"],
        "holdings": current["holdings"],
        "current_allocation": current,
        "monitoring_method": monitoring["method"],
        "monitoring_notes": current["notes"],
        "promotion_eligible": False,
        "execution_enabled": False,
        "strategy_definition": c.definition().to_dict(),
        "nav_series": nav_rows,
        "benchmark_series": bench,
        "warnings": warnings,
        "input_provenance": inputs["provenance"],
        "analytics": {"refresh": {"strategy_price_through": days[-1]}},
        "lean_receipts": {},
        "model_training": {"model_version": c.FROZEN_PARAMS["version"], "prospective_start": c.PROSPECTIVE_START},
        "usd_model": None,
    }

    (folder / "validation.json").write_text(
        encode({"metrics": stats, "independent_ledger": replay_data["ledger"]}),
        encoding="utf-8",
    )

    documents = [
        {"point_key": f"detail/{c.KEY}", "media_type": "application/json", "payload": encode(detail)},
        {"point_key": f"report/{c.KEY}", "media_type": "application/json", "payload": encode(report)},
    ]
    observations = [
        {
            "point_key": f"{c.KEY}/{row['trade_date']}",
            "family": "tracked_strategy_nav",
            "entity": c.KEY,
            "observed_at": row["trade_date"],
            "available_at": computed_at,
            "payload": encode(row),
        }
        for row in nav_rows
    ]
    observations.append(
        {
            "point_key": f"{c.KEY}/allocation",
            "family": "tracked_strategy_allocation",
            "entity": c.KEY,
            "observed_at": days[-1],
            "available_at": computed_at,
            "payload": encode(current),
        }
    )

    from systematic_trading.research.strategy_asset_monitoring import core_mf_publication

    asset_doc, asset_rows = core_mf_publication(signal_data, inputs["provenance"], cost_bp=cost)
    documents.append(asset_doc)
    observations.extend(asset_rows)
    return documents, observations, inputs["provenance"]
