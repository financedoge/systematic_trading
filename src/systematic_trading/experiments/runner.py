"""End-to-end auto-research runner, compact report writer, and LEAN USD bundle export."""
from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from systematic_trading.config import AppSettings
from systematic_trading.experiments.data import GovernedPanel, load_governed_panel
from systematic_trading.experiments.diagnostics import (
    generate_weakest_etf_inspection,
    run_benchmark_controls,
    run_winner_withholding,
)
from systematic_trading.experiments.ledger import (
    ExperimentLedger,
    PromotionStage,
    evaluate_walk_forward_gate,
)
from systematic_trading.experiments.metrics import format_num, format_pct
from systematic_trading.experiments.spec import load_experiment_spec
from systematic_trading.experiments.walk_forward import run_walk_forward


def export_lean_usd_decisions_and_quotes(
    panel: GovernedPanel,
    stitched_weights,
    stitched_adoptions,
    *,
    oos_start: int,
    oos_end: int,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, str]]], list[str]]:
    """Export OOS adoption schedule and adjusted USD quotes for freeze_usd_bundle / native LEAN."""
    sessions = list(panel.days[oos_start : oos_end + 1])
    decisions: dict[str, dict[str, str]] = {}
    for q in stitched_adoptions:
        q_int = int(q)
        if q_int < oos_start or q_int > oos_end:
            continue
        row = stitched_weights[q_int]
        decisions[panel.days[q_int]] = {
            panel.symbols[j]: f"{float(row[j]):.8f}"
            for j in range(len(panel.symbols))
            if float(row[j]) > 1e-9
        }

    traded_syms = {sym for targets in decisions.values() for sym in targets}
    quotes: dict[str, dict[str, dict[str, str]]] = {}
    for sym in sorted(traded_syms):
        j = panel.symbol_index[sym]
        by_day: dict[str, dict[str, str]] = {}
        for t in range(oos_start, oos_end + 1):
            day_str = panel.days[t]
            o_px = float(panel.adj_open[t, j])
            c_px = float(panel.adj_close[t, j])
            by_day[day_str] = {
                "open": f"{o_px:.6f}" if o_px > 0 else "0",
                "close": f"{c_px:.6f}" if c_px > 0 else "0",
                "reference": f"{o_px:.6f}" if o_px > 0 else f"{c_px:.6f}",
            }
        quotes[sym] = by_day
    return decisions, quotes, sessions


def _render_markdown_report(summary: dict[str, Any]) -> str:
    pm = summary["walk_forward"]["primary_metrics"]
    fm = summary["walk_forward"]["fixed_control_metrics"]
    zm = summary["walk_forward"].get("zero_cash_sweep_ablation")
    gate = summary["gate_evaluation"]

    lines = [
        f"# Experiment Report: {summary['title']} (`{summary['experiment_id']}`)",
        "",
        f"- **Run ID**: `{summary['run_id']}`",
        f"- **Spec SHA-256**: `{summary['spec_sha256']}`",
        f"- **Governed Batch**: `{summary['governed_batch']}`",
        f"- **OOS Window**: `{summary['walk_forward']['oos_start']}` to `{summary['walk_forward']['oos_end']}` ({pm['sessions']} sessions)",
        f"- **Walk-Forward Gate**: `{'PASS' if gate['passed'] else 'FAIL'}` | Stage: `{summary['promotion_stage']}`",
        "",
        "## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)",
        "",
        "| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| Stitched OOS Primary | {format_num(pm['excess_sharpe'])} | {format_num(pm['raw_sharpe_zero_rf'])} | "
            f"{format_pct(pm['cagr'])} | {format_pct(pm['rf_cagr'])} | {format_pct(pm['excess_cagr'])} | "
            f"{format_pct(pm['max_drawdown'])} | {format_num(pm['annual_one_way_turnover'], 2)}x |"
        ),
        (
            f"| Matched Fixed-Interval ({summary['walk_forward']['fixed_control_name']}) | "
            f"{format_num(fm['excess_sharpe'])} | {format_num(fm['raw_sharpe_zero_rf'])} | "
            f"{format_pct(fm['cagr'])} | {format_pct(fm['rf_cagr'])} | {format_pct(fm['excess_cagr'])} | "
            f"{format_pct(fm['max_drawdown'])} | {format_num(fm['annual_one_way_turnover'], 2)}x |"
        ),
    ]
    if zm is not None:
        lines.append(
            f"| Zero-Cash-Sweep Ablation (0% idle cash) | {format_num(zm['excess_sharpe'])} | {format_num(zm['raw_sharpe_zero_rf'])} | "
            f"{format_pct(zm['cagr'])} | {format_pct(zm['rf_cagr'])} | {format_pct(zm['excess_cagr'])} | "
            f"{format_pct(zm['max_drawdown'])} | {format_num(zm['annual_one_way_turnover'], 2)}x |"
        )
    for label, entry in summary["benchmark_controls"].items():
        bm = entry["metrics"]
        lines.append(
            f"| Control: `{label}` | {format_num(bm['excess_sharpe'])} | {format_num(bm['raw_sharpe_zero_rf'])} | "
            f"{format_pct(bm['cagr'])} | {format_pct(bm['rf_cagr'])} | {format_pct(bm['excess_cagr'])} | "
            f"{format_pct(bm['max_drawdown'])} | {format_num(bm['annual_one_way_turnover'], 2)}x |"
        )

    lines.extend(["", "## Walk-Forward Gate Checks", ""])
    for name, check in gate["checks"].items():
        lines.append(f"- `{name}`: **{'PASS' if check['passed'] else 'FAIL'}** (`{json.dumps(check)}`)")

    lines.extend(["", "## Weakest Risky ETFs (Mandatory Inspection)", ""])
    for rec in summary["weakest_etf"]["records"]:
        lines.append(
            f"- `{rec['era']}` -> `{rec['symbol']}` | Net contrib: `{rec['cumulative_net_contribution']*100:.2f} pp` | "
            f"Chart: `{rec['chart_file']}`"
        )
    return "\n".join(lines) + "\n"


