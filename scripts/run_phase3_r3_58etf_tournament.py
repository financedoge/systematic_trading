"""Phase 3 Round 3: 58-ETF Core-Satellite + Unlevered Managed Futures tournament runner.

Executes all four declarative Round 3 specs across SUPPORTED_58_ETF_POOL on the
newly onboarded audited batch (`CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, `USMV` +
52 core ETFs), records runs in an isolated SQLite ledger under `var/experiments/`,
and writes compact reproducible findings + weakest-risky-ETF PNG charts to
`research/phase3-r3-58etf-core-mf-20261212-v1/`.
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

from systematic_trading.experiments.data import load_governed_panel  # noqa: E402
from systematic_trading.experiments.diagnostics import run_benchmark_controls  # noqa: E402
from systematic_trading.experiments.ledger import ExperimentLedger  # noqa: E402
from systematic_trading.experiments.metrics import (  # noqa: E402
    compute_window_metric_summary,
    format_num,
    format_pct,
    risk_free_slice,
)
from systematic_trading.experiments.rebalance import select_adoption_schedule  # noqa: E402
from systematic_trading.experiments.runner import run_experiment  # noqa: E402
from systematic_trading.experiments.simulator import simulate_portfolio  # noqa: E402
from systematic_trading.experiments.spec import (  # noqa: E402
    RebalanceCandidateSpec,
    SUPPORTED_58_ETF_POOL,
    load_experiment_spec,
)
from systematic_trading.experiments.walk_forward import (  # noqa: E402
    generate_walk_forward_folds,
    run_walk_forward,
)
from systematic_trading.research.governed_inputs import GovernedInputs  # noqa: E402

ROUND3_SPECS: tuple[Path, ...] = (
    REPO_ROOT / "config/experiments/phase3_r3_core_satellite_mf_v1.toml",
    REPO_ROOT / "config/experiments/phase3_r3_canary_mf_v1.toml",
    REPO_ROOT / "config/experiments/phase3_r3_all_weather_mf_v1.toml",
    REPO_ROOT / "config/experiments/phase3_r3_core_mf_ensemble_v1.toml",
)

MF_ERA_START = "2020-06-01"


def _resolve_58etf_batch(repo_root: Path) -> tuple[str, str]:
    gov_dir = repo_root / "var/governance"
    candidates = sorted(
        (p for p in gov_dir.iterdir() if p.is_dir() and (p / "manifest.json").exists()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    required = set(SUPPORTED_58_ETF_POOL)
    for cand in candidates:
        batch_hash = hashlib.sha256((cand / "manifest.json").read_bytes()).hexdigest()
        gi = GovernedInputs(cand, batch_hash)
        try:
            catalog = json.loads(gi.checked("catalog.json").read_text(encoding="utf-8"))
        except Exception:
            continue
        present = {r["symbol"] for r in catalog if r.get("rows", 0) > 0}
        if required <= present:
            return str(cand.relative_to(repo_root)).replace("\\", "/"), batch_hash
    raise FileNotFoundError(f"No audited catalog batch under {gov_dir} covers all 58 ETFs.")


def _prepare_runtime_spec(spec_path: Path, runtime_dir: Path, repo_root: Path) -> Path:
    spec, _ = load_experiment_spec(spec_path)
    root_path = Path(spec.data.governed_root or "")
    resolved_root = root_path if root_path.is_absolute() else (repo_root / root_path)
    if spec.data.governed_root and spec.data.governed_batch and (resolved_root / "manifest.json").exists():
        return spec_path
    live_root, live_batch = _resolve_58etf_batch(repo_root)
    lines = []
    for line in spec_path.read_text(encoding="utf-8").splitlines():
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
    for fname in ("summary.json", "winner_stress.json", "report.md", "weakest_summary.json"):
        src = src_dir / fname
        if src.exists():
            shutil.copy2(src, dst_dir / fname)
    for rec in summary.get("weakest_etf", {}).get("records", []):
        rel = rec.get("chart_file")
        if rel and (src_dir / rel).exists():
            shutil.copy2(src_dir / rel, dst_dir / rel)


def _compute_mf_era_and_correlations(
    spec_paths: list[Path],
    repo_root: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, float]], dict[str, Any]]:
    """Compute MF-active era metrics (2020-06..2025-05), reused holdout controls, and correlations."""
    shared_panel = None
    oos_excess: dict[str, np.ndarray] = {}
    mf_era_metrics: dict[str, dict[str, float]] = {}
    mf_era_controls: dict[str, dict[str, float]] = {}
    reused_holdout_controls: dict[str, Any] = {}
    mf_bounds: tuple[int, int] | None = None
    oos_start = 0
    oos_end = 0

    for path in spec_paths:
        spec, _ = load_experiment_spec(path)
        if shared_panel is None:
            shared_panel = load_governed_panel(spec.data, spec.cash_sweep, repo_root=repo_root)
            _, holdout_range = generate_walk_forward_folds(shared_panel.days, spec.walk_forward)
            if holdout_range is not None:
                h_start, h_end = holdout_range
                rf_h = risk_free_slice(shared_panel, sweep_symbol="BIL", start_idx=h_start, end_idx=h_end)
                dummy_w = np.zeros((len(shared_panel.days), len(shared_panel.symbols)), dtype=np.float64)
                dummy_w[:, shared_panel.symbol_index["BIL"]] = 1.0 - spec.cash_sweep.cash_reserve
                h_adopts, _ = select_adoption_schedule(
                    dummy_w,
                    shared_panel.days,
                    RebalanceCandidateSpec(name="ctrl_monthly", mode="monthly"),
                    start_idx=h_start,
                    end_idx=h_end,
                )
                dummy_sim = simulate_portfolio(
                    shared_panel,
                    dummy_w,
                    h_adopts,
                    start_idx=h_start,
                    end_idx=h_end,
                    friction=spec.friction,
                )
                reused_holdout_controls = run_benchmark_controls(
                    shared_panel, spec, dummy_sim, rf_h, oos_start=h_start, oos_end=h_end
                )

        wf = run_walk_forward(shared_panel, spec)
        sim = wf["primary_sim"]
        rf = wf["rf_oos"]
        oos_start = wf["oos_start_idx"]
        oos_end = wf["oos_end_idx"]
        oos_excess[spec.experiment_id] = sim.daily_returns - rf

        if mf_bounds is None:
            mf_indices = [
                idx
                for idx in range(oos_start, oos_end + 1)
                if shared_panel.days[idx] >= MF_ERA_START
            ]
            mf_bounds = (mf_indices[0], mf_indices[-1])
            rf_mf = risk_free_slice(shared_panel, sweep_symbol="BIL", start_idx=mf_bounds[0], end_idx=mf_bounds[1])
            ctrl_dummy_w = np.zeros((len(shared_panel.days), len(shared_panel.symbols)), dtype=np.float64)
            ctrl_dummy_w[:, shared_panel.symbol_index["BIL"]] = 1.0 - spec.cash_sweep.cash_reserve
            m_adopts, _ = select_adoption_schedule(
                ctrl_dummy_w,
                shared_panel.days,
                RebalanceCandidateSpec(name="ctrl_monthly", mode="monthly"),
                start_idx=mf_bounds[0],
                end_idx=mf_bounds[1],
            )
            m_sim = simulate_portfolio(
                shared_panel,
                ctrl_dummy_w,
                m_adopts,
                start_idx=mf_bounds[0],
                end_idx=mf_bounds[1],
                friction=spec.friction,
            )
            mf_ctrls = run_benchmark_controls(
                shared_panel, spec, m_sim, rf_mf, oos_start=mf_bounds[0], oos_end=mf_bounds[1]
            )
            mf_era_controls = {lbl: val["metrics"] for lbl, val in mf_ctrls.items()}

        rel_s = mf_bounds[0] - oos_start
        rel_e = mf_bounds[1] - oos_start
        mf_era_metrics[spec.experiment_id] = {
            "start": shared_panel.days[mf_bounds[0]],
            "end": shared_panel.days[mf_bounds[1]],
            **compute_window_metric_summary(
                sim.daily_returns[rel_s : rel_e + 1],
                rf[rel_s : rel_e + 1],
            ),
        }

    assert shared_panel is not None
    spy_idx = shared_panel.symbol_index["SPY"]
    rf_oos_full = risk_free_slice(shared_panel, sweep_symbol="BIL", start_idx=oos_start, end_idx=oos_end)
    oos_excess["SPY_excess"] = (
        np.nan_to_num(shared_panel.daily_returns[oos_start : oos_end + 1, spy_idx], nan=0.0) - rf_oos_full
    )
    if mf_bounds is not None and "DBMF" in shared_panel.symbol_index:
        dbmf_idx = shared_panel.symbol_index["DBMF"]
        rf_mf = risk_free_slice(shared_panel, sweep_symbol="BIL", start_idx=mf_bounds[0], end_idx=mf_bounds[1])
        dbmf_ex = np.nan_to_num(shared_panel.daily_returns[mf_bounds[0] : mf_bounds[1] + 1, dbmf_idx], nan=0.0) - rf_mf
        rel_s = mf_bounds[0] - oos_start
        rel_e = mf_bounds[1] - oos_start
        # Store MF-era DBMF excess correlation per series separately in payload.
        dbmf_corr = {
            k: round(float(np.corrcoef(v[rel_s : rel_e + 1], dbmf_ex)[0, 1]), 4)
            for k, v in oos_excess.items()
            if len(v) >= rel_e + 1
        }
    else:
        dbmf_corr = {}

    keys = list(oos_excess.keys())
    matrix: dict[str, dict[str, float]] = {}
    for k1 in keys:
        matrix[k1] = {}
        x = oos_excess[k1]
        for k2 in keys:
            y = oos_excess[k2]
            n = min(len(x), len(y))
            corr = 0.0 if (n < 10 or np.std(x[:n]) < 1e-12 or np.std(y[:n]) < 1e-12) else float(np.corrcoef(x[:n], y[:n])[0, 1])
            matrix[k1][k2] = round(corr, 4)

    return mf_era_metrics, mf_era_controls, matrix, {"reused_holdout_controls": reused_holdout_controls, "dbmf_2020_2025_corr": dbmf_corr}


def _row_from_summary(summary: dict[str, Any]) -> dict[str, Any]:
    wf = summary["walk_forward"]
    pm = wf["primary_metrics"]
    fm = wf["fixed_control_metrics"]
    zm = wf.get("zero_cash_sweep_ablation") or {}
    later = (wf.get("holdout") or {}).get("metrics") or {}
    sens = wf.get("sensitivity") or {}
    ws = summary.get("winner_stress", {}).get("cases", {})
    w1 = (ws.get("withhold_top_1") or {}).get("metrics") or {}
    w3 = (ws.get("withhold_top_3") or {}).get("metrics") or {}
    weakest_oos = next((r for r in summary.get("weakest_etf", {}).get("records", []) if r.get("era") == "oos"), {})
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
        "oos_avg_sweep_weight": pm.get("avg_sweep_weight", 0.0),
        "dynamic_vs_fixed_sharpe_delta": pm["excess_sharpe"] - fm["excess_sharpe"],
        "bil_sweep_cagr_pickup": pm["cagr"] - zm.get("cagr", pm["cagr"]),
        "stress_15x_excess_sharpe": (sens.get("1.5x_delay1") or {}).get("excess_sharpe", 0.0),
        "stress_20x_excess_sharpe": (sens.get("2x_delay1") or {}).get("excess_sharpe", 0.0),
        "stress_delay2_excess_sharpe": (sens.get("1x_delay2") or {}).get("excess_sharpe", 0.0),
        "withhold_top1_excess_sharpe": w1.get("excess_sharpe", 0.0),
        "withhold_top3_excess_sharpe": w3.get("excess_sharpe", 0.0),
        "later_eval_frozen_cell": (wf.get("holdout") or {}).get("frozen_cell", ""),
        "later_eval_excess_sharpe": later.get("excess_sharpe", 0.0),
        "later_eval_cagr": later.get("cagr", 0.0),
        "later_eval_excess_cagr": later.get("excess_cagr", 0.0),
        "later_eval_max_dd": later.get("max_drawdown", 0.0),
        "weakest_oos_symbol": weakest_oos.get("symbol", ""),
        "weakest_oos_contrib": weakest_oos.get("cumulative_net_contribution", 0.0),
    }


def _render_markdown(
    summaries: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    mf_era_metrics: dict[str, dict[str, float]],
    mf_era_controls: dict[str, dict[str, float]],
    corr_matrix: dict[str, dict[str, float]],
    extra: dict[str, Any],
) -> str:
    ref = summaries[0]
    wf0 = ref["walk_forward"]
    benchmarks = ref["benchmark_controls"]
    later0 = wf0.get("holdout") or {}
    reused_controls = extra.get("reused_holdout_controls") or {}
    dbmf_corr = extra.get("dbmf_2020_2025_corr") or {}

    lines = [
        "# Phase 3 Round 3: 58-ETF Core-Satellite + Unlevered Managed Futures Tournament",
        "",
        f"- **Audited Batch**: `{ref['governed_batch']}` (`{ref['governed_root']}`)",
        "- **Universe**: Full supported **58-ETF** audited pool (`SUPPORTED_52_ETF_POOL` + `CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, `USMV`; 100% long-only unlevered USD ETFs, `$150,000` tiered-ADV friction, integer shares)",
        f"- **Expanding Walk-Forward OOS Window**: `{wf0['oos_start']}` to `{wf0['oos_end']}` ({wf0['primary_metrics']['sessions']} sessions, 21-session purge gap)",
        f"- **Later Evaluation Context (Reused 2025-2026 Window)**: `{later0.get('start', 'n/a')}` to `{later0.get('end', 'n/a')}` — explicitly disclosed as reused development history (already inspected in Phase 3 Rounds 1-2), not a fresh holdout",
        "",
        "## 1. Stitched Expanding OOS Leaderboard (2013-02-14 to 2025-05-30) vs Controls",
        "",
        "| Sleeve / Benchmark | Gate (<=25% DD) | OOS Excess Sharpe | OOS Raw Sharpe | OOS CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr | Avg BIL Sweep | Dynamic vs Fixed ΔSh | BIL Pickup |",
        "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        lines.append(
            f"| `{r['experiment_id']}` | {'PASS' if r['gate_passed'] else 'FAIL'} | "
            f"{format_num(r['oos_excess_sharpe'])} | {format_num(r['oos_raw_sharpe'])} | "
            f"{format_pct(r['oos_cagr'])} | {format_pct(r['oos_rf_cagr'])} | {format_pct(r['oos_excess_cagr'])} | "
            f"{format_pct(r['oos_max_dd'])} | {format_num(r['oos_turnover'], 2)}x | "
            f"{format_pct(r['oos_avg_sweep_weight'])} | {format_num(r['dynamic_vs_fixed_sharpe_delta'])} | "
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
            "> **Empirical Baselines for Context**: Phase 3 Round 2 best `phase3_canary_dual_momentum_v1` achieved `0.508` OOS Excess Sharpe / `6.93%` CAGR / `26.51%` Max DD (FAIL on DD gate); legacy `FR25` 2023-Nov 2026 baseline earned `6.12%` CAGR (`1.162` zero-RF Sharpe, ~`1.1%` over ~5% `BIL` RF).",
            "",
            "## 2. Managed-Futures-Active Era (2020-06-01 to 2025-05-30) — Direct DBMF/KMLM/CTA/SGOV Impact",
            "",
            "| Sleeve / Control | Excess Sharpe | Raw Sharpe | Net CAGR | Excess CAGR | Max DD | Corr vs DBMF Excess |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for r in rows:
        exp_id = r["experiment_id"]
        m = mf_era_metrics[exp_id]
        lines.append(
            f"| `{exp_id}` | {format_num(m['excess_sharpe'])} | {format_num(m['raw_sharpe_zero_rf'])} | "
            f"{format_pct(m['cagr'])} | {format_pct(m['excess_cagr'])} | {format_pct(m['max_drawdown'])} | "
            f"{dbmf_corr.get(exp_id, 0.0):.3f} |"
        )
    for label, m in mf_era_controls.items():
        c_val = f"{dbmf_corr.get('SPY_excess', 0.0):.3f}" if label == "spy_buy_hold" else "—"
        lines.append(
            f"| Control: `{label}` | {format_num(m['excess_sharpe'])} | {format_num(m['raw_sharpe_zero_rf'])} | "
            f"{format_pct(m['cagr'])} | {format_pct(m['excess_cagr'])} | {format_pct(m['max_drawdown'])} | {c_val} |"
        )

    lines.extend(
        [
            "",
            "## 3. Later Evaluation (Reused 2025-06-02 to 2026-12-07), Friction Stress & Winner Withholding",
            "",
            "| Sleeve | Frozen Cell | Later ExSh | Later CAGR | Later ExCAGR | Later MaxDD | 1.5x Cost ExSh | 2.0x Cost ExSh | +2d Delay ExSh | Ex-Top1 ExSh | Ex-Top3 ExSh |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| `{r['experiment_id']}` | `{r['later_eval_frozen_cell']}` | "
            f"{format_num(r['later_eval_excess_sharpe'])} | {format_pct(r['later_eval_cagr'])} | "
            f"{format_pct(r['later_eval_excess_cagr'])} | {format_pct(r['later_eval_max_dd'])} | "
            f"{format_num(r['stress_15x_excess_sharpe'])} | {format_num(r['stress_20x_excess_sharpe'])} | "
            f"{format_num(r['stress_delay2_excess_sharpe'])} | {format_num(r['withhold_top1_excess_sharpe'])} | "
            f"{format_num(r['withhold_top3_excess_sharpe'])} |"
        )
    for label, entry in reused_controls.items():
        bm = entry["metrics"]
        lines.append(
            f"| Control: `{label}` | `monthly_ref` | {format_num(bm['excess_sharpe'])} | {format_pct(bm['cagr'])} | "
            f"{format_pct(bm['excess_cagr'])} | {format_pct(bm['max_drawdown'])} | — | — | — | — | — |"
        )

    lines.extend(["", "## 4. Chronological Era Stability (Net Excess Sharpe / Net CAGR / Max DD)", ""])
    era_keys = list(wf0["era_metrics"].keys())
    lines.append("| Sleeve | " + " | ".join(era_keys) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in era_keys) + " |")
    for s in summaries:
        em = s["walk_forward"]["era_metrics"]
        cells = [
            f"Sh {format_num(em[ek].get('excess_sharpe', 0.0), 2)} / {format_pct(em[ek].get('cagr', 0.0))} / DD {format_pct(em[ek].get('max_drawdown', 0.0))}"
            for ek in era_keys
        ]
        lines.append(f"| `{s['experiment_id']}` | " + " | ".join(cells) + " |")

    lines.extend(["", "## 5. Pairwise Full-OOS Daily Excess-Return Correlations", ""])
    ckeys = list(corr_matrix.keys())
    lines.append("| Series | " + " | ".join(f"`{k}`" for k in ckeys) + " |")
    lines.append("| --- | " + " | ".join("---:" for _ in ckeys) + " |")
    for k1 in ckeys:
        lines.append(f"| `{k1}` | " + " | ".join(f"{corr_matrix[k1][k2]:.3f}" for k2 in ckeys) + " |")

    lines.extend(
        [
            "",
            "## 6. Mandatory Weakest Risky ETF Inspection (Lowest Cumulative Net Contribution, BIL/SGOV Excluded)",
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
                f"{rec['invested_sleeve_return']*100:+.2f}% | `{exp_id}/{rec['chart_file']}` |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3 Round 3 58-ETF Core-Satellite + Managed Futures tournament.")
    parser.add_argument("--output-root", type=Path, default=REPO_ROOT / "var/experiments/phase3_r3")
    parser.add_argument("--ledger-db", type=Path, default=REPO_ROOT / "var/experiments/phase3_r3_ledger.sqlite3")
    parser.add_argument("--report-dir", type=Path, default=REPO_ROOT / "research/phase3-r3-58etf-core-mf-20261212-v1")
    args = parser.parse_args(argv)

    args.output_root.mkdir(parents=True, exist_ok=True)
    args.report_dir.mkdir(parents=True, exist_ok=True)
    runtime_spec_dir = args.output_root / "_resolved_specs"
    ledger = ExperimentLedger.from_sqlite(args.ledger_db)

    resolved_specs = [_prepare_runtime_spec(p, runtime_spec_dir, REPO_ROOT) for p in ROUND3_SPECS]
    summaries: list[dict[str, Any]] = []
    for spec_path in resolved_specs:
        print(f"[Phase 3 R3] Running {spec_path.name} ...", flush=True)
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
        lm = (summary["walk_forward"].get("holdout") or {}).get("metrics") or {}
        print(
            f"  -> {summary['experiment_id']}: gate={'PASS' if summary['gate_evaluation']['passed'] else 'FAIL'} "
            f"| OOS ExSh={pm['excess_sharpe']:.3f}, CAGR={pm['cagr']*100:.2f}%, MaxDD={pm['max_drawdown']*100:.2f}%, Turn={pm['annual_one_way_turnover']:.2f}x "
            f"| Later ExSh={lm.get('excess_sharpe', 0.0):.3f}, CAGR={lm.get('cagr', 0.0)*100:.2f}%",
            flush=True,
        )

    rows = [_row_from_summary(s) for s in summaries]
    rows.sort(key=lambda r: (r["gate_passed"], r["oos_excess_sharpe"]), reverse=True)
    mf_metrics, mf_controls, corr_matrix, extra = _compute_mf_era_and_correlations(resolved_specs, REPO_ROOT)

    payload = {
        "schema_version": 1,
        "governed_batch": summaries[0]["governed_batch"],
        "governed_root": summaries[0]["governed_root"],
        "rows": rows,
        "mf_era_2020_2025": mf_metrics,
        "mf_era_controls_2020_2025": mf_controls,
        "correlations": corr_matrix,
        "benchmarks": summaries[0]["benchmark_controls"],
        **extra,
    }
    (args.report_dir / "leaderboard.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    with (args.report_dir / "leaderboard.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    report_md = _render_markdown(summaries, rows, mf_metrics, mf_controls, corr_matrix, extra)
    (args.report_dir / "report.md").write_text(report_md, encoding="utf-8")
    print(f"[Phase 3 R3] Compact report written to {args.report_dir / 'report.md'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
