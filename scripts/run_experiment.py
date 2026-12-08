"""CLI for validating, executing, listing, and promoting declarative strategy experiments."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from systematic_trading.config import AppSettings  # noqa: E402
from systematic_trading.experiments.ledger import ExperimentLedger  # noqa: E402
from systematic_trading.experiments.runner import run_experiment  # noqa: E402
from systematic_trading.experiments.spec import load_experiment_spec  # noqa: E402


def _build_ledger(args: argparse.Namespace) -> ExperimentLedger:
    if args.backend == "postgres":
        return ExperimentLedger.from_postgres(AppSettings())
    return ExperimentLedger.from_sqlite(Path(args.ledger_sqlite))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("sqlite", "postgres"), default="sqlite")
    parser.add_argument(
        "--ledger-sqlite",
        type=Path,
        default=ROOT / "var" / "experiments" / "ledger.sqlite3",
        help="SQLite ledger path when --backend sqlite.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate-spec", help="Validate a declarative experiment TOML/JSON file.")
    p_val.add_argument("spec_path", type=Path)

    p_run = sub.add_parser("run", help="Run a declarative walk-forward experiment on governed data.")
    p_run.add_argument("spec_path", type=Path)
    p_run.add_argument("--output-root", type=Path, default=ROOT / "var" / "experiments")
    p_run.add_argument("--no-ledger", action="store_true")
    p_run.add_argument("--no-auto-wf-promote", action="store_true")

    p_list = sub.add_parser("list", help="List recorded runs from the experiment ledger.")
    p_list.add_argument("--experiment-id", default=None)

    p_prom = sub.add_parser("promote", help="Advance or retire an experiment in the gated promotion state machine.")
    p_prom.add_argument("experiment_id")
    p_prom.add_argument("to_stage")
    p_prom.add_argument("--expected-revision", type=int, required=True)
    p_prom.add_argument("--actor", required=True)
    p_prom.add_argument("--event-id", required=True)
    p_prom.add_argument("--evidence-json", default="{}")

    args = parser.parse_args(argv)
    if args.command == "validate-spec":
        spec, spec_sha = load_experiment_spec(args.spec_path)
        print(json.dumps({"valid": True, "experiment_id": spec.experiment_id, "spec_sha256": spec_sha}, indent=2))
        return 0

    if args.command == "run":
        ledger = None if args.no_ledger else _build_ledger(args)
        summary = run_experiment(
            args.spec_path,
            output_root=args.output_root,
            ledger=ledger,
            settings=AppSettings(),
            repo_root=ROOT,
            auto_promote_wf=not args.no_auto_wf_promote,
        )
        print(
            json.dumps(
                {
                    "run_id": summary["run_id"],
                    "experiment_id": summary["experiment_id"],
                    "governed_batch": summary["governed_batch"],
                    "oos_excess_sharpe": summary["walk_forward"]["primary_metrics"]["excess_sharpe"],
                    "oos_cagr": summary["walk_forward"]["primary_metrics"]["cagr"],
                    "oos_max_drawdown": summary["walk_forward"]["primary_metrics"]["max_drawdown"],
                    "gate_passed": summary["gate_evaluation"]["passed"],
                    "promotion_stage": summary["promotion_stage"],
                    "artifact_dir": summary["artifact_dir"],
                },
                indent=2,
            )
        )
        return 0

    ledger = _build_ledger(args)
    if args.command == "list":
        print(json.dumps({"runs": ledger.list_runs(experiment_id=args.experiment_id)}, indent=2, default=str))
        return 0

    if args.command == "promote":
        state = ledger.promote(
            args.experiment_id,
            args.to_stage,
            expected_revision=args.expected_revision,
            actor=args.actor,
            event_id=args.event_id,
            evidence=json.loads(args.evidence_json),
        )
        print(json.dumps(state, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