def _json_safe_walk_forward(wf_result: dict[str, Any]) -> dict[str, Any]:
    skip = {"rf_oos", "stitched_weights", "stitched_adoptions", "primary_sim"}
    return {k: v for k, v in wf_result.items() if k not in skip}


def run_experiment(
    spec_path: Path,
    *,
    output_root: Path,
    ledger: ExperimentLedger | None = None,
    settings: AppSettings | None = None,
    repo_root: Path | None = None,
    auto_promote_wf: bool = True,
) -> dict[str, Any]:
    """Run an end-to-end declarative experiment from audited inputs to report + ledger."""
    spec, spec_sha = load_experiment_spec(spec_path)
    panel = load_governed_panel(spec.data, spec.cash_sweep, settings=settings, repo_root=repo_root)

    run_id = f"{spec.experiment_id}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    artifact_dir = Path(output_root) / spec.experiment_id / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)

    wf_result = run_walk_forward(panel, spec)
    oos_start = wf_result["oos_start_idx"]
    oos_end = wf_result["oos_end_idx"]
    primary_sim = wf_result["primary_sim"]
    rf_oos = wf_result["rf_oos"]

    benchmark_controls = run_benchmark_controls(
        panel,
        spec,
        primary_sim,
        rf_oos,
        oos_start=oos_start,
        oos_end=oos_end,
    )
    winner_stress = run_winner_withholding(
        panel,
        spec,
        wf_result["stitched_weights"],
        wf_result["stitched_adoptions"],
        primary_sim,
        rf_oos,
        oos_start=oos_start,
        oos_end=oos_end,
    )
    sweep_symbols = frozenset(
        s for s in (spec.cash_sweep.sweep_symbol, spec.cash_sweep.fallback_sweep_symbol) if s
    )
    weakest_etf = generate_weakest_etf_inspection(
        panel,
        primary_sim,
        output_dir=artifact_dir,
        policy_name=f"{spec.experiment_id} (stitched OOS primary)",
        eras=wf_result["era_slices"],
        sweep_symbols=sweep_symbols,
    )

    lean_decisions, lean_quotes, lean_sessions = export_lean_usd_decisions_and_quotes(
        panel,
        wf_result["stitched_weights"],
        wf_result["stitched_adoptions"],
        oos_start=oos_start,
        oos_end=oos_end,
    )
    (artifact_dir / "lean_usd_payload.json").write_text(
        json.dumps(
            {"sessions": lean_sessions, "decisions": lean_decisions, "quotes": lean_quotes},
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    summary: dict[str, Any] = {
        "schema_version": 1,
        "run_id": run_id,
        "experiment_id": spec.experiment_id,
        "title": spec.title,
        "hypothesis": spec.hypothesis,
        "spec_sha256": spec_sha,
        "governed_batch": panel.batch,
        "governed_root": panel.root,
        "artifact_dir": str(artifact_dir),
        "walk_forward": _json_safe_walk_forward(wf_result),
        "benchmark_controls": benchmark_controls,
        "winner_stress": winner_stress,
        "weakest_etf": weakest_etf,
        "promotion_stage": PromotionStage.CANDIDATE.value,
    }
    summary["gate_evaluation"] = evaluate_walk_forward_gate(summary, spec)

    if ledger is not None:
        state = ledger.record_run(summary)
        summary["promotion_stage"] = state["stage"]
        if auto_promote_wf and summary["gate_evaluation"]["passed"] and state["stage"] == PromotionStage.CANDIDATE.value:
            promoted = ledger.promote(
                spec.experiment_id,
                PromotionStage.WF_PASS,
                expected_revision=int(state["revision"]),
                actor="experiment_runner",
                event_id=f"wf_pass:{run_id}",
                evidence={"run_id": run_id, "gate_evaluation": summary["gate_evaluation"]},
            )
            summary["promotion_stage"] = promoted["stage"]

    (artifact_dir / "spec.json").write_text(
        json.dumps(spec.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "walk_forward.json").write_text(
        json.dumps(summary["walk_forward"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "winner_stress.json").write_text(
        json.dumps(winner_stress, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "report.md").write_text(_render_markdown_report(summary), encoding="utf-8")
    return summary
