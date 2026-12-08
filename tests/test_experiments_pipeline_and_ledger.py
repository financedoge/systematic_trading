from __future__ import annotations

from datetime import date, timedelta
import gzip
import hashlib
import json
import math
from pathlib import Path
import sqlite3

import pytest

from scripts import run_experiment as cli
from systematic_trading.experiments.ledger import (
    ExperimentLedger,
    PromotionStage,
)
from systematic_trading.experiments.runner import run_experiment
from systematic_trading.live.trading_calendar import is_us_trading_day


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _build_synthetic_governed_root(root: Path, n_days: int = 1100) -> tuple[Path, str, str, str]:
    """Create a SHA-256 verified GovernedInputs directory strictly inside tmp_path."""
    gov_dir = root / "governed_batch"
    (gov_dir / "audits").mkdir(parents=True, exist_ok=True)
    (gov_dir / "bars").mkdir(parents=True, exist_ok=True)

    days: list[str] = []
    cur = date(2019, 1, 2)
    while len(days) < n_days:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    # Distinct synthetic return regimes across 6 symbols + BIL T-bill yield.
    profiles = {
        "SPY": (0.00045, 0.00025),
        "IEF": (0.00012, 0.00018),
        "GLD": (0.00030, 0.00022),
        "TLT": (-0.00015, 0.00035),
        "DBC": (0.00015, 0.00040),
        "BIL": (0.00016, 0.0),
    }

    manifest: dict[str, str] = {}
    for sym_idx, (sym, (drift, amp)) in enumerate(profiles.items()):
        audit_rel = f"audits/{sym}.json"
        audit_path = gov_dir / audit_rel
        audit_path.write_text(
            json.dumps({"symbol": sym, "status": "audited_with_limitations"}),
            encoding="utf-8",
        )
        manifest[audit_rel] = _sha256_file(audit_path)

        bar_rel = f"bars/{sym}.jsonl.gz"
        bar_path = gov_dir / bar_rel
        price = 100.0 + sym_idx * 5.0
        with gzip.open(bar_path, "wt", encoding="utf-8") as handle:
            for t, day_str in enumerate(days):
                cyc = amp * math.sin((t / 35.0) + sym_idx)
                ret = drift + cyc
                open_px = price
                close_px = max(1.0, price * (1.0 + ret))
                high_px = max(open_px, close_px) * 1.002
                low_px = min(open_px, close_px) * 0.998
                vol = 2_000_000.0 if sym != "DBC" else 800_000.0
                row = {
                    "trade_date": day_str,
                    "adjusted_open": round(open_px, 6),
                    "adjusted_high": round(high_px, 6),
                    "adjusted_low": round(low_px, 6),
                    "adjusted_close": round(close_px, 6),
                    "raw_open": round(open_px, 6),
                    "raw_high": round(high_px, 6),
                    "raw_low": round(low_px, 6),
                    "raw_close": round(close_px, 6),
                    "raw_volume": vol,
                }
                handle.write(json.dumps(row) + "\n")
                price = close_px
        manifest[bar_rel] = _sha256_file(bar_path)

    manifest_path = gov_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    batch = _sha256_file(manifest_path)
    return gov_dir, batch, days[0], days[-1]


