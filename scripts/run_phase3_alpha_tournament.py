"""Phase 3 multi-cycle expanding walk-forward alpha tournament runner.

Runs all four declarative Phase 3 unlevered long-only ETF sleeves on the full
audited 52-ETF pool, records every run in an isolated SQLite experiment ledger,
keeps disposable bulky artifacts under `var/experiments/phase3/`, and writes
compact reproducible findings + mandatory weakest-risky-ETF inspection charts
into `research/phase3-alpha-discovery-20261209-v1/`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from systematic_trading.experiments.diagnostics import run_benchmark_controls  # noqa: E402
from systematic_trading.experiments.ledger import ExperimentLedger  # noqa: E402
from systematic_trading.experiments.metrics import format_num, format_pct, risk_free_slice  # noqa: E402
from systematic_trading.experiments.rebalance import select_adoption_schedule  # noqa: E402
from systematic_trading.experiments.runner import run_experiment  # noqa: E402
from systematic_trading.experiments.simulator import simulate_portfolio  # noqa: E402
from systematic_trading.experiments.spec import RebalanceCandidateSpec, load_experiment_spec  # noqa: E402
from systematic_trading.experiments.data import load_governed_panel  # noqa: E402
from systematic_trading.experiments.walk_forward import generate_walk_forward_folds, run_walk_forward  # noqa: E402


PHASE3_SPECS: tuple[Path, ...] = (
    # Round 1: initial 1/vol-scaled sleeves (retained as empirical diagnostic baseline)
    REPO_ROOT / "config/experiments/phase3_cluster_dual_tsmom_v1.toml",
    REPO_ROOT / "config/experiments/phase3_carry_trend_v1.toml",
    REPO_ROOT / "config/experiments/phase3_overnight_drift_v1.toml",
    REPO_ROOT / "config/experiments/phase3_core_satellite_ensemble_v1.toml",
    # Round 2: unlevered macro-budgeted, canary-protected, hysteresis low-turnover sleeves
    REPO_ROOT / "config/experiments/phase3_canary_dual_momentum_v1.toml",
    REPO_ROOT / "config/experiments/phase3_all_weather_trend_v1.toml",
    REPO_ROOT / "config/experiments/phase3_damped_mom_carry_v1.toml",
    REPO_ROOT / "config/experiments/phase3_macro_ensemble_v2.toml",
)


def orthogonal_etf_onboarding_candidates() -> list[dict[str, Any]]:
    """Audited-onboarding candidates permitted by the unlevered ETF mandate.

    Per AGENTS.md, none of these ETFs may be read from unaudited web downloads;
    each must be onboarded via `config/research-etf-recorders.json` with verified
    issuer HTML tokens, ISIN, and listing-date boundary before inclusion in a new
    `governance/catalog` batch.
    """
    return [
        {
            "symbol": "DBMF",
            "category": "Unlevered Managed Futures (1x active CTA replication)",
            "approx_er_bps": 85,
            "why_orthogonal": "Long/short cross-asset futures trend inside an unlevered 1x US ETF wrapper; strong 2022 inflation/rate-shock crisis alpha.",
            "inception": "2019-05-08",
            "onboarding_step": "Add verified iMGP issuer page token + ISIN to config/research-etf-recorders.json and publish audited batch.",
        },
        {
            "symbol": "KMLM",
            "category": "Unlevered Managed Futures (1x rules-based trend index)",
            "approx_er_bps": 90,
            "why_orthogonal": "Pure commodities/currencies/rates futures trend with zero equity exposure; low correlation to SPY and long-only bonds.",
            "inception": "2020-12-02",
            "onboarding_step": "Add verified KraneShares/Mount Lucas issuer token + ISIN to config/research-etf-recorders.json and publish audited batch.",
        },
        {
            "symbol": "CTA",
            "category": "Unlevered Managed Futures (1x active systematic trend + carry)",
            "approx_er_bps": 75,
            "why_orthogonal": "Systematic rates & commodities CTA with mean-reversion/carry sleeves; explicitly excludes equity futures.",
            "inception": "2022-03-08",
            "onboarding_step": "Add verified Simplify issuer token + ISIN to config/research-etf-recorders.json and publish audited batch.",
        },
        {
            "symbol": "SGOV",
            "category": "0-3 Month US Treasury Bill Cash Sweep (lower fee than BIL)",
            "approx_er_bps": 9,
            "why_orthogonal": "5 bp lower expense ratio than BIL (14 bp) for the idle cash sweep sleeve once audited history starts 2020-05-29.",
            "inception": "2020-05-29",
            "onboarding_step": "Add verified iShares issuer token + ISIN to config/research-etf-recorders.json; keep BIL as pre-2020 sweep fallback.",
        },
        {
            "symbol": "USMV",
            "category": "US Minimum Volatility Equity Factor (1x unlevered)",
            "approx_er_bps": 15,
            "why_orthogonal": "Defensive low-beta equity exposure with lower drawdown and cleaner vol-scaled risk parity fit than broad SPY.",
            "inception": "2011-10-18",
            "onboarding_step": "Add verified iShares issuer token + ISIN to config/research-etf-recorders.json and publish audited batch.",
        },
        {
            "symbol": "QUAL",
            "category": "US Quality Equity Factor (1x unlevered)",
            "approx_er_bps": 15,
            "why_orthogonal": "High-ROE, low-leverage balance-sheet quality factor; improves equity sleeve resilience during rising-rate/credit stress.",
            "inception": "2013-07-16",
            "onboarding_step": "Add verified iShares issuer token + ISIN to config/research-etf-recorders.json and publish audited batch.",
        },
    ]


def _resolve_live_governed_batch(repo_root: Path) -> tuple[str, str]:
    gov_dir = repo_root / "var/governance"
    candidates = sorted(
        (p for p in gov_dir.glob("listed-*") if p.is_dir() and (p / "manifest.json").exists()),
        key=lambda p: p.name,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(f"No audited listed-* batch found under {gov_dir}")
    newest = candidates[0]
    batch_hash = hashlib.sha256((newest / "manifest.json").read_bytes()).hexdigest()
    return str(newest.relative_to(repo_root)).replace("\\", "/"), batch_hash


def _prepare_runtime_spec(spec_path: Path, runtime_dir: Path, repo_root: Path) -> Path:
    spec, _ = load_experiment_spec(spec_path)
    root_path = Path(spec.data.governed_root or "")
    resolved_root = root_path if root_path.is_absolute() else (repo_root / root_path)
    if spec.data.governed_root and spec.data.governed_batch and (resolved_root / "manifest.json").exists():
        return spec_path
    live_root, live_batch = _resolve_live_governed_batch(repo_root)
    text = spec_path.read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        if line.strip().startswith("governed_root ="):
            lines.append(f'governed_root = "{live_root}"')
        elif line.strip().startswith("governed_batch ="):
            lines.append(f'governed_batch = "{live_batch}"')
        else:
            lines.append(line)
    out = runtime_dir / spec_path.name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _copy_compact_sleeve_artifacts(summary: dict[str, Any], report_dir: Path) -> None:
    src_dir = Path(summary["artifact_dir"])
    dst_dir = report_dir / summary["experiment_id"]
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("summary.json", "winner_stress.json", "report.md"):
        src = src_dir / fname
        if src.exists():
            shutil.copy2(src, dst_dir / fname)
    for rec in summary.get("weakest_etf", {}).get("records", []):
        # Commit compact PNG inspection charts + weakest_summary.json; keep bulky daily JSON/CSV tables
        # in disposable var/experiments/phase3/ per AGENTS.md storage discipline.
        rel = rec.get("chart_file")
        if rel and (src_dir / rel).exists():
            shutil.copy2(src_dir / rel, dst_dir / rel)
    weakest_summary = src_dir / "weakest_summary.json"
    if weakest_summary.exists():
        shutil.copy2(weakest_summary, dst_dir / "weakest_summary.json")


def _compute_sleeve_correlations_and_holdout_benchmarks(
    spec_paths: list[Path],
    repo_root: Path,
) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    """Compute stitched OOS excess-return correlations and matched untouched-holdout benchmarks."""
    excess_series: dict[str, np.ndarray] = {}
    dates_ref: tuple[str, ...] | None = None
    spy_excess: np.ndarray | None = None
    shared_panel = None
    holdout_benchmarks: dict[str, Any] = {}

    for path in spec_paths:
        spec, _ = load_experiment_spec(path)
        if shared_panel is None:
            shared_panel = load_governed_panel(spec.data, spec.cash_sweep, repo_root=repo_root)
            _, holdout_range = generate_walk_forward_folds(shared_panel.days, spec.walk_forward)
            if holdout_range is not None:
                h_start, h_end = holdout_range
                rf_h = risk_free_slice(
                    shared_panel,
                    sweep_symbol=spec.cash_sweep.sweep_symbol,
                    start_idx=h_start,
                    end_idx=h_end,
                )
                bil_w = np.zeros((len(shared_panel.days), len(shared_panel.symbols)), dtype=np.float64)
                bil_w[:, shared_panel.symbol_index[spec.cash_sweep.sweep_symbol]] = 1.0 - spec.cash_sweep.cash_reserve
                h_adopts, _ = select_adoption_schedule(
                    bil_w,
                    shared_panel.days,
                    RebalanceCandidateSpec(name="ctrl_monthly", mode="monthly"),
                    start_idx=h_start,
                    end_idx=h_end,
                )
                dummy_sim = simulate_portfolio(
                    shared_panel,
                    bil_w,
                    h_adopts,
                    start_idx=h_start,
                    end_idx=h_end,
                    friction=spec.friction,
                    cost_multiplier=1.0,
                    execution_delay_sessions=spec.friction.execution_delays[0],
                )
                holdout_benchmarks = run_benchmark_controls(
                    shared_panel,
                    spec,
                    dummy_sim,
                    rf_h,
                    oos_start=h_start,
                    oos_end=h_end,
                )
        wf = run_walk_forward(shared_panel, spec)
        sim = wf["primary_sim"]
        rf = wf["rf_oos"]
        excess_series[spec.experiment_id] = sim.daily_returns - rf
        if dates_ref is None:
            dates_ref = sim.dates
            spy_idx = shared_panel.symbol_index["SPY"]
            oos_start = wf["oos_start_idx"]
            oos_end = wf["oos_end_idx"]
            spy_r = np.nan_to_num(shared_panel.daily_returns[oos_start : oos_end + 1, spy_idx], nan=0.0)
            spy_excess = spy_r - rf

    if spy_excess is not None:
        excess_series["SPY_excess"] = spy_excess

    keys = list(excess_series.keys())
    matrix: dict[str, dict[str, float]] = {}
    for k1 in keys:
        matrix[k1] = {}
        x = excess_series[k1]
        for k2 in keys:
            y = excess_series[k2]
            n = min(len(x), len(y))
            if n < 10 or np.std(x[:n]) < 1e-12 or np.std(y[:n]) < 1e-12:
                corr = 0.0
            else:
                corr = float(np.corrcoef(x[:n], y[:n])[0, 1])
            matrix[k1][k2] = round(corr, 4)
    return matrix, holdout_benchmarks


def _row_from_summary(summary: dict[str, Any]) -> dict[str, Any]:
    wf = summary["walk_forward"]
    pm = wf["primary_metrics"]
    fm = wf["fixed_control_metrics"]
    zm = wf.get("zero_cash_sweep_ablation") or {}
    holdout = (wf.get("holdout") or {}).get("metrics") or {}
    sens = wf.get("sensitivity") or {}
    s_15x = sens.get("1.5x_delay1") or {}
    s_20x = sens.get("2x_delay1") or {}
    s_d2 = sens.get("1x_delay2") or {}
    ws = summary.get("winner_stress", {}).get("cases", {})
    w1 = (ws.get("withhold_top_1") or {}).get("metrics") or {}
    w3 = (ws.get("withhold_top_3") or {}).get("metrics") or {}
    weakest_oos = next(
        (r for r in summary.get("weakest_etf", {}).get("records", []) if r.get("era") == "oos"),
        {},
    )
    return {
        "experiment_id": summary["experiment_id"],
        "title": summary["title"],
        "gate_passed": bool(summary["gate_evaluation"]["passed"]),
        "promotion_stage": summary["promotion_stage"],
        "oos_start": wf["oos_start"],
        "oos_end": wf["oos_end"],
        "oos_excess_sharpe": pm["excess_sharpe"],
        "oos_raw_sharpe": pm["raw_sharpe_zero_rf"],
        "oos_cagr": pm["cagr"],
        "oos_rf_cagr": pm["rf_cagr"],
        "oos_excess_cagr": pm["excess_cagr"],
        "oos_max_dd": pm["max_drawdown"],
        "oos_calmar": pm["calmar"],
        "oos_turnover": pm["annual_one_way_turnover"],
        "oos_avg_cash_sweep_weight": pm.get("avg_sweep_weight", 0.0),
        "fixed_excess_sharpe": fm["excess_sharpe"],
        "fixed_cagr": fm["cagr"],
        "dynamic_vs_fixed_sharpe_delta": pm["excess_sharpe"] - fm["excess_sharpe"],
        "zero_cash_excess_sharpe": zm.get("excess_sharpe", 0.0),
        "zero_cash_cagr": zm.get("cagr", 0.0),
        "bil_sweep_cagr_pickup": pm["cagr"] - zm.get("cagr", pm["cagr"]),
        "stress_15x_excess_sharpe": s_15x.get("excess_sharpe", 0.0),
        "stress_20x_excess_sharpe": s_20x.get("excess_sharpe", 0.0),
        "stress_delay2_excess_sharpe": s_d2.get("excess_sharpe", 0.0),
        "withhold_top1_excess_sharpe": w1.get("excess_sharpe", 0.0),
        "withhold_top3_excess_sharpe": w3.get("excess_sharpe", 0.0),
        "holdout_start": (wf.get("holdout") or {}).get("start", ""),
        "holdout_end": (wf.get("holdout") or {}).get("end", ""),
        "holdout_frozen_cell": (wf.get("holdout") or {}).get("frozen_cell", ""),
        "holdout_excess_sharpe": holdout.get("excess_sharpe", 0.0),
        "holdout_cagr": holdout.get("cagr", 0.0),
        "holdout_excess_cagr": holdout.get("excess_cagr", 0.0),
        "holdout_max_dd": holdout.get("max_drawdown", 0.0),
        "weakest_oos_symbol": weakest_oos.get("symbol", ""),
        "weakest_oos_contrib": weakest_oos.get("cumulative_net_contribution", 0.0),
    }


def _render_tournament_markdown(
    summaries: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    corr_matrix: dict[str, dict[str, float]],
    holdout_benchmarks: dict[str, Any],
    onboarding: list[dict[str, Any]],
) -> str:
    ref = summaries[0]
    wf0 = ref["walk_forward"]
    benchmarks = ref["benchmark_controls"]
    holdout0 = wf0.get("holdout") or {}

    lines = [
        "# Phase 3 Unlevered Long-Only ETF Alpha Discovery Tournament",
        "",
        f"- **Audited Batch**: `{ref['governed_batch']}` (`{ref['governed_root']}`)",
        "- **Universe**: Full supported 52-ETF audited pool (100% long-only, unlevered, non-leveraged USD ETFs, `$150,000` tiered-ADV friction, integer shares)",
        f"- **Expanding Walk-Forward OOS Window**: `{wf0['oos_start']}` to `{wf0['oos_end']}` ({wf0['primary_metrics']['sessions']} sessions, 21-session purge gap)",
        f"- **Untouched Holdout Window**: `{holdout0.get('start', 'n/a')}` to `{holdout0.get('end', 'n/a')}` (frozen final-fold selection, never used for training selection)",
        "",
        "## 1. Stitched Expanding OOS Leaderboard vs Matched Net Controls",
        "",
        "| Sleeve / Benchmark | Gate | OOS Excess Sharpe | OOS Raw Sharpe | OOS CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr | Avg BIL Sweep | Dynamic vs Fixed ΔSharpe | BIL Sweep CAGR Pickup |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        lines.append(
            f"| `{r['experiment_id']}` | {'PASS' if r['gate_passed'] else 'FAIL'} | "
            f"{format_num(r['oos_excess_sharpe'])} | {format_num(r['oos_raw_sharpe'])} | "
            f"{format_pct(r['oos_cagr'])} | {format_pct(r['oos_rf_cagr'])} | {format_pct(r['oos_excess_cagr'])} | "
            f"{format_pct(r['oos_max_dd'])} | {format_num(r['oos_turnover'], 2)}x | "
            f"{format_pct(r['oos_avg_cash_sweep_weight'])} | {format_num(r['dynamic_vs_fixed_sharpe_delta'])} | "
            f"{format_pct(r['bil_sweep_cagr_pickup'])} |"
        )
    for label, entry in benchmarks.items():
        bm = entry["metrics"]
        lines.append(
            f"| Control: `{label}` | ref | {format_num(bm['excess_sharpe'])} | {format_num(bm['raw_sharpe_zero_rf'])} | "
            f"{format_pct(bm['cagr'])} | {format_pct(bm['rf_cagr'])} | {format_pct(bm['excess_cagr'])} | "
            f"{format_pct(bm['max_drawdown'])} | {format_num(bm['annual_one_way_turnover'], 2)}x | "
            f"{format_pct(bm.get('avg_sweep_weight', 0.0))} | — | — |"
        )

    lines.extend(
        [
            "",
            "> **Empirical Legacy Incumbent Context (`FR25` / Seven-Group Baseline)**: Per frozen `docs/research-state.md` (Dec 3, 2026),",
            "> the legacy 2023–Nov 2026 monthly baseline earned `6.12%` CAGR / `1.162` zero-RF Sharpe / `4.72%` max DD (with ~`5.0%` BIL RF during 2023–2025, implying ~`1.1%` excess CAGR and ~`0.2–0.3` excess Sharpe) while legacy selected-linear earned `4.47%` CAGR (below BIL). Treat `FR25` strictly as empirical incumbent context alongside `BIL`, `SPY`, `60/40`, and `52-ETF Equal-Weight`.",
            "",
            "## 2. Untouched Holdout (`2025-06-02` to `2026-12-07`), Friction Stress & Winner Withholding",
            "",
            "| Sleeve | Holdout Cell | Holdout Excess Sharpe | Holdout CAGR | Holdout Excess CAGR | Holdout Max DD | 1.5x Cost Sharpe | 2.0x Cost Sharpe | +2d Delay Sharpe | Ex-Top1 Sharpe | Ex-Top3 Sharpe |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| `{r['experiment_id']}` | `{r['holdout_frozen_cell']}` | "
            f"{format_num(r['holdout_excess_sharpe'])} | {format_pct(r['holdout_cagr'])} | "
            f"{format_pct(r['holdout_excess_cagr'])} | {format_pct(r['holdout_max_dd'])} | "
            f"{format_num(r['stress_15x_excess_sharpe'])} | {format_num(r['stress_20x_excess_sharpe'])} | "
            f"{format_num(r['stress_delay2_excess_sharpe'])} | {format_num(r['withhold_top1_excess_sharpe'])} | "
            f"{format_num(r['withhold_top3_excess_sharpe'])} |"
        )
    for label, entry in holdout_benchmarks.items():
        bm = entry["metrics"]
        lines.append(
            f"| Control: `{label}` | `monthly_ref` | "
            f"{format_num(bm['excess_sharpe'])} | {format_pct(bm['cagr'])} | "
            f"{format_pct(bm['excess_cagr'])} | {format_pct(bm['max_drawdown'])} | "
            "— | — | — | — | — |"
        )

    lines.extend(["", "## 3. Chronological Era Stability (Net Excess Sharpe / Net CAGR / Max DD)", ""])
    era_keys = list(wf0["era_metrics"].keys())
    header = "| Sleeve | " + " | ".join(era_keys) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in era_keys) + " |"
    lines.extend([header, sep])
    for s in summaries:
        em = s["walk_forward"]["era_metrics"]
        cells = []
        for ek in era_keys:
            m = em.get(ek, {})
            cells.append(
                f"Sh {format_num(m.get('excess_sharpe', 0.0), 2)} / {format_pct(m.get('cagr', 0.0))} / DD {format_pct(m.get('max_drawdown', 0.0))}"
            )
        lines.append(f"| `{s['experiment_id']}` | " + " | ".join(cells) + " |")

    lines.extend(["", "## 4. Pairwise Stitched OOS Daily Excess-Return Correlations (Orthogonality Check)", ""])
    ckeys = list(corr_matrix.keys())
    lines.append("| Series | " + " | ".join(f"`{k}`" for k in ckeys) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in ckeys) + " |")
    for k1 in ckeys:
        lines.append(f"| `{k1}` | " + " | ".join(f"{corr_matrix[k1][k2]:.3f}" for k2 in ckeys) + " |")

    lines.extend(
        [
            "",
            "## 5. Mandatory Weakest Risky ETF Inspection (Lowest Cumulative Net Contribution, Cash/BIL Excluded)",
            "",
            "| Sleeve | Era | Weakest ETF | Net Contribution | Invested Sleeve Return | Chart |",
            "| --- | --- | :---: | ---: | ---: | --- |",
        ]
    )
    for s in summaries:
        exp_id = s["experiment_id"]
        for rec in s.get("weakest_etf", {}).get("records", []):
            lines.append(
                f"| `{exp_id}` | `{rec['era']}` | `{rec['symbol']}` | "
                f"{rec['cumulative_net_contribution']*100:+.2f} pp | "
                f"{rec['invested_sleeve_return']*100:+.2f}% | "
                f"`{exp_id}/{rec['chart_file']}` |"
            )

    lines.extend(
        [
            "",
            "## 6. Next-Cycle Unlevered Orthogonal ETF Onboarding Checklist (Audited Recorder Queue)",
            "",
            "| Symbol | Category | Fee (bps) | Inception | Why Orthogonal | Audited Onboarding Action |",
            "| :---: | --- | ---: | :---: | --- | --- |",
        ]
    )
    for item in onboarding:
        lines.append(
            f"| `{item['symbol']}` | {item['category']} | {item['approx_er_bps']} | {item['inception']} | "
            f"{item['why_orthogonal']} | {item['onboarding_step']} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3 unlevered ETF alpha discovery tournament.")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=REPO_ROOT / "var/experiments/phase3",
        help="Disposable bulky artifact root (gitignored).",
    )
    parser.add_argument(
        "--ledger-db",
        type=Path,
        default=REPO_ROOT / "var/experiments/phase3_ledger.sqlite3",
        help="SQLite experiment ledger path.",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=REPO_ROOT / "research/phase3-alpha-discovery-20261209-v1",
        help="Compact committed research report directory.",
    )
    args = parser.parse_args(argv)

    args.output_root.mkdir(parents=True, exist_ok=True)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    runtime_spec_dir = args.output_root / "_resolved_specs"
    ledger = ExperimentLedger.from_sqlite(args.ledger_db)

    resolved_specs = [_prepare_runtime_spec(p, runtime_spec_dir, REPO_ROOT) for p in PHASE3_SPECS]
    summaries: list[dict[str, Any]] = []
    for spec_path in resolved_specs:
        print(f"[Phase 3] Running {spec_path.name} ...", flush=True)
        summary = run_experiment(
            spec_path,
            output_root=args.output_root,
            ledger=ledger,
            repo_root=REPO_ROOT,
            auto_promote_wf=True,
        )
        summaries.append(summary)
        _copy_compact_sleeve_artifacts(summary, args.report_dir)
        pm = summary["walk_forward"]["primary_metrics"]
        hm = (summary["walk_forward"].get("holdout") or {}).get("metrics") or {}
        print(
            f"  -> {summary['experiment_id']}: gate={'PASS' if summary['gate_evaluation']['passed'] else 'FAIL'} "
            f"| OOS ExSh={pm['excess_sharpe']:.3f}, CAGR={pm['cagr']*100:.2f}%, MaxDD={pm['max_drawdown']*100:.2f}% "
            f"| Holdout ExSh={hm.get('excess_sharpe', 0.0):.3f}, CAGR={hm.get('cagr', 0.0)*100:.2f}%",
            flush=True,
        )

    rows = [_row_from_summary(s) for s in summaries]
    rows.sort(key=lambda r: (r["gate_passed"], r["oos_excess_sharpe"]), reverse=True)
    corr_matrix, holdout_benchmarks = _compute_sleeve_correlations_and_holdout_benchmarks(
        resolved_specs, REPO_ROOT
    )
    onboarding = orthogonal_etf_onboarding_candidates()

    leaderboard_payload = {
        "schema_version": 1,
        "governed_batch": summaries[0]["governed_batch"],
        "governed_root": summaries[0]["governed_root"],
        "rows": rows,
        "correlations": corr_matrix,
        "benchmarks": summaries[0]["benchmark_controls"],
        "holdout_benchmarks": holdout_benchmarks,
        "orthogonal_etf_onboarding_candidates": onboarding,
    }
    (args.report_dir / "leaderboard.json").write_text(
        json.dumps(leaderboard_payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    with (args.report_dir / "leaderboard.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    report_md = _render_tournament_markdown(summaries, rows, corr_matrix, holdout_benchmarks, onboarding)
    (args.report_dir / "report.md").write_text(report_md, encoding="utf-8")
    print(f"[Phase 3] Compact report written to {args.report_dir / 'report.md'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
