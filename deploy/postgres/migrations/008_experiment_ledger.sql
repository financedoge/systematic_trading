-- Immutable research experiment runs and compare-and-swap strategy promotion state machine (P4.2).
CREATE TABLE ops.experiment_runs (
    run_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    spec_sha256 TEXT NOT NULL,
    governed_batch TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    oos_excess_sharpe DOUBLE PRECISION,
    oos_cagr DOUBLE PRECISION,
    oos_max_drawdown DOUBLE PRECISION,
    wf_passed BOOLEAN NOT NULL,
    artifact_dir TEXT NOT NULL,
    payload JSONB NOT NULL
);

CREATE TRIGGER experiment_runs_immutable
BEFORE UPDATE OR DELETE OR TRUNCATE ON ops.experiment_runs
FOR EACH STATEMENT EXECUTE FUNCTION ops.reject_lean_evidence_mutation();

CREATE TABLE ops.strategy_promotion_state (
    experiment_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    revision INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload JSONB NOT NULL
);

CREATE TABLE ops.strategy_promotion_events (
    experiment_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    actor TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    payload JSONB NOT NULL,
    PRIMARY KEY (experiment_id, revision),
    UNIQUE (experiment_id, event_id)
);

CREATE TRIGGER strategy_promotion_events_immutable
BEFORE UPDATE OR DELETE OR TRUNCATE ON ops.strategy_promotion_events
FOR EACH STATEMENT EXECUTE FUNCTION ops.reject_lean_evidence_mutation();

GRANT USAGE ON SCHEMA ops TO st_app;
GRANT SELECT, INSERT ON ops.experiment_runs TO st_app;
GRANT SELECT, INSERT, UPDATE ON ops.strategy_promotion_state TO st_app;
GRANT SELECT, INSERT ON ops.strategy_promotion_events TO st_app;