def _write_test_spec(tmp_path: Path, gov_dir: Path, batch: str, start_s: str, end_s: str) -> Path:
    spec_path = tmp_path / "test_exp.toml"
    holdout_d = (date.fromisoformat(end_s) - timedelta(days=90)).isoformat()
    spec_path.write_text(
        f"""
schema_version = 1
experiment_id = "synth_tsmom_wf_v1"
title = "Synthetic Walk-Forward Auto-Research Test"
hypothesis = "Vol-scaled TSMOM with BIL cash sweep produces verifiable OOS artifacts."

[mandate]
long_only = true
max_gross_exposure = 1.0
max_single_risky_weight = 0.40
allow_leveraged_etfs = false
base_currency = "USD"

[data]
governed_root = {json.dumps(str(gov_dir))}
governed_batch = {json.dumps(batch)}
start_date = {start_s}
end_date = {end_s}
universe_symbols = ["SPY", "IEF", "GLD", "TLT", "DBC", "BIL"]
allow_subset_universe = true
subset_rationale = "Synthetic 6-ETF fixture for unit integration test"
min_adjusted_history_sessions = 120
min_raw_activity_sessions = 30
min_median_dollar_volume_63d = 100000.0
min_daily_dollar_volume_63d = 50000.0

[cash_sweep]
enabled = true
sweep_symbol = "BIL"
fallback_sweep_symbol = "SGOV"
cash_reserve = 0.01
include_zero_cash_ablation = true

[walk_forward]
mode = "expanding"
warmup_sessions = 260
min_train_sessions = 250
test_sessions = 126
rolling_train_sessions = 500
purge_sessions = 15
holdout_start = {holdout_d}

[walk_forward.guardrails]
min_excess_sharpe = -1.0
min_excess_cagr = -0.5
max_drawdown = 0.50

[friction]
mode = "tiered_adv"
account_capital_usd = 100000.0
integer_shares = true
cost_multipliers = [1.0, 1.5]
execution_delays = [1, 2]

[[signal_candidates]]
name = "tsmom_core"
family = "vol_scaled_tsmom_v1"
[signal_candidates.params]
lookbacks = [42, 84, 126]
skip_sessions = 3
top_k = 3
target_asset_vol = 0.14

[[rebalance_candidates]]
name = "monthly_ctrl"
mode = "monthly"
drift_threshold = 0.15
min_sessions_between_trades = 5

[[rebalance_candidates]]
name = "dyn_l1"
mode = "l1_drift"
drift_threshold = 0.10
min_sessions_between_trades = 5
""",
        encoding="utf-8",
    )
    return spec_path


