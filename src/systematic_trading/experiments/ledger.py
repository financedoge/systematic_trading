"""Append-only experiment ledger and gated strategy promotion state machine (P4.2)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from systematic_trading.config import AppSettings
from systematic_trading.experiments.spec import ExperimentSpec
from systematic_trading.market_data.analytics_store import digest, encode


class PromotionStage(StrEnum):
    CANDIDATE = "candidate"
    WF_PASS = "wf_pass"
    LEAN_VERIFIED = "lean_verified"
    PAPER_SHADOW = "paper_shadow"
    PAPER_FUNDED = "paper_funded"
    LIVE_READY = "live_ready"
    REJECTED = "rejected"
    RETIRED = "retired"


ALLOWED_TRANSITIONS: dict[PromotionStage, frozenset[PromotionStage]] = {
    PromotionStage.CANDIDATE: frozenset({PromotionStage.WF_PASS, PromotionStage.REJECTED, PromotionStage.RETIRED}),
    PromotionStage.WF_PASS: frozenset({PromotionStage.LEAN_VERIFIED, PromotionStage.REJECTED, PromotionStage.RETIRED}),
    PromotionStage.LEAN_VERIFIED: frozenset({PromotionStage.PAPER_SHADOW, PromotionStage.REJECTED, PromotionStage.RETIRED}),
    PromotionStage.PAPER_SHADOW: frozenset({PromotionStage.PAPER_FUNDED, PromotionStage.REJECTED, PromotionStage.RETIRED}),
    PromotionStage.PAPER_FUNDED: frozenset({PromotionStage.LIVE_READY, PromotionStage.REJECTED, PromotionStage.RETIRED}),
    PromotionStage.LIVE_READY: frozenset({PromotionStage.RETIRED}),
    PromotionStage.REJECTED: frozenset({PromotionStage.RETIRED}),
    PromotionStage.RETIRED: frozenset(),
}

SQLITE_LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiment_runs (
    run_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    spec_sha256 TEXT NOT NULL,
    governed_batch TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    oos_excess_sharpe REAL,
    oos_cagr REAL,
    oos_max_drawdown REAL,
    wf_passed INTEGER NOT NULL,
    artifact_dir TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS experiment_runs_no_update BEFORE UPDATE ON experiment_runs
BEGIN SELECT RAISE(ABORT, 'Experiment runs are append-only'); END;
CREATE TRIGGER IF NOT EXISTS experiment_runs_no_delete BEFORE DELETE ON experiment_runs
BEGIN SELECT RAISE(ABORT, 'Experiment runs are append-only'); END;

CREATE TABLE IF NOT EXISTS strategy_promotion_state (
    experiment_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    revision INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS strategy_promotion_events (
    experiment_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (experiment_id, revision),
    UNIQUE (experiment_id, event_id)
);
CREATE TRIGGER IF NOT EXISTS strategy_promotion_events_no_update BEFORE UPDATE ON strategy_promotion_events
BEGIN SELECT RAISE(ABORT, 'Promotion events are immutable'); END;
CREATE TRIGGER IF NOT EXISTS strategy_promotion_events_no_delete BEFORE DELETE ON strategy_promotion_events
BEGIN SELECT RAISE(ABORT, 'Promotion events are immutable'); END;
"""