def test_end_to_end_pipeline_generates_required_artifacts_and_cli_works(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gov_dir, batch, start_s, end_s = _build_synthetic_governed_root(tmp_path)
    spec_path = _write_test_spec(tmp_path, gov_dir, batch, start_s, end_s)

    ledger_db = tmp_path / "ledger.sqlite3"
    ledger = ExperimentLedger.from_sqlite(ledger_db)
    summary = run_experiment(spec_path, output_root=tmp_path / "out", ledger=ledger)

    art = Path(summary["artifact_dir"])
    assert (art / "spec.json").exists()
    assert (art / "summary.json").exists()
    assert (art / "walk_forward.json").exists()
    assert (art / "winner_stress.json").exists()
    assert (art / "report.md").exists()
    assert (art / "lean_usd_payload.json").exists()
    assert (art / "weakest_summary.json").exists()
    assert (art / "weakest_oos.png").stat().st_size > 1000
    assert (art / "weakest_oos.json").exists()
    assert (art / "weakest_oos.csv").exists()

    # Walk-forward purge window respected on every fold.
    folds = summary["walk_forward"]["folds"]
    assert len(folds) >= 2
    for f in folds:
        assert f["train_end"] < f["test_start"]

    # Dynamic vs fixed, zero-cash ablation, benchmark controls, and weakest-ETF checks exist.
    assert "fixed_control_metrics" in summary["walk_forward"]
    assert summary["walk_forward"]["zero_cash_sweep_ablation"] is not None
    assert {"bil_cash", "spy_buy_hold", "sixty_forty_spy_ief", "equal_weight_pool"} <= set(
        summary["benchmark_controls"]
    )
    weakest_recs = summary["weakest_etf"]["records"]
    assert weakest_recs
    assert all(rec["symbol"] != "BIL" for rec in weakest_recs)

    # CLI commands validate-spec & list work cleanly on synthetic SQLite ledger.
    assert cli.main(["validate-spec", str(spec_path)]) == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["valid"] is True

    assert cli.main(["--ledger-sqlite", str(ledger_db), "list", "--experiment-id", "synth_tsmom_wf_v1"]) == 0
    list_out = json.loads(capsys.readouterr().out)
    assert len(list_out["runs"]) == 1


def test_ledger_promotion_state_machine_and_immutability_guards(tmp_path: Path) -> None:
    ledger_db = tmp_path / "promo_ledger.sqlite3"
    ledger = ExperimentLedger.from_sqlite(ledger_db)

    summary = {
        "run_id": "run-001",
        "experiment_id": "exp_promo_test",
        "spec_sha256": "a" * 64,
        "governed_batch": "b" * 64,
        "artifact_dir": str(tmp_path / "artifacts"),
        "walk_forward": {"primary_metrics": {"excess_sharpe": 0.9, "cagr": 0.11, "max_drawdown": 0.08}},
        "gate_evaluation": {"passed": True, "checks": {}},
    }
    state = ledger.record_run(summary)
    assert state["stage"] == PromotionStage.CANDIDATE.value
    assert state["revision"] == 1

    # Cannot skip stages (candidate -> paper_funded blocked).
    with pytest.raises(ValueError, match="Disallowed promotion transition"):
        ledger.promote(
            "exp_promo_test",
            PromotionStage.PAPER_FUNDED,
            expected_revision=1,
            actor="tester",
            event_id="skip-1",
            evidence={"shadow_sessions": 20, "risk_limits": {"max_capital_usd": 50000, "max_drawdown_pct": 10}, "operator_approval": "ok"},
        )

    # Step 1: candidate -> wf_pass.
    s2 = ledger.promote(
        "exp_promo_test",
        PromotionStage.WF_PASS,
        expected_revision=1,
        actor="runner",
        event_id="ev-wf",
        evidence={"gate_evaluation": {"passed": True}},
    )
    assert s2["stage"] == PromotionStage.WF_PASS.value

    # Step 2: lean_verified blocked without parity_passed=True.
    with pytest.raises(ValueError, match="lean_verified"):
        ledger.promote(
            "exp_promo_test",
            PromotionStage.LEAN_VERIFIED,
            expected_revision=2,
            actor="lean",
            event_id="ev-lean-bad",
            evidence={"lean_receipt": {"status": "failed"}, "lean_parity_passed": False},
        )
    s3 = ledger.promote(
        "exp_promo_test",
        PromotionStage.LEAN_VERIFIED,
        expected_revision=2,
        actor="lean",
        event_id="ev-lean-ok",
        evidence={"lean_receipt": {"status": "succeeded"}, "lean_parity_passed": True},
    )
    assert s3["stage"] == PromotionStage.LEAN_VERIFIED.value

    # Step 3: lean_verified -> paper_shadow (live_authority=False enforced).
    s4 = ledger.promote(
        "exp_promo_test",
        PromotionStage.PAPER_SHADOW,
        expected_revision=3,
        actor="operator",
        event_id="ev-shadow",
        evidence={"live_authority": False},
    )
    assert s4["stage"] == PromotionStage.PAPER_SHADOW.value

    # Step 4: paper_funded blocked without operator_approval and >=10 shadow sessions.
    with pytest.raises(ValueError, match="operator_approval"):
        ledger.promote(
            "exp_promo_test",
            PromotionStage.PAPER_FUNDED,
            expected_revision=4,
            actor="operator",
            event_id="ev-pf-bad",
            evidence={"shadow_sessions": 12, "risk_limits": {"max_capital_usd": 25000, "max_drawdown_pct": 12}},
        )
    s5 = ledger.promote(
        "exp_promo_test",
        PromotionStage.PAPER_FUNDED,
        expected_revision=4,
        actor="operator",
        event_id="ev-pf-ok",
        evidence={
            "shadow_sessions": 12,
            "risk_limits": {"max_capital_usd": 25000, "max_drawdown_pct": 12},
            "operator_approval": "approved-defeng-2026-12-08",
        },
    )
    assert s5["stage"] == PromotionStage.PAPER_FUNDED.value

    # Step 5: live_ready requires reconciliation_clean, rollback_plan, >=20 paper_sessions & keeps live_execution_enabled=False.
    s6 = ledger.promote(
        "exp_promo_test",
        PromotionStage.LIVE_READY,
        expected_revision=5,
        actor="operator",
        event_id="ev-live",
        evidence={
            "paper_sessions": 25,
            "reconciliation_clean": True,
            "risk_limits": {"max_capital_usd": 25000, "max_drawdown_pct": 12},
            "rollback_plan": "Flatten to BIL and pause operator auto-rebalance.",
            "operator_approval": "approved-defeng-live-ready",
        },
    )
    assert s6["stage"] == PromotionStage.LIVE_READY.value
    assert s6["live_execution_enabled"] is False

    # Stale revision fails CAS.
    with pytest.raises(ValueError, match="revision mismatch"):
        ledger.promote(
            "exp_promo_test",
            PromotionStage.RETIRED,
            expected_revision=5,
            actor="operator",
            event_id="ev-stale",
            evidence={"reason": "retire"},
        )

    # SQLite immutability triggers prevent deleting/updating runs or promotion events.
    with sqlite3.connect(ledger_db) as conn:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM experiment_runs")
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            conn.execute("UPDATE strategy_promotion_events SET actor = 'tamper'")