def evaluate_walk_forward_gate(run_summary: dict[str, Any], spec: ExperimentSpec) -> dict[str, Any]:
    """Evaluate objective multi-cycle OOS and robustness pass/fail gates."""
    primary = run_summary["walk_forward"]["primary_metrics"]
    sensitivity = run_summary["walk_forward"]["sensitivity"]
    withholding = run_summary.get("winner_stress", {}).get("cases", {})
    weakest = run_summary.get("weakest_etf", {}).get("records", [])

    guard = spec.walk_forward.guardrails
    checks: dict[str, dict[str, Any]] = {}

    checks["governed_batch_verified"] = {
        "passed": bool(run_summary.get("governed_batch")),
        "actual": run_summary.get("governed_batch"),
    }
    checks["weakest_etf_inspected"] = {
        "passed": len(weakest) > 0,
        "actual": len(weakest),
    }
    checks["dynamic_vs_fixed_evaluated"] = {
        "passed": bool(run_summary["walk_forward"].get("fixed_control_metrics")),
        "actual": run_summary["walk_forward"].get("fixed_control_name"),
    }
    checks["oos_excess_sharpe"] = {
        "passed": float(primary["excess_sharpe"]) > float(guard.min_excess_sharpe),
        "actual": float(primary["excess_sharpe"]),
        "threshold": f"> {guard.min_excess_sharpe}",
    }
    checks["oos_excess_cagr_positive"] = {
        "passed": float(primary["excess_cagr"]) > 0.0,
        "actual": float(primary["excess_cagr"]),
        "threshold": "> 0.0 (beats BIL net)",
    }
    checks["oos_max_drawdown"] = {
        "passed": float(primary["max_drawdown"]) <= float(guard.max_drawdown),
        "actual": float(primary["max_drawdown"]),
        "threshold": f"<= {guard.max_drawdown}",
    }

    stress_key = "1.5x_delay2"
    if stress_key in sensitivity:
        stress = sensitivity[stress_key]
        checks["cost_1_5x_delay2_robust"] = {
            "passed": float(stress["cagr"]) > 0.0 and float(stress["excess_sharpe"]) > -0.15,
            "actual_cagr": float(stress["cagr"]),
            "actual_excess_sharpe": float(stress["excess_sharpe"]),
        }
    else:
        checks["cost_1_5x_delay2_robust"] = {"passed": True, "skipped": "scenario_not_configured"}

    if "withhold_top_1" in withholding:
        w1 = withholding["withhold_top_1"]["metrics"]
        checks["winner_withholding_top1"] = {
            "passed": float(w1["excess_sharpe"]) > -0.15,
            "actual_excess_sharpe": float(w1["excess_sharpe"]),
        }
    else:
        checks["winner_withholding_top1"] = {"passed": True, "skipped": "no_risky_winners"}

    passed = all(bool(item["passed"]) for item in checks.values())
    return {"passed": passed, "checks": checks}


def _validate_stage_evidence(
    target_stage: PromotionStage,
    run_row: dict[str, Any],
    evidence: dict[str, Any],
) -> None:
    if target_stage in {PromotionStage.REJECTED, PromotionStage.RETIRED}:
        if not str(evidence.get("reason", "")).strip():
            raise ValueError(f"Transition to {target_stage.value} requires a non-empty evidence['reason'].")
        return

    if target_stage == PromotionStage.WF_PASS:
        run_payload = json.loads(run_row["payload"]) if isinstance(run_row["payload"], str) else run_row["payload"]
        gate = evidence.get("gate_evaluation") or run_payload.get("gate_evaluation") or {}
        if not bool(run_row["wf_passed"]) or not bool(gate.get("passed")):
            raise ValueError("Cannot promote to wf_pass: walk-forward gate_evaluation did not pass.")
        return

    if target_stage == PromotionStage.LEAN_VERIFIED:
        receipt = evidence.get("lean_receipt") or {}
        if receipt.get("status") != "succeeded" or evidence.get("lean_parity_passed") is not True:
            raise ValueError("Cannot promote to lean_verified without succeeded LEAN receipt and lean_parity_passed=True.")
        return

    if target_stage == PromotionStage.PAPER_SHADOW:
        if evidence.get("live_authority", False) is not False:
            raise ValueError("paper_shadow must explicitly keep live_authority=False.")
        return

    if target_stage == PromotionStage.PAPER_FUNDED:
        if int(evidence.get("shadow_sessions", 0)) < 10:
            raise ValueError("Cannot promote to paper_funded with fewer than 10 shadow_sessions.")
        limits = evidence.get("risk_limits") or {}
        if float(limits.get("max_capital_usd", 0.0)) <= 0.0 or float(limits.get("max_drawdown_pct", 0.0)) <= 0.0:
            raise ValueError("paper_funded requires positive risk_limits (max_capital_usd, max_drawdown_pct).")
        if not str(evidence.get("operator_approval", "")).strip():
            raise ValueError("paper_funded requires explicit non-empty operator_approval.")
        return

    if target_stage == PromotionStage.LIVE_READY:
        if int(evidence.get("paper_sessions", 0)) < 20:
            raise ValueError("Cannot promote to live_ready with fewer than 20 paper_sessions.")
        if evidence.get("reconciliation_clean") is not True:
            raise ValueError("live_ready requires reconciliation_clean=True.")
        limits = evidence.get("risk_limits") or {}
        if float(limits.get("max_capital_usd", 0.0)) <= 0.0 or float(limits.get("max_drawdown_pct", 0.0)) <= 0.0:
            raise ValueError("live_ready requires positive risk_limits.")
        if not str(evidence.get("rollback_plan", "")).strip():
            raise ValueError("live_ready requires non-empty rollback_plan.")
        if not str(evidence.get("operator_approval", "")).strip():
            raise ValueError("live_ready requires explicit non-empty operator_approval.")


class ExperimentLedger:
    """Dual SQLite / PostgreSQL ledger for immutable experiment runs and gated promotion."""

    def __init__(self, *, backend: str, sqlite_path: Path | None = None, settings: AppSettings | None = None) -> None:
        if backend not in {"sqlite", "postgres"}:
            raise ValueError(f"Unsupported ledger backend: {backend!r}")
        self.backend = backend
        self.sqlite_path = Path(sqlite_path) if sqlite_path is not None else None
        self.settings = settings
        if backend == "sqlite":
            if self.sqlite_path is None:
                raise ValueError("sqlite_path is required when backend='sqlite'.")
            self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.executescript(SQLITE_LEDGER_SCHEMA)

    @classmethod
    def from_sqlite(cls, path: Path) -> "ExperimentLedger":
        return cls(backend="sqlite", sqlite_path=path)

    @classmethod
    def from_postgres(cls, settings: AppSettings) -> "ExperimentLedger":
        return cls(backend="postgres", settings=settings)

    @classmethod
    def from_settings(cls, settings: AppSettings) -> "ExperimentLedger":
        if settings.transactional_store_backend == "postgres":
            return cls.from_postgres(settings)
        return cls.from_sqlite(settings.data_dir / "experiments" / "ledger.db")

    def _sql(self, statement: str) -> str:
        if self.backend == "sqlite":
            return statement
        translated = statement
        for tbl in ("experiment_runs", "strategy_promotion_state", "strategy_promotion_events"):
            translated = translated.replace(f" {tbl}", f" ops.{tbl}")
        return translated.replace("?", "%s")

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self.backend == "sqlite":
            conn = sqlite3.connect(self.sqlite_path)
            conn.row_factory = sqlite3.Row
            try:
                with conn:
                    yield conn
            finally:
                conn.close()
        else:
            import psycopg
            from psycopg.rows import dict_row

            assert self.settings is not None
            pwd = self.settings.postgres_app_password or self.settings.app_postgre_db_password
            kwargs: dict[str, Any] = {
                "host": self.settings.postgres_host,
                "port": self.settings.postgres_port,
                "dbname": self.settings.postgres_database,
                "user": self.settings.postgres_app_user,
                "sslmode": self.settings.postgres_sslmode,
                "application_name": f"{self.settings.app_name}-experiments",
                "options": "-c timezone=UTC",
                "row_factory": dict_row,
            }
            if pwd:
                kwargs["password"] = pwd
            with psycopg.connect(**kwargs) as conn:
                with conn.transaction():
                    yield conn

    def _encode_json(self, value: Any) -> str:
        return json.dumps(value, sort_keys=True)

    def record_run(self, summary: dict[str, Any]) -> dict[str, Any]:
        """Persist an immutable experiment run and initialize candidate stage if new."""
        run_id = str(summary["run_id"])
        experiment_id = str(summary["experiment_id"])
        spec_sha = str(summary["spec_sha256"])
        batch = str(summary["governed_batch"])
        primary = summary["walk_forward"]["primary_metrics"]
        gate = summary["gate_evaluation"]
        now_iso = datetime.now(UTC).isoformat()
        payload_json = self._encode_json(summary)

        with self._connect() as conn:
            if self.backend == "postgres":
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (experiment_id,))
            existing_run = conn.execute(
                self._sql("SELECT run_id FROM experiment_runs WHERE run_id = ?"),
                (run_id,),
            ).fetchone()
            if existing_run is not None:
                raise ValueError(f"Immutable experiment run already exists: {run_id}")

            conn.execute(
                self._sql(
                    "INSERT INTO experiment_runs "
                    "(run_id, experiment_id, spec_sha256, governed_batch, recorded_at, "
                    "oos_excess_sharpe, oos_cagr, oos_max_drawdown, wf_passed, artifact_dir, payload) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                ),
                (
                    run_id,
                    experiment_id,
                    spec_sha,
                    batch,
                    now_iso,
                    float(primary["excess_sharpe"]),
                    float(primary["cagr"]),
                    float(primary["max_drawdown"]),
                    bool(gate["passed"]) if self.backend == "postgres" else int(bool(gate["passed"])),
                    str(summary["artifact_dir"]),
                    payload_json,
                ),
            )

            state_row = conn.execute(
                self._sql("SELECT stage, revision, run_id, payload FROM strategy_promotion_state WHERE experiment_id = ?"),
                (experiment_id,),
            ).fetchone()
            if state_row is None:
                state_payload = {
                    "experiment_id": experiment_id,
                    "stage": PromotionStage.CANDIDATE.value,
                    "revision": 1,
                    "run_id": run_id,
                    "live_execution_enabled": False,
                }
                event_payload = {
                    "run_id": run_id,
                    "spec_sha256": spec_sha,
                    "governed_batch": batch,
                    "state": state_payload,
                    "request_hash": digest(encode(state_payload)),
                }
                conn.execute(
                    self._sql(
                        "INSERT INTO strategy_promotion_state "
                        "(experiment_id, stage, revision, run_id, updated_at, payload) "
                        "VALUES (?, ?, ?, ?, ?, ?)"
                    ),
                    (
                        experiment_id,
                        PromotionStage.CANDIDATE.value,
                        1,
                        run_id,
                        now_iso,
                        self._encode_json(state_payload),
                    ),
                )
                conn.execute(
                    self._sql(
                        "INSERT INTO strategy_promotion_events "
                        "(experiment_id, revision, event_id, from_stage, to_stage, actor, recorded_at, payload) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                    ),
                    (
                        experiment_id,
                        1,
                        f"init:{run_id}",
                        None,
                        PromotionStage.CANDIDATE.value,
                        "experiment_runner",
                        now_iso,
                        self._encode_json(event_payload),
                    ),
                )
                return state_payload

            parsed = state_row["payload"]
            return json.loads(parsed) if isinstance(parsed, str) else parsed

    def get_state(self, experiment_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                self._sql("SELECT payload FROM strategy_promotion_state WHERE experiment_id = ?"),
                (experiment_id,),
            ).fetchone()
        if row is None:
            return None
        parsed = row["payload"]
        return json.loads(parsed) if isinstance(parsed, str) else parsed

    def list_states(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                self._sql("SELECT payload FROM strategy_promotion_state ORDER BY updated_at DESC")
            ).fetchall()
        out = []
        for row in rows:
            parsed = row["payload"]
            out.append(json.loads(parsed) if isinstance(parsed, str) else parsed)
        return out

    def list_runs(self, *, experiment_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if experiment_id:
                rows = conn.execute(
                    self._sql(
                        "SELECT run_id, experiment_id, spec_sha256, governed_batch, recorded_at, "
                        "oos_excess_sharpe, oos_cagr, oos_max_drawdown, wf_passed, artifact_dir "
                        "FROM experiment_runs WHERE experiment_id = ? ORDER BY recorded_at DESC"
                    ),
                    (experiment_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    self._sql(
                        "SELECT run_id, experiment_id, spec_sha256, governed_batch, recorded_at, "
                        "oos_excess_sharpe, oos_cagr, oos_max_drawdown, wf_passed, artifact_dir "
                        "FROM experiment_runs ORDER BY recorded_at DESC"
                    )
                ).fetchall()
        return [dict(r) for r in rows]

    def promotion_events(self, experiment_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                self._sql(
                    "SELECT revision, event_id, from_stage, to_stage, actor, recorded_at, payload "
                    "FROM strategy_promotion_events WHERE experiment_id = ? ORDER BY revision"
                ),
                (experiment_id,),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            if isinstance(item["payload"], str):
                item["payload"] = json.loads(item["payload"])
            out.append(item)
        return out

    def promote(
        self,
        experiment_id: str,
        to_stage: PromotionStage | str,
        *,
        expected_revision: int,
        actor: str,
        event_id: str,
        evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compare-and-swap stage transition with strict gate and evidence enforcement."""
        target = PromotionStage(to_stage)
        evidence_map = dict(evidence or {})
        request_hash = digest(
            encode(
                {
                    "experiment_id": experiment_id,
                    "to_stage": target.value,
                    "actor": actor,
                    "evidence": evidence_map,
                }
            )
        )
        now_iso = datetime.now(UTC).isoformat()

        with self._connect() as conn:
            if self.backend == "postgres":
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (experiment_id,))

            prev_event = conn.execute(
                self._sql(
                    "SELECT payload FROM strategy_promotion_events WHERE experiment_id = ? AND event_id = ?"
                ),
                (experiment_id, event_id),
            ).fetchone()
            if prev_event is not None:
                prev_payload = (
                    json.loads(prev_event["payload"])
                    if isinstance(prev_event["payload"], str)
                    else prev_event["payload"]
                )
                if prev_payload.get("request_hash") != request_hash:
                    raise ValueError("Idempotency event_id already used for a different promotion payload.")
                return prev_payload["state"]

            state_row = conn.execute(
                self._sql(
                    "SELECT stage, revision, run_id FROM strategy_promotion_state WHERE experiment_id = ?"
                ),
                (experiment_id,),
            ).fetchone()
            if state_row is None:
                raise ValueError(f"Unknown experiment_id in promotion ledger: {experiment_id}")

            cur_revision = int(state_row["revision"])
            if cur_revision != expected_revision:
                raise ValueError(
                    f"Promotion revision mismatch for {experiment_id}: expected {expected_revision}, actual {cur_revision}."
                )

            cur_stage = PromotionStage(state_row["stage"])
            if target not in ALLOWED_TRANSITIONS[cur_stage]:
                raise ValueError(
                    f"Disallowed promotion transition for {experiment_id}: {cur_stage.value} -> {target.value}."
                )

            run_row = conn.execute(
                self._sql("SELECT run_id, wf_passed, payload FROM experiment_runs WHERE run_id = ?"),
                (state_row["run_id"],),
            ).fetchone()
            if run_row is None:
                raise ValueError(f"Missing experiment run record {state_row['run_id']} for {experiment_id}")

            _validate_stage_evidence(target, dict(run_row), evidence_map)

            next_rev = cur_revision + 1
            next_state = {
                "experiment_id": experiment_id,
                "stage": target.value,
                "revision": next_rev,
                "run_id": state_row["run_id"],
                "live_execution_enabled": False,
                "updated_by": actor,
                "updated_at": now_iso,
            }
            if "risk_limits" in evidence_map:
                next_state["risk_limits"] = evidence_map["risk_limits"]

            event_payload = {
                "request_hash": request_hash,
                "evidence": evidence_map,
                "state": next_state,
            }
            conn.execute(
                self._sql(
                    "UPDATE strategy_promotion_state "
                    "SET stage = ?, revision = ?, updated_at = ?, payload = ? "
                    "WHERE experiment_id = ?"
                ),
                (target.value, next_rev, now_iso, self._encode_json(next_state), experiment_id),
            )
            conn.execute(
                self._sql(
                    "INSERT INTO strategy_promotion_events "
                    "(experiment_id, revision, event_id, from_stage, to_stage, actor, recorded_at, payload) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                ),
                (
                    experiment_id,
                    next_rev,
                    event_id,
                    cur_stage.value,
                    target.value,
                    actor,
                    now_iso,
                    self._encode_json(event_payload),
                ),
            )
            return next_state
