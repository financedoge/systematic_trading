# Project Log

## 2026-12-13 — Fix startup IB Paper Gateway auto-launch & operator dashboard cold-start timeout

Resolved startup failures where IB Paper Gateway was not launched during startup and `start_operator_dashboard.ps1` timed out after 12 seconds under startup backup/worker load:
- **`scripts/start_local_platform.ps1`**: Updated Stage 06 (`Update-IbTwsHealthState`) to check `AppSettings().ib_gateway_auto_reload_enabled` when the initial IB probe fails (unless `-SkipIbGatewayAutoLaunch` is passed), launch `scripts/start_ib_paper_gateway.py --reload`, and re-probe IB API before Stage 07/08. Passed `-SkipIbProbe` to `start_operator_dashboard.ps1` in Stage 08 so the dashboard does not repeat a 12s failing probe.
- **`scripts/start_operator_dashboard.ps1` & `scripts/serve_operator_dashboard.py`**: Raised `/health` wait timeout from `12s` (`TimeoutSec 2`) to `45s` (`-HealthTimeoutSeconds`, `TimeoutSec 5`) to survive cold-start PostgreSQL dump / worker disk contention, resolved real child PID in `Start-AnalyticsWorker` instead of the `.venv` shim PID, guarded timeout cleanup of the child `serve_operator_dashboard.py` PID via `Get-ServiceProcessState` with explicit `$lastHealthError` diagnostics, and added a flushed startup banner before `uvicorn.run(...)`.
- **`tests/test_operator_scripts.py`**: Extended contract checks for the new startup switches and child-PID cleanup helper.
- **Verification**: PowerShell AST parse (`0` errors on both `.ps1` files); `pytest tests/test_operator_scripts.py tests/test_startup_console.py tests/test_ib_paper_gateway.py -v` (**17 passed, 8 skipped**); `ruff check` (**exit 0**); strategy dependency & asset contracts (**exit 0**); `scripts/start_ib_paper_gateway.py --check` (`ready_to_reload: true`).

## 2026-12-13 — Fix `phase3_r3_core_mf_ensemble_v1` allocation zero-volume rejection

Resolved `Unsupported audited observation: ('CPER', '2012-01-09')` when previewing or scheduling an allocation to `phase3_r3_core_mf_ensemble_v1`:
- **Root cause**: `DecisionInputSession.load(..., raw_activity=True)` in `src/systematic_trading/portfolio/decision_inputs.py` unconditionally routed all rows through `candidate_pool.audited_bar()`, which rejects `raw_volume <= 0`. Twelve of the 58 ETFs (`CPER` 329 early post-inception days starting `2011-11-17`/`2012-01-09`, `DBMF`, `KMLM`, `INDA`, `WEAT`, `USMV`, `MCHI`, `IGOV`, `LEMB`, `IBND`, `EMB`, `QUAL`) carry genuine audited `raw_volume=0.0` bars (`zero_volume_observed`), which `core_mf_strategy.py` preserves as `volume >= 0` while enforcing 63-session non-zero dollar-volume gating.
- **Changes**: Added `_audited_bar_allow_zero_volume` and `allow_zero_volume=False` to `DecisionInputSession.load()` (with `(symbol, raw_activity, allow_zero_volume)` cache keying) in `src/systematic_trading/portfolio/decision_inputs.py`, and set `allow_zero_volume=True` for `core_mf_ensemble_58` (when not paired with `audited_etf_activity`) in `src/systematic_trading/live/sota.py`, keeping legacy `candidate_pool.audited_bar` untouched and fail-closed. Added regression test `test_decision_input_session_and_live_rebalance_allow_zero_volume_for_core_mf_58` in `tests/test_core_mf_strategy_integration.py`.
- **Verification**: Unpatched `build_allocated_plan` dry-run against host catalog `924292bb5094` succeeded (`16` orders, `validation_issues: []`); `pytest` across 6 suites (`test_core_mf_strategy_integration.py`, `test_candidate_pool.py`, `test_governed_refresh.py`, `test_strategy_control.py`, `test_live_sota.py`, `test_initial_allocation.py`): **108 passed, 2 skipped in 92.26s**; `ruff check`: **exit 0**; `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only`: **exit 0**.

## 2026-12-13 — Remediate 4 degraded health-check services

Resolved the 4 `degraded` service findings reported on `/health` while preserving all audit, point-in-time, reconciliation, and fail-closed backup invariants:
- **`market_data_recorder`** (`src/systematic_trading/market_data/backfill.py`, `src/systematic_trading/market_data/__init__.py`, `scripts/backfill_clickhouse_daily_bars.py`): Registered retired lineage ticker `HYXU` (`hyxu-euhy-2025`, superseded by `EUHY`, last bar `2026-05-22`) in `RETIRED_SERVING_SYMBOLS` and excluded retired symbols from default `_resolve_symbols(None, client)` daily backfill polling while keeping historical `daily_bars` rows and explicit `--symbols` CLI overrides intact. Eliminates recurring IB error `200: No security definition has been found for the request`.
- **`system_backup`** (`src/systematic_trading/storage/system_backup.py`): Added `PendingSourceMissingError(FileNotFoundError)` with missing-path counts/samples in `publish()`. When `once()` resumes a deferred `pending.json` whose retired governance directory (`research-2026-12-11-ea1d7070e7a8`) was legitimately cleaned up while offline, it unlinks only the stale `pending.json` and immediately runs a fresh `capture()` + `publish()` from live PostgreSQL; missing paths inside a fresh capture still fail closed.
- **`execution_benchmarks`** (`src/systematic_trading/execution/benchmark_archive.py`): Tracked `error_streak` alongside monotonic `attempt_count` in `capture()` so local `IB Gateway handshake cooldown active` deferrals schedule a 60s retry without inflating `attempt_count`, and transitioning from legacy `No execution admission` (`attempt_count=678`) to a new error class resets `error_streak` to `1` (300s backoff instead of 3,600s). Unblocks the 2 May 2026 `USO`/`DBB` windows/sessions cleanly while leaving the 10 pre-window partial May 2026 orders honestly disclosed.
- **`catalog_backfill_coverage`** (`src/systematic_trading/recorders/listed_daily.py`): Added `quarantine_streak` exponential backoff (`6h → 12h → 24h → 48h → 96h → 168h` cap) on identical repeated non-core equity quarantine errors, stopping unnecessary 6h inspection loops and directory churn without weakening `validate_revision()` or `listing_boundary` checks (`market_data_coverage` for all 58 core ETFs remains `58/58 ok`).
- **Verification**: `pytest` across 8 test suites (`test_golden_market_data.py`, `test_system_backup.py`, `test_benchmark_collection.py`, `test_twap_benchmark.py`, `test_listed_daily.py`, `test_market_data_coverage.py`, `test_service_health.py`, `test_governed_refresh.py`): **91 passed in 90.29s**; `ruff check`: **exit 0**; `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only`: **exit 0**.

## 2026-12-13 — Fix Windows `StartIBC.bat` flags, `/TwsSettingsPath`, and early-exit detection

Fixed live auto-reload failure observed against `C:\IBC\scripts\StartIBC.bat` (`Error: Invalid parameter '/LogPath:...'`):
- **`src/systematic_trading/execution/ib_gateway_launcher.py`**: Replaced `/IbcIni:` and `/LogPath:` with IBC 3.x Windows switches (`/Config:` and `/TwsSettingsPath:`), auto-detected `settings_path` (`C:\Jts\ibgateway\1050` when `jts.ini` resides inside the version folder rather than `C:\Jts`), evaluated `dry_run` before cooldown gating, and added immediate `proc.poll()` early-exit failure reporting with `ib_paper_gateway.out.log` tail diagnostics instead of waiting the full 90s timeout.
- **`tests/test_ib_paper_gateway.py` & `tests/test_api.py`**: Added Windows `/Config:`/`/TwsSettingsPath:`, `settings_path`, and early-exit unit tests, and pinned `ib_gateway_auto_reload_enabled=False` in `test_platform_service_actions_catalog_marks_safe_restart_targets` so host `.env` overrides never leak into the default-disabled API test.

## 2026-12-13 — Phase 4: Paper-only IB Gateway `keyring` credential vault, IBC auto-reload & readiness control plane

Implemented Phase 4 paper-only IBKR Gateway automation and control-plane endpoints while keeping live trading disabled and paper-first invariants strictly enforced:
- **OS Keyring Credential Vault**: Added `keyring>=25.0.0` to `pyproject.toml` (`[project.optional-dependencies] ib`) and installed `keyring-25.7.0` into `.venv`. Created `src/systematic_trading/execution/ib_credentials.py` (`PAPER_KEYRING_SERVICE = "systematic-trading-ib-paper"`, masked `credential_status`) and interactive CLI `scripts/manage_ib_paper_credentials.py` (`set`/`status`/`delete` using `getpass` with no CLI `--password` flag).
- **Paper-Only IBC Auto-Launcher & Reload Guard**: Added `AppSettings` flags (`ib_paper_username`, `ib_gateway_auto_reload_enabled=False`, `ib_gateway_path`, `ib_ibc_path="C:/IBC"`, `ib_gateway_reload_cooldown_seconds=300`, `ib_gateway_max_reloads_per_hour=3`, `ib_gateway_startup_timeout_seconds=90`, `ib_gateway_auto_restart_time="23:45"`) in `src/systematic_trading/config.py`, plus `src/systematic_trading/execution/ib_gateway_launcher.py` and `scripts/start_ib_paper_gateway.py`. Enforces `OrderEnvironment.PAPER`, refuses live/unsafe ports (`7496`, `4001`) and non-`DU*` managed accounts, auto-detects Windows (`C:\Jts\ibgateway\1050`) and POSIX/macOS installs, and writes ephemeral `TradingMode=paper` `config.ini` under restricted ACLs that is zero-filled and unlinked on exit.
- **Service & Control-Plane Wiring**: Extended `BrokerHealthMonitor` (`src/systematic_trading/services/broker_monitor.py`) and `app.py` to trigger opt-in auto-reload after 3 consecutive probe failures with Gmail alert notification; updated `scripts/watch_local_platform.ps1` (`-Repair` + `ST_IB_GATEWAY_AUTO_RELOAD_ENABLED`) and `src/systematic_trading/web/platform_actions.py` (`ib_tws_api` conditional restart, `GET /api/v1/broker/gateway-status`, `GET /api/v1/experiments/ledger`, `ExperimentLedger.from_settings`).
- **Operator Readiness & Runbook**: Added `scripts/check_phase4_readiness.py` and `docs/ib-paper-gateway-automation.md` covering Windows laptop/mini-PC and macOS Mac mini setup.
- **Verification**: `tests/test_ib_paper_gateway.py` + 5 control-plane/recovery test suites: **54 passed**; `watch_local_platform.ps1` AST parse: **0 errors**; `ruff check`: **exit 0**; `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only`: **exit 0**. Live `check_phase4_readiness.py --account DU8959779` confirmed IB API OK, reconciliation OK, Postgres migration `008_experiment_ledger.sql` applied, and Gmail alerts configured; operator actions remaining: store password (`manage_ib_paper_credentials.py set`), extract IBC to `C:\IBC`, run `admit_paper_execution_registry.py --account DU8959779` (`14/58` currently admitted), and opt in to `ST_IB_GATEWAY_AUTO_RELOAD_ENABLED=true`.

## 2026-12-13 — Optimize strategy calculations, signal decay, and listed daily price refreshes (#1–#5)

Implemented all five performance optimizations while preserving exact calculation determinism, cryptographic audit hashes, LEAN parity, and pinned dependency/asset contracts:
- **#1 Native Windows LEAN parallelization**: Narrowed `worker_slot` mutex in `src/systematic_trading/lean/windows_worker.py` to ACL mutations (`grant` / `icacls /remove:g`) and extracted `_launch_isolated_process`; scaled native Windows `workers` by CPU & RAM headroom (`max(1, min(jobs, host//2, ram_slots, 6))`, `cpus_per_run = max(2, host // native_workers)`) in `src/systematic_trading/research/compute.py`; parallelized `oracle` and `lean` `isolated_run` inside `src/systematic_trading/lean/native_runner.py` (`engines='parallel'`).
- **#2 `signal-decay` short-circuit & parallel bootstrap**: Added `_input_fingerprint` check against prior `signal-decay/report` provenance in `src/systematic_trading/research/signal_decay_job.py` so unchanged catalog batches skip the 20,000-rep bootstrap immediately, and parallelized `summarise_signal` across `ThreadPoolExecutor`.
- **#3 Cross-family `GovernedInputs` cache, prefetch & verification**: Added thread-safe `RLock`, `fork()`, `prefetch()`, `verify_used_files()`, and digest-keyed row/audit caches to `src/systematic_trading/research/governed_inputs.py`; threaded optional `reader=None` across `tracked_inputs.py`, `usd_monitored.py`, `m1_monitoring.py`, `broadtrend.py`, and `core_mf_strategy.py`; wired `_optional_shared_reader`, signature-safe `_call_with_reader`, and parallel `verify_used_files` in `validate_publication()` inside `src/systematic_trading/research/tracked_runtime.py`.
- **#4 Concurrent `listed_daily` & `governed_refresh`**: Added `_acquire_and_validate_symbol` with `fetch_workers=8` and `acquisition_budget_seconds=45` (1-symbol probe + concurrent chunks) in `src/systematic_trading/recorders/listed_daily.py`, and parallelized symbol validation/gzip writes and final manifest SHA-256 hashing inside `src/systematic_trading/research/governed_refresh.py::_build_publish`.
- **#5 Parallel tail families & report hoisting**: Parallelized active `complete_cross_pool_reports`, `broadtrend`, and `core_mf_58` execution in `src/systematic_trading/research/tracked_runtime.py`, and hoisted repeated `PriceBar.model_validate`, date parsing, and `governance/fx-usd-cnh` observation reads (`_load_cnh_bridge_context`) outside the `build_reports` loop in `src/systematic_trading/research/usd_monitored.py`.
- **Verification**: `python -m pytest` across 17 test modules (`160 passed, 7 skipped`, 11 nested-AppContainer tests deselected while `test_acl_mutations_serialize_while_worker_execution_overlaps` and `test_run_native_bundle_executes_oracle_and_lean_in_parallel` passed); `ruff check` on all 19 modified files **exit 0**; `scripts/check_strategy_dependencies.py --contracts-only` and `scripts/check_strategy_assets.py --contracts-only` **exit 0**. Note: run native AppContainer tests (`test_native_calculation_pool.py`, `test_native_worker.py`) on host to exercise Windows AppContainer spawning natively outside the agent sandbox.

## 2026-12-13 — Optimize platform startup & guarded storage retention (single-pass DB scan + smart gate)

Eliminated the 192–439s startup bottleneck in Stage 04 (`Guarded storage retention`) while preserving every safety, protection, and disk-headroom guard:
- **`scripts/retire_research_artifacts.py`**: Added `scan_operational_references(...)` (using a single materialized `LIKE ANY(...)` CTE + `UNION ALL` per JSON/JSONB column executed concurrently across up to 4 worker connections) and `plan_all(...)` (`action = plan-all`) so all 4 scopes (`tracked`, `models`, `closed_studies`, `governance`) share one DB scan and one `protection()` pass instead of 8 serial full-table scans across 4 separate Python processes.
- **`config/storage-retention.json` & `scripts/maintain_research_storage.ps1`**: Added `"startup_cooldown_hours": 24` and `"startup_min_free_gib": 40`; switched `maintain_research_storage.ps1` to single-invocation `plan-all`, and skipped redundant startup scans when `research-retention.pending.json` is absent, free disk space on repo + `bulk_root` is `>= 40 GiB`, and a clean check (`var/run/research-retention.last-clean.json`) completed within 24 hours.
- **`scripts/start_local_platform.ps1`**: Added `-SkipRetention` and `-ForceRetention` switches.
- **Verification**: PowerShell AST parse (`maintain_research_storage.ps1` and `start_local_platform.ps1`): **0 errors**; `pytest tests/test_artifact_retention.py tests/test_artifact_budget.py tests/test_startup_console.py tests/test_operator_scripts.py tests/test_postgres_readiness.py`: **37 passed, 10 skipped** (DB-gated); `ruff check`: **exit 0**; `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only`: **exit 0**.

## 2026-12-13 — Migrate EIA `petroleum` recorder to working `psw00.json` endpoint

Updated the EIA `petroleum` recorder after `ir.eia.gov/wpsr/table1.csv` and `table9.csv` began returning upstream `HTTP 403 Forbidden`:
- **`config/energy-recorders.json` (`eia-energy-first-seen-v2`)**: Removed the 403 CSV URLs from `petroleum` (`stocks.json` -> `https://ir.eia.gov/wpsr/psw00.json` only) and recorded `"migrated_from_config_sha256": ["bd30e84390a2fa9d4e24916c377b6a0dc3a64a9c0453ffd29176ffebb6af001a"]`.
- **`src/systematic_trading/recorders/energy.py`**: Allowed explicitly declared prior `config_sha256` entries in `migrated_from_config_sha256` during `_refresh_product` so existing local `eia-energy` catalogs preserve all prior captures cleanly while undeclared registry edits still fail closed.
- **`src/systematic_trading/recorders/energy_parsers.py`**: Extracted shared `_parse_stocks_series` and added JSON-only `petroleum({"stocks.json": ...})` parsing for `crude-ex-spr` (with 52-week `year_ago_value` lookup) and regional `padd-1`..`padd-5` (`by_padd`) series while keeping legacy CSV cross-check support when CSV files are supplied.
- **Verification**: Live fetch + parse of `https://ir.eia.gov/wpsr/psw00.json` succeeded (`report_date: 2026-12-04`, `crude-ex-spr: 424.555` million barrels, change `+2.361`, plus PADD 1–5); `pytest tests/test_energy_recorder.py` **16 passed**; `ruff check` **exit 0**; `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` **exit 0**.

## 2026-12-13 — Fix `core_mf_strategy.load_inputs` dict parsing, zero-volume handling, and common-session tail alignment

Fixed `tracked-strategies` calculation failure (`'dict' object has no attribute 'trade_date'`) on the real 58-ETF governed catalog:
- **`src/systematic_trading/research/core_mf_strategy.py`**:
  - Replaced `candidate_pool.audited_bar` (which returns a `dict` and raises on early historical zero-volume sessions such as `CPER`/`DBMF`/`INDA`/`KMLM`/`QUAL`/`WEAT`) with direct `adjusted_*` / `raw_*` numeric parsing matching `experiments/data.py` while keeping zero-volume / unsupported sessions un-admitted in `GovernedPanel`.
  - Trimmed all 58 symbols in `load_inputs` to `common_end = min(latest_by_symbol.values())` and recorded `latest_by_symbol` in `provenance` so one lagging ETF (e.g. `USO` ending `2026-12-07` vs 57 ETFs at `2026-12-11` when `listed-daily-recorder` has not yet advanced `USO`) never causes `DailyBacktestEngine` to fail valuing held positions past their last bar; added common-session warning in `src/systematic_trading/research/core_mf_monitoring.py`.
- **EIA Energy Recorder (`energy-recorder`) Diagnosis**: Verified live against `ir.eia.gov` that `wpsr/table1.csv` and `wpsr/table9.csv` return external upstream `HTTP 403 Forbidden` (non-blocking for all strategies; `psw00.json` and `natural-gas` return `200`).
- **Verification**:
  - End-to-end smoke check of `load_inputs` -> `core_mf_monitoring.calculate` against real governance batch `var/governance/research-2026-12-11-7b05b0a29347` (`4c3c98e4...`): completed cleanly through `2026-12-07` (`$2,658,868.17` final USD NAV from `$1,000,000`, `9.39%` CAGR, `0.832` Sharpe, `-20.55%` max DD, `0` independent ledger discrepancies, max NAV error `$0.04`).
  - Added governed dict/zero-volume/tail-alignment regression test in `tests/test_core_mf_strategy_integration.py`; `pytest` across 5 modules **83 passed, 1 skipped**, `ruff check` **exit 0**, `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` **exit 0**.

## 2026-12-13 — Platform stability fixes (API JSON errors, NATS JetStream 5 GB cap, outbox log bloat, SMTP TLS)

Diagnosed live platform logs (`var/log/operator_dashboard.err.log`, `var/log/analytics_worker.err.log`, `var/log/native-nats.log`, `var/log/event_outbox_dispatcher.out.log`, `var/log/automation_alert_email_errors.log`) and fixed four operational bugs:
- **Stale runtime + API JSON 500s (`Unexpected token 'I'`)**: The running `operator_dashboard` / `analytics_worker` processes dated from `2026-12-12 23:30:37` (before commit `885ef76`), holding the old 15-strategy catalog in memory while reading updated `config/strategy-monitoring.json`. Added a `/api/*` unhandled exception JSON handler in `src/systematic_trading/app.py` (returning JSON `{"detail": ...}`), wrapped `registered_strategy_definition(key)` inside `src/systematic_trading/web/strategy_control.py` so missing keys degrade to `routing_warnings` instead of HTTP 500, and updated `src/systematic_trading/web/strategy_control_ui.py` to read `r.text()` and surface HTTP/non-JSON server errors cleanly.
- **NATS JetStream 5 GB saturation (`err_code=10023`) & outbox 195 MB log bloat**: Updated `scripts/configure_nats_stream.py` to configure `ST_EVENTS` with `max_bytes=2_000_000_000`, `max_age=30d`, `discard=DiscardPolicy.OLD` (and call `update_stream` if an existing stream is unbounded), and updated `scripts/dispatch_event_outbox.py` to summarize failures to at most 3 unique samples (`_summarize_dispatch_result`) with exponential backoff up to 60s on consecutive failure batches and throttled stdout logging.
- **Gmail SMTP alert drops**: Increased default `automation_alert_smtp_timeout_seconds` to `25` in `src/systematic_trading/config.py`, added `ehlo -> starttls -> ehlo` (plus port `465` `SMTP_SSL` support) and 1 retry on transient `(SMTPServerDisconnected, TimeoutError, OSError)` in `src/systematic_trading/live/alerts.py`.
- **Verification**: Added regression tests in `tests/test_api.py`, `tests/test_strategy_control.py`, `tests/test_event_outbox.py`, and `tests/test_alerts.py`; ran `pytest` across 7 modules (**104 passed, 1 skipped**), `ruff check` (**exit 0**), `check_strategy_dependencies.py --contracts-only` (**exit 0**), and `check_strategy_assets.py --contracts-only` (**exit 0**).

## 2026-12-12 — Promote `phase3_r3_core_mf_ensemble_v1` to full allocatable tracked strategy

Registered the Phase 3 Round 3 frozen 58-ETF Core-Satellite + Unlevered Managed Futures ensemble (`phase3_r3_core_mf_ensemble_v1`, `50% Core-Satellite-MF + 25% Canary-MF + 25% All-Weather-MF`, `static_monthly`, USD accounting) as a first-class, app-calculated, capital-allocatable strategy:
- **Frozen Signal Pack & Runtime Modules**:
  - Froze the exact Round 3 signal/cash-sweep math into `src/systematic_trading/research/core_mf_signals.py` (`core_mf_ensemble_v1`, `apply_long_only_and_cash_sweep`, `risk_free_slice`) with zero imports from `experiments/` so isolated LEAN/worker sandboxes remain self-contained.
  - Added `src/systematic_trading/research/core_mf_strategy.py` (`KEY = "phase3_r3_core_mf_ensemble_v1"`, `universe_instruments()` reusing exact `MULTI_ASSET_ETF_UNIVERSE` and `RESEARCH_SECTOR_ETFS` `Instrument`s plus static entries for all 58 symbols, `definition()`, `load_inputs`, `signal_history`, `replay` via `DailyBacktestEngine` + local whole-share `independent_ledger`, `CoreMfEnsemble58Overlay`, and `diagram()`).
  - Added `src/systematic_trading/research/core_mf_monitoring.py` (`calculate`, `current_allocation`, matched SPY USD & T-Bill benchmarks, SOTA-format report/detail docs, `tracked_strategy_nav` + `tracked_strategy_allocation` observations) and extended `src/systematic_trading/research/strategy_asset_monitoring.py` (`core_mf_publication`, `evidence`, `series` for `core-mf-ensemble-58-signals-v1`).
- **Catalog, Allocation & Paper Execution Wiring**:
  - Wired `strategy_catalog.py`, `strategy_lifecycle.py` (`replay_supported` + USD currency), `tracked_runtime.py`, `calculation_reuse.py`, `execution/registry.py` (`CAPABILITIES` += `'core_mf_ensemble_58'`), `live/sota.py` (`needs_raw` + `overlay.raw`), and `portfolio/strategy_allocation.py` (`combine_targets` exempts `BIL`/`SGOV` cash-sweep ETFs from the 45% single-symbol limit while keeping 45% strictly enforced on all risky ETFs and <= 25% inside `core_mf_ensemble_58`).
  - Pinned `phase3_r3_core_mf_ensemble_v1` (`f39f51ba65a15ae1ef8b1f3b09e22c7b30a579e7595e73b032f9d275aeb3af22`) in `strategy_dependencies.json/.py` (`core-mf-58-inputs`), pinned `core-mf-ensemble-58-signals-v1` (`e155453647fde7c833156e22b17847c465004aa6d46de4f8e0d0edd7ee29b69f`) + `reuse_reviews` in `strategy_assets.json/.py`, and added `"phase3_r3_core_mf_ensemble_v1"` to `config/strategy-monitoring.json`.
  - Created paper-only CLI `scripts/admit_paper_execution_registry.py` (`--account DU*`, `--dry-run`, IB `qualify_funds` + `whatIf=True` `preview_permissions` + `publish_registry`).
- **Verification**:
  - `pytest` across 12 test modules (`test_core_mf_strategy_integration.py`, `test_tracked_runtime.py`, `test_broadtrend.py`, `test_broadtrend_monitoring.py`, `test_strategy_dependencies.py`, `test_strategy_assets.py`, `test_strategy_lifecycle.py`, `test_strategy_control.py`, `test_execution_registry.py`, `test_operator_ui.py`, `test_phase3_r3_core_mf.py`, `test_experiments_math_and_sim.py`): **123 passed, 7 skipped** (DB/Docker gated). The single failure `test_python_engine_runs_frozen_definition_without_native_claim` failed at `lean/resources.py` `import ctypes` (`DLL load failed while importing _ctypes`) inside the agent's nested Windows AppContainer sandbox after completing `run_reference` calculations; re-verify natively on host.
  - `ruff check` on all 16 touched/new Python files: exit `0`.
  - `scripts/check_strategy_dependencies.py --contracts-only` and `scripts/check_strategy_assets.py --contracts-only`: exit `0`.
  - `scripts/admit_paper_execution_registry.py --dry-run` against real `var/governance/research-2026-12-11-7b05b0a29347`: exit `0` (verified 58/58 ETFs: 14 already admitted, 44 ready for IB paper qualification/preview on `DU8959779`).

## 2026-12-12 — Phase 3 Round 3: 58-ETF Core-Satellite + Unlevered Managed Futures tournament

Executed Phase 3 Round 3 (`research/phase3-r3-58etf-core-mf-20261212-v1/report.md`) on the newly published 58-ETF audited catalog batch (`var/governance/research-2026-12-11-24c90deb68e0`, `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255`) incorporating `CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, and `USMV`:
- **Quant & Feature Additions**: Added `fallback_sweep_symbol` (`SGOV` -> `BIL`) to `risk_free_slice` (`experiments/metrics.py`); implemented 4 causal long-only unlevered sleeves in `experiments/core_mf_sleeves.py` (`core_satellite_mf_v1`, `canary_mf_dual_momentum_v1`, `risk_balanced_mf_all_weather_v1`, `core_mf_ensemble_v1`) with pre-2020 point-in-time haven fallback before Managed Futures inception and post-2020 equal-weighted `DBMF`/`KMLM`/`CTA` crisis alpha; created 4 declarative specs (`config/experiments/phase3_r3_*.toml`) and `scripts/run_phase3_r3_58etf_tournament.py`.
- **Empirical Findings (Expanding WF OOS `2013-02-14..2025-05-30`, `$150k` tiered-ADV friction)**:
  - All 4 sleeves passed the `<= 25%` max drawdown gate (`18.51%–21.11%`).
  - `phase3_r3_core_satellite_mf_v1`: `0.667` Excess Sharpe (`0.816` raw), `7.66%` CAGR, `20.93%` Max DD, `2.36x/yr` turnover (2.0× cost `0.644` ExSh, Ex-Top1 `0.559`, reused later `2025-06..2026-12` `0.908` ExSh / `14.42%` CAGR, worst OOS ETF `DBMF` `-1.23 pp`), vs `60/40 SPY/IEF` (`0.746` / `8.73%` / `20.98%` DD), `100% SPY` (`0.744` / `13.50%` / `33.41%` DD), and `58-ETF Equal-Weight` (`0.454` / `6.34%` / `28.00%` DD).
  - During the **Managed-Futures-Active Era (`2020-06-01..2025-05-30`)**, `phase3_r3_core_mf_ensemble_v1` achieved `0.670` ExSh / `9.90%` CAGR / `12.54%` DD, `phase3_r3_all_weather_mf_v1` `0.631` / `9.46%` / `11.22%` DD, and `phase3_r3_core_satellite_mf_v1` `0.629` / `8.89%` / `11.44%` DD — all beating `60/40` (`0.523` / `8.09%` / `20.96%` DD) and `Equal-Weight` (`0.559` / `8.92%` / `19.13%` DD) at roughly half the drawdown.
  - Note: Later `2025-06-02..2026-12-07` window is explicitly recorded as reused development context (already inspected in Phase 3 Rounds 1–2), not a fresh holdout.
- **Verification**: 15 pytest tests passed, Ruff exited `0`, strategy dependency/asset contracts exited `0`.

## 2026-12-12 — Audited onboarding of six orthogonal unlevered ETFs (`CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, `USMV`)

Added the six orthogonal unlevered ETFs identified in Phase 3 into the audited research-ETF recorder pipeline (outside `CALCULATION_PACKAGES`):
- **`src/systematic_trading/recorders/research_etfs.py`**: Added SEC EDGAR Fair-Access `User-Agent` handling (`ST_SEC_USER_AGENT` for `sec.gov` / `*.sec.gov` issuer references such as 497K prospectuses) and optional keyword-only `symbols` filter in `refresh_research_etfs` with unknown-symbol validation.
- **`config/research-etf-recorders.json` (`research-etf-recorders-v4`)**: Registered `CTA` (Simplify 1x Managed Futures, `US82889N6994`), `DBMF` (iMGP DBi 1x Managed Futures, `US53700T8273`, SEC 497K reference), `KMLM` (KraneShares Mount Lucas 1x Managed Futures, `US5007676522`, SEC 497K reference), `QUAL` (iShares MSCI USA Quality Factor, `US46432F3394`), `SGOV` (iShares 0-3 Month Treasury, `US46436E7182`), and `USMV` (iShares MSCI USA Min Vol, `US46429B6974`), preserving `BWX` and `XOP` admission holds.
- **`scripts/onboard_research_etfs.py`**: Added `--dry-run` preflight validator (works offline from Postgres) and live targeted `governance/catalog` publication CLI.
- **`experiments/`**: Added `ORTHOGONAL_ONBOARDED_6_ETFS` and `SUPPORTED_58_ETF_POOL` in `experiments/spec.py` plus cluster mappings (`managed_futures`, `cash_sweep`, `us_equities`) in `experiments/alpha_sleeves.py` while leaving `SUPPORTED_52_ETF_POOL` and Phase 3 Round 1/2 formulas untouched.
- **Verification**: `scripts/onboard_research_etfs.py --dry-run` passed all 6 symbols against live issuer documents and live Yahoo Finance consolidation (`CTA` 1,197 rows from `2022-03-08`, `DBMF` 1,911 from `2019-05-08`, `KMLM` 1,514 from `2020-12-02`, `QUAL` 3,372 from `2013-07-18`, `SGOV` 1,643 from `2020-06-01`, `USMV` 3,808 from `2011-10-20`, all through `2026-12-11`, `0` gaps, `0` distribution-audit errors); 63 pytest tests passed; Ruff exited `0`; `check_strategy_dependencies.py --contracts-only` and `check_strategy_assets.py --contracts-only` exited `0`. Host Postgres (`127.0.0.1:5432`) is blocked inside the sandbox, so host publication runs via `.\.venv\Scripts\python.exe scripts\onboard_research_etfs.py` (or automatically on the next `analytics_worker` refresh).

## 2026-12-12 — Phase 3 unlevered ETF alpha discovery tournament & web UI scroll/pagination polish

Completed Track B Phase 3 and full web UI pagination/scroll polish:
- **Web UI Polish**: Added `src/systematic_trading/web/ui_polish.py` wired into `web/shell.py` (`with_app_shell`, outside `CALCULATION_PACKAGES`, zero `localStorage` or external scripts) providing unified headers across all pages (`trading_workspace.py`, `market_history_ui.py`), bounded scrollable tables (`440px` / `#service-cards: 620px`) with sticky headers, bounded `<pre>` blocks (`320px`), non-destructive `MutationObserver` client-side pagination + search filters (preserving open `<details>` across 15s polling and exact table columns for all `.cjs` tests), sticky quick-jump navigation with compact mode toggle, top-placed Strategy Registry (`operator.py`), `Prev 100` + search on `governed_panel.py`, and `First page` + 250-item `<datalist>` cap on `research_archive_panel.py`. Fixed pre-existing 4-vs-5 link mismatch in `tests/test_operator_ui.py` and `AnalyticsService._refresh` inspection in `tests/test_signal_decay.py`.
- **Quant Engine Fix & Causal Data Extensions**:
  - Fixed a benchmark-control bug in `experiments/diagnostics.py`: `run_benchmark_controls` previously applied the strategy's `max_single_risky_weight=0.25` cap to `spy_buy_hold` and `sixty_forty_spy_ief` (clipping SPY to 25% SPY / 74% BIL); controls now use `max_single_risky_weight=1.0` while preserving long-only, unlevered, non-leveraged rules.
  - Added strictly causal `compute_causal_carry_and_session_returns` in `experiments/data.py` (`trailing_carry_256` extracting ex-dividend distribution yield while excluding splits via `1e-5 < ratio < 0.15`, plus `overnight_returns` and `intraday_returns`).
- **Phase 3 Expanding Walk-Forward Alpha Tournament (`research/phase3-alpha-discovery-20261209-v1/report.md`)**:
  - Audited batch: `var/governance/listed-2026-12-08-ee091175b336` (`ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`), full 52-ETF pool, `2008-01-02` to `2026-12-07`, OOS `2013-02-14..2025-05-30` (3,092 sessions, 21-session purge), untouched holdout `2025-06-02..2026-12-07`.
  - **Round 1 (`1/vol` scaling)**: All 4 sleeves (`phase3_overnight_drift_v1` `0.316` ExSh / `3.33%` CAGR, `phase3_cluster_dual_tsmom_v1` `0.293` / `3.37%`, `phase3_carry_trend_v1` `0.272` / `3.03%`, `phase3_core_satellite_ensemble_v1` `0.212` / `2.55%`) passed the walk-forward gate (`MaxDD 13.8–21.3%`) with positive `BIL` sweep pickup (`+0.27` to `+0.38 pp/yr`), but pure `1/vol_63` allowed `4–6%`-vol bonds (`EMB`, `MBB`, `AGG`) to absorb excessive unlevered capital and hard `top_k=6` ranking drove `5.1–7.9x/yr` turnover.
  - **Round 2 (macro-budgeted / canary-protected / vol-damped + hysteresis)**: `phase3_canary_dual_momentum_v1` lifted OOS Excess Sharpe to `0.508` (`6.93%` CAGR, `+4.59%` CAGR in `2022_rate_shock`, beating `52-ETF Equal-Weight` `0.444` / `6.21%` and holding `0.448` ExSh at 2.0× cost / `0.423` Ex-Top1), and earned `0.926` ExSh / `23.82%` CAGR (`phase3_macro_ensemble_v2`: `1.145` ExSh / `30.44%` CAGR) on the untouched `2025-06..2026-12` holdout vs `SPY` (`0.823` / `14.90%`) and `60/40` (`0.681` / `9.46%`). However, `canary_dual_momentum_v1` honestly failed the `<= 25%` DD gate at `26.51%`, and full 2013–2025 OOS still trailed true `100% SPY` (`0.744` / `13.50%`, DD `33.41%`) and `60/40` (`0.746` / `8.73%`, DD `20.98%`).
  - **Weakest Risky ETFs Inspected**: All 40 era/OOS 5-panel PNG inspection charts committed (`PPLT -5.77 pp` for `canary_dual_momentum_v1`, `SLV -8.02 pp` for `all_weather_trend_v1`, `USO -5.12 pp` for `overnight_drift_v1`, `EWU -2.29 pp` for `cluster_dual_tsmom_v1`); bulky daily CSV/JSON outputs kept in disposable `var/experiments/phase3/`.
  - **Next-Cycle Decisions**: Do not tune retrospectively on holdout; onboard unlevered orthogonal ETFs (`DBMF`, `KMLM`, `CTA`, `SGOV`, `USMV`, `QUAL`) through the audited `config/research-etf-recorders.json` issuer-verification workflow and evaluate a permanent multi-asset core + low-turnover Canary Dual-Momentum + Managed Futures satellite structure alongside Phase 4 auto-trading controls.
- **Verification**: All 13 pytest suites passed, Ruff exited 0, and `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` exited 0.

## 2026-12-09 — Startup hotfix: external-worker `/health` 500 and governed catalog head protection

Diagnosed and fixed two bugs hit on the first full-stack restart after Track A/retention drain:
- Fixed `GET /health` HTTP 500 in `ST_ANALYTICS_WORKER_MODE=external` (`RemoteAnalyticsServiceProxy.alert_notifier` was `None`, causing `app.py` `/health` to raise `AttributeError`): initialized `AutomationAlertNotifier` on `RemoteAnalyticsServiceProxy`, guarded `alert_notifier is not None` in `app.py`, cleaned up unhealthy spawned dashboard processes on `/health` timeout in `start_operator_dashboard.ps1`, and reduced `maintain_research_storage.ps1` default startup batch cap from `200` to `25` per scope (`-Full` still unlimited).
- Protected `analytics.latest('governance/catalog')` and the two most recent live on-disk catalog publications in `scripts/retire_research_artifacts.py`, filtered receipted retired direct references (such as alert event mentions of retired folders) out of `protected`/`protected_governance_manifests` while keeping unreceipted missing paths fail-closed, skipped empty `apply_research_retention.ps1` runs in `maintain_research_storage.ps1` + verified PID identities in `apply_research_retention.ps1`, and added receipt-verified auto-heal (`NativeAnalyticsStore._heal_retired_governed_head` in `market_data/native_analytics.py`) so a previously retired head (`listed-2026-12-07-600ca251d212`) with a valid retirement receipt advances atomically to the newest intact verified `GovernedInputs` batch while unreceipted missing files remain fail-closed.
- Added regression tests in `tests/test_analytics_worker_split.py` and `tests/test_artifact_retention.py`, stopped stale half-started processes via `stop_local_platform.ps1`, and verified `pytest`, Ruff exit 0, and PowerShell AST 0 parse errors.

## 2026-12-08 — Phase 2 quant engine math fixes and declarative auto-research pipeline

Completed Track B Phase 2 (isolated under `src/systematic_trading/experiments/` outside `CALCULATION_PACKAGES`):
- Fixed quantitative evaluation distortions: added opt-in excess-over-RF Sharpe/Sortino in `backtest/reporting.py` and full excess-RF metrics + paired circular block bootstrap in `experiments/metrics.py`; added automatic `BIL`/`SGOV` residual cash sweep + `AllocationTarget` adapter (`cash_sweep.py`); built unified USD next-open+ simulator with causal tiered ADV half-spread + square-root impact and non-negative cash affordability (`simulator.py`); added fixed-vs-dynamic target-change rebalancing comparing cash weights (`rebalance.py`); and built SHA-256-verified point-in-time panel loader respecting `admission_hold` quarantines (`data.py`) + pluggable signal registry (`signals.py`).
- Built declarative auto-research pipeline (`spec.py`, `walk_forward.py`, `diagnostics.py`, `runner.py`, `scripts/run_experiment.py`, `config/experiments/baseline_tsmom_pool_v1.toml`) with purged walk-forward folds, zero-cash & fixed-interval ablations, cost/delay sensitivity grid, winner-withholding stress tests, mandatory weakest-risky-ETF 5-panel inspection charts, LEAN USD bundle export helper, PostgreSQL migration `deploy/postgres/migrations/008_experiment_ledger.sql`, and dual SQLite/PostgreSQL immutable promotion ledger (`ledger.py`).
- Verification: 30 focused tests passed across new Phase 2 unit/integration suites and existing backtest/tracked runtime suites (1 nested-sandbox AppContainer test deselected), Ruff passed (exit 0), and strategy dependency/asset contract checks passed (exit 0). Next: run `008_experiment_ledger.sql` migration against local Postgres and begin Phase 3 unlevered ETF alpha discovery once background storage cleanup completes.

## 2026-12-08 — Phase 1B process split, IBKR gate, sleep recovery, portability and retention

Completed Phase 1B (finishing Track A platform stabilization):
- Verified Gmail SMTP alert configuration (`AutomationAlertNotifier(AppSettings()).email_configured() == True`).
- Decoupled heavy `AnalyticsService` calculation into standalone daemon `scripts/run_analytics_worker.py` (`ST_ANALYTICS_WORKER_MODE=external`) and FastAPI `RemoteAnalyticsServiceProxy` (`var/run/analytics_worker.state.json`, `var/run/analytics_refresh_request.json`), keeping `"embedded"` default for test compatibility.
- Raised `DOCUMENT_QUERY_SLOTS` to 3, added `check=ConnectionPool.check_connection` + `max_size=6` to `native_pool` in `storage/parquet_lake.py` for sleep/wake resilience, and retained verified `_performance_payload` on transient `dashboard-serving` errors.
- Added `safe_ib_run` and a per-endpoint 25s IBKR handshake cooldown gate (`execution/ib_compat.py`), wired across all IBKR clients with `bypass_cooldown=True` on `ib_health.py` probes.
- Added `ST_EXTERNAL_DATA_ROOT` fallback via `resolve_external_data_path` (`research/tracked_inputs.py`, `research/usd_monitored.py`) and created isolated `systematic_trading.experiments` outside `CALCULATION_PACKAGES`.
- Expanded `CLOSED_STUDIES` (`storage/artifact_retention.py`), added `--max-candidates` (`scripts/retire_research_artifacts.py`), and added PID-identity verification + `'governance'` scope + `-MaxCandidatesPerScope 200` / `-Full` (`scripts/maintain_research_storage.ps1`).
- Hotfix (`stop_operator_dashboard.ps1`, `start_operator_dashboard.ps1`, `sync_databases.py`): verified `Get-ServiceProcessState` script identity before trusting `.state.json` PIDs so recycled Windows PIDs (such as `postgres`) are cleanly skipped and stale PID files removed; verified `stop_local_platform.ps1` exited cleanly (`tests/test_operator_scripts.py`, Ruff, PowerShell AST pass).

Verification: 165 focused tests passed (4 skipped, 1 nested-sandbox AppContainer test deselected), Ruff passed (exit 0), strategy dependency/asset contract pins passed (exit 0), and PowerShell syntax checks passed with 0 parse errors.

## 2026-12-08 — Track A/B roadmap decisions and Phase 1A stabilization

Operator decisions recorded on 2026-12-07/08:
- Mandate stays strictly 100% long-only, unlevered, non-leveraged ETFs (no IBKR
  margin leverage or leveraged ETFs); unlevered managed-futures ETFs and low-fee
  unlevered active ETFs with orthogonal return sources are permitted in Phase 3.
- Keep running on the Windows laptop for now while keeping paths/services
  portable for a future mini-PC or Mac mini migration; execute Track A
  (stabilization) before Track B (quant engine, auto-research, alpha research).
- Created a separate IB paper trading username to prevent live mobile session
  evictions; selected Gmail (`defeng.wu@gmail.com`) for operator alerts.
- Discarded the opt-in Rust/PyO3 experiment (`native/`,
  `docs/rust-calculation-experiment-20261118.md`) and stray `docs/log.md` before
  checkpointing Nov 22–Dec 3 work (`1e5ffe3`).

Phase 1A changes: fixed NumPy 2.x NEP 50 float32 threshold demotion in
`economic_models.predict_tree`, added Windows `PermissionError` retry/backoff to
`runtime_io.atomic_json`, batched `listed-daily-state.json` flushes, split core
active ETF freshness (`required=True`) from background catalog backfill and
intraday recovery (`required=False`), added 20 MiB × 5 rotation in
`services/operational_log.py`, raised outbox heartbeat log interval to 120
iterations, removed `docker ps` checks from `watch_local_platform.ps1`,
configured Gmail SMTP fields in ignored `.env` (awaiting App Password in
`ST_AUTOMATION_ALERT_SMTP_PASSWORD`), and added `CREATE_NEW_PROCESS_GROUP` +
sanitized stderr diagnostics in `LocalDatabases.pg`. Verification: 188 focused
tests passed (4 skipped, 1 nested-sandbox AppContainer test deselected), Ruff
passed, strategy dependency/asset contract pins passed, and PowerShell syntax
checks passed.

## P4.24 remaining data gates — 2026-11-22 (bounded checks complete; study gated)

Counterpart evidence fills 97 of 112 missing anchor requests; combined coverage
is 217/232. All 96 ambiguous-case contexts have one raw currency match, which
is not listing admission. Retained 2,307 price rows, 283 factors, 244 dividends
and one split. Assembled prices agree exactly, but 1,034 finite factor comparisons
differ and 665 USD assembled factors are missing. Explicit smaller-batch recovery
preserved the failed receipts. The GBP FX route covers 13 currencies on 202 dates
with exact cross-feed agreement. A vendor manual documents conversion direction,
not current fixing time or historical availability. U.S. capture retains 68
distributions, eight delistings and 56 daily rows; all four selected terminal
returns already appear in daily total returns. All 51 focused tests pass.

Not ready for strategy discovery: full-cohort listing rules, readable U.S. 2026
coverage (monthly/quarterly aliases previously denied), factor/tax/terminal
semantics, FX timing and full audited publication remain required. No reduced
universe, historical backfill, return calculation or publication. All WRDS rows
remain locally reusable and outside Git. Next: resolve those input contracts and
source access before full-history capture/publication; preserve the 29-fund scope.
[Findings](research/p424-data-gates-20261122-v1/report.md).

## P4.24 issue/listing diagnostic — 2026-11-22 (complete)

Completed 32 deterministic cases / 58 issue pairs / 232 date requests with six
retained read-only queries. Current global descriptors cover 33 pairs; 112 date
requests have no observation. Raw SEC currency matches one observed issue in
80/96 ambiguous-case contexts, but missing competing-feed evidence prevents
listing admission. Corrected conditional SEC currency parsing in a versioned
audit; preserved the initial result and all original source receipts. 23 focused
tests pass. Next: counterpart-feed metadata and matched currency/unit/status
projection, plus documented primary-issue semantics. No prices, returns,
publication, allocation or strategy change.
[Findings](research/p424-listing-cases-20261122-v1/report.md).

## 2026-11-22 — Global identifier route repaired and full cohort captured

Captured 4,339 distinct source records for 3,527/3,559 frozen foreign ISINs
from the verified sec_idhist route; all 36 batches and 232 holdings snapshots /
29 funds audited. There are 27,888 consistent report/decision issue candidates;
9,438 holdings observations have competing issues, 63 have date gaps and 119
have no returned history. NULL/reversed/duplicate source intervals: zero.
Explicit year-2900 endpoints remain intact; no historical-availability claim.

The failed connection and successful empty old-table capture remain preserved.
A bounded diagnosis showed g_sec_history contains flags rather than ISIN items;
new routing uses observed sec_idhist fields, the same cohort and query limits.
All licensed extracts remain locally reusable. No prices, FX, publication or
performance calculation. Next: dated listing/primary-issue, currency and quote-
unit qualification for ambiguous mappings, then bounded return/action diagnostics;
U.S. 2026 source coverage remains unresolved.
[Findings](research/p424-global-identity-20261122-v3/report.md).

## 2026-11-22 — WRDS identity refresh and global history source found

The restored WRDS login passed. All 40 frozen identity batches completed:
10,262 intervals for 3,270/3,904 requested CUSIPs; all 232 snapshots / 29 funds
replayed. Paired report/decision matches rose from 16,401 to 17,444 observations.
Returned intervals stop by 2025-12-31; 2026 identity coverage remains missing.
Foreign identities, six missing identifiers, the Marqeta conflict and VGK pooled
scope remain explicit. Identity matches confer no price/return admission.

Two retained captures contain 147 query receipts / 133 payloads and 14 explicit
permission denials. The second metadata pass found readable global historical
identifier intervals (g_sec_history), price/return-factor and action component
tables. Monthly/quarterly CRSP alias checks were denied; no fresher source was
established. Next: the prepared bounded history capture for all 3,559 foreign
ISINs, then qualified U.S. coverage and return/event diagnostics. No licensed
rows entered Git, no price rows downloaded, no publication or performance run.
[Findings](research/p424-identity-capture-20261122-v2/report.md).

## 2026-11-22 — P4.24 identity capture stopped before queries

Froze the next 3,904-CUSIP / 40-batch identity capture and bounded global/CRSP
metadata discovery. The connection failed before any query; the saved WRDS
login file is absent, and the existing proxy route to WRDS was separately
verified. Retained the incomplete attempt and source hashes unchanged. No new
coverage, entitlement or return evidence was obtained. Offline capture/audit
guards are prepared; no publication or strategy change. Next: restore the local
WRDS login, then make an explicitly versioned capture with the same scope.
[Attempt and resume instructions](research/p424-identity-capture-20261122-v1/report.md).

## 2026-11-22 — P4.24 stock-source gaps and VGK pooled-series review

Continued the next prerequisite with frozen offline source rules. Verified eight
WRDS manifests and 74 retained payloads, including legacy compressed-only receipts
and explicit failed/incomplete captures. No new WRDS extract or online price data.
Checked all 232 original snapshots and 64,952 common-equity line observations;
prepared 3,904 valid CUSIPs and 3,559 non-US ISINs from public SEC sources only.
Foreign bridges, dated-identity gaps and original weights remain explicit. IWM's
June 2026 Marqeta line has valid but contradictory CUSIP/ISIN fields (0.044048870609%
NAV); no correction or substitution was made. Licensed rows remain local.

The broad CRSP archive has 64 raw-price sessions. The full-field 11-security pilot
has no positive delisting-return case. A bounded GovernedInputs catalog/policy
inspection found 1,071 limited audits, 3,482 review and 803 unavailable records;
its long union date range is not full cohort coverage or a reinvestment total-
return panel. Source releases/historical availability remain uncertified.

Parallel independent VGK review verifies all eight sources under pooled-series
identity/accounting semantics, preserving every class and pooled NAV. Retained
prior exclusion unchanged; no ETF-class NAV or daily return admission. Confirmed
CRSP CIZ return/event conventions from primary docs, including avoiding duplicate
dividends/DLRET and retaining post-delist rows. Prepared a bounded dated-identity
and global/event-schema capture plan before a larger daily return/event extract.

15 new and 52 existing focused tests plus Ruff pass; no service, strategy,
publication, allocation or execution change. Updated plan/state/Kanban. No
performance outcome or weakest-ETF chart applies to this source-only audit.
[Findings](research/p424-stock-sources-20261122-v1/report.md).

## 2026-11-22 — Full equity-cohort holdings source extension completed

Operator requested the next research item. Froze all 235 candidates across the
29 equity funds and eight quarterly dates per fund, reusing the existing SEC
capture, metadata and XML audit helpers without changing their pinned contracts.
Asset searches still find no registered holdings/corporate-action provider;
recorded inspected versions and reuse decisions. No runtime asset was registered.

Captured/reused all 235 XMLs, 235 filing indexes and 50 daily indexes (520 sources).
57 prior sources are referenced without copying; 463 new compressed sources and
receipts occupy about 8.97 MiB under the retained local prerequisite archive.
The no-retry first pass had one TLS unexpected EOF on an EWY filing index.
Recorded a separate recovery amendment and preserved the first-pass receipt;
one additional request recovered it. No access-denial retry, certificate change,
service restart, price acquisition or WRDS extract was performed.

227 filings for 28 funds pass the existing identity/accounting checks. All balance
residuals are zero and weight residuals remain below the frozen tolerance.
VGK's eight filings list multiple classes of a pooled Vanguard fund, including
its ETF class. The retained SEC registry corroborates the first observed class
set. Kept this named exclusion under the single-class contract, preserving pooled
NAV and all classes rather than forcing the earlier nine-file validator to pass.
A separately versioned pooled-series/ETF-class contract remains necessary.

Three passing original snapshots have common-equity identifier gaps; largest
affected weight 0.014009661725% NAV, IBB December 31, 2025. Retained all original
position values, non-equities, foreign currencies, missing IDs and duplicates.
Conditional timelines select newest eligible report date before revision order;
July amendments of September 2025 cannot roll a current March 2026 snapshot back.
Historical runtime availability remains null, and no data is published.

Eleven new regressions plus 41 earlier tests pass; all 15 strategy and 22 asset
contracts and Ruff pass. This is an eight-observation source extension, not
multi-era continuous holdings, stock-return coverage or performance evidence.
Next: long stock total-return/action/delisting/identifier qualification, while
retaining VGK and older holdings-availability requirements. P4.24 strategy remains
deferred. Updated current plan/state/Kanban and retained source/archive policy.
[Findings](research/p424-holdings-20261122-v1/report.md).

## 2026-11-22 — Authorized SEC contact restored downloads; bounded XML check complete

Operator supplied their real contact email for SEC requests. Set only the ignored
local ST_SEC_USER_AGENT entry, verified effective settings, and made one frozen
XML probe: HTTP 200, valid NPORT XML. The captured request receipts support the
missing declaration as the observed cause of this session's rejection; no claim
about all future network/IP filtering is needed. No service restart occurred.

Resumed the already authorized nine-file scope in p424-filings-20261122-v2,
with parent protocol/manifest pins and all v1 bytes preserved. Captured nine
XMLs, nine acceptance indexes and five unique daily indexes. Fixed a newly
reached capture bug caused by repeating historical_available_at as a keyword;
retained null availability. Added sealed-revision protection and SEC-host-only
contact headers for this runner; external identity-notice requests use a generic
project header. The personal contact and local probe remain outside Git.

The offline audit verifies original source hashes, CIK/file/series/class/form,
report and fiscal dates, LEI, exact Decimal fund balances and weight diagnostics.
All nine pass. The three SPY XMLs corroborate the previously scoped name review.
IBB/IWM/SOXX holdings are identical outside securities lending: amendments change
N to Y plus loan values on 184/975/10 lines respectively. The only other semantic
differences are explanatory notes and amendment form/original-accession headers.
No ticker joins, duplicate collapse, normalization or amended-vintage backfill.

Public-day evidence places conditional first decision opens at December 1, 2025
for originals and July 15, 2026 for amendments under the frozen later-close rule.
Exact public intraday dissemination remains unknown; historical runtime
available_at stays null. Twenty new regressions plus 21 prior tests pass; Ruff
passes. This is source qualification, with no price research, strategy mutation,
publication or execution authority. P4.24 still needs longer full-cohort holdings
and stock total-return/action/delisting qualification. Updated plan/state/Kanban.
[Findings](research/p424-filings-20261122-v2/report.md).

## 2026-11-22 — Diagnosed SEC download rejection

On the operator's question, inspected the saved 403 response bodies rather than
only their HTTP status. SEC explicitly identifies an undeclared automated tool
and requests an identifying User-Agent. The effective sec_user_agent is still
the project default, systematic-trading/0.1, with no contact email. SEC's
Accessing EDGAR Data guidance shows a declared organization/contact header.
This is a concrete configuration deficiency and the leading explanation; a
successful corrected request is still needed to separate it from IP filtering.
The captured 27 requests span 35.02 seconds with a minimum 0.726-second gap,
so this runner alone did not approach the published 10 requests/second limit.
Other traffic on the same egress was not measured.

Next repair: configure ST_SEC_USER_AGENT with an accurate operator/project
identity and a real contact address authorized for SEC request headers, then
test one source before resuming. Do not invent a contact, impersonate a browser
or repeatedly retry the undeclared header. No configuration or source bytes
were changed by this diagnosis. The earlier generic access-block account is
refined by this finding; the frozen filing evidence remains unchanged.

## 2026-11-22 — P4.24 filing metadata checked; SPY identity resolved within controls

Operator authorized the next prerequisite step. Froze six September 2025
IBB/IWM/SOXX original/amended filings and three SPY chronological controls.
Retained exact sponsor/NYSE notice responses: the trust's name changes effective
January 26, 2026, separate from the December 19 deed amendment. Existing units
remain unaffected per the sponsor. All three SEC controls share CIK, investment-
company file and LEI; March/June names are corroborated within this scoped review.
No global alias, inventory rewrite, price identity or source admission follows.

Reverified four retained SEC prefixes and their metadata-member hashes. All
nine CIK/file/series/form/report/filing records match; assets minus liabilities
equals NAV exactly. Fund-information rows for each amendment pair differ only
in accession. Originals were filed November 26, 2025, amendments July 13, 2026
(229 days). IBB's rendered explanation identifies securities-on-loan corrections.
No full holdings/weight equality claim; other amendment reasons remain unverified.

All 27 direct XML/index/daily-feed attempts returned HTTP 403. Preserved failed
response bytes/metadata. Browser access timed out; web-rendered excerpts are
labelled as such, not raw XML substitutes. One official bulk ZIP suffix succeeded,
but following notes-range requests failed. Recorded a bounded fallback amendment;
no 264 MB compressed holding table or complete ZIP was downloaded. The offline
metadata check is reproducible; full qualification remains access-blocked, with
historical available_at null and no new publication/backtest/strategy authority.

Twelve new regressions plus nine prior inventory tests pass; Ruff passes.
Updated plan/state/Kanban without reopening Alpha33 or stops. Next: restore
original-file/dissemination acquisition and complete the exact position/lending
comparison; broader holdings/stock-return/action work remains subsequent.
[Findings and evidence](research/p424-filings-20261122-v1/report.md).

## 2026-11-22 — Research plan resumed with constituent-source readiness inventory

Operator asked where the research plan stopped and requested continuation.
Reconciled stale Kanban priorities/work-order text with the completed net-retest
queue, retained P4.20 governance, set-aside Alpha33 pilot, closed FR25 stop study
and archived conditional sleeve. P4.24 remains a deferred direct-stock strategy;
continued its data prerequisites without choosing a momentum horizon or tilt.

Frozen source-only inventory reused eight hash-verified SEC release prefixes
and the full prior 52-candidate taxonomy. All 29 equity funds have eight candidate
report dates: 232 originals plus three amendments, covering August 2024–July 2026.
IBB/IWM/SOXX September 2025 amendments were filed July 13, 2026. Two SPY filings
have a new trust name against the pinned 2024 identity; kept them explicitly
withheld. The initial inventory stopped at that mismatch; a recorded amendment
permits reporting the excluded records without accepting an identity alias.
Only 16 full XML snapshots are retained; index coverage is not a holdings series.

Verified both referenced WRDS archives, their supporting files and 36 exact
compressed/decoded query responses with row counts. Licensed rows remain local.
The existing stock publication records 173,702 observations over 64 raw open/close
sessions; neither long total returns nor direct-share action accounting follows
from it. Native price-publication readback was not rerun for this metadata check.
No P4.24-ready fund is established. Existing longer stock sources still need
study-specific identity, coverage, action and availability qualification.

Asset searches and all 15 executable pins pass. Reuse decisions retain the
governed price/activity providers, distinguish ETF selection from stock-relative
tilts, and record missing holdings/action assets. Nine new source-integrity,
identity, amendment and licensed-row regression tests plus Ruff pass. No research
returns, publication, registry/allocation change or broker activity occurred.
Next bounded data check: original/amendment documents and dissemination for the
three affected funds, plus dated SPY identity evidence, before broader acquisition.
[Readiness report](research/p424-readiness-20261122-v1/report.md).

## 2026-11-22 — Archived the historical-only conditional FR25 candidate

Operator asked why FR25 80/20 + conditional short life-cycle sleeve appeared to
outperform SOTA and was unavailable for allocation, then explicitly requested
archival after the UI failed with "no supported replay definition". The error
was an unconditional restore/monitoring check incorrectly applied to archive.
Restricted that check to lifecycle=monitored; preserved archive role guards,
dependency and asset impact review, idempotency, revision checks and audit commit.

Preflight via scripts/check_strategy_dependencies.py --key
fr25_lifecycle_conditional_v1 --action archive passed: no consumers, 20 assets
continue for other strategies, conditional-snapshot-v1 alone becomes idle.
No recipe or pinned input was removed. Regression tests cover archival of the
actual historical candidate, stale impact rejection, idempotent retry, retained
report, blocked restore and unsupported-replay strategies with protected roles.
Lifecycle/dependency/asset suites: 53 passed; focused Ruff passed.

Restarted through the standard guarded dashboard launchers. Normal monitoring
API accepted event archive-fr25-conditional-20261122, revision 7 -> 8. Verified
PostgreSQL event/effective membership and served catalog: archived/Paused,
allocation_ready=false, can_restore=false, absent from Monitored. Report HTTP 200
with calculations-paused banner; archived detail HTTP 200. SOTA/active/pending
allocation control state unchanged. Receipt and preceding snapshot retained at
var/audit/fr25-conditional-archive-20261122.json and corresponding -before.json.
The launcher performed its normal paper-API health probe; no orders were placed.

The performance comparison was mismatched: candidate stops October 12, 2026
and starts in 2023; current SOTA spans 2016–November 20. Verified all six files
against the corrected October 20 study manifest. Matched 5 bp/next-open results:
candidate CAGR/Sharpe/maxDD 15.85%/1.459/-7.64% versus FR25 16.51%/1.450/-8.65%.
The small risk benefit is strongest in 2024, reverses in 2025/2026, and fails
every extra-session-delay case; two random-condition controls beat its Sharpe.
The historical do-not-promote verdict stands. Current signal extension and
dynamic execution remain unimplemented; no further fitting or strategy
implementation was undertaken after the operator directed archival.

## 2026-11-22 — Operator closed the FR25 stop-loss research round

After reviewing the results, the operator asked to record them and call it a day.
Retain the [findings](research/fr25-stops-20261122-v1/findings.md), protocol,
runner and compact evidence; close this round with no further tests or deployment
scheduled. Tight stops helped the recent correction mainly by moving to cash,
but no robust return-preserving improvement was established across the historical
evaluation. Winner dependence warrants scrutiny without establishing an
AI-specific overfit explanation. The allocated FR25 recipe remains unchanged.
Any future downside-budget or stop-policy study requires a new declared question;
do not continue tuning this round automatically.

## 2026-11-22 — FR25 trailing-stop rotation research

Operator revisited per-asset protection after the correction and confirmed daily
close trailing stops, next-open replacements using refreshed ranks, and exclusion
until the next monthly selection. Implemented a finite research harness reusing
the app's pinned FR25 targets, financial/rolling providers and accounting. All 14
FR25 candidates were included; no expansion or change to allocated FR25. Dependency
preflight found five protected consumers, so the registered recipe was preserved.
Audited batch `8d7b8b6d3a00385dac50bb1d05f11472925acdffaf3c83edb719133e6e33e213`
through November 20 is pinned and worker bars/raw activity verified. 107 monthly
decisions reproduce exactly. Macro forecasts retain monthly availability rather
than pretending daily refits. New thresholds use adverse price performance over
21/63/252/1260 sessions; 18 candidates and selection guards froze before returns.

No fixed candidate qualified in any annual fold. Adaptive selected the 21-session
1x rule only in 2021; later years and the current trailing-three-year selector keep
monthly. Evaluation 2021–November 2026: monthly CAGR/Sharpe 11.17%/1.023; selected
adaptive rotation 10.54%/1.006, both about 11% max drawdown. Fixed 3% protects the
recent October–November correction (-0.17% versus -8.86%) but sacrifices longer-run
CAGR (5.59%). Every recent 3% exit had no admissible replacement and went to cash.
7.5% yields 8.96% drawdown with 9.10% CAGR: an explicit risk/return trade-off, not
a selected improvement. Winner withholding confirms concentration sensitivity;
varying era leaders do not establish the operator's AI-specific overfit hypothesis.

Validation caught and corrected unrounded-notional attribution, raw versus app
cent-rounded fill prices, and postponement of a pending stop at a monthly boundary.
Original source seal/amendments and superseded attempt evidence are retained;
same frozen grid and selection were rerun, with no post-result parameter tuning.
Final native accounting checks cover monthly and selected adaptive primary/stress
paths. Dated weakest charts and FIFO outcomes cover each evaluation year. Evidence
remains retrospective, daily-resolution and limited to the allocated pool.
[Findings](research/fr25-stops-20261122-v1/findings.md). No monitored recipe,
allocation, broker order, approval policy or live authority changed. Next: review
charts; separately declare a downside-budget objective if accepting reduced return.
Final acceptance: 39 focused tests and Ruff pass, and all three native cases
match fills, fees, cash and NAV exactly. The evidence validator preserves the
broader supported-pool gap; the scoped allocated-recipe study is complete, but
its generalization/promotion dossier remains `incomplete_evidence`.

## 2026-11-22 — Structured startup progress and CLI logs

The operator requested visible stages and more readable startup output.
`start_local_platform.ps1` now uses a presentation helper for ten numbered stages,
an overall progress bar and current-stage activity, elapsed time, periodic
heartbeats during foreground commands, timestamped colored messages and a final
per-stage timing summary. Skips, nonfatal warnings and failures have distinct
statuses; a failed check stops later stages. Plain foreground output is appended
to `var/log/platform_startup.log`, separately from existing operational JSONL
events and daemon logs. Color/progress can be disabled and the log path selected.

Progress represents stage completion, not a fabricated ETA. Background analytics
freshness remains a separate application health concern. Windows service/UAC
control keeps its existing implementation and displays its wait limit. Foreground
Python and child PowerShell commands stream both output pipes while updating
progress, preserve exit-code decisions, and cannot wait indefinitely on a pipe
inherited by a detached service. Existing launch order, database read/retention
gates, optional-backup behavior, service identity checks, paper posture and
broker authority remain unchanged.

Validation: 28 focused tests passed across Windows PowerShell 5.1 and PowerShell 7;
Ruff and whitespace checks passed. Fixtures covered fatal readiness/preparation/
retention/operator failures, a nonfatal broker failure, skip states, silent-command
heartbeats, quoting/Unicode, both output streams, progress cleanup, failed process
creation and detached output handles. No production launch, restart, broker
connection or retention operation was performed. The requested Linux version was
not found among tracked or local launcher files; asked the operator for its path.

## 2026-11-19 — Analytics pause recovery status and verification fixes

Investigated the operator-reported 7,008-second monitoring gap, detected at
22:16:42 Shanghai time (14:16:42 UTC). The captured state had no failed
calculation or database job: operations and archives had verified after resume,
research was still completing its first full post-resume cycle, and strategy
prices were current through November 18. A stack sample showed governed-history
publication work in research, account serialization in operations and an idle
archive worker. The gap does not by itself establish a database failure; no
database restart or broker action was needed.

Corrected the status banner to show **Verifying calculations after resume**,
including the pending lane/job and already verified lanes, when the pause is the
only issue and all workers/watchdog are running within their deadlines with
current strategy inputs. It explains the automatic retry rather than asking for
manual repair. Health remains degraded until verification finishes; real job
errors, stopped/overdue workers, unknown worker state and stale data still use
the error path. The pause notification is a warning. No approval, reconciliation,
publication, strategy freshness or order guard changed.

Also fixed two recovery-state defects: deferred jobs no longer count as a
successful verification cycle, and later refreshes no longer overwrite the first
recovery timestamp. Each lane records its post-resume success time; a new pause
resets verification and pre-pause cycles remain ineligible. Shutdown cannot
complete verification. The captured incident now renders the expected waiting
banner in an isolated replay of the real status payload.

96 focused analytics/recovery/control/runtime tests passed; the explicit legacy
ClickHouse integration test was skipped. Ruff, whitespace checks and all 15
unchanged executable pins passed. Read-only dependency impact was inspected
before the shared service change. Restarted only the native operator and
dispatcher; PostgreSQL, NATS and broker services remained running.

New calculation `6feb70dbdadc1746d6d67419f7cc4fad011110a307c46d1302748abbe9da471c`
completed at 22:40:12 Shanghai time. All nine native LEAN runs passed and their
artifact manifests/parity receipts were rechecked; both family input manifests
contain the exact deployed recovery-service source. Serving publication
`450a56f93627cede00625f7ec360a18d382053f1e3e5a17a27bf4c911c295edc`
is current through November 18. Research completed its first full startup cycle
at 22:41:10, with successful post-restart operations and archive cycles as well.
Final control status is OK, analytics errors are empty and all workers/watchdog
are alive within their deadlines. The compute interval was 757.391 seconds on
this live run; no performance improvement is claimed for this recovery fix.
The separate intermittent HTTP timeout investigation remains open. Receipts are
under `var/maintenance/analytics-resume-20261119/`.

## 2026-11-18 — Shared-feature reuse deployed; intermittent status stall remains

Implemented the operator-approved explicit `FeatureWorkspace` in USD/M1 target
workers, sharing the four measured pure providers across variants for one
verified input generation and decision date. Exact arithmetic, Decimal flags,
raw/adjusted/PIT semantics and existing validation remain; copies protect mutable
outputs and bounded admission falls back to normal calculation. All references
clear at scope exit. `calculation.feature_reuse_enabled=false` is the rollback
in a new immutable revision. Existing asset definitions and 15 executable pins
were reviewed and retained; no fingerprints were regenerated.

Matched 131-date/five-recipe A/B/B/A serial means were 29.483 seconds disabled
and 13.564 enabled (54.0% less). All 655 saved targets, five complete economic
outputs and five latest indicative targets exactly matched. Four-worker native
preparation/replay took 19.317 versus 14.300 seconds in a single paired run.
Workspace peaks were 43 results, 14,000 referenced bars and 141,582 counted
result/key bytes, with no bypasses or residual references. 143 focused tests,
Ruff and contract checks passed.

Restarted the native operator and dispatcher through their normal scripts;
infrastructure and broker remained running. The isolated-console helper safely
refused a shared console before the normal verified service stop. New calculation
`655b3fd4b823fc02b8f0d52920cd040e50ca2846a3662d21d8cc8bf0f2526916`
passed all nine native LEAN runs and their artifact/parity checks. Serving
`d3743a52cb55a0b2eb205edd9ed6b90261c94b294f498bd1084acf8c2a4cfb6e`
has six current daily strategies through November 17 and the existing conditional
historical-only report through October 12. Final analytics errors were empty.
Full compute was 391.805 seconds, versus 397.608 in the earlier uncontrolled run;
serial speedup does not imply a comparable full-refresh gain. Current parallel
target stages total 14.118 seconds, only 3.6% of compute time.

The complete deployment log caught three simultaneous 20-second timeouts among
225 requests at 15:37:27.952 UTC, during M1 report assembly. Control/catalog/signals
failed that round; analytics status still answered, the next round recovered,
and post-publication checks passed 25/25 with maximum 1.613 seconds. Earlier
progress updates had not yet inspected those completed log entries. The original
intermittent status stall remains unresolved. Next: measure document-slot and
SQL-pool waits plus serialization/CPU contention during refresh, then evaluate
small verified serving views or report/calculation process isolation. A single
document lane and shared process are candidates, not a proven root cause.

Automatic approval review blocked deleting the two disposable native benchmark
copies with only "blocked by policy". Their 301,198,042 bytes including worker receipts remain classified
for retirement in the diagnostic receipt; compact findings/scripts are retained
and no canonical input/reference publication was removed. See
[implementation and full measurements](docs/shared-feature-implementation-20261118.md).

## 2026-11-18 — Shared-feature duplication measured; bounded reuse trial

Following the operator's request for further profiling, traced the verified
120-date/five-recipe M1/14 workload. Technical vectors are requested 10,080 times
for 1,680 distinct inputs (sixfold); trend ratios repeat eightfold, audited
activity fourfold, and base portfolio volatility fivefold. FR25's selector and
sizing stages share technical inputs; zero selection weight does not authorize
removing existing XGBoost diagnostics/validation. Asset-pool demand deduplication
does not yet prevent these repeated physical provider calls.

Added diagnostic-only tracing and process-local reuse scripts with immutable
window identities, per-decision cleanup, separate raw/adjusted/configuration
keys, Decimal context/flags, and copied outputs. No application source, strategy
definitions, broker authority or publication state changed. A/B/C/C/B/A means
were 62.189 seconds original, 45.040 technical-only reuse and 28.927 four-provider
reuse: 27.6% and 53.5% reductions in this serial target workload. All six timed
legs plus exhaustive duplicate verification matched all 600 frozen decisions,
including weights, rationales and known-through fields. Workstation conditions
differed from the earlier Rust session; only same-session timings are compared.

Broader reuse retains at most 43 results and about 2.30 MiB of bookkeeping per
decision, referencing existing immutable bars and clearing on exit. No capacity
bypass or retained entries after scope exit occurred. 86 focused tests passed,
including 15 diagnostic cache-contract tests; Ruff and all 15 strategy pins
passed. Dependency impact and existing technical/activity assets were reviewed.
A short follow-up control investigated the slower absolute baseline: timing drift
also occurred before any wrapper, provider call counts stayed identical and all
hooks restored correctly. The matched-run result stands with the documented
uncontrolled-workstation limitation; no power/load cause is claimed.

Next: introduce a normal explicit feature workspace across consumers, preserve
all existing provider/model diagnostics and native worker lineage, validate full
portfolio/LEAN/latest-indicative results, then measure the parallel refresh.
The retained M1/14 target stage was 9.90 seconds with 16 workers; a 53.5% serial
gain is not a 53.5% platform gain. Immutable prepared histories and remaining
refresh orchestration/report/model work are subsequent profiling candidates.
Recipe and findings: `docs/shared-feature-profile-20261118.md`;
compact disposable evidence: `var/maintenance/shared-feature-profile-20261118/`.

## 2026-11-18 — Rust/PyO3 kernel tested; production migration deferred

Operator approved trying Rust/PyO3 after the calculation profile. Built an opt-in
native Windows relative-activity smoothing extension under `native/activity_kernel`
without changing app imports, runtime environment or strategy definitions. Selected
an existing float loop; did not replace Decimal EMA/MACD with float arithmetic.
Dependency impact and governed activity/technical asset versions were inspected;
all 15 executable pins remain unchanged. Local toolchain/artifacts are ignored and
rebuildable; Rust and crate downloads were verified against official checksums.

On verified publication `5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086`,
480 feature calls and all 600 decisions matched exactly. The 14-asset smoothing
microbenchmark gained 11.8× including conversion, while full sampled serial target
ABBA means were 28.106 seconds Python and 27.928 seconds Rust: 0.63%, smaller than
run variation. Worker memory stayed about 413 MiB. This does not establish a full
refresh gain, so retain the experiment rather than deploy it. 71 Python experiment
tests, three Rust core tests and 54 related regressions passed; Ruff, formatting,
Clippy and executable-contract checks passed. No broker or publication state was
changed; existing paper/live controls and independent validation remain intact.

Next: measure calculation-scoped sharing of identical technical features and
instrument the full parallel refresh's preparation/validation/model-fit critical
path before expanding the native boundary. Any deployed native component needs
binary/toolchain identity in frozen worker lineage, exact replay/LEAN validation
and a Python rollback. (Opt-in Rust/PyO3 experiment files were discarded on 2026-12-07.)

## 2026-11-18 — Profile-led optimizations deployed and verified

Packaging verification for the operator-requested commit/push: 210 targeted
tests passed, with two environment skips (legacy ClickHouse and unavailable
Windows symlink privilege); the native PostgreSQL checks ran. Ruff and whitespace
checks passed. Earlier verified PnL repairs are checkpointed separately from the
performance work. Generated broker reconciliation state remains local.

The operator approved implementing the measured optimization priorities. Added
numerical-result reuse only when the consumed hashes, availability, definitions,
models, configuration, SOTA, FX and loaded source identity match. Only the three
catalog identity fields can differ. Fresh loaders and the existing final
publication guards still run. A new immutable revalidation receipt links to the
original calculation/native evidence; reports, original input lineage and
availability timestamps are retained. A new implementation's first run performs
a full replay. No strategy/dependency pin was regenerated.

Account ingestion now publishes hash-bound latest/daily views and a compact
capture index, with original captures retained. Native startup migrates the view
before attempting NAV reconstruction. Daily selection preserves exact reset
captures, funding/tracking boundaries, invalid/backdated warnings and gaps.
Operational PostgreSQL uses a separate bounded 1–4 connection pool with checkout
health checks and unchanged commit/rollback behavior. Browser status/catalog
requests use smaller responses; full evidence APIs remain available. Dashboard
requests coalesce in flight and hidden-tab dashboard/PnL/status polling pauses.
Alpha101 histories are reused within each decision; holiday membership is cached
by year without exposing mutable cached data.

The full optimized publication `5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086`
passed the existing native validation path and completed its recorded compute
interval in 397.61 seconds versus the earlier 482.29. All seven monitored
strategies exactly match prior NAV/CNH NAV, benchmarks, current allocations and
headline metrics on equivalent consumed inputs. The isolated target benchmark
matched 600 cases per run and saved 17.9% mean serial elapsed time in the loaded
ABBA comparison. BroadTrend's instrumented input loading fell from 16.35 to
8.75 seconds with identical inputs, arrays and 701 NAV observations.

Verified all 33,733 account capture hashes and exact parity of 43 daily NAV points,
reset boundary and tracking start. Seventy-two concurrent served requests had no
timeouts. During calculation, median status/catalog/holdings/performance latency
was 1.50/1.29/1.71/0.12 seconds; holdings previously timed out beyond 30 seconds.
Status/catalog bodies are approximately 83/49 KB. Targeted regressions passed,
including disposable native PostgreSQL rollback/dead-connection recovery,
publication-race refusal, summary rollback data and browser request coalescing;
all 15 registered pins, Ruff and whitespace checks passed.

The native dashboard/dispatcher were reloaded normally; final analytics errors
are empty and strategy freshness is current. The transient dashboard race during
the publication swap retried successfully while retaining the previous complete
view. No broker/approval/reconciliation guard or live default changed.
No Rust/C++ was introduced. A real-publication read-only reuse rehearsal took
0.42 seconds for 51,228 observations and 25 documents, without publishing a
synthetic batch; live identity-only refresh duration remains to be measured.
Follow-ups are residual feature sharing, native setup/validation amortization,
process separation and a kernel experiment only if measured total benefit
justifies its maintenance cost. Details and evidence:
[performance report](docs/platform-performance-profile-20261118.md),
`var/maintenance/platform-profile-20261117/`.

## 2026-11-18 — Measured platform profiling; optimization discussion prepared

At the operator's request, profiled the running native platform and isolated
hash-verified application inputs before selecting further implementation.
[Full measurements and priorities](docs/platform-performance-profile-20261118.md).
Read-only samplers/HTTP probes and deterministic computation benchmarks are in
`var/maintenance/platform-profile-20261117/`, with hashed replay scripts.

Four prior completed runs and the newly completed run share consumed-file hashes
and configuration; adjacent input provenance changes only the three catalog batch
IDs. Two comparisons before the earlier fix and the latest comparison also have
identical frozen source files. The latest compute interval is 482.29 seconds,
542.34 seconds from observed tracked-job start. Dependency-scoped numerical reuse
with a new validated publication receipt is the leading calculation opportunity;
simply dropping batch identity or skipping verification is not acceptable.

Six-round HTTP medians: status 3.17 s, catalog 1.85 s, signals 1.99 s, performance
1.24 s. Holdings timed out at 30 seconds; latest-account display still reads the
entire capture history. Status transfers 962 KB, mostly historical allocation
evidence. A separate warm performance handler profile spent 0.85 of 0.93 seconds
opening/waiting on eight operational database connections. Candidate remedies:
compact incremental publications, bounded operational pooling, small summary
responses, demand-loaded history and single-flight/visibility-aware polling.

The 120-date, five-recipe target workload is CPU-bound and exactly matched all
600 committed cases. Alpha101 builds the same symbol history for each of 16 alphas.
A separate process-local prototype reused it within the decision call: baseline
46.28/46.74 seconds, reuse 32.38/34.37 seconds, 28.2% mean reduction with exact
targets throughout. No application implementation was patched for this experiment.
FR25 full accounting replay matched committed output over 2,734 sessions in 0.45
seconds; BroadTrend signals over all 51 ETFs took 2.60 seconds and preserved all
701 NAV observations. Calendar/input conversion and native validation setup are
more material than those accounting/portfolio loops. The current app already
parallelizes target calculation; serial prototype gains are not batch speedups.

Recommend a small batched feature kernel only after reuse/preparation improvements.
Rust/PyO3 is a reasonable new-kernel option, with Python reference parity, bounded
array inputs, preserved rounding/missing-data/PIT semantics and native LEAN checks.
No compiler implementation or overall speedup was measured. Cold model fitting,
browser rendering and some short-lived restricted child stacks remain coverage
limits; add complete stage/queue timings before selecting worker concurrency.

This round changed documentation/diagnostic artifacts only. Production services
continued normally; no additional runtime settings, strategies, publications,
approvals or broker state were changed by diagnostics. Raw sampling/profiling
outputs may be retired after retaining the compact report and recipes; no new
protected bulky research dependency was created.

## 2026-11-17 — Strategy status timeout isolated and report reads unblocked

Operator reported the 20-second strategy-control freshness timeout and asked
whether compiled Rust/C++ strategy/signal calculations would help. Reproduced
status requests exceeding 25 seconds while strategy HTML/analytics status took
less than one second. Isolated status reads took 3.72 seconds. Read-only py-spy
stack snapshots identified both bulk query slots consumed by dashboard account
history scans over 33,661 publications; strategy reports, signals, the operations
lane, trading reads and watchdog queued behind the same semaphore. This incident
is a query scheduling/serving bottleneck, not evidence for porting signal math.

Added one separate document-read slot limited to 256 MB DuckDB engine memory and
one thread. Bulk limits are unchanged; native publication selection, manifest
identity, fragment hashes and missing/corrupt-input behavior remain enforced.
Catalog profiling found 1,197 definition inventory rebuilds and 174 retirement
directory scans. A render-scoped verified definition snapshot and one targeted
receipt scan remove repeated work without a persistent cache. Changed definitions
are checked on the next request; write/approval boundaries are outside the read
scope. No recipe/pin regeneration or source substitution. No retirement/deletion.

Dependency inspection covered all seven protected roots and transitive providers;
all 15 executable pins still pass. Tests cover occupied bulk slots, packed source/
version isolation, corruption, retirement ancestor precedence/new receipts, scope
exception cleanup, worker-thread separation and changed model-pack detection.
Storage/lifecycle/analytics suite: 129 passed, eight environment skips. After the
final definition-scope optimization, catalog/dependency/lifecycle/assets/control
suite: 85 passed (overlaps the first suite). Scoped Ruff passed.

Normal guarded dashboard/dispatcher reload restored the native PostgreSQL/Parquet
profile with a healthy paper Gateway probe. Final three concurrent-request rounds:
status 4.69–5.85 s, strategy catalog 3.64–4.91 s, signals 3.36–3.72 s, attribution
1.14–1.74 s; all HTTP 200. The published daily strategy dates reach November 16;
startup readiness is still accurately reported while workers catch up. The UI's
20-second bound stays intact. Evidence: `var/maintenance/strategy-latency-20261117/`.

Remaining performance work is the large account-history scan and separately
profiling full fit/replay/verification phases. Benchmark a narrowly scoped native
kernel only if those measurements justify it; no full-calculation acceleration
was established here. Existing pending local edits were preserved. Broker guards,
paper authority, live-disabled posture and strategy definitions are unchanged.

## 2026-11-10 — Missing November 9 Actual PnL investigated

The actual account chart stopped at November 8 because no valid November 9
New York account capture exists. Retained logs show IB 2110 server disconnection,
execution timeouts, account-summary timeouts and repeated bounded circuit retries
through that session. EOD also lacked current market/FX inputs. By inspection on
November 10, broker reconciliation was matched and EOD had caught up through
November 9, with stored-price cumulative PnL -47,253.29 CNH (snapshot eebf120eb9d9).
This is separate ledger accounting, not a substitute for missing account NAV.
The underlying connectivity interruption is external; reconnect had already
recovered and current account snapshots resumed before this repair.

Fixed a reporting defect: missing sessions were silently omitted and later points
could draw across the hole. Added completed-session account-gap metadata with
separate missing-capture and incomplete-valuation reasons, a prominent dated
message, line breaks including live endpoints, and unavailable path-risk metrics
across missing sessions while retaining observable endpoint NAV change. Preserve
New York capture boundaries, opening resets, calendar holidays and missing values;
do not backdate a current snapshot or synthesize a broker account value. The new
account projection contract causes normal app-owned republication.

Inspected direct/transitive FR25 dependency impact; no strategy version, pin,
approval, reconciliation or execution authority changed. Validation: 61 focused
tests passed and one disposable legacy ClickHouse integration test skipped; scoped
Ruff and all 15 executable contracts passed. Incident, replay and test receipts
are in `var/maintenance/pnl-20261109/`. Dashboard/dispatcher reloaded normally;
served publication verification passed with the November 9 gap explicitly
identified. Recovering actual November 9 NAV would require authentic historical
broker evidence, not a current account query.

The operator additionally requested the latest actual point on the chart. The
live feed was healthy but its account preview was suppressed by an unrelated
strategy weights/catalog batch mismatch. Added an independently prepared account
spot basis using the existing observed holdings/cash, audited close/FX inputs,
account identity and historical return anchor. Strategy preview failure leaves
this account endpoint available. Fresh marks retain the existing live status;
same-session position marks up to ten minutes old can supply an explicitly stale
account point, timestamped by its oldest position callback. Older marks, stale
cash, account/quantity/currency mismatch and missing FX still block valuation.
No strategy, reconciliation or execution guard changes. The endpoint remains
provisional and cannot fill the missing November 9 historical close. Expanded
regression suite: 88 passed, one legacy ClickHouse integration skip. Scoped Ruff,
documentation links and all executable pins pass. Final guarded reload completed;
reconciliation is matched and the live endpoint is independent of the still
unavailable strategy preview. Exercised the served chart JavaScript with real
API responses: November 10 actual account point rendered at NAV 816,511.61 CNH,
comparison PnL -47,748.56 CNH, explicitly provisional/stale with oldest callback
23:42:26 Shanghai. This is a changing intraday value, not November 9 closing PnL.
Saved `var/maintenance/pnl-20261109/chart-verified.json`. The missing historical
session remains visibly broken and explained. No further action is required to
display the latest endpoint; an official November 9 value requires historical
broker evidence.

## 2026-11-10 — Package recovery-only NAS backup and startup fixes

Operator requested commit and push. Reviewed the recovery-only configuration,
background startup behavior, consistent dependency capture, isolated restore
verification, bounded restic/SQL/recycle retention, backup status UI and regression
tests. Include the storage audit, recovery instructions and recorded pruning/
restore outcomes. Confirmed the recorded suite has 96 passes and four skips;
scoped Ruff passes again. Publish on the existing master branch. The generated
paper-reconciliation snapshot stays outside this checkpoint; keys, licensed data
and local maintenance receipts remain outside Git.

## 2026-11-09 — NAS recovery pruning completed; scheduler resumed

Final inventory at 01:36 Shanghai: 83,588,643,997 bytes of project NAS files,
including an 83,588,576,514-byte restic repository. The project recycle subtree
is empty. NAS volume free space is 1,027,281,301,504 bytes, a measured gain of
844,657,397,760 bytes over the pre-prune baseline. The main recycle retirement
removed 11,228 known backup files; final cleanup removed 14 lock/lease records
(1,917 bytes), with no skipped files. Recurring retention now performs the same
scoped cleanup after a successful live repository check. Other projects and
unknown files remain outside deletion scope.

The first hourly successor completed at 00:35 with 162,944,032,062 logical bytes,
831,832 files and 88,258,293 newly packed bytes. Automatic pruning retained only
`249445d75c708a6bb14164edded50085ab38d363e49cf6fa1da2c9418ab8693a`.
The November8 full isolated restore acceptance remains the recovery profile's
verification evidence; each successor additionally passes publication checks.
The backup scheduler resumed at 01:37 after the one-time recycle cleanup and
started its next capture. Health and backup endpoints return HTTP 200; the worker
is active with a fresh heartbeat, and the retired SQL lane reports recovery_only.

Final focused suite: 96 passed, four environment-dependent skips; all 15 strategy
contracts and scoped Ruff pass. Three retention tests passed after the final
narrow duplicate-lease filename adjustment. Evidence is in
`var/maintenance/recovery-pruning-20261108/`, including `nas-final.json`,
`recycle-retirement-main.json`, `recycle-retirement-final.json`,
`focused-tests.xml`, `dependency-contracts-final.json` and `served-final.json`.

The local disposable restore copy remains solely because automatic approval
review rejected deletion as "blocked by policy" even after explicit operator
authorization. Its services are stopped and acceptance evidence is saved. The
operator was given the literal native PowerShell cleanup command; do not ask for
approval again. No other local retention opportunities are claimed as reclaimed.

## 2026-11-08 — Recovery transition and startup incident (chronological record)

The backup maintenance writer pause left the platform offline longer than intended.
The operator's restart stopped after NATS initialization because `prepare` performed
a full SQL checkpoint and NAS transfer synchronously. Stopped only that preparation
process after confirming no restore was active, then restarted the dashboard,
dispatcher, recorder and recovery supervisor. PostgreSQL/NATS remained running.
Local restore safety now completes without NAS IO in recovery-only mode; routine
start/stop no longer dumps or automatically replaces the database. The interrupted
restore guard and broker/approval checks remain intact. Standalone safety probe:
0.0001 seconds; core service health passed after restart.

Recovery-only capture resumed online. It includes explicit durable roots and
registered external dependencies, a consistent PostgreSQL/Parquet inventory,
NATS and a Git-based code delta. The redundant recurring SQL lane is disabled.
Legacy NAS lock crash recovery was evidenced; new SMB byte-range leases passed
cross-process exclusion checks. Reduced restore verification and NAS reclamation
are still pending; no freed-space claim is warranted yet.

The operator was unsure whether the recovery key existed off-laptop. After being
told that a NAS-side key allows anyone with folder access to unlock the backup,
they explicitly selected a copy alongside the NAS backup. Copied and hash-verified
`system-backup-recovery-key.txt` in the project NAS root at 20:42 Shanghai without
displaying its contents. This copy remains outside the encrypted repository and
the SQL-generation pruning root. Receipt: `var/maintenance/recovery-pruning-20261108/recovery-key-copy.json`.

The reduced capture completed at 19:51 Shanghai (162.44 GB logical source,
830,986 files). The isolated NAS restore remains in progress. Preflight found
181 loose runtime files pinned despite capture exclusions: 180 empty dataset/run
locks and a UUID-suffixed atomic request left by an incomplete November 6 model
write. Consumers read the committed request and completion receipt, not that
temporary file. Future inventories omit only those recognized runtime patterns;
the restore verifier records excluded legacy pins and still checks every declared
sealed artifact. All 1,734 sealed inventories inspected contain no `.tmp`/`.lock`
payload; classification and missing-artifact regression tests pass.

Actual NAS extraction and restic verification completed at 22:38 Shanghai. The
isolated application recovery passed at 23:01: 729,885 dependencies, 24 SQL table
counts, portfolio controls, all publication heads, 86 current report documents,
and NATS stream/consumer state. The isolated PostgreSQL/NATS services stopped.
The acceptance receipt was copied and hash-verified on NAS. Pruning preview keeps
`c6d4f7fb18c339ab663ff095abc20b0c02e818afd13e5a590da7c51ff8ca4d60`
and retires 145 older managed snapshots; actual pruning is underway. Automatic
bounded retention is enabled following this accepted recovery profile.

Long background compaction needed explicit restic progress reporting to avoid a
false 15-minute silence timeout. Enabled ten-second progress and separated forget
from prune so retry still compacts when snapshot references were already removed;
an actual repository regression exercises that interruption/retry sequence.
Compaction was restarted under the same accepted snapshot after normal stale-lock
recovery. Dashboard-only code reload took 7.93 seconds at 23:29; PostgreSQL/NATS
continued running and all six core service checks passed. The served backup API
now marks the redundant SQL lane as included in application recovery, with no
stale October19 generation or error presented as a current backup failure.

November9 00:07: 145 restic snapshots and 2,148 SQL generations were retired
(770,124,353,124 SQL bytes). The retained repository passed check with zero errors
and no suggested prune; project backup files total 83,549,241,465 bytes. However,
the NAS moved deleted files to a separate `Recycle Bin - Volume_1` share, so
volume free space did not rise. Its project subtree contains the retired backup
files. Implement scoped, checked recycle cleanup in recurring retention rather
than claiming these bytes were physically reclaimed. The temporary local restore
copy remains: automatic approval review rejected its deletion as blocked by
policy despite resolved-path, saved-acceptance and stopped-service checks.
The operator subsequently explicitly approved deleting that exact test copy.
Automatic review still rejected the guarded native PowerShell delete before
execution, with only "blocked by policy". Authorization persists; the test copy
remains a tool-permission limitation, not an unapproved action.

## 2026-11-08 — Storage audit and NAS recovery-only direction

Operator questioned 3.76 TB of backup processing, then clarified the recovery
goal: Git supplies code after laptop disk failure; NAS supplies durable data,
without preserving the entire research replay history. Recorded this scope in
project memory and the backup guide. Runtime changes and deletion are pending.

Measured 764.53 GB of SQL generations (2,146 directories, including 905 legacy
SQLite copies), plus 157.65 GB restic. The processed counter is logical source
size: var/governance contributes about 3.60 TB/29.13 million names, largely
hard-linked histories. D: used approximately 373 GB. A sampled stock history has
259 links. PostgreSQL is 10.42 GB; Parquet 74.75 GB. The event outbox is 6.81 GB,
dominated by 3.716 million delivered market-data events. Typed Parquet reduced
a ten-symbol gzip JSONL sample by 11.3%; redundant retention is the larger issue.

Existing guarded dry-runs identified 58 superseded tracked revisions (23.54 GB)
and 115 model schedules (3.15 GB), protecting 26/24 paths respectively. The
closed-study planner deferred on the application's retention lock. No deletion,
lock override, broker action or runtime change. All 15 strategy dependency
contracts validate. Additional review targets include a 36.22 GB restore-drill
workspace and 6.04 GB pre-migration backup. These are not reclaimed-space claims.

Recovery concern: NAS SQL latest is October19, blocked by operation.lock; the
restic capture completed November8 at 00:49 Shanghai time. Preserve the newer
complete recovery point until a reduced, dependency-complete replacement passes
an isolated restore. PostgreSQL is only part of the recoverable dataset: external
Parquet/canonical histories, protected model files and operational evidence must
remain consistent. The new 17 MB source-archives root is absent from inspected
backup sources; retain WRDS locally and include irreplaceable captures in the
recovery contract. [Full audit and next actions](docs/storage-audit-2026-11-08.md).

## 2026-11-08 — Package completed research and deferred momentum plan

Operator requested a Git commit and push. This checkpoint packages the completed
holdings-identity findings, both frozen Alpha33 versions, compact findings and
inspection charts, versioned runners/tests, and the decision to set Alpha33 aside
and defer direct-stock momentum as P4.24. Report HTML and PNGs are explicitly
included despite the general generated-report ignore patterns. Licensed WRDS
rows, credentials, bulky native/replay inputs and the generated paper-reconciliation
snapshot are excluded. Thirty-five focused tests and scoped Ruff checks pass;
research manifests and registered dependency pins are verified before commit.

## 2026-11-08 — Alpha33 set aside; direct-stock momentum added as deferred P4.24

Operator rejected further pursuit of Alpha33 and proposed tilting an ETF's
underlying stock weights toward stronger cross-sectional momentum. Clarified
through the user-input question that the intended portfolio holds stocks directly,
not ETFs ranked by constituent scores. Operator subsequently allowed deferring
the idea until direct-stock research is ready. Added P4.24 to the research plan
and Kanban with this exact scope; no new experiment was launched or ETF-ranking
substitute introduced.

Readiness check: the broad Alpha33 CRSP publication covers 64 raw open/close
sessions, 173,702 observations and 2,734 securities. It does not qualify a
multi-month stock total-return panel or prove dividend/split/delisting accounting.
Other adjusted histories exist but have not been qualified for this new scope.
Record prerequisites for dated holdings across eras, adjusted/total-return and
corporate-action data, stable identities, raw-share versus synthetic-unit
accounting, replication gaps and realistic many-stock costs. The application
already represents stocks and has reusable accounting; research readiness is
distinct from later paper/live promotion.

Define the future matched question as momentum tilt versus an untilted clone of
the same dated stock basket, with the actual ETF as a replication reference.
Include monthly and dynamic controls, training-only selection if parameters are
searched, chronological net evaluation, weakest-basket/stock charts and winner
dependence. Prior months 2–12 is a literature starting candidate, not an approved
or performance-selected parameter. No new horizon, tilt bound, return floor or
backtest window was frozen in this planning session.

Ran `scripts/check_strategy_dependencies.py --contracts-only`: all 15 registered
strategy contracts validate, with no Alpha33 strategy/asset references. Recorded
asset-pool searches and reuse decisions for adjusted prices, raw activity and M1;
no registered holdings or corporate-action asset matched. Setting Alpha33 research
aside changes no runtime definition, publisher, monitoring or allocation. Retained
its evidence and all WRDS archives; no files deleted or fingerprints regenerated.
Receipt: `research/constituent-momentum-roadmap-20261108-v1/decision-and-reuse.json`.

## 2026-11-08 — New constituent-alpha backtests completed; pause for strategy discussion

Followed the operator's instruction to continue through plumbing until new
backtesting. Froze a price-only Alpha33 constituent-rank pilot before performance:
public December 2024 SEC holdings, March 3–May 30, 2025, unchanged top-six/inverse
volatility construction; monthly primary plus daily/0.40 target-change controls,
5/10/20 bp and zero/one extra session delay. The first field-qualified projection
covered only five ETFs, so its alpha policies stayed in cash. Retained that run,
its 108 cases and native checks; it is not signal-performance evidence.

WRDS acquisition retained 2,755 holdings-date identity rows, 2,816 signal-window
identity rows and 174,259 daily records. One large request dropped its TLS
connection; the retained retry uses bounded 100-security requests. Exact SQL,
parameters, types, timestamps, original response hashes and failed receipts remain
under `D:/systematic_trading_data/source-archives/wrds/`. Credentials and licensed
source rows remain outside Git.

Diagnosed actual missing historical series (including MCD and regional banks),
not poor alpha returns. Froze a data-only v2 amendment before any non-cash alpha
result: qualify one CRSP raw open/close panel by permanent identity, trade-close
flag, positive finite fields, expected sessions and overlapping independent prices.
Same-session open/close ratios are invariant to common adjustment factors; no
raw cross-session stock returns are presented as adjusted. ETF portfolio returns
still use the existing pinned audited adjusted batch. Publish and verify native
readback before backtesting; never silently splice provider sources. Preserve
496 conflicting overlaps and 61 non-trade closes as missing. Of 173,702 published
observations, 144,312 are overlap-corroborated and 29,390 explicitly single-source
audited. Public filing availability is evidenced; price-vintage dissemination
remains unknown. Existing catalog, registered assets and dependency pins unchanged.

The same strategy rules now support 14 ETFs. Completed 108 new net cases plus
one frozen-weight winner-removal diagnostic. Primary constituent monthly: −2.37%
net, Sharpe −0.286, DD 13.93%; direct ETF Alpha33: −3.86%, −0.468, 14.58%; matched
momentum: −2.51%, −0.267, 15.15%. Covered-pool buy-and-hold: −2.35%; FR25 reference:
−0.50%. Constituent daily/dynamic: −3.95%/−4.10%. All six primary friction cases
lose money; extra delay changes the result materially. No parameter selection,
fresh OOS claim, promotion, funding or execution authority follows.

MDY is weakest overall (−1.38 pp); March/April/May weakest are IAT/MDY/XLV.
Charts include adjusted ETF prices, audited raw volume, theoretical/adopted/held
weights, exact fills, absence of protection and FIFO outcomes. ITA contributes
+1.96 pp; replacing its frozen weights with cash gives −4.34%. Three independent
native LEAN cases have zero daily NAV difference. Fifteen new tests and thirteen
identity regressions pass. Retain the compact report/protocol/recipes and local
WRDS sources; bulky exploratory replay bundles become retirement-eligible after
operator review, with a retirement record. Stop now for strategy discussion.

Report: `research/p421-alpha33-pilot-20261108-v2/index.html`.

## 2026-11-07 — Checkpoint pushed; dated identifiers and mixed receipts checked

Committed the completed P4.21 work as 18061ce and pushed to origin/master before
continuing, as requested. Staged bytes matched all 153 new files exactly. The
generated paper-reconciliation snapshot remained local and untouched.

Froze a new source-inspection protocol for 19 unmatched MDY equity candidates
and the largest mixed-receipt spread in the previous 29-fund coverage. Retained
34 CRSP dated security intervals, 31 legacy name intervals and 1,371 VGK holdings
locally, with exact SQL, parameters, types, timestamps and hashes. Retained four
primary public documents separately. No credentials or licensed rows entered Git.

The official Nasdaq notice and dated CRSP stock history corroborate VNOM's
November 13, 2023 CUSIP transition. The December 2024 mutual-fund holding retains
the old identifier; the SEC filing uses the successor. Preserved both records.
Eight Bermuda/Cayman/BVI identifiers additionally match through documented
numbering rules, both checksums and unique dated CUSIPs. All nine newly supported
share/value pairs match the filing exactly. Total: 391 of 401 MDY equities;
ten foreign bridges remain unresolved. Earlier audits were not regenerated.

VGK January 31, 2022 has 1,367 holdings dated February 21 receipt, two March 21
and two April 7. The four later-dated rows represent approximately 0.25% of NAV.
This 45-day span makes earliest-receipt dating of the full current snapshot
invalid under the retained metadata. Exact group counts/rank counts/weight sums
reconcile; no exact repeated rows or repeated nonmissing CUSIPs. Thirty-eight
CUSIPs remain missing. Labels do not establish late reporting versus revisions,
actual end-user dissemination or unmodified historical vintage availability.

Twenty-four focused tests and Ruff pass. No registered assets, source values,
active catalog or execution authority changed. No strategy replay or portfolio
result, so no weakest-ETF chart applies. Retain active qualification archives.
Next: ten foreign bridges, dissemination/revision evidence, portfolio completeness
and broader price/activity coverage.
[Report](research/p421-holdings-identity-20261107-v1/results.md).

## 2026-11-07 — Research checkpoint prepared for authorized commit/push

Operator requested commit and push before further research. Reviewed all pending
P4.21 recipes, compact evidence, tests and WRDS retention guidance. The 153 new
files total approximately 0.71 MB; 140 focused tests, Ruff and all 88 artifact
hashes pass. Credential scanning found no matches. Added exact-byte Git attributes
for the pinned research artifacts and recipes so checkout newline conversion
cannot invalidate their evidence hashes. Licensed raw rows, credentials and the
generated paper-reconciliation snapshot remain local. After push, continue dated
identifier and holdings-completeness qualification under the existing stopping
rule: discuss investment decisions or new strategy findings.

## 2026-11-07 — WRDS holdings access and 29-fund coverage retained

Continued pipework under the operator's revised cadence. Reused the existing
read-only TLS/passfile helper and prior 29-equity-fund cohort. Actual reads pass
for CRSP holdings, dated fund names, fund headers, summary and portfolio mappings.
Retained eight access/metadata responses, then froze a separate bounded coverage
extract. Five further responses retain 238 dated fund-name rows, 29 portfolio
mappings, 2,518 report/receipt coverage groups and 402 December 2024 MDY holdings.
Every WRDS payload, SQL, parameter set, type description and hash stays locally
archived outside Git. No credential or source-data copy was sent elsewhere.

Coverage spans 2,012 distinct portfolio/report dates, December 2020–September
2026, for all 29 fund candidates. Eighteen report-grid snapshots are absent.
Multiple receipt dates within some snapshots require whole-portfolio availability
review; rank ties are not treated as duplicate records. Current vintage and
vendor receipt dates do not prove historical dissemination.

Compared the predeclared MDY December 31 snapshot with the retained SEC filing.
All 382 unique CUSIP/US-ISIN matches agree exactly on shares and market value.
Eighteen foreign identifier bridges remain unresolved, including FLEX. VNOM's
filed CUSIP is absent from the CRSP snapshot; the same-ticker candidate has a
different CUSIP and remains unmatched. CRSP additionally includes a cash row.
No ticker-only repair or weight normalization. The CRSP receipt date is February
8, 2025; the SEC filing was accepted February 27. Kept both without asserting
that the current vendor vintage was historically available on the earlier date.

Fifteen focused holdings tests and Ruff pass, in addition to the 41 earlier
source-reconciliation tests. No active input publication or strategy replay.
Retain compact findings and active source archives. Next pipework is the dated
identifier gaps, completeness across receipt groups and source dissemination/
revision semantics, alongside the remaining price/activity qualification gates.
[Access report](research/p421-wrds-holdings-access-20261107-v1/results.md) ·
[Coverage report](research/p421-wrds-holdings-coverage-20261107-v1/results.md).

## 2026-11-07 — Broker/CRSP controls complete; persistent source differences retained

Operator instructed autonomous continuation of pipework, with discussion for
investment decisions and new strategy discoveries. After the operator opened
the paper Gateway, completed all five frozen IBKR full-day controls and the
separately declared UTHR early-close control. Retained initial access failures,
all raw responses, terminal pages, executed recipes and backward-tail evidence.
No orders, subscriptions, broker-policy or promotion changes.

Five large residuals: Alpaca eligible trades reproduce all five daily bars.
IBKR agrees for RPM April 29 and UTHR June 21/25. FIX differs by 6,359 shares on
February 7 and 3,118 on February 4. CRSP agrees with IBKR on both FIX daily totals.
Three direct minute queries reproduce the original Alpaca records exactly:
February 7 at 10:53 New York; February 4 at 12:16 and 14:59. This rules out the
full-day pagination route as the explanation for these observed gaps, without
establishing an upstream correction/capture cause. Other offsetting minute
differences and tiny FINRA price differences are preserved unchanged.

WRDS extract retained locally: 2,783 daily rows for eleven candidate securities.
Nine dated identifier matches yield 2,277 stock-days; WSO Class B's 253 rows are
separate. FLEX's 253 rows remain unjoined pending a retained CUSIP/ISIN bridge;
the public SEC download failed with 403. All matched closes meet the existing
half-cent diagnostic and all 24 cash-distribution dates/amounts agree. Current
capture and effective intervals do not prove historical vendor availability.

The largest CRSP/SIP outlier, UTHR July 3, has exact Alpaca/IBKR agreement on
7,635 trades, 281,294 shares and all actual 13:00-close clock buckets. CRSP differs.
No source is selected as a universal winner; no tolerance widening or splicing.
Licensed rows and exact comparisons remain outside Git in the local WRDS archive.

Published isolated native evidence: five large-case observations, 2,277 CRSP
comparison observations and one early-close observation, plus two documents per
publication. Exact payload hashes read back; historical available_at stays null.
No active catalog admission or registered input migration. 41 focused tests and
Ruff pass. The minute audit adds source-manifest pin verification; original
capture code remains archived. Compact reports, acceptance and artifact hashes
close the four checks; active qualification archives remain protected.

P4.21 constituent-alpha replay remains data-blocked. Next work is the retained
identifier bridge, historical holdings/membership and source-definition evidence,
with historical availability and qualified lookback coverage still required.
No strategy result or weakest-ETF trade chart exists for these data-only checks.
Preserved unrelated health fixes and the pre-existing paper-reconciliation file.

[Five cases](research/p421-large-volume-20261107-v1/results.md) ·
[CRSP](research/p421-crsp-qualification-20261107-v1/results.md) ·
[Early close](research/p421-crsp-early-close-20261107-v1/results.md) ·
[Minute gaps](research/p421-fix-minute-gaps-20261107-v1/results.md).

## 2026-11-07 — System health repair and calculation invalidation review

Operator requested diagnosis/repair of degraded System services, then questioned
full strategy recalculation on historical-source changes. Verified healthy native
PostgreSQL reads, NATS, publication storage, backup and recovery workers, zero
pending outbox events, ample disk headroom and recovered paper API connectivity.
App-owned reconciliation matched again. Restarted the operator through its
guarded launcher after an on-disk calculation-source change; preserved ongoing
research, existing publications and all broker/approval/reconciliation gates.

Separated transient Yahoo acquisition failures from audit quarantine: a typed
transport failure retries after 15 minutes, while certificate/permanent errors
and identity/return-path failures retain the conservative path. Requeued 82 old
transient failures with a saved before-state receipt while the operator was
stopped. Bounded each broad-history acquisition pass to 120 seconds before it
finishes its current request/audit, publishes accepted peers and yields to
strategy calculations. The first deployed pass published 23 additional symbols.
Post-trade health now explains unavailable evidence and counts session gaps;
historical missing TWAP windows and USO/DBB admission exclusions remain visible.
HYXU identity/contract trouble and unconfigured email delivery remain open.
Focused tests and Ruff passed. See [incident review](docs/system-health-2026-11-07.md).

The operator's invalidation concern is confirmed by a hash-verified read-only
comparison: 441 catalog entries changed while all recorded base, M1/FR25 and
BroadTrend price/audit artifacts compared to the new catalog stayed identical.
The sole code difference in the prior FR25 training request is the independent
`research/sip_volume_pilot.py` module, included by the broad research-package
hash. The prior model receipt reused all 131 monthly fits; repeated scheduling,
replay and reports are distinct from refitting. Added a read-only reproducible
diagnostic, including independently pinned scope disclosure and tamper tests.

Record the required direction: separate capture lineage from consumer content
identity; verify unchanged-input compatibility first, then support append-only
continuation and dependency-directed revision replay. Do not introduce arbitrary
"small change" tolerances or simply remove the common-batch gate. Shared
compatibility receipts, shadow comparison, native parity and rollback must precede
enabling reuse. [Detailed review and staged acceptance](docs/calculation-invalidation-review-2026-11-07.md).
This architecture change is not deployed by the health repair. At handoff the
current conservative replay remains application-owned and running without a new
worker exception; finished publication and cleared trading readiness are still
pending. Daily coverage is 2,728/3,133 and reconciliation is matched. The overall
System status remains degraded; no all-clear or completed replay is claimed.

## 2026-11-07 — Ten-stock SIP pilot retained; larger volume exceptions found

Operator authorized the versioned pilot. Froze protocol
97fb0548e0d656275c9e1aaf329ef671f6942747be9136f61e26ef959f5d6635
before acquisition; reused the asset/dependency registries, existing hash reader
and native publication service without changing tracked contracts. Retained
2,480 newly captured daily bars plus 50 previously acquired rows, preserving each
source's capture timestamp. Two transport failures precede one successful response;
all receipts remain local, credentials stayed in the ignored local environment.

All 2,530 stock-days are present. Median absolute volume difference is 0.006888%,
but the largest is RPM April 29, 2024 at +11.1644%; UTHR June 25 is +7.4032%.
Five days differ by over 1%, a descriptive finding rather than an admission rule.
Kept exact residuals; no fitted scale, rounding repair, tolerance widening or
source substitution. All closes are within half a cent of prior IBKR RTH bars.
FLEX October 18 narrowly exceeds the existing half-cent published-close diagnostic
at −$0.005001525878906; retained rather than widening the threshold. No split
multipliers differ from one; retained 24 dividend records without certifying the
ledger's independent completeness or historical availability.

Published 2,530 audit observations and five documents under
`governance/pilots/p421-sip-volume-v1`, batch
`35d1efe82c7d7fbd77edd043fe2f33b34d7b9dec74190c0609374195aa2cb1b9`.
Every payload/document hash passed native-store readback. This is isolated
field-audit evidence, not admission to `governance/catalog`; the active catalog
head remained unchanged across publication. All historical available_at fields
remain null. No registered input/consumer migration or strategy backtest.

32 focused tests, Ruff and dependency checks pass. Saved compact report, protocol,
reuse review, exact hashes, acceptance and source lineage. Keep active qualification
archives; no new trade-by-trade full-year download or bulky output. No broker,
subscription, order, execution-policy or promotion changes. Left the pre-existing
paper-reconciliation file untouched.

Stop for discussion. Propose freezing the five largest percentage volume residuals
for eligible-trade reconstruction and independent IBKR full-day tick controls:
RPM 2024-04-29, UTHR 2024-06-25 and 2024-06-21, FIX 2025-02-07 and 2025-02-04.
This prospective diagnostic does not retroactively qualify the pilot. P4.21 still
needs dated security/holdings and availability checks before constituent-alpha work.
[Pilot report](research/p421-sip-volume-pilot-20261107-v1/results.md).

## 2026-11-07 — Fourteen volume exceptions compared; SIP pilot recommended

Operator continued after the CSL full-day discussion. Froze the original 14
nearest-100 exceptions and three independent IBKR controls before downloading:
FIX February 25 (largest absolute residual), CSL February 26 (largest relative),
and MANH February 27 (largest Nasdaq relative). This is diagnostic case selection,
not random validation. Retained every response locally; existing providers,
strategies, broker guards and published histories remain unchanged.

All 307,092 Alpaca records reconstruct the 14 daily bars exactly under documented
NYSE/Nasdaq condition rules. All 4,289 returned minute volumes match; 1,916 absent
minutes lack a price-eligible trade and contain 550,359 shares. No update flags
appear, which does not establish historical correction or availability semantics.
All three IBKR controls match full-day volume and condition-size multisets and
pass independent backward boundary checks. Their 46,214 in-day ticks remain
archived with 3,056 separate boundary-check ticks. Filtered regular-session tick
sums reproduce the retained IBKR regular-day bars. CSL/FIX have 2,538/100 shares
on opposite sides of 16:00 between provider clocks; daily agreement does not make
session-clock definitions interchangeable.

The 14 published residuals remain 52–184 shares, maximum 0.049799%, with no exact
or nearest-100 match. Did not fit a multiplier, switch to truncation or widen a
tolerance. The provider/capture-vintage cause is unresolved; no database repair
or automatic field qualification follows from this sample alone.

Alpaca completed 37 pages after one bounded resumed run; completed pages were
verified and reused. IBKR completed 55 requests including one interrupted request,
three terminal empty responses and three backward controls, with one reconnect.
Ninety-two new payload hashes, 18 prior payloads and pinned publication inputs
verify. Dependency preflight, 17 focused tests, Ruff and whitespace checks pass.
Credentials stayed in the ignored local environment and fixed-origin HTTPS auth
used stdin. No subscriptions, orders, publications or strategy replays.

Stop for discussion. Recommend moving to a versioned, audited SIP-volume pilot
for the frozen ten-stock history, preserving the previous series and residuals.
Declare corporate-action basis, full-day activity and decision-time availability
before admission; regular-session data requires a separate clock contract.
[Comparison report](research/p421-volume-exceptions-20261107-v1/results.md).

## 2026-11-07 — Full-day CSL activity reconciled; filtering and absent bars explain the gaps

Operator authorized one full-day follow-up, then discussion. Frozen CSL February
24, 2025, New York day; reused pinned bars/publication inputs and existing paper
and Alpaca access. Retained all raw responses locally outside Git. No new
publication, strategy replay, subscription or trading change.

Alpaca returned 14,681 records. Excluding 12 official price-reference records
leaves 14,669 eligible trades and exactly 413,821 shares, matching both IBKR's
14,669 historical ticks and Alpaca's daily bar. The published 413,800 is 21 shares
lower; compatible rounding for this day is not a new tolerance or a solution for
the 14 rounding exceptions in the original 50-stock-day comparison.

IBKR bars exclude 162,920 odd-lot, 6,501 average-price and 21,086 extended-hours
prior-reference-price shares, leaving exactly 223,314. All 931 IBKR minute bars
match unflagged ticks. Full-day evidence refines the earlier 33-minute inference:
71 flagged records are not odd lots. Alpaca's 242 present minutes match exactly;
205 absent minutes have no price-eligible trade but contain 36,439 eligible shares,
fully explaining the minute-to-daily gap. Never infer zero activity from an absent
OHLC bar or use filtered broker bar volume as full-tape activity.

Condition-size multisets and all clock bins agree across sources. Primary exact
second/price/size comparison retains 164 unmatched occurrences per side. Separate
exploratory diagnostics identify 153 one-second timestamp shifts and 11 $0.0001
price offsets; these do not become a qualification tolerance or alter source
values. No Alpaca update flags appeared; historical correction timing remains
uncertified. A one-day match does not qualify the universe or availability.

IBKR page three timed out amid farm disconnect/reconnect messages. One resumed
connection preserved completed pages and continued at the verified next whole
second. The terminal empty response and independent 1,001-tick backward sample
validate the ending boundary. Alpaca's saved complete response initially failed
a too-strict positive-size check on zero-volume official price markers; corrected
the validator and revalidated without downloading again. Preserved old runner,
failed manifests and both amendments. Twenty-two new and 18 prior payloads and
pinned input hashes verify; 23 focused tests, Ruff and whitespace checks pass.

Stop for discussion. Recommend the same activity reconciliation on the original
14 stock-days that failed nearest-100 rounding before field-specific publication
qualification. Do not overwrite the database with IBKR's filtered bar volume.
[Full-day evidence](research/p421-csl-trades-20261107-v1/results.md).

## 2026-11-07 — Alpaca sample captured; IBKR history recovered; volume filtering diagnosed

Used the Alpaca pair already stored in the ignored `.env`, without copying or
logging values. Retained a complete raw-SIP sample of 50 daily and 13,878 minute
bars for the frozen ten stocks across February 24–28, 2025. Every close agrees
with the pinned publication within half a cent; daily-volume differences have
median 0.006373% and maximum 0.049799%. None is exact, and nearest-100 rounding
leaves 14 exceptions. No post-result qualification tolerance was introduced.

Operator confirms no other IBKR live session. Bounded retries returned 1,004 CSL
historical ticks, five regular and five all-hours daily bars, and 931 minute bars.
The earlier session/IP messages did not recur; recovery cause remains unknown.
MANH/SPY frozen quotes returned 10089 additional API permission responses; actual
billing subscriptions were not inspected or changed. Warning 2188 did not prevent
older historical requests from completing.

In 33 complete minutes, total IBKR tick volume is 24,441 shares; excluding the
11,523 shares flagged as odd lots leaves exactly its minute-bar volume, 12,918.
All 23 Alpaca common-minute totals match all IBKR ticks. Its ten absent minutes
contain only flagged odd-lot ticks, totaling 2,303 shares. Treat this as a strong
local aggregation/eligibility diagnostic, not a full-day or universe-wide causal
claim. Daily reconstruction, corrections and historical availability remain open.

Saved all source responses locally outside Git. Eighteen payload hashes across
ten attempts, executed runner copies and pinned comparison inputs verify. Added
a replayable assessment runner; 35 focused tests, Ruff and whitespace checks pass.
Final Alpaca capture used the existing local proxy with verified HTTPS/IPv4;
each page succeeded on its first transport attempt. Earlier timeouts and exact
requests remain retained, with no network-setting or feed substitution.

Updated the plan, research state and Kanban. No registered strategy, shared asset,
publication or broker order changed. Stop after this item for discussion; proposed
next item is a predeclared full-day CSL February 24 trade-level reconciliation
before any broader historical-data expansion.
[Report](research/p421-alpaca-access-20261107-v1/results.md).

## 2026-11-07 — Alpaca dashboard ready; IBKR subscriptions/coverage rechecked

Operator completed Alpaca signup and reports Paper Trading ready. Browser
inspection timed out twice, so opened the existing masked local credential setup
window. Keys remain unentered as of this checkpoint; no Alpaca observations yet.

Operator asked to double-check paid IBKR access alongside Alpaca. Existing paper
Gateway port 4002 and server time verify, with paper managed accounts. A dedicated
read-only client requested three non-regulatory frozen quote snapshots; none
returned ticks, and MANH explicitly returned 10197 (competing live session).
A five-session CSL daily-history retry timed out after 40 seconds without an
explicit entitlement error; stopped remaining bar requests. A separate, declared
1,000-tick historical Time & Sales request for CSL February 24, 2025 explicitly
returned 10187 with the specific message "Trading TWS session is connected from
a different IP address", with zero observations. This actual message narrows the
generic permission-code label to session/IP conflict evidence; it does not prove
a missing paid data package.

Five compressed callback/result payloads and both executed runners remain under
the local IBKR source archive; hashes/counts verify. Two focused tests and Ruff
pass. These results do not establish absence of a paid subscription: billing
packages were not inspected, and username/API/paper sharing plus competing
sessions need clarification. Earlier 23 successful IBKR series remain evidence.
Current official documentation separately confirms historical trade filtering and
a three-year historical Time & Sales window; paid access does not automatically
establish the required volume contract. No subscriptions, live sessions, trading
settings or publications changed. Await local Alpaca credentials and operator
session clarification, then finish the bounded comparison and discuss.
[IBKR source-access findings](research/p421-alpaca-access-20261107-v1/ibkr-recheck.md).

## 2026-11-07 — Alpaca sample prepared; free account setup pending

Operator authorized the recommended source qualification and confirmed no Alpaca
account. No project or standard environment credentials found. Opened the actual
free Trading API signup for personal entry/email verification/MFA and asked the
operator to select Paper Trading afterward. Authentication remains with the user.

Prepared bounded historical raw-SIP daily/minute acquisition and source comparison
runners. Preserve literal historical tickers; refuse redirects, implicit feed
fallback, missing stock-days, duplicate bars and pagination loops. Credentials
use masked local entry and the existing new-file ACL helper, with no secret argv
or archived headers. Exact responses, token-free queries, capture times, executed
runner and hashes will be retained under the local Alpaca source archive. Existing
50-stock-day published/IBKR comparison inputs all pass pinned hash checks. Minute
clock bins retain 16:00 separately; no inferred volume scale or session certainty.

Asset reuse/dependency checks pass; no shared service or registered input changed.
Thirty focused tests and Ruff pass. Approximately 632 GB disk headroom available.
No Alpaca credential, market observation, new publication or strategy calculation
yet. The item is prepared but incomplete, awaiting account/key setup before the
access probe and frozen sample. Stop after that result for discussion.
[Preparation and protocol](research/p421-alpaca-access-20261107-v1/results.md).

## 2026-11-07 — Online alternatives to the unavailable TAQ entitlement

Completed the operator-requested primary-source search. Alpaca's historical FAQ
explicitly allows SIP queries ending at least 15 minutes ago without a paid
subscription; its plan table provides history since 2016. Recommend that bounded
first pilot with explicit `feed=sip`, subject to actual access and correction/
identity checks. Massive Developer currently lists $79/month for individual
access to ten years of trades, including condition/correction and TRF metadata.
AlgoSeek's daily product exposes full-day, market-hours and FINRA volume; request
the exact small-extract terms if needed rather than buying its advertised
$1,500/month full TAQ product. Databento remains secondary pending historical
venue/TRF coverage checks. Vendor documentation is not data qualification.

Retained the [sourced shortlist](research/p421-source-alternatives-20261107-v1/results.md)
and reused the frozen ten-stock/five-day request. No credentials read, new account,
purchase, vendor contact, market-data extraction, source substitution, shared
service change or publication. Documentation-only item; stop for source discussion
before a bounded acquisition. CRSP remains a separate daily comparison control.

## 2026-11-07 — Tushare assessed as a possible TAQ alternative

The operator suggested existing Tushare access. Read current official U.S.
daily/adjusted/catalog and permission documentation, reviewed the existing optional
adapter and searched registered assets. Reused the configured token reader and
verified HTTP helper; preserved the existing audited raw-volume asset and every
registered contract. Dependency preflight passed. No runtime/provider changes.

The first `us_daily` request failed at transport; `us_daily_adj` explicitly denied
permission. One bounded native Windows HTTPS POST retry passed the token via stdin
and returned all five requested CSL dates, February 24–28, 2025. The next WSO
request explicitly hit a one-call-per-minute limit. Stop on that response; do not
label rate limiting as missing observations or blanket denial. Ten-stock coverage
and independent price/volume agreement have not been checked.

Three compressed API responses (five market rows plus two errors), the failed
transport receipt, exact token-free requests, timestamps, checksums and executed
runners remain under `D:\systematic_trading_data\source-archives\tushare`.
No token was retained in output. Ten focused tests and Ruff pass; response/runner
hashes and row counts verify. Current U.S. endpoint docs expose daily OHLC, volume,
amount and VWAP, but do not certify consolidated venues, trade-condition rules,
corrections or full/regular-session volume. Do not assume A-share lot units or
historical availability. Tushare is a limited daily cross-check candidate, not an
established TAQ replacement. No catalog publication, qualified history or strategy
replay. Stop for discussion; the bounded CRSP comparison is still next.
[Assessment](research/p421-tushare-access-20261107-v1/results.md).

## 2026-11-07 — WRDS setup and source-archive retention

The operator supplied school WRDS access, requested the Python setup guide be read
and authorized saving the local password file. Read the authenticated guide and
checked standard Windows/home locations without displaying credentials: no file
was present. Prepared `scripts/setup_wrds_access.py` with masked local entry,
new-file-only writes, user/SYSTEM file ACLs, verified TLS, read-only/time-bounded
queries and reconnect validation. Uses the existing psycopg driver; an isolated
WRDS-package install was stopped at its older pandas dependency, leaving runtime
dependencies unchanged. Fourteen focused tests and Ruff pass.

The first direct login failed without saving a password; subsequent direct TCP
probes timed out. An explicit tunnel through the existing loopback HTTP proxy
successfully verified the WRDS certificate and reached the database's password
request. No global routing or TLS setting changed. A new local prompt is waiting;
actual login and CRSP/TAQ table access are not yet verified. No market rows were
downloaded, no existing catalog status relaxed and no strategy ran.

The operator additionally directed that every WRDS extract be kept locally to
build the research collection. Added this durable rule to AGENTS and the storage
policy, prepared `D:\systematic_trading_data\source-archives\wrds`, and froze the
existing 50-stock-day request by hash. Retain source rows, exact query/parameters,
capture time, source version, identifiers, row counts and checksums; deduplicate
identical payloads while preserving receipts. Protect the sole retained WRDS copy
from exploratory-output cleanup, keep credentials/licensed rows outside Git, and
require audit/publication before strategy use. Setup record:
[WRDS access](research/p421-wrds-access-20261107-v1/results.md).

Acceptance at 17:12 Asia/Shanghai: the operator reported approving phone
authentication. The initial database login succeeded and saved the password file;
two reconnect failures preceded successful saved-file read-only connections.
Windows ACL inspection confirms inheritance is disabled and only the user/SYSTEM
have access. Actual reads pass for `crsp_a_stock.dsf_v2`, `dsenames` and
`stksecurityinfohist`. Do not infer TAQ access from visible view grants: both
`taqmsec.ctm_20250224` and `mastm_20250224` explicitly refuse reads (42501), and
raw 2024/2025 schema usage is false. No permission workarounds were attempted.
Retained nine query payloads, two denied-query receipts and the executed runners
under `D:\systematic_trading_data\source-archives\wrds\access-20261107T091155271163Z`;
all payload hashes/counts and the runner hash pass. Latest local connection status
is updated; failed attempts remain. Stop after this completed access item. Next:
the bounded CRSP sample comparison and field/session definitions, with separate
TAQ source access still needed. No market observation rows or new publication.

## 2026-11-07 — Volume definition, scaling and availability review

Continued the next P4.21 item after the operator's platform fixes. Searched the
asset pool for volume/raw/constituent inputs and retained inspected version pins
and reuse decisions; dependency contract preflight passed. Reused the existing
governed reader and verified HTTP transport for governance evidence only.
No registered strategy, asset, shared service or executable fingerprint changed.

All 2,530 current rows have split multiplier one and raw volume equals source
volume. Fixed 0.01/1/100 scalings fail; fitted per-name constants still leave
43.6%–77.7% 99th-percentile relative discrepancies. All 759 existing all-hours
control volumes exceed regular hours yet remain below the publication. Documented
price/volume sale-condition differences support separating their qualification;
they do not certify either provider's exact coverage. Four historical Nasdaq
probes returned zero rows; the recent control returned three.

Prepared a reviewable consolidated-activity field contract and 50-stock-day
source request. Preserve the prior-close cutoff: full-session volume including
after-hours trading must be from an earlier actually available session, with
the complete activity stencil shifted together. Current captures do not establish
historical publication availability. Thirty-two focused tests pass. Kept compact
diagnostics, sources, asset reuse review, protocol, request and runner; classify
public-probe/rendered outputs as disposable after closure while earlier broker
evidence stays protected. No new publication or strategy replay. Stop for
discussion; matching-source access and earlier qualification reviews remain open.
[Report](research/p421-volume-contract-20261107-v1/results.md).

## 2026-11-07 — Economic and EIA transport incident

The operator reported six November 6 ALFRED snapshots failing with connection
closes/timeouts and EIA petroleum acquisition failing with URLError. The catalog
was 16 snapshots behind (2,576/2,592). A read-only exact-URL probe reproduced the
IPMAN timeout in urllib while Windows curl/Schannel returned the 4,835-byte
response in 1.08 seconds; EIA's stocks and balance files were responding on both
transports by the probe. Probe bytes were not used as strategy inputs.

Dependency preflight passed before the shared recorder change. Economic CSV
acquisition now opts into the existing verified native fallback after bounded
transient retry exhaustion. EIA now uses that same reader instead of one direct
urllib attempt. URLs, proxies, TLS verification, response bounds, raw capture,
vintage/actual-first-seen semantics and publication audits are preserved. Permanent
certificate/authorization failures still fail closed. Stopped the dashboard and
dispatcher through the guarded launcher before changing calculation-hashed code.
105 focused tests and Ruff passed. Recovery uses the application's capture,
publication, calculation and native-validation services; deployment acceptance is
recorded below once complete. Evidence: `var/maintenance/recorder-transport-20261107/`.

Acceptance at 14:23 Asia/Shanghai: fallback initially also encountered transient
curl timeout/connection failures (exits 28/35). The recorder retained those failed
attempts and respected its five-minute identity cooldown; ordinary bounded passes
then published all 16 missing snapshots. Economic catalog
`f21e17826dada265b319a159f0fc8f77de5f7b4282968c8378888f9bc6ba4170` is complete
at 2,592/2,592 with zero recorder failures. All new first-seen timestamps are
November 7; none was backdated. Petroleum reacquisition passed all three file
audits and was unchanged, preserving its prior publication; both EIA products
are current with no recorder errors.

Calculation `21e223e286c5d7a4c4199eec9f3a025d2f8d48d5b23e587e1aaa6d2d4c45d1a6`
and serving `433baec48a7dbd6f58c82f7b22cbad70e28c96ceb1d98ecff006d0b1e11c3d63`
passed all nine native checks on attempt 1. All ten retained report NAV arrays
and current allocations exactly equal the prior `ea53d68a...` publication.
The 14 automatically monitored signals remain available and BroadTrend reaches
November 6. Restarted with the normal launcher: dashboard PID 26260, dispatcher
PID 18120. Live APIs show empty errors, `strategy_stale=false`, November 6
price/NAV/allocation-comparison dates, complete economics and clear EIA status.
Regular startup lanes remain running; the unrelated broad-stock coverage backlog
is outside this incident. No allocation, promotion, approval or broker-guard change.

## 2026-11-07 — Governed asset pool and automatic signal monitoring

The operator requested mandatory retirement checks, a separate reusable pool of
time-series/signals/rolling models, composite-driven maintenance, an inspection
workspace, and reuse-first future development. They also identified BroadTrend's
absence from signal monitoring and required every new tracked signal to appear
automatically. Implemented a versioned asset DAG and decomposition for the 15
registered composites, recorded reuse reviews, demand/lifecycle receipts and
automatic signal-panel discovery. Strategy archive now records/revalidates its
impact, including continuing/newly idle assets. Asset retirement is an independent
audited, idempotent transition guarded against membership/allocation changes and
all retained consumers; no physical evidence deletion is implied.

BroadTrend now computes reusable per-ETF signal history once and passes it into
the unchanged capital-allocation replay. Its actual states, scores, adjusted
prices, stops and shadow NAV are published for inspection, with prospective
next-open completed-label diagnostics. No cross-sectional IC substitution or
unapproved effectiveness threshold; the short prospective evidence is explicitly
insufficient. Existing legacy forecasts expose lineage and diagnostic gaps,
rather than pretending all have independent observation publications. Shared data
acquisition and paper/live/approval safeguards remain unchanged. Validation and
served-publication evidence follow below when deployment completes.

201 focused tests passed with one existing optional integration skip; Ruff and
assembled Strategies/asset-page scripts pass. Tests include new-signal automatic
discovery, required monitoring/reuse contracts, shared-demand release, retained
archived consumers, stale reviews and concurrent membership protection, actual
BroadTrend observations, uncompleted-label exclusion and unchanged frozen policy
replay. Before deployment, an already-running worker loaded a new monitoring
module with the old BroadTrend module and failed with `fast_up`; revision
`617f25ed58c2ff74903aca55af611556676a4bb85db0ffd26b2a9082bda5ff90` was not
published and prior complete results remained served. Stopped dashboard/dispatcher
through their guarded launcher. The consistent source rebuild is
`77c285cc44f96e270295198ee2ac00636c074c0851e986a0a30c4d1c2da232d7`.
Live read-only preflight blocks BroadTrend signal retirement and shows its two
exclusive assets becoming idle on report archive. Membership remains revision 7,
asset lifecycle revision 0. Evidence: `var/maintenance/strategy-assets-20261107/`.

Final acceptance at 13:08 Asia/Shanghai: all nine native runs passed on attempt 1;
calculation `77c285cc44f96e270295198ee2ac00636c074c0851e986a0a30c4d1c2da232d7`
and serving `6c5c6e6547f34a8223f84cf6f5329dfce8a2daa36641ba3003da0fb56fc9cdc8`
are published. All ten retained report NAV arrays and current allocations equal
the prior `7a167fe9...` publication exactly. Registry
`aa7422b10ed6276361397829d94d66243c29cfb06d1895ff8a4c53b0f26ea816` resolves 21
required assets and 14 automatically monitored signals from 22 definitions.
BroadTrend observations reach November 6: 20/51 next-open long intents and four
completed prospective daily labels. The aggregate signed next-open return mean
is 0.017993% gross, a descriptive diagnostic with no effectiveness claim. Real
browser verification covers current states, a 260-session GLD chart, the required
asset retirement blocker, automatic signal-panel entry and the strategy archive
dialog's mandatory impact review. Cancelled the preview; no lifecycle write.

Restarted through the normal launcher: dashboard PID 23940, dispatcher PID 31428.
API errors are empty, `strategy_stale=false`, prices/NAV/allocation comparison
reach November 6, membership revision remains 7 and asset lifecycle remains 0.
Operations warmed; research and archive workers are still initializing. This
accepts the asset/retirement/monitoring changes, not the unrelated broad stock
coverage backlog or all startup workers. No execution/promotion/approval change.

## 2026-11-07 — Strategy dependency contracts and retirement impact

Following the hidden FX-publication dependency incident, the operator requested
explicit dependency tracking so changes and retirement cannot silently break
other strategies. Added a checked-in registry for all 15 executable strategy
contracts, with recipe parents, shared services, required report benchmarks,
continuing-monitoring requirements and optional comparisons. Executable fields
are fingerprinted separately from display names/prose. Dependency checks reject
missing references/providers, cycles and changed existing-version contracts;
new behavior requires a new version and explicit consumer migration.

The calculation plan binds dependencies before work, rechecks before publication,
and stores the resolved receipt plus registry snapshot in the atomic publication.
M1/FR25-only membership now schedules its USD reference replay even when both
older USD reports are archived. Internal dependency results cannot advance an
archived report or restore monitoring. BroadTrend discloses an unavailable
optional FR25 comparison. Lifecycle writes recheck dependency identity under the
existing membership/allocation guards and retain the receipt in their audit event.
Affected allocation readiness and preparation also validate the pinned contracts.

The Strategies page has a read-only dependency/impact panel and API. Impact
includes monitored/funded/SOTA/pending roots and retained archived consumers;
archiving preserves recipes, while recipe removal or incompatible modification
requires migrating consumers first. Shared publisher ownership remains independent
of report membership. This does not pin disposable historical generated artifacts.
Added `scripts/check_strategy_dependencies.py`, developer preflight instructions
in `AGENTS.md`, and `docs/strategy-dependencies.md`.

235 focused tests passed with two existing optional integration skips; Ruff,
all 15 contract pins and assembled Strategies-page script compilation passed.
The initial rebuild revision `0d3c9ca31931059e5a32b470fdbd995c0ebd3e9c4be83a64f1233f3e3ce35ee3`
was deliberately stopped before publication when final review identified that
archived consumers also needed explicit retirement impact. Stopped only the
verified recovery process tree; preserved its partial evidence and log. The
expanded archived-consumer regression passes, and the final rebuild is running.
Evidence: `var/maintenance/strategy-dependencies-20261107/`.

Final revision `7a167fe9eac3de655e649ab20edda5bfd5d985833266b1ea85b5e2d29b4eeded`
encountered another native LEAN `ObjectActivator.Clone` failure in M1 attempt 1
(`IndexOutOfRangeException`, followed by an incomplete synchronized slice).
Eight other native cases passed. The original failed receipt is retained.
The existing bounded attempt service reran the identical M1 manifest
`ee35ac3fb3cddd0926ca323c3ff7df7b803b28a196cc99dd3858f52877069888`
at attempt 2, with the same 16-CPU limit and unchanged engine; parity passed
without differences. All nine cases now have successful receipts. The normal
application publication resume reuses verified evidence and retains all source,
membership, dependency and native checks. This repeats the earlier native cloning
incident; investigate the engine's concurrent cloning/cache behavior separately
before treating bounded retries as a permanent reliability solution.

Publication resume completed. The atomic dependency snapshot verifies registry
hash `38ce50167a735bbe8123529031f1e3c2fc1f7eea2b05cd1c7b523a03842fadc4`,
with 12 executable definitions required by this run (15 registered overall).
Serving version `58c4eeb7c93064d59dbe2299c30742fe25a1c62f95b7513002e4723df6cd350a`
is current after guarded restart: dashboard PID 2704, dispatcher PID 30160.
At 12:23 Asia/Shanghai, API errors are empty and `strategy_stale=false`;
expected/prices/NAV/allocation comparison all reach November 6. The theoretical
NAV remains exactly CNH 818840.6648723571705201472151, matching the repaired
pre-dependency publication. The real browser verifies the dependency panel and
the legacy-base removal blocker for five protected and six archived consumers.
Membership revision remains 7; no monitoring, allocation, approval or broker
authority was changed by inspection/deployment. Operations warmed successfully;
research is running listed-daily acquisition and archives are still initializing.
Their startup notice remains subject to the existing guards. This is not an
assertion that the separate stock-coverage backlog or native engine race is solved.

## 2026-11-07 — Operator alert markup and allocation CNH cutoff

The Operator page inserted `ALERT_JS` before its opening script tag, exposing
the source as visible page text. It now inserts the alert inside the script;
the assembled-page parser regression checks that it appears once as executable
script and never as visible content. All four assembled scripts compile.

The allocation theoretical chart stopped at October 30 although FR25's USD
NAV reached November 6. Audited FX capture files already covered November 6,
but `governance/fx-usd-cnh` remained at its October 30 publication: publishing
was a side effect of loading the older CNH strategy, which had been archived.
The USD-only calculation path now audits and publishes the same observed FX
independently. M1/FR25-only membership also includes the FX version in its
calculation revision. Publication rejects an FX revision change during replay.
Exact-date conversion, raw-leg validation and source hashes remain required.
The allocation comparison now discloses a truncated CNH conversion endpoint
instead of silently ending there. Missing rates are never carried forward.

148 focused tests passed; one legacy ClickHouse integration test was skipped under its
existing environment gate. Ruff and diff checks passed. Tests cover M1-only
monitoring, new-FX invalidation, rejected raw-leg mismatches, exact-date gaps,
source tampering, allocation comparisons and Operator behavior. Recovery is
running through the application services with the dashboard/dispatcher stopped
to prevent concurrent publication. Evidence and the one-shot main-guarded
launcher are in `var/maintenance/operator-display-20261107/`.

Recovery completed with nine successful native parity cases and no differences.
Calculation `24baa3fe16ef1eed388863161a948642afe3c261b80ec8d1f9a69bb6269df211`
and serving `cf1e2605ae3a735a015ec0a98441af6148047e1e0cb2b77961405c954e0243fa`
use FX publication `18286d485ee8ddec1c71d95e80763d8c690e04b5f9b1ad6db0f9fd8d072e358e`.
Guarded restart restored dashboard PID 25628 and dispatcher PID 6848. At 11:56
Asia/Shanghai, API and real browser both show the allocation comparison and
current FR25 period through November 6; latest theoretical NAV is CNH
818840.6648723571705201472151. The warning renders as a warning rather than source
text. Calculation errors are empty, prices/NAV reach November 6, and allocation,
approval, reconciliation and broker guards are unchanged. The operator requested
general dependency tracking and modification/retirement safeguards; implementation
continues under `docs/strategy-dependencies.md` and the new Kanban item.

## 2026-11-07 — USD vintage timeout repair

The November 6 update failed before replay while `refresh_usd` fetched ALFRED
DTWEXBGS vintage November 5. The single urllib request timed out or lost TLS.
This was a separate acquisition path from the issuer/economic recorder repair.
Repeated Python requests (including an ICSA control) failed through the local
proxy, while Windows curl 8.21.0/Schannel retrieved the identical USD URL in
3.26 seconds, HTTP 200, 104938 bytes, with certificate checks enabled.
The precise upstream/interoperability cause remains unconfirmed.

USD acquisition now uses bounded retry/size handling and, only after transient
retry exhaustion, one bounded native Windows HTTPS GET with the same URL,
headers and urllib proxy routing. Curl configuration files and non-HTTPS
redirects are disabled; certificate/HTTP-denial errors do not trigger fallback.
Partial/oversized/failed responses never become archives or publications. Errors
identify DTWEXBGS, vintage and signal-close dates. Raw hashes, actual retrieval
times and the existing vintage/availability audit remain unchanged.

41 focused tests and Ruff pass, covering timeout recovery, retry exhaustion,
native routing, TLS failures, size limits, partial responses, wrong vintages,
archive tampering, idempotence and existing USD strategy/freshness contracts.
The app published the November 5 USD vintage for the November 6 signal close
as `2377ce5e6343c8294c2af8747558a3116e2c7975d3eacfd2955184213886b568`.
Last underlying observation is October 30, within the unchanged 14-day gate;
retrieval occurred November 7, not backdated. Finished the one-shot app services
with dashboard/dispatcher stopped to avoid competing catalog writes. An initial
stdin recovery launcher could not spawn Windows model workers; replaced it with
the retained `recover.py` main-guarded launcher. No publication was bypassed.

Application calculation `883587fa22171fb80760e0782b919043f4d2cf851e6f60496293d7b690dd9805`
completed November 7 at 11:34 Asia/Shanghai. All nine native cases passed parity
on their first attempts. Serving and decay services completed; restarted dashboard
PID 28392 and dispatcher PID 4564 through the normal guarded launcher. The API
serves `3ccd28723c611180ae07e734031ad5a88db753d7e96b4c169021799a3bb327ed`,
expected/prices/NAV November 6, `strategy_stale=false`, and no calculation errors.
All six current reports, including BroadTrend, reach November 6. Conditional FR25
remains October 12 historical-only. No strategy definition, membership, allocation, approval policy or broker guard
changed. Existing broader stock-coverage and historical-report limitations are
not whole-platform health acceptance. Evidence:
`var/maintenance/strategy-timeout-20261107/`.

## 2026-11-06 — Repair strategy recorder transport and shared ETF admission

The operator reported TLS EOF errors in research ETF/ICSA acquisition, missing
XLE admission and strategies stale at November 4. Verified XLE already had
November 5 audited prices but its audit lacked `research_recorder`: the shared
price publisher replaced that metadata when refreshing an admitted fund.
It now revalidates the pinned issuer contract against the new source and keeps
the original admission timestamp/hash. The research recorder checks the actual
published admission before skipping current prices, and labels errors by fund.

Issuer and economic reads retry transient EOF/reset/timeout/temporary HTTP
failures three times with bounded backoff and response sizes. Certificate checks,
configured proxies, raw capture, identity/coverage/adjustment audits and historical
availability restrictions remain enforced. Fresh requests succeeded through the
existing local proxy; its intermittent upstream disconnect cause is unconfirmed.

113 relevant tests passed, including shared/listed refresh, prior-review
preservation, bounded retries, certificate rejection, partial-body discard,
M1 completeness and signal freshness. Ruff and diff checks passed. Reloaded the
dashboard through its normal guarded launcher; native services remain in use.
New XLE publication `157b854b4730423ef2489110235437f21cf5eb669d829e2e07dd8b6234f24607`
passes the application's 14-constituent input loader through November 5.
ICSA vintage November 5 is published; economic coverage is 2576/2576.
At 00:26 Asia/Shanghai on November 7, application replay and serving verification
completed: prices and NAV/held weights through November 5, `strategy_stale=false`,
no calculation errors. Calculation revision starts `61c94f2f35e4`; serving version
starts `853ba4a8949f`. All nine native cases pass parity. One 14-ETF risk-parity
attempt failed when concurrent LEAN `ObjectActivator.Clone` cache writes raised
`IndexOutOfRangeException`, resulting in an incomplete initial data slice.
Retained that failed attempt and used the existing separate bounded retry with
unchanged pinned inputs: 2727 NAV points, 1823 fills and 131 decisions matched
without differences. No engine patch or validation bypass. Track this engine
startup race for a separately validated reliability repair if it recurs.

The broader listed-price publisher rejected its older snapshot when the repaired
XLE catalog committed; its optimistic guard preserved the newer evidence.
Finished the one-shot recovery through the application's calculation, serving
and decay services with the dashboard stopped, then restarted the dashboard and
dispatcher through the guarded launcher. Normal acquisition resumes. Five
current reports reached November 5; BroadTrend remains November 3 (separate
catch-up), and conditional FR25 remains October 12 historical-only. Broad stock
coverage is still degraded; do not describe the entire platform as healthy.
Evidence: `var/maintenance/strategy-refresh-20261106/`. No strategy definition,
membership, allocation, approval policy or broker guard was changed.

## 2026-11-06 — Independent IBKR histories captured and reconciled

After the operator restored the session, captured ten TRADES and ten
ADJUSTED_LAST histories through a dedicated paper client, with 253 matched
sessions each. Retained three additional all-hours TRADES controls for CSL,
WSO and XPO. 2,529 of 2,530 closing prices agree within half a cent; the sole
exception is MANH on June 24, 2024 (241.47 versus 241.48). Maximum adjusted
daily log-return difference is 0.414 bp. Regular-hours broker-volume median
ratios range from 31.5% to 68.7%; all-hours controls narrow but do not resolve
the gap. Opening-price differences reach $2.00 (FIX, July 25, 2024).

Source definitions and filtering need explicit field-specific dispositions.
Kept all prior action/identity reviews. No publication or research replay;
closing-price agreement cannot establish historical availability. The initial
collector stopped prematurely on advisory 2188; the attempt is archived and
the collector now waits for completion while retaining the warning. All 23
successful requests reached completion. Twenty-six focused tests pass; hashes,
session coverage and report values were verified. No orders or operational
configuration changes. Preserve broker source/receipt evidence while this
qualification is active. Stop after this item for operator discussion.
[Report](research/p421-ibkr-reconcile-20261106-v1/index.html).

Operator requested a commit/push checkpoint. Packaged this completed comparison,
its compact evidence, runners and tests; byte-preserving Git attributes protect
the evidence hashes. Rendered reports and raw/private broker receipts follow
the existing local-storage policy. Separate daily-refresh repair remains active.

## 2026-11-06 — Ten-stock qualification reached the data-access gate

Completed the evidence checks for CSL, WSO, MANH, RPM, UTHR, XPO, FIX, FLEX,
CASY and RS. Twenty SEC periodic filings corroborate listing identities.
All ten filed ISINs passed the existing paper-only broker contract verifier.
Each published 253-session window and December valuation check passed.
Raw OHLC agrees across captures for ten names and raw volume for eight.
The older WSO and XPO publications withheld raw volume.
No new publication qualified. IBKR historical data failed with error 162
reporting a trading session at another IP, while public Nasdaq returned no
required-window records. Asked the operator about releasing the other session.
Prepared a ten-instrument historical extract request. Independent daily
comparison, dated identity continuity and earlier source reviews remain open.
Nineteen focused tests passed. Stopped for discussion.
[Report](research/p421-ten-qualification-20261106-v1/results.md).

## 2026-11-05 — Classified remaining MDY historical coverage

Completed the authorized inventory of 320 review positions and nine unavailable
positions using the frozen December filing and November 3 price batch. There
are 295 complete published windows (71.84% of MDY equity value), six complete
comparison candidates excluded by identity matching (0.87%), four documented
later-ticker candidates (0.68%), and 24 gaps in the checked publications (5.12%).
Retained the published reviews. The missing-history queue needs security-aware
archive/alias checks before acquisition. Next discussion is a ten-holding
qualification pilot from the complete group, worth 5.35% of equity value.
Seventeen focused tests passed. Stopped at the requested discussion checkpoint.
[Inventory](research/p421-mdy-inventory-20261105-v1/results.md).

## 2026-11-04 — Diagnosed the five largest MDY price reviews

WSM, ILMN, EME and IBKR have 253 complete sessions in the pilot and inherited
earlier conflicts. EMCOR's two December 2012 dividends reconcile to the later
adjustment. Illumina's 2024 GRAIL distribution is encoded as a vendor split
factor. Pure Storage's PSTG record stops in 2020, but the later P history
has the full window, a matching filing valuation and a documented CUSIP
transition. Separate Pandora's earlier use of P. Retained all existing price
reviews. Propose a weighted inventory of the remaining 320 review positions
and nine unavailable names before a broader backfill. Stopped for discussion.
[Diagnosis](research/p421-mdy-audit-20261104-v1/results.md).

## 2026-11-04 — December 2024 constituent filing pilot

Completed the operator-authorized P4.21 pilot and stopped for discussion.
Mapped all 29 equity funds, captured 16 original December portfolios, verified
their daily public dissemination records, and found zero amendments in the
releases through 2026 Q3. January and February monthly decisions had no
December filings available. March 3 had 16. All 3,687 positions and fund
balance sheets were retained. Of 3,629 common-equity lines, 315 had a dated
candidate symbol and a complete 253-session audited price/volume window.
None had a certified price-side security identity across that window. MDY
disclosed all 401 tickers and only 17.92% of equity value had complete windows.
Historical replay remains blocked. The discussion point is whether to inspect
MDY's largest review-status prices before extending the holdings history.
[Report](research/p421-quarter-20261104-v1/results.md).

## 2026-11-02 — Restore the unavailable approval workflow

Operator reported a grey approval button for pending proposal `9350e7454cc8`,
seven orders scheduled for November 2. The existing browser retained the earlier
proposal but displayed Execution records unavailable / Failed to fetch. Port8000
had no listener and the old dashboard/dispatcher evidence ended November1.
The reason the previous processes stopped is unconfirmed.

PostgreSQL application-relation read readiness passed. The normal guarded
dashboard launcher verified the paper Gateway API and started dashboard PID10524
and dispatcher PID28588 at21:51 Asia/Shanghai. Broker reconciliation subsequently
matched with no position or execution breaks. Verified the existing browser at
21:57: proposal selected, Ready for review, approval enabled, reconciliation
Matched. Proposal remains pending with zero broker records; no decision, reset,
order submission, policy change or guard bypass was performed.

Preserved prior logs/policy/reconciliation and captured after-recovery API evidence
under `var/maintenance/approval-unavailable-20261102/`. No application source
behavior changed, so validation used database/broker probes, API reads and actual
browser readiness rather than new tests. Separate host-interruption, analytics
progress and stopped/stale recorder warnings remain outside this button repair;
do not describe the whole platform as healthy. Investigate the stopped-process
cause if it recurs. Existing unrelated working-tree changes preserved.

## 2026-10-29 — Backtest N15, then operator-requested N20/N30

Completed fixed N15, then the operator-requested N20/N30 extension with unchanged
63/252 strategy ranks, daily symmetric-HMM policy, monthly capital, cash and costs.
N30 improves diversification and later Sharpe; it does not repair weak selection.
Equal monthly net return / Sharpe: later N15 18.15%/.776, N20 13.84%/.682,
N30 16.72%/.917; earlier −4.19%/−.217, −4.53%/−.269, −4.03%/−.251.
Unranked full pool: 17.50%/1.144 later, −1.13%/−.049 earlier. N30 passes
8/12 guarded comparisons versus N15, 0/12 versus unranked. No width is optimal
or promoted. N fixed by operator; prior proposal to search6/10/15/20/30 deferred.

N30 averages16.51/15.35 active ETFs, still45%/49%cash. Strategy-risk parity
reduces concentration but gives10.77%/−3.90%return. Dynamic10%L1 has a width
interaction (one sleeve cash flip=2/N); more trading offers no stable replacement.
Raw-price rank/hold controls have better returns but more exposure/drawdown;
future isolation should separate rank source from daily gate with matched cash.

Post-fit252day warmup makes funded periods2024-02-01..2026-10-16 and
2021-01-04..2022-12-30; repeatedly inspected development evidence.226portfolio
cases,612exact shadow matches,20tests,five native accounting fixtures. All100ETF
charts, three widths, dated ranks/fills and full attribution. N30 weakest actual
equal contributors CPERlater−.960pp/PPLTearly−1.187pp; risk WEAT/GLD. Weakest
shadows TLT−18.56%/MCHI−31.99%. No production, monitoring or broker changes.
[Width comparison](docs/trend-sleeve-width-2026-10-29.md) ·
[N15 methods](docs/trend-sleeve-portfolio-2026-10-29.md).

## 2026-10-29 — Close single-ETF exploration; specify monthly strategy ranking

Operator ends this research direction, requests lessons, one selected algorithm,
full math/flowcharts and limitations, then clarifies continuous strategy records,
monthly top-N membership and daily member buy/sell signals. Larger N should be
examined for diversification. No further reviewer tuning requested.

Retain entry-value B as exact alias `symmetric-trend-sleeve-v1`: symmetric fast
HMM, two Kalman filters, fixed per-ETF policy, selected simple thesis exit and
closing protection. This is transparent research continuity, not a proven best
strategy; original fixed detector has stronger later medians. Standing stops
remain separate. Chosen Sharpe medians .392/.322, cumulative12.35%/7.38%.
Weakest CORN later−23.25%, MCHI earlier−34.29%, with dedicated figures/all charts.

Prepared23 equations,2 flows,102 exact snapshots and612 baseline-return matches.
Pinned published inputs verified; no fitting/new prices. Historical Oct16 rank
preview uses63/252d strategy return/Sharpe, equal percentile score,N6/10/15/20/30,
EW/ERC. All51 risky ETFs considered; EMB short variancezero leaves50rankable.
N15 illustrative: EW40%invested/60%cash; ERC59.73%invested and22.29%capital SHY.
Larger N alone does not establish diversified exposure.

Next: month-end selection/capital, next-open fills, daily member signals,
continuous unselected shadow records, no state reset/cash redistribution.
Strategy covariance uses50%diagonal shrinkage/5%annual volfloor. Monthly primary,
separate10%cash-inclusive target-change control. Select N in prior chronological
validation, preferring largest near-best plateau; show full curve. Require causal
post-fit ranking warmup, actual netted fill/cash accounting, costs charged once,
full-pool controls and chronological robustness. No portfolio performance,
monitoring, promotion, allocation, broker or live change in this synthesis.
[Full specification](docs/trend-sleeve-synthesis-2026-10-29.md).

## 2026-10-29 — Historical-data outage and guarded storage recovery

The operator reports a connected IB Gateway but stale strategies and no recovered
orders. Read-only account/server-time callbacks and contract resolution succeed.
USD/CNH (resolved conId 113342317), EUR/USD (12087792) and SPY (756733) each time
out without historical daily bars. Gateway's own display confirms apachmds ON
and cashhmds/ushmds OFF; API connectivity does not establish historical-data
availability. Diagnostic evidence is saved in
`var/live/ib-diagnostics-2026-10-29.json`. The independent 20-second probes agree
with the earlier 45-second USD/CNH timeout. No orders were sent by these probes.

An independent admission failure blocked calculations at 38.8 GiB of generated
artifacts against the existing 40 GiB limit plus 2 GiB work reserve. Temporarily
paused the existing paper policy (23 -> 24), operator/dispatcher and backup/sync
writers. Applied the existing guarded retention CLI with sealed manifest
`var/maintenance/incident-20261029-tracked.json` (SHA-256 d13ba2c33d9586aab209f9d53adecb932e61720d2637dbfcd521d99a2eb9ac90).
Retired 137 unused attempts older than seven days and one superseded complete
calculation, reclaiming 24.897 GiB. Verified all 138 immutable receipts and native
PostgreSQL retirement rows. Generated footprint is now 13.907 GiB and admission
passes without changing limits. All 16 existing protected directories remain;
the seventeenth protected reference was already retired on October 17, as its
prior receipt confirms. Latest two complete publications, membership and allocation
control snapshots are unchanged. No audited history or broker evidence was retired.

Restarted dashboard PID 82036, dispatcher 43096, database sync 68592 and backup
71512; temporary stop/pause markers are cleared and local recovery is running.
Fresh reconciliation at 2026-10-28 16:26:20 UTC matched the paper account with no
warnings or breaks. Restored the same DU8959779 account, allocation binding and
CNH 1,000,000 cap through the audited policy API as revision 25. Requested an
application-owned strategy refresh. Published strategy prices and NAV are still
October 19 versus required October 27; queued refresh is not verified completion.
The last observed historical farm status remains disconnected. Existing unrelated
NAS backup timeout and broad daily/intraday coverage problems remain visible.

Computer Use reported an Escape stop. After the operator explicitly authorized
continuing interactive work, it still rejected the next call as stopped, so no
further UI calls were made. The proposed market-data reconnect shortcut was not
sent. Next resume interactive Gateway diagnosis, verify historical bars, let the
app ingest/audit and calculate current inputs, then verify normal paper recovery.
Do not claim the order incident fixed end to end. Compact retention, reconciliation,
policy and runtime verification is in `var/maintenance/incident-20261029/`.

## 2026-10-28 — Activate the rebalance repair and verify remaining blockers

The operator reported no resubmission since October 21. Inspection confirmed
that commit 8874c49 had never reached the running application: dashboard PID
24488 and its management service started October 20, and served OpenAPI lacked
the new cancellation route. The October 21 batch still had only synthetic missed
records. The last actual broker submission remains October 19 at 16:50:27 UTC.
Offline implementation and Git publication had not completed operational recovery.

190 focused tests passed on the current checkout, including disposable native
PostgreSQL, residual recovery, auto approval, management, UI and strategy contracts.
Paused existing paper policy revision 21 via the audited API (revision 22),
restarted the operator stack using its native PostgreSQL/Parquet launcher, and
verified new dashboard PID 67664 / management start 2026-10-28 16:04:53 UTC.
Fresh broker reconciliation matched. Restored the same account, allocation and
CNH 1,000,000 cap via the ordinary policy API as revision 23. Live stays disabled;
no allocation change, target substitution or forced order was performed.

The running repair persisted the October 21 objective as outstanding with its
effective October 16 target date, exposed pending age/retry conditions, and recorded
an automatic recovery attempt at 16:05:43 UTC. The attempt blocks on stale model
publication: FR25 prices through October 19, model batch 9ce26f663281, required
audited batch a58f943cb77f. The app's calculation workers restarted and are catching
up; their previous source-change/restart error is no longer present. This does
not yet establish a current verified strategy calculation.

Alignment also requires October 27 USD/CNH and HKD/CNH, both last observed October
21. An independent read-only USD/CNH request with a 45-second timeout still failed;
IB reports cashhmds and ushmds disconnected despite working account reconciliation.
No successor was produced and submission attempts are unchanged. Next restore
Gateway's historical-data connection, allow normal audited acquisition/calculation
and paper-policy retries, then verify the successor and broker evidence. Do not
claim end-to-end recovery until those steps pass. No Gateway login/2FA or data
freshness guard was bypassed. Existing unrelated research changes remain intact.
Compact before/activation/after evidence and prior error-log tail are retained in
`var/live/recovery-activation-2026-10-28/`.

## 2026-10-28 — Coherent decision review; consistency without broad trading gain

Operator authorizes testing the proposed shared-value/evidence-change direction.
Completed per-ETF price and price/volume forecasts of the same next-session
underlying return, independent of held/cash state. Purged expanding validation
chooses constant/ridge; only nonconstant >0.5% MSE improvement with two winning
folds activates review. Fixed .05 action margin/.10 evidence change, original
standing protection, recovery handoff including pending delayed buys. No online
coefficient resets or post-evaluation retuning. Protocol SHA256
0d6536c40954294011db18ae7aae33ec5f65302204d2c869f8356ff055a4c459;
same verified published audited batch and adjusted OHLC/raw volume. One-session
target is not a Bellman value or actual stop-clipped PnL. Reused eras are
development evidence; reviewer independence does not make the parent fully nested.

1,836 main/816 diagnostic cases, 52/50 ETFs. Both challengers fail all 12
era/friction gates. Median Sharpe A/B/C later .402/.397/.402, earlier all .312.
Just five asset/era/model fits activate; each worsens evaluation forecast MSE
versus constant. XLU B improves return 24.27%→48.55% later, 23.01%→35.41%
earlier; all cost/delay return comparisons positive, but later harshest margin
only .30pp and earlier 10bp no-delay Sharpe/DD worsen. ITA C 38.48%→19.72%:
October12,2023 entry sold October20 at−2.31% versus A January10,2024 at+10.56%.
LEMB B/MBB C also worsen. WEAT−15.98%/GLD+52.22% preserved via abstention,
not active improvement. CPER/IWM nominated windows remain+10.00%/−9.64%.

Weakest CORN later−22.73%, MCHI earlier−34.96%, both disabled and unchanged.
CORN July19–31,2023 loses6.27% after fast rebound inside slow decline; MCHI
June29–July8,2021 loses8.75% including gap through active stop. All ETF charts,
exact date selection, formulas, strongest/weakest inspection images retained.
42 focused Python tests, 306 offline chart combinations, 612 exact parent and
disabled controls pass; ledger error5.55e−15. Native Windows LEAN accounting
CPER/IWM/CORN later and MCHI earlier matches independent reference to$0.
Synthetic clocks do not verify execution/inference; browser layout not certified.

Keep the research baseline. Next examine trade-thesis horizon and temporary
pullback versus failure, preserving coherent decisions and abstention. No
portfolio overlay, monitoring, promotion, broker or live change.
[Results and recipe](docs/coherent-review-results-2026-10-28.md).

## 2026-10-28 — Train the reviewer; reject inconsistent decision values

Operator authorizes training the reviewer. Completed per-ETF price and price/volume
protected-path regressions, episode weighting, chronological reviewer calibration,
training-selected margins and HMM recovery handoff. Frozen protocol
38a22ef38f411fe536aead6b686ef7c3b974cf3d3ab057b4b1490360068a66c9;
same verified audited published batch, adjusted OHLC/raw volume. Parent HMM uses
outer-training snapshot during internal calibration; not fully nested validation.
Historical evaluation is repeatedly inspected development evidence.

1,836 main/612 diagnostic cases across 52/50 ETFs. Both challengers fail all 12
era/friction gates. Later median Sharpe A/B/C .402/.241/.251; earlier
.312/.202/.182. C recovery counts 704 later/544 earlier, unlike previous inactive
review, but net outcomes worsen. DBA +24.93%→+50.18%, SLV +50.80%→+114.63%, while
GLD +52.22%→+6.65%. SOXX price-only +76.82%→−52.36%; C disabled by training.

Weakest C WEAT later −45.79% versus A −15.98%; constant holding value −.45974
and positive recovery value create 315 one-session trades, 312 recoveries, annual
fee drag 834 bp. GLD's constant holding value −.79972 cuts all 35 completed trades
at the following open. Recovery targets assume no learned exits, so actual policy
and label continuation differ. HMM handoff does not solve this model conflict.
Weakest earlier MCHI −34.96% with reviewers disabled; June29–July8,2021 loss8.75%
includes gap from above active69.30 stop to67.42 scheduled exit opening fill.
CPER selected interval unchanged+10.00%; IWM −9.64%→B+.14%/C−1.25%, but full-era
IWM worsens +4.83%→−6.74%/−14.82%. Shadow learning worsens median error in all
task/era comparisons; no trading authority granted.

612 exact parent and disabled-review paths; ledger error2.91e−14.41 focused tests,
306 offline chart combinations and four native Windows LEAN accounting fixtures
pass (CPER/IWM/WEAT later, MCHI earlier; reference differences$0). Report includes
three main arms, formulas, allETF charts, weakest/incident views and isolated
review-value points. Native synthetic clocks validate accounting, not execution;
browser layout not certified. Frozen sources unchanged after evaluation. No
overlay/promotion/broker/live changes. Next unify action values and continuation
policy, test same-information decision consistency and abstention, and validate
rolling nested fits before further adaptive complexity.
[Results](docs/trained-review-results-2026-10-28.md).

## 2026-10-28 — Independent decision review and adaptive model evidence

Operator authorizes the proposed literature-informed review study. Implemented
three single-ETF comparisons: frozen standing protection, separate price/volume
entry/exit review, and review with established/recent model averaging. Per-ETF
fits use only matured five-session labels. Model weights score stored forecasts
before updates; loss/reversal warnings accelerate forgetting without forced
switches, stops widening or permanent pauses. No HMM refit or BOCPD claim.

Protocol2fdb1cc9e3f982591d4fef9e8452d54ae55eacdb028ca32d7036028dc6feaade;
same audited published batch and adjusted OHLC/raw volume. No parent source edits
or evaluation tuning.1,836 main/612 diagnostic cases on52/50 ETFs.612 exact
standing-stop controls,612 exact disabled-review paths, ledger error5.55e-15.
41 tests,306 offline chart combinations and4 native event-accounting fixtures
pass (CPER late,IWM late,TLT late,IWM early; native/reference$0 differences).
Representative incident/weakest/equation figures inspected; browser layout not
certified. Native synthetic clocks validate accounting, not intraday execution.

Both challengers fail all12 era/friction gates. Later Sharpe medians all .402;
earlier A/B/C .312/.312/.268. CPER+10.00% and IWM−9.64% nominated windows unchanged.
Recovery audit: later adaptive482 evidence crossings,22 pass nearby price,1 passes
all filters then cancelled at open; no executed recovery. Earlier3 adaptive
recoveries win, too few for efficacy claims. Fixed/adaptive forecasts fail median
Brier comparison with training base rates; adaptive forecast IC−.040/−.004.
Warnings without proven forecast edge can worsen outcomes.

Weakest adaptive TLT later−24.49%, IWM earlier−32.05%. TLT fixed review improves
two exits but adaptation erases benefits and cuts August2024 upswing. IWM retains
7.28% initial risk and aMay2020 one-day−7.42% loss. PPLT fixed reviewer cuts an
April2025 winner from35.48% to12.09%, later re-entering for−11.44%; full-era return
+21.60%→−4.08%. All ETF charts, exact dates, evidence/weights, fills/stops and
formulas ready. Retain research baseline; next test decision-conditioned
reclaim/adverse-excursion labels, simplify repeated confirmation gates and study
an independent entry risk budget. Adaptation stays experimental until predictive
shadow controls improve. No overlay, recurring calculation, promotion or broker
changes. See docs/decision-review-results-2026-10-28.md and
research/decision-review-20261028-v1/index.html.

## 2026-10-27 — Standing stops and reviewing reversed decisions

Final verification completed October28 Asia/Shanghai:48 focused tests and306
offline chart combinations pass; native CPER/IWM/TLT/PPLT event-accounting
differences$0.00. Static incident/weakest figures and mathematical rendering
inspected; browser layout not certified.

Operator chooses entry-value B baseline and nominates CPER2025-03-04..09-04,
IWM2024-07-01..12-01. New frozen full-pool study:original B0, standing stop B1,
and B2 with near-exit recovery plus discounted three-policy shadow learning and
warning resets to recent21 observed returns. Same pinned published audited batch,
adjusted OHLC/raw volume. Protocol8c639aee04780ed2651372910d57c131c1a780e2b89b6a1534e897a1ed8c86f9.

All612 original B controls match exactly. First event-engine control validation
found30 delayed-exit cases erasing rearming observed while awaiting fill; fixed
before accepting evaluation, no threshold tuning, all102 training fits unchanged.
Correctness amendment and original protocol/source/checks retained. New close-only
engine now matches all612 paths exactly; multi-fill ledger max6.44e-15.
1,836 main cases plus1,632 diagnostics. CPER interval-15.45%→+10.00%/+11.81%;
IWM-14.04%→-9.64%/-11.60%. CPER July28 intraday touch exits before later crash;
April30 illustrates premature-stop cost. IWM recovery never triggers during
user interval because up-HMM evidence arrives after the nearby-price band is
exceeded. Adaptive wider July policy erases early-stop benefit. B2 lowers later
median Sharpe .392→.350; earlier .322→.326, but preservation fails. Both B1/B2
fail all12 era/friction gates. Weakest TLT later-23.36%,PPLT earlier-41.52%.

All ETF charts, exact-date OHLC/candles, interval PnL, trade/warning tables and
mathematics retained. Same-close low-touch estimates conditional only:daily bars
cannot establish auction cutoff feasibility. Native Windows accounting checks
use explicitly synthetic ordered event fixtures, never research price substitutes;
they do not validate intraday fills/inference. No broker/runtime/overlay/monitoring
or promotion changes. Next separate independent disaster boundary, exit
invalidation without the same HMM gate, partial recovery and tempered memory
review; retain B0 until broad evidence supports replacement. Report:
research/stop-review-20261027-v1/index.html; docs/stop-review-results-2026-10-27.md.

## 2026-10-27 — Directional HMM repaired; online entry-value gate rejected

Operator approved next round after regime-entry rejection. Frozen protocol
3473303edc16cedb865ec771a3aa46003c64b722dd683b400cbafc5b12a83406; pinned
audited batch unchanged. Three fixed-policy arms: original, symmetric fast HMM,
and symmetric HMM with discounted mature-label return/adverse forecast gate.
Full52/50 ETF pool,1,836 cases; single-ETF only. Shared directional variance
and opposite means make log-emission U/D odds strictly increase with slope.
Prefix refits and chronological final252 forecasts select model/memory; fixed
risk penalty.25. Both challengers fail all12 cost/delay acceptance cases.
B median Sharpe .392/.322 vs A .419/.276; C -.007/.000. Mostly intercept-only
selection46/51 and45/49, negative median forecast IC. C spends nearly all time
in cash yet still admits late bad setups. CPER later-31.51%, including July24–31
2025-24.96% trade; IWM earlier-17.53%,six losses. TLT/WEAT rebound capture fails.

Recorded text-only clarification for inherited descriptive-volume sentence
(C's explicit full-feature model uses audited raw volume) and unused legacy
prefix metadata; actual prefix_end/new fits govern. Dependency test verifies
legacy HMM cannot affect features/eligibility. No frozen models/results edited.
40 tests,612 exact A controls,independent ledger error6.22e-15; nativeINDA/GLD/
CPER app-reference NAV discrepancies$0.00.306 chart combinations tested offline;
static math/incident figures inspected, browser layout not certified. Report
research/entry-value-20261027-v1/index.html and docs/entry-value-results-2026-10-27.md.
No promotion, monitoring, paper, overlay or live changes. Next study setup-specific
continuation before invalidation, with separate independent sizing/boundary
component; do not calibrate on these inspected failures or assume tighter daily
stops would fill before a sudden crash. All results remain development evidence.

## 2026-10-27 — Market dependence and HMM/entry component rejection

Operator requested better range/down-market detection and fewer false breakouts,
while approving the previous re-entry/attribution direction. Audited current
adaptive thesis B daily returns: later median correlation .601,beta .360,
annualized descriptive intercept-.49%; earlier .542/.293/+.59%. Correlation
alone is not a trading objective. Kept overlays excluded.

New protocol a464de989ffd329ab2944816687470cb38915612f105c436d59fde247f276378
pins parent/audited histories. Three fixed-policy component arms isolate market
signals from shadow-policy feedback: original detector and selected thesis exit;
new per-ETF HMM with separate emission variances and narrow zero-mean range;
plus adverse-context/post-loss confirmation. Four guard choices with training
guards/disable; no evaluation tuning. One initialization-bound correction before
evaluation was recorded, original protocol retained, all fitting restarted.

1,836 cases, neither challenger passes12 era/friction cases. Later median
Sharpe .419/.367/.247; earlier .276/.255/.309 but preservation/return guards fail.
WEAT fixed-control improvement does not imply large incumbent improvement:
-32.51→-13.21%, actual adaptive incumbent-13.88%. TLT weakest later-21.14%,
extra trades and2024 rebound fragmentation; ITA weakest earlier-34.12%,
confirmation misses profitable2020 rebounds. An economic specification failure
is exposed: wide negative-state Gaussian tails absorb large positive slopes.
ITA April9,2020 +.970 normalized slope gets99.89% down. Opposite-sign high-score
states in11/51 later and17/49 earlier risky ETFs. Keep rejected results frozen.

31 implementation tests,612 exact fixed controls (<9.4e-15), independent ledger
(<5.8e-15),306 offline chart combinations and three native Windows accounting
checks pass. These are not economic acceptance. All ETF charts,8 figures,
mathematics, fitted matrices, semantic audit and weakest-case inspection ready.
No browser-layout certification. Next directional semantic tests before fitting,
conditional future-return/downside forecast validation, and entry value relative
to structural invalidation; reconnect adaptive policy only after component
improvement. No monitored/paper/live/runtime/broker changes.
[Results](docs/regime-entry-results-2026-10-27.md).

## 2026-10-27 — Full-pool thesis invalidation and shallow-decline exits

Operator approved the incident's recommended simple thesis exit and shallow-decline
investigation. New frozen protocol c472d56e579a4981db65d727d80170bc4680a693966ab9792a991cad3951a30d.
Keep parent reset-policy untouched. Three algorithms: exact parent C; persistent
low up probability with nonpositive fast slope and extra lenience during slow up;
plus HMM-neutral mass weighted by Gaussian negative-slope evidence. The latter is
an exit heuristic, not HMM refitting or a calibrated posterior. Fit six tuples per
ETF on final 756 training returns, fixed base-policy scores; disable additions
that fail Sharpe/return/DD/trade-count checks. Recompute training payoff seeds and
evaluation shadow trades using the same exits. No external prices or portfolios.

1,836 evaluation cases. New exits enable for 27/28 later and 10/14 earlier risky
ETFs. INDA's December 3 entry exits December 19 at -1.12%, versus February 27
at -10.82%. Later cumulative A/B/C -18.99%/-0.57%/-7.82%; B drawdown 15.44%
versus 35.25%. Later median Sharpe 0.370/0.415/0.403, but preservation 86.3%/84.3%
misses 90%. Earlier GLD +14.70% becomes -12.74%/-0.38%. The earlier exit permits
fresh losing COVID-period entries, and altered shadow rewards change later policy.
USO similarly saves one loss then re-enters into another. B passes 1/12 era/friction
gates, C none. No blanket adoption; these are previously inspected development eras.

Weakest C TLT later -17.66%, unchanged because all additions failed training;
MCHI earlier -41.37%, with 29 closed trades/seven winners. Its Gaussian-slope family
makes B=C; one actual thesis exit nevertheless changes later learning paths. All
ETF charts and seven static figures include three states, slow context, actual
fills/stops, exit evidence, NAV and exact-date inspection. INDA incident and GLD
2020 shortcuts included. Next separate exit and learning effects, test genuinely
renewed re-entry evidence, and preserve independent risk-boundary research.

44 tests passed; 612 exact controls have zero NAV difference; independent ledger
error <5.8e-15; 306 offline chart combinations. Native INDA delay0, GLD delay1,
TLT delay0 match the application whole-unit reference exactly; fractional NAV
differs, maximum normalized path difference 1.03pp for GLD. Native does not
independently validate learning logic. No broker, runtime, monitoring, promotion,
funding or overlay changes. See docs/thesis-exit-results-2026-10-27.md and
research/thesis-exit-20261027-v1/index.html.

## 2026-10-27 — INDA failed-reversal holding-period review

Operator asks why the December 3, 2024 entry persisted through February 27, 2025
despite obvious deterioration, and proposes daily testing of the entry hypothesis.
Replayed the frozen reset-policy model on the pinned audited inputs: entry/exit
and trade return match exactly, cached NAV within 1.12e-16. No frozen code changed.
Entry fast up 68.91%, slow down 81.64%, but selected policy disables context.
Fast up falls to 15.16% on December 16 and 3.83% on December 17; neutral absorbs
moderate declines. The down state's fitted fast-slope mean is about -0.823% per
session; this is a filtered-slope emission, not a daily return forecast. Fast down
peaks at 66.30%, below the 70% exit threshold. Initial stop distance 11.25%, later
stop $49.242; February 14 evidence reset retains the same position and policy.
February 26 close breaches the stop; February 27 open exit loses 10.82% net.

Two descriptive rules, no optimization: up probability below 20% for two closes
would sell December 18 at -0.59%; two negative fast slopes sell December 19 at
-1.12%. These are inspected-event counterfactuals, not new validation; later
re-entry paths are not simulated. Report includes all three fast state probabilities,
fast/slow slopes, prices/fills/protection, volume and exact-date daily table.
Recommend testing context-dependent thesis invalidation, conditional predictive
likelihood evidence and independent price-risk limits, with coordinated re-entry.
Do not multiply correlated HMM posteriors or call daily repeated nominal p-values
valid hypothesis testing. Full market-model refitting remains separate. No runtime,
broker, promotion, portfolio or overlay changes. Artifacts and replay recipe:
research/inda-trade-20261027-v1/ and scripts/inspect_inda_reset_trade.py.

## 2026-10-26 — Hard Bayesian resets and confirmed HMM transition experiment

Operator adds full forgetting after big drawdown/3–4losses and possible HMM
regime-change reset. Audited existing memory: trainingcap4(mean not years of
undiminished counts),medianseed2.49; preceding75%forgetting leaves medianselected
effective0.59. Underlying market fits still frozen. Implemented protocol
0b2857f166d62a570bbc4e38a34501df903e10e07a940d8006b357e8b093241d:
continuous, hardloss/DDreset, plusconfirmedHMMtransition. Filtered joint transition
q>=.8 with destinationposterior>=.9 for3closes; causal confirmation,20session
shared/63HMM cooldowns. Reset N,S,W,fresh tozero; retain properneutralprior/current
policy fallback, binding orders/stops; only entry-after-reset trades supply payoff.
Ordinary losingstop alone noreset. Never health-pauses; no portfolio tests.

Full1,836cases: medianSharpe .284→.370later/.195→.217earlier, but preservation
72.5%/69.4% fails90%; neitherresetpassesany12era/frictiongates. GLD+88.30%→+90.66%,
WEAT-10.69%→-13.88%, TLT-12.59%→-17.66%. PPLTlater+3.66%→+36.93%, but earlier
A/B/C-26.42%/-31.77%/-40.98%. HMM resets in4later/14earlier riskyETFs, sparse and
not extra forGLD/WEAT/TLT. WEAT261sessionswithoutfreshoutcome vs2continuous yet
15actualtrades; fullforgetting can delaylearning and discard triggering-loss data.
WeakestC INDA-18.99%later/PPLT-40.98%earlier chartsready. INDA2025Feb14markedloss
reset keepssamepolicy and trade eventuallyloses10.82%; resetisnotstoploss.
TLTNovember2023reboundpreserved+11.43%inallarms; differentfailurefrompriorstudy.

15focusedtests,612exactcontinuouscontrols(zeroerror),independentledger5.6e-15,
306offlinecharts and3nativeWindowschecks pass. Nativewhole-unitreferenceexact;
largestfractionalnormalizedNAVdifference1.35ppdelayedGLD, disclosed. Fivefigures
and9equationsprepared; no browser-layoutcertification. Next: predictive/marked
dailyfeedback, estimatedrecentchangeboundary, incumbent/freshchallenger, separate
structuraldriftfromHMMstates. No fullHMMrefitclaim, no broker/runtime/promotion.
See docs/reset-policy-results-2026-10-26.md.

## 2026-10-26 — Continuous Bayesian policy adaptation, single ETFs only

Operator asks to replace loss-triggered long pauses with learning and explicitly
defers every portfolio overlay/monthly rebalance test. Implemented three-arm
protocol52a79975a9ac143da7659fc2631bec4db88004647a2e3fb54ac141210c923635:
frozen per-ETF policy; discounted Bayesian learning over nine entry/exit/protection
tuples; same learning with warning-accelerated forgetting. Parent latent filters
remain fixed. No health pause. Separate shadow policy ledgers, completed causal
payoffs, magnitude-aware Normal posterior and diagnostic Beta win-rate; actual
losses trigger updates without double counting. Queued orders bind, adopted
protection cannot widen. Initial states sealed before evaluation. First attempted
evaluation aborted on duplicate Calmar output keyword; only writer repaired,
original protocol/repair receipt retained, no settings changed after results.

All1,836ETF/friction cases complete. Ordinary B improves GLD+56.69% ->+88.30%,
WEAT-32.51% ->-10.69%; warning C+85.34%/-18.17%. Neither passes full-pool guards
in either era/any friction. Later medianSharpe A/B/C .412/.284/.277; earlier
.276/.195/.195. Primary weakest C: TLT-24.08% later, PPLT-32.56% earlier.
TLT loss-streak update2023-09-22 tightens protection7.5 ->2.5volunits; November
trade stops2023-11-10+1.23% versus B until2024-01-05+11.43%. Full-reset rearming
misses the continuing rise; wider shadow winner only known January. WEAT initial
two losses6.99%/9.01% unchanged: learning request is not emergency risk control.

16focused tests pass,612fixed controls match8.9e-15, independent ledger5.2e-15,
306offline chart cases and four static figures/nine equations inspected. Three
native Windows single-ETF runs match application whole-unit reference exactly;
fractional NAV differences explicitly reported (GLDdelay1terminal+113.17% vs
+114.29%). No claim of independent learning validation or browser-layout QA.
Report has actual parameter tables, warning/change histories, dates and everyETF.
Next declared hypotheses: hard risk independent of learning, unfinished/daily
reward, separate exit/re-entry credit, context-conditioned retained evidence.
No overlay/runtime/promotion/broker changes. See docs/online-policy-results-2026-10-26.md.

## 2026-10-26 — Single-large-loss and protective-stop feedback, actual simulations

Operator requests warnings for a single large loss (one sigma of tested gains)
and losing protective exits, beyond3/4 consecutive losses. Frozen three-arm
protocol814ecf84e479e300abd093af17e37deb773d344ea207532675aba37c29059ff0:
A existing fitted per-ETF policy, B streak/defensive/pause recovery, C additional
marked/realized loss and losing-stop features. Calibrated winner-return sigma
from completed training trades before evaluation; require5winners, no proxy when
unavailable(CPER later/BIL). All arms start fresh and flat at each era boundary.

Re-simulated1,836 ETF/friction cases and138 portfolio cases on pinned published
audited histories, 5/10/20bp each side and0/1extra-session delay. Actual fractional
cash/share ledger, fixed entry risk budgets, close decisions/next-open fills,
no retroactive erase of the warning loss. Marked losses request earlier exit;
completed large losses pause and emit refit-review events. No online market-model
refit is performed. Frozen reference outcomes govern fresh shadow recovery.

WEAT training winner sigma4.2067%(13winners/32trades): C exits January5,2023 for
-5.36% and pauses925/951sessions, recovering to probation September15,2026.
A returns-32.51%, B-22.45%. GLD A+56.69% falls toC+10.66%; later medianSharpe
.412 -> -.102. Neither adaptive arm passes full-pool guards in either era/any
friction. Monthly C selection improves Sharpe/DD versus monthly A in both eras/
all6frictions within1ppCAGR, a limited allocation result; it does not consistently
beat stronger controls. Dynamic C overlay10.93%CAGR/1.470Sharpe/DD5.98% fails
return preservation versus A13.18%CAGR; FR25 remains empirical16.51%/1.450.

612 fixed controls match prior simulator under the fresh-start convention to
8.9e-15 NAV; independent ledger error4.9e-15.29focused tests pass. Three native
Windows LEAN replays have zero NAV difference.306 offline chart controls cover
every ETF/era/arm, dates/hover/two-click selection and weakest defaults. Four static
figures and seven equations inspected. Weakest C cases EWH(-20.57%) and EWY(-19.36%)
are ready, alongside WEAT and harmed-winner GLD. No browser-layout certification,
runtime/promotion changes or broker effects. Retain severity as a feature; redesign
response/recovery and test bounded refitting separately before the multiscale work.
See docs/loss-feedback-results-2026-10-26.md.

## 2026-10-26 — Learning from losses: controller and full-pool warning audit

Operator accepts the structural/intermediate/fast and spectral research direction,
and requests strategy win-rate/recent-return feedback with3–4 consecutive losses
triggering mode change/refitting. Implemented a research-only health controller:
three closed net losses -> half-risk defensive state, four -> pause/refit-review
event, fresh shadow recovery -> quarter-risk probation. Actual outcomes and shadow
recovery are separate; versions, availability, delayed knowledge, next-session
actions, one declared candidate per pause and failed recovery are explicit.
Recent risk-normalized expectancy/win rate are descriptive; sequential shortfall
and adaptive entry/exit/refit integration remain specified future work. No orders,
runtime activation, model refits or adaptive-return claims.

Pinned diagnostic recipe audits all51 later/49 earlier risky ETF cases on frozen
training-selected policies, excluding carried-in/open trade outcomes and starting
health neutral each era. WEAT first3 losses close2023-06-29 at-17.21% cumulative;
first4 close2023-08-01 at-20.28%; reactions start next session. June/July2023
positions reach+8.75%/+7.09% held-close gains then exit-2.18%/-3.71% net. Seven
of ten losers have positive gross close excursions, although one is only+.17%.
Entry lag and exit giveback require separate diagnosis. Later27/41 profitable
cases also have a three-loss streak; GLD has one in both eras. Avoid equating
streaks with a confirmed market regime change or automatic full-model retraining.

Seventeen controller/audit tests pass, including prefix invariance, duplicate/
backdated evidence, fresh recovery, version identity and no exit-day-close lookahead.
WEAT/MCHI warning charts visually inspected. Source report hashes and all52 frozen
ETF fits verified. New compact report contains the full pool, exact trade dates,
warning markers and gross excursion/net return distinctions. The accepted research
direction now includes the common health controller, feedback-disabled controls,
event/scheduled refit controls and dynamic/monthly portfolio adoption, with only
three main market-model families. Existing research outcomes and operational
changes remain untouched. See docs/strategy-health-framework-2026-10-26.md.

## 2026-10-26 — Structural regimes, spectral direction and weakest-case charts

Operator proposes a multi-year TLT range, three interacting timescales and
frequency analysis, questions FR25's regime dependence, and requests WEAT plus
a ready weakest-ETF chart every round. Prepared a research direction, not a new
fitted strategy. The current model is two Kalman slope filters plus one fast HMM;
its boundary-hitting smoothness fits do not establish learned adaptive horizons.
Pinned audited TLT closes support range-like behavior particularly after late
2023, but a driftless random walk must be distinguished from mean reversion.

Propose structural/intermediate/fast roles, explicit duration and change-point
uncertainty, then a causal time-frequency diagnostic atlas across the full pool.
Only three later comparisons: matched two-scale control, duration-aware hierarchy,
and that hierarchy plus spectral features. Retain chronological selection,
cost/delay and dynamic/fixed-interval controls; all already inspected dates remain
development evidence. Macro stories are hypotheses; external methodological
references supply no new price inputs. FR25 is an empirical incumbent requiring
its own attribution and stability checks, not a universal gold standard. Existing
frozen verdicts and operational/promotion authority remain unchanged.

Report now defaults to the weakest training-selected risky ETF by primary net
cumulative return: later WEAT/B -32.51%, Sharpe -.619, maximum drawdown35.11%,
10/14 closed losses; gross -31.56%. Earlier weakest is MCHI/A -29.80%. Added raw
audited volume, a weakest-case button for both eras, WEAT full/2023 close-up and
MCHI earlier figures, plus compact weakest-case metrics/trade records. Standing
AGENTS/playbook instructions require this inspection each round and preserve
visual comments as hypotheses for a newly declared experiment.

Two report tests pass, including JSON-null context rendering; all312 selector
combinations/306 charts pass offline controls; Ruff passes and three new figures
were visually inspected. No browser-layout certification; local-file browser
restriction respected. No signal, fit, trading parameter or performance changes.
See docs/regime-hierarchy-direction-2026-10-26.md and the updated latent-slope report.

## 2026-10-26 — Continuous slopes, three mathematical models and all ETF charts

Completed the operator-approved continuous-slope extension, frozen October 25 as
latent-slope-20261025-v1. Separate slow/fast local-linear price filters, with
Gaussian fast direction (A), fast-slope HMM (B), and slow-context exits (C).
Three main report choices only, 306 ETF/era/model charts, actual fitted values,
31 rendered equations and precise decoding of prior variant names. Date inputs,
crosshair/two-click selection and model-preserving ETF navigation remain.

Protocol45065827882125899586431e72b071ceb0cf5d8d919462cd4bbdf1891718c831;
signals184c74e448ff5270d674e56d00e32a5964d7ed2ebe72968989b0f0bcfa857ef8.
Published audited inputs pinned/verified; all52 fits sealed before3060 asset/friction
and102 portfolio cases. Per-ETF training choice, both inspected chronologies,
5/10/20bp and0/1 extra-session delays, dynamic/monthly portfolio controls.

Later median Sharpe A/B/C .374/.449/.461 versus prior .319; earlier
.340/.291/.271 versus .214. TLT C -12.48%/-.340/DD16.87% versus prior
-18.53%/-.656/DD20.36%; B -11.45%. C captures November6,2023–January9,2024
for+11.59% and July17–September27,2024 for+5.51%; full interval gains +5.12%
and+4.41%. Slow context confirms down310/up275 of951 later sessions. EWA/MCHI
improve; CORN C -14.19%; GLD C+76.60% versus prior+85.78%, while training selects
A+58.32%. WEAT B worst -32.51%,10/14 closed losses; gross loss31.56%.

All102 slow lambda fits and100/102 fast fits hit their upper bounds. Do not call
this unconstrained or online timescale learning. No family preservation gate
passes. Four earlier dynamic-selector/friction gates pass, none later; dynamic
overlay13.46% CAGR/1.372 Sharpe/DD7.48% versus FR25 16.51%/1.450/DD8.65%.
Keep research-only; revisit false rebounds and slow-context smoothness before
a new declared design. No silent event-date tuning or promotion.

35 focused tests/Ruff pass. Training prefixes/scores reproduce; independent
asset-ledger relative NAV error2.976e-14. All612 asset and66 portfolio controls
match exactly;3 native Windows LEAN replays have zero NAV difference. Offline
Node tests cover312 selectable combinations/306 charts;8 figures and4 equation
proof sheets inspected. Browser local-file restriction remains; no alternate
browser/server path used or layout certification claimed. Shared arrays and a
compressed chart cache retire only the redundant122MB presentation cache;
all frozen model/input/fit/result evidence and unrelated operational edits remain.
See docs/latent-slope-research-2026-10-26.md and the linked report.

## 2026-10-25 — TLT countertrend capture and coupled daily latent trends

Operator requested TLT's late-2023 and mid-2024 rebounds, interacting long/short
HMMs without fixed trend windows, context-sensitive exits, and better chart date
selection. Preserved frozen prior models and unrelated operational changes. Added
exact start/end/session date inputs, hover crosshairs, two-click selection and
copyable intervals to the existing multiscale report and the new focused report.
The new charts show 2021 price context but hide future-trained state labels before
the evaluation boundary; earlier evaluation is separately selectable.

Frozen coupled daily-trend protocol
80b4e47541b5d047e59805191c56bd0fd622fe7696f04036922c6d8c35d5f25f;
published/audited adjusted prices and raw volume only. Eight paired families,
144 training policies per ETF/cutoff, all 52 fits sealed before 6,120 asset/friction
and 102 portfolio cases. Independent/coupled nine-state additive drift models,
uniform/context exits, price/volume controls. Persistence constraints identify
timescales; no trend lookback features. Research-only, no deployment/approval edits.

Prior TLT December 15, 2023 entry missed the October–December 22.63% rebound and
exited March 4 for −4.55%; June 27, 2024 entry reached +9.41% but kept +0.47%.
New selected buys November 3 and exits January 5 for +9.24%. June–October 2024
loses 0.98% (−2.28%, then +1.33%). Full later TLT −17.81%, Sharpe−0.596, DD25.13%
versus prior −18.53%/−0.656/DD20.36%. Independent model −15.49% and same event
trades. No slow-up/down confirmation in 951 sessions: context rules never activate.
Daily return factors did not learn the intended broad downward corridor. Volume
changes also leave these TLT event trades unchanged; do not credit coupling for
the captured rally. GLD falls +85.78% to +18.02%; no family or portfolio gate
passes. Dynamic overlay11.35% CAGR/1.401 Sharpe vs FR25 16.51%/1.450.

32 focused tests, Ruff, all prefix/score checks, 66 exact portfolio controls and
three native Windows LEAN comparisons pass (zero NAV difference). Independent
asset ledger error3.864e-14. Offline controls cover118 charts and1040 combinations;
four static figures retained, browser layout not certified. Report and findings:
research/coupled-trends-20261025-v1/index.html,
docs/tlt-coupled-trends-2026-10-25.md. Next declared research should test a continuous
latent slow price slope plus a fast switching rebound component, directly checking
corridor recognition and recovery timing before interpreting net improvements.

## 2026-10-25 — Multiscale contexts, adaptive windows, protection and HMM comparison

Operator requested specific GLD/CORN/EWA failure diagnosis and TLT/MCHI charts,
then added HMM regime modelling while implementation was underway. Incorporated
HMMs before sealing protocol or new fitting. Prior GLD long never confirms down
in 2026: 126-session slope stays upward until June, then quality/volume/persistence
conditions fail jointly. EWA's 21-day setting was range, not its 10-day up / 42-day
down pair, and the previous strategy had no separate stop-loss. Four of five EWA
exits with complete next-21-day history precede gains; only two of 11 MCHI exits
do. Future exit diagnostics remain excluded from trading inputs.

New research-only modules compare fixed multiscale, adaptive horizons, protective
trails, stress tightening and unprotected/protected/stress HMMs, each paired with
price/volume. HMMs independently fit fast/slow three-state diagonal Gaussian
emissions and persistence; combine forward probabilities for decisions. No
retrospective smoothing in signals. This is not a factorial HMM or hidden horizon
model. A NumPy EM/filter avoids a Python 3.14 hmmlearn compiler dependency; short
sequence exhaustive enumeration validates filtering, posteriors and transition
counts. Protection is tested at closes and filled later, with gap risk explicit.

Frozen protocol 60ef669a458665a043b5d790b24fe1dd440a1352b7b7d84957d87420f2e9a86b
pins audited inputs and code before 45,696 initial scores plus finalist frictions.
All 52 per-ETF files sealed before evaluation. Completed 9,792 asset/friction and
102 portfolio cases; matched prior control is short/long position union, with
identical 0.5+0.5*position portfolio overlay. Both chronologies are development
history. Old model/runner hashes remain unchanged; original report gains missing
TLT/MCHI domains and GLD short charts without altering results.

GLD selected fixed model exits March 26, +85.78% / 18.52% DD. CORN selected protected
HMM -9.86% versus union -29.19%; MCHI +7.95% versus -9.72%. EWA -18.00%, TLT -18.53%
remain poor. Later selected median Sharpe 0.319 vs union 0.615, only three of 51
improve CAGR; earlier 0.214 vs 0.198. No family passes preservation. HMM price has
earlier median Sharpe 0.292, but sharper exits damage later participation. Near-
binary probabilities need semantic/calibration/covariance diagnosis. Dynamic
overlay 13.95% CAGR / 1.339 Sharpe trails FR25 16.51% / 1.450. Six earlier dynamic
selector gates pass, none later; no promotion, monitoring or runtime changes.

All training scores/prefixes reproduce, event-ledger relative NAV error <=2.91e-14;
54 unchanged portfolio controls exact, three native Windows LEAN checks zero NAV
difference. Twenty-six focused tests and Ruff pass. Offline report checks cover
1,632 details, 118 charts, 608 windows; nine static figures inspected. Browser
layout is not certified. Full table includes fees, delays, parameters, actual
trades, daily windows/protection and filtered HMM probabilities. Next hypothesis
requires HMM state/covariance/duration and missed-recovery diagnosis before more
latent-state or horizon parameters; do not retune this completed run.
[Findings](docs/multiscale-hmm-research-2026-10-25.md) ·
[Interactive research report](research/multiscale-modes-20261025-v1/index.html).

## 2026-10-25 — Fit separate range/up/down detectors and trade mode transitions

The operator requested separate identification parameters for range-bound, upward
and downward corridors, comparing price/volume methods and buying range/down-to-up
while selling only on confirmed down. Implemented a separate causal research model
and runner, preserving prior frozen strategies and unrelated operational work.
Three methods (regression, channel structure, average corridor), each price-only
and volume-confirmed, have independent range/up/down blocks jointly selected by
training trading outcomes. Range/uncertain modes retain holdings; initial unknown
to up does not buy. No TP/SL, time exit or cooldown overrides the primary rule.
Intact prior-range priority, cross-timescale conflict arbitration, binding delayed
orders and cash-funded fee accounting are explicit and tested.

Protocol 8e230d2622e0be26436a48c0592d06f22264803521004dde811e268c999bb656
pins the audited adjusted OHLC/raw-volume batch and runner/model hashes before
fitting. All 52 ETF fit files sealed before evaluation: 104 later / 100 earlier
ETF-domain fits, 384 configurations each, 78,336 initial fits and six-friction
finalist rescoring. Completed 8,568 asset/friction and 102 portfolio cases with
dynamic/monthly controls. Historical membership/vintage limitations remain; both
chronologies are previously inspected development evidence, not fresh holdouts.

Later selected modes: 92/102 risky cases positive, 74 improve prior breakout CAGR,
median Sharpe 0.562; earlier 59/98 positive, median Sharpe 0.190. Only 15 later
cases beat own buy-hold CAGR; no positive alpha survives Holm in either era.
GLD long +94.09%, IAT short +64.48%, SOXX short +374.90% show better participation.
SLV long +69.78% suffers 52.96% drawdown: first down confirmation July 6 follows
the January 28 peak, with eight further up-retained sessions before July 16 down
and July 17 sale. Its long down window causes most lag; arbitration adds delay.
IAT's range label covers 88.85% of sessions, exposing semantic ambiguity despite
profit. CORN short -29.19% is worst; EWA short loses 19.47% versus buy-hold +45.80%.
Dynamic mode overlay 15.51% CAGR / 1.430 Sharpe trails FR25 16.51% / 1.450;
all 36 portfolio gates fail. No SOTA, monitoring, allocation or execution changes.

Validation: all selected training scores/prefixes reproduce; event-ledger relative
NAV error at most 2.31e-14; 66 matched controls exact; three native Windows LEAN
checks have zero NAV error. Eighteen focused tests, Ruff and offline report controls
covering 1,428 detail records / 30 chart windows pass. Six static figures inspected;
browser layout is not certified. The report retains all ETF fits, costs/delays,
state charts, trade ledgers, input/output hashes and limitations.
Next hypothesis is a separate predeclared study of faster down detection,
state-dependent conflict handling and range-shape identification independent of
return utility. Do not retune this completed experiment on its evaluation failures.
[Findings](docs/trend-mode-research-2026-10-25.md) ·
[Full ETF inspection](research/trend-modes-20261025-v1/index.html).

## 2026-10-24 — Diagnose October 21 missed batch and implement durable intent recovery

The operator supplied an external code review and requested both local diagnosis
and implementation. Read-only native PostgreSQL inspection confirms
`drift-97f2af32c2d7-20261021` contains sell 1 SPY, buy 3 VGK and buy 2 XLE, with
three synthetic missed markers and no broker submission, fills or automatic
attempt claim. It was prepared October 20 using October 19 data for October 21;
the saved policy rejects an expired session and the old prepared-account-only
renewal excludes this ordinary drift batch. Its weights match the adopted
October 16 handover but the builder stamped September 30. This establishes the
code/runtime gates, not exact computer/Gateway uptime during the original window.
Current alignment is separately blocked by missing October 23 USD/CNH and HKD/CNH;
IB historical requests time out with disconnected cashhmds/ushmds farms.

Implemented a separate durable rebalance-intent lifecycle through the existing
transactional CAS/immutable audit store (isolated scope, no schema migration).
Execution expiry no longer erases approval/adopted targets or virtual transfers.
Background expiry covers closed-market/manual-policy periods; queue validation
continues past stale/ineligible entries. Ordinary scheduled/drift/initial batches
can receive fresh residual proposals after reconciliation. Partial executions need
terminal evidence and complete fills; new claims distinguish provably unsent router
phases from uncertain legacy outcomes. No absence-based duplicate-order inference
is permitted. Explicit cancellation survives restart and stale writes, newer
adoption supersedes earlier intent, and source lineage/benchmarks remain retained.
The UI exposes cancellation, pending age and retry conditions; retained-target
drift no longer requires successful order-plan rebuilding, and unavailable current
valuation retains only a clearly dated/stale previous table. Read-only production
selection now chooses the October 21 batch and resolves its target date to October 16.

Validation: 282 distinct tests exercised successfully across targeted runs covering
recovery, approval, native PostgreSQL/SQLite state, broker IDs and synchronization,
reconciliation, model/execution alignment, virtual accounting, service, API and UI
contracts. Native PostgreSQL used disposable clusters; Node exercised dashboard
behavior. Ruff and diff whitespace checks pass. Existing unrelated changes and the
prior uncommitted newest-intent safeguard were preserved. Details and limits:
`docs/rebalance-intent-recovery-2026-10-24.md`.

Runtime activation remains pending. No running service was restarted, since a
restart also loads unrelated pre-existing uncommitted research changes. No policy,
allocation, approval, market-data or broker records were changed by this work.
Live remains disabled. Next action is a coordinated restart followed by fresh
matched reconciliation, observed FX recovery and verification of the app's normal
paper recovery cycle. Missing FX, uncertain attempts, changed target vectors and
reversed required directions remain visible blockers; none is bypassed.

## 2026-10-20 — Allocation theoretical NAV resumed through the latest audited session

The operator reported that the dashboard's allocation theoretical NAV stopped at 2026-10-16
while the account NAV continued to 2026-10-19, and expected the theoretical curve to advance
automatically. Two independent causes were found. First, the tracked-strategy calculation
had not completed since 2026-10-19 21:02 UTC because generated artifacts had reached
38.5 GiB against the 40 GiB admission limit that reserves 2 GiB for new work, so every
refresh raised "Calculation deferred ... run guarded retention". The allocation theoretical
series is built from the published tracked strategy NAVs (FR25/M1), so it stayed at
2026-10-16 while prices and FX advanced to 2026-10-19. Second, the last successful revision
had itself valued only through 2026-10-16: it was built at 21:02 UTC, one minute after the
2026-10-19 USD/CNH observation was captured at 21:01 UTC, so its pinned inputs raced the
publication and recorded "Valuation stops before missing supported FX on 2026-10-19". A
guarded retention request had been queued since that publication ("retire unreferenced
predecessors at the next stopped startup"), but only dashboard-level restarts had occurred,
so the bounded startup maintenance never ran.

Fix: the full platform was stopped with `stop_local_platform.ps1 -KeepInfrastructure`
(NATS/Postgres kept), the app-owned `maintain_research_storage.ps1` ran at the stopped
boundary, and the platform restarted with `start_local_platform.ps1 -SkipNats`. Retention
verified its protection set (latest two complete calculation revisions, monitored/SOTA and
active-allocation pins, compute revision, operational references) and retired two
superseded tracked calculation revisions (`160cadad…`, `b528d106…`) plus five unreferenced
model fits (`3be92a01…`, `45b0f116…`, `aed9f702…`, `c9ca0658…`, `dac7f68b…`), with manifests
and retirement receipts under `var/maintenance`; the pending marker was cleared. Unique
generated footprint fell from 38.48 GiB to 37.40 GiB, so admission passed
(37.40 + 2 <= 40 GiB). The subsequent tracked calculation (revision `de9c8cb1…`) completed
normally, strategy-serving republished as `ae428582…` with valuation through 2026-10-19,
and the dashboard-serving publication rebuilt (one transient "Strategy publication changed
during performance calculation" race cleared on the next operations cycle).

Verification: `/api/v1/dashboard/performance` now returns the theoretical series through
2026-10-19, matching the account series; the final allocation period (started 2026-10-15)
is valued through 2026-10-19 with three observations, theoretical return -0.12% and
theoretical P&L -1,048.64 CNH, and the missing-FX valuation warning is gone. All monitored
strategies except the frozen-input conditional candidate report "Current" through
2026-10-19; analytics errors are empty. No trading, allocation, funding, promotion,
monitoring or broker state changed: allocation revision 7 and its active allocation are
unchanged, no proposals or orders were created, and the expired cleanup proposals remain
`missed`. Known outstanding: the optional NAS sync still reports a pre-existing
"NAS operation.lock exists" local-only state (backup worker paused between scheduled runs),
and the conditional candidate remains "Catching up" by design (its pinned panel ends
2026-10-12). Each new tracked revision adds roughly 2 GiB, so the guarded retention must run
at the next full stopped start again; closed-study retirement can recover more headroom if
needed.

## 2026-10-20 — Performance panel N/A after a proposal expiry retired its publication

The operator reported that every value in the Performance section was N/A. Cause: the
dashboard page loads `/api/v1/proposals`, and that endpoint expires due pending proposals.
At 20:35:50 local (12:35:50 UTC) `drift-97f2af32c2d7-20261019` moved `pending` → `missed`
with no fills. `allocation_ledger_revision` counted every missed proposal, so that
never-routed expiry retired the saved `dashboard-serving/performance` publication:
`/api/v1/dashboard/performance` answered 503 "Performance publication is refreshing for the
current account baseline", the failure text was written only into the collapsed
diagnostics panel, and the browser retried on its 60-second cycle. The saved publication
was republished at 12:37:51 UTC, but the user saw four `n/a` chips and an empty chart for
the intervening window and reported it at 12:37:30 UTC.

Fix: (1) `allocation_ledger_revision` now counts only approved proposals plus missed
proposals that carry execution evidence (fills); a never-routed expiry changes no
performance figure and must not retire the publication. (2) On a stale publication the
performance endpoint requests an in-process analytics refresh
(`reason=performance_publication_stale`) and returns `Retry-After: 2`. (3) The dashboard
Performance panel shows a visible "refreshing" status, retries a 503 after 1.5/3/5/8 s,
and shows `refreshing…` placeholders only when no earlier publication exists; previously
rendered values are kept while the next publication is built.

Validation: new tests cover that a missed proposal without fills leaves the ledger revision
unchanged while a filled missed proposal still invalidates it, and that a stale publication
requests a rebuild with the short Retry-After; the operator JavaScript checks now cover the
error classifier, visible status and pending placeholders. Ruff clean; focused suites
(`test_strategy_control`, `test_analytics_projection`, `test_dashboard_performance`,
`test_operator_ui`, `test_presentation_assets`, `test_api`) pass. The dashboard was
restarted through the guarded launcher (PID 50528); the served page contains the new loader,
the live 503 path requested the refresh, and `/api/v1/dashboard/performance` returned 200
after warm-up. The due pending proposal expired at 14:06:49 UTC during verification and the
publication stayed valid. No trading, allocation, funding, promotion, monitoring or broker
state changed.

Known outstanding, not caused by this fix: the tracked-strategy calculation is still
deferred by the 40 GiB artifact admission limit (~38.5 GiB used), so the strategy-serving
publication remains stale ("Catching up"), and the monitored conditional candidate's report
page has a separate missing-current-allocation-field rendering defect that needs its
calculation/publication to resume before it can be regenerated.

## 2026-10-20 — Missed 2026-10-16 handover had no automatic recovery; paper renewal added

The operator reported that the FR25 allocation activated after the 2026-10-15 close
missed its 2026-10-16 orders and that switching automatic paper trading on produced no
proposal, approval or order. Investigation: the prepared handover
`handover-fe2d3613-…` targeted the 2026-10-16 09:30–10:00 New York TWAP, was never
approved or routed, and expired to `missed` at 2026-10-17 03:44 UTC with six synthetic
missed records and no broker attempt. The policy revision in force on 2026-10-16 was
bound to the previous allocation, a new allocation requires a fresh opt-in, and the
re-enabled revisions (11, 19) were bound to the current allocation. However, the
automatic approval controller only scans pending proposals and nothing renewed an
expired application-prepared intent, so the enabled policy had nothing eligible to act
on. Three latent blockers would also have prevented recovery: renewal rebuilt component
models at the source target date, for which the advancing FR25 publication no longer
publishes an exact daily decision; renewal rejected a legitimate whole-share top-up leg
because it required exact original legs; and the execution market-data refresh, drift
valuation and end-of-day account snapshot still used the 12-ETF SOTA designation instead
of the active 14-ETF allocation, so XLB/XLE had no bars in the execution store.

Changes: an enabled paper policy bound to the current allocation now renews one expired
application-prepared rebalance per management cycle into the next complete TWAP window.
The successor preserves the retained target weights and original price/TWAP benchmark,
recalculates whole-share quantities from the latest completed session and current
reconciled account, records the policy revision in its deferred-rebalance lineage, and
then goes through the ordinary eligibility, preflight, approval and router checks.
Renewals are persisted in the policy file under `renewals`; a blocked renewal retries no
sooner than five minutes. Real/uncertain broker attempts, claimed attempts, rejected,
superseded or direction-reversed intents, changed target vectors and session-limited
operator catch-up authorizations are never renewed automatically. Manual refresh keeps
the existing explicit-approval path. The execution data universe (market-data refresh,
EOD account snapshot and drift valuation) now follows the SOTA ∪ active-allocation
universe. Two further defects found during recovery were also fixed: allocation component
targets now bind the requested monthly decision session instead of `max(target date,
activation close)` (which broke mid-month drift with "Exact FR25 decision missing"), and
a `missed` rebalance with at least one fill keeps its frozen targets as the adopted target
so a residual cancelled leg cannot make the account drift toward an older month-end
target. Contract and incident record: `docs/paper-rebalance-renewal-2026-10-20.md`; code
in `live/auto_approval.py`, `live/deferred_rebalance.py`, `live/allocated_plan.py`,
`live/market_data.py`, `live/management_service.py`, `live/initial_allocation.py`,
`live/account_snapshot.py` and `portfolio/targets.py`.

Validation and recovery: focused renewal/approval/allocation/market-data/management
suites passed; a write-intercepted dry run against the live state renewed
`handover-fe2d3613-…` into proposal `renew-d349f9fb67b4efa58df5` (seven orders,
346,488.42 CNH gross), passed the real preflight (including plan/size recheck) and
simulated approval and TWAP submission without touching the store, policy file or
broker; and the missing XLB/XLE daily bars through 2026-10-16 were acquired through the
app-owned refresh path (7,438 bars, 2 symbols). The recovery then executed through the
normal automatic path: policy renewal audit at 16:47:59 UTC, automatic approval at
16:50:24 under policy revision 19, seven paper TWAP orders submitted at 16:50:27 (IB IDs
47–53), six legs fully filled (DBC 185, EWH 813, EWJ 18, SPY 2, VGK 22, XLE 327), the
unfilled 1-share EWY remainder cancelled by IB at the 13:20 New York window end, and a
fresh matched reconciliation (six positions, zero breaks). The batch's residual miss was
blocked from becoming a stale month-end rebalance: the first drift proposal
`drift-2fdda5799533-20261019` was rejected with no broker records and automatic approval
paused at policy revision 20 while the target-source fix deployed; after guarded restarts
at 17:24 and 17:29 UTC the restored policy (revision 21, same allocation, paper account
and CNH 1,000,000 cap) reports all holding drifts under the 2pp threshold (largest SPY
+0.56pp). A one-share EWY residual cleanup proposal `drift-97f2af32c2d7-20261019`
(1,005.89 CNH) remains pending operator review; it predates the restored revision and is
not auto-eligible. Three full-suite runs completed: run 1 had two transient native-worker
mutex-contention failures from the live analytics worker, run 2 exited zero, and run 3
after the final target-source fix had one transient native-worker mutex-contention failure;
all failed tests passed on isolated rerun, and focused renewal/allocation/market-data/
management suites pass. No promotion, monitoring membership, allocation change, funding or
live authority changed.

## 2026-10-19 — Tracked calculation reported a backup lock as Permission denied; locks decoupled

The operator dashboard showed `Strategy calculation error` /
`tracked-strategies: [Errno 13] Permission denied` on top of "Last complete results
are retained". The strategies were healthy: prices and valuations were current
through 2026-10-16 and the last complete publication stayed published; only the
next refresh was affected.

**Root cause.** The native-migration commit `b7d6d1f` (2026-10-18) made the hourly
full-system backup take the same OS lock as every tracked-strategy refresh,
`var/run/research-retention.lock` (`system_backup.py` and `tracked_runtime.py` both
gained that lock in the commit). The calculation acquires it before deciding
whether anything changed, so while a backup held it the non-blocking `msvcrt`
acquire raised a bare `[Errno 13] Permission denied` (no path, unlike a real
file-permission error) and the analytics service surfaced the raw string as a
calculation failure. Eight such alerts appeared on 2026-10-18 between 15:00 and
22:54 local, matching the hourly backups; each normally cleared when the roughly
five-minute backup finished. The 22:54 restart's backup then stalled in its NAS
upload with no command output and no sustained SMB traffic; it held the shared
lock until a later retry released it, so the banner persisted for about 50 minutes
instead of minutes. That retry was then itself deferred by the running
calculation — the same collision in reverse.

**Changes.** (1) `exclusive_lock` now raises `LockUnavailable` (an `OSError`
subclass), so transient contention is distinguishable from filesystem denial.
(2) A tracked calculation that cannot start because of the artifact lock raises
`CalculationDeferred`; the analytics service records it in a new `deferred` status
field and logs an info line instead of an error/alert, and the Strategy page shows
a waiting warning with an explicit heading (`Strategy recalculation waiting`)
rather than "Strategy calculation error"/"Strategy data is stale"; the
saved-report poll script reports the waiting state too. (3) A backup no longer
takes the calculation lock: it owns `var/system-backup/capture.lock` for
capture/upload/verify, which research-retention maintenance already probes before
deleting files, while calculations keep the artifact lock; the two jobs can now
overlap safely. (4) Restic commands fail after `stall_timeout_seconds` (900 s
configured) without stdout/stderr growth, `unlock` is bounded to 120 s, and
System → Backups flags an active stage with no progress for 30 minutes as
possibly stalled.

**Verification.** 224 focused tests (one optional skip) and Ruff pass, covering
the deferral status/heading and UI, the decoupled backup lock (an upload proceeds
while the calculation lock is held and the capture lock stays held for retention
safety), the no-output stall timeout and a progress-producing command that must
not trip it, the stalled-stage panel flag, and existing recovery/lock behavior.
Live recovery: the wedged backup was stopped, the dashboard was restarted through
the normal recovery chain at 00:07, and a full recalculation published revision
`160cadad…` at 00:32:55 (preparation 201 s, backtests 422 s) with `errors={}` and
`deferred={}`. The backup was then restarted: while it uploaded, the 60-second
tracked-strategy refresh ran concurrently at 00:36:28 with
`errors={}`/`deferred={}` (previously the failure point), the panel showed live
progress, and the upload finished verification as snapshot `cf1b9a34…` at
00:46:25. Strategy readiness is `ok`; daily strategies are current through
2026-10-16. The original NAS stall did not reproduce on retry and is now bounded
and visible instead of holding locks for the six-hour command timeout. No
allocation, funding, order, approval or broker change.

## 2026-10-18 — GLD-only drill-down; operator replaces calendar timing with daily trading

Operator asks for dated range windows, entry decisions, daily SL/TP calculations
and fitting evidence, then explicitly removes monthly execution from this whole
study. Future numeric fitting and 2023 variant selection must compare daily
strategies only. Work stays on GLD until the lifecycle is understood; do not
expand or re-fit every ETF in parallel. Pre2023 fitting/2023 selection/2024+
evaluation boundaries and return/Sharpe/Calmar preference remain.

Built research/gld-breakout-drilldown-20261018-v1/index.html with a date/episode
inspector, preceding quantile range boxes, all candidate pass/fail calculations,
crossings, confirmations, actual daily fills, initial/range/ratcheted stops,
trailing activation and time hurdles, exact formulas, all33 parameter bounds,
retained22,885-evaluation fitting summaries, finalists and perturbation scores.
Discarded search vectors are not invented. The inherited v3 parameter vector
is deliberately fixed to isolate execution; it is not a new daily optimum.
Future changes informed by these exposed dates are development retests.

Daily completed-close signals execute at the following session open; 98% entry
target, fixed quantity until exit, 5bp each side, zero cash yield. No calendar
rebalance or intraday stop order. Seven recent confirmed signals all become
entries, with six completed trades exiting on the five-session progress test.
Example: preceding252-session range2023-02-28..2024-02-28, q20/q80 bands
$178.056/$187.568, crossing2024-02-29 at boundary$188.479876, confirmation
March11, entryMarch12 at$200.42. On March19 the peak$201.19 failed the
$204.598168 progress hurdle; saleMarch20 at$199.16, despite price above stop.
Latest entryAugust17,2026: peak$428.07 never reaches trail activation$431.98;
effective stop$357.45 remains below October16 close$382.01. Volume/heat are
disabled in this vector. Daily2024+ CAGR−1.84%, Sharpe−0.229, DD−11.99%.

The old report confused daily model shading with calendar-held positions. That
execution contract is now superseded for this study; original v3 evidence is
preserved. Every GLD variant failed the original2023 guards, including all daily
variants. The drill-down displays daily2023 results without claiming a new pass.

Validation:7 new diagnostic tests plus16 joint/replay tests pass (23 total);
source-level JavaScript data/control checks and scoped lint pass. Detailed trace
matches all5,512 original daily signal/stop/risk rows; IS/2023/OOS daily metrics
match retained records. A new Windows-native GLD daily accounting replay matches
13 fills and701 NAV values exactly, maximum error$0. Browser security rejected
automated opening of the local file URL; visual browser QA was not performed.
Audited input hashes are verified; no new provider prices, filling, execution
authority, monitoring, funding or broker changes. Next: inspect the progress
deadline, then make one GLD numerical-rule revision with the same daily audit.

## 2026-10-18 — Joint lifecycle v3 complete; fitting and one-year selection fail to generalize

Implemented the operator's expanded joint fit and return/Sharpe/Calmar preference:
45/40/15 scaled utility relative to matched buy-hold, soft penalties for near-buy-hold
exposure/correlation and oversized initial/trailing percentage stop risk. Fitting
uses only physically truncated pre2023 histories; 2023 selects regularization,
model variant and event/monthly clock, as explicitly requested. Numeric variants
and all 52 selections were hash-sealed before 2024+ replay. No later retuning.

33 mixed continuous/integer dimensions cover dynamic ranges, distribution tails,
drift/volatility, confirmation/volume, ATR, initial/range/trailing/heat/time exits
and cooldown. Differential evolution handles discontinuous trade rules: three
objectives, two seeds, population128 and30 generations. 1,100,502 distinct IS
evaluations across50 qualified ETFs; CPER/XLC use shared numeric fallback.
Compare raw/weak/moderate/strong, chronological/local stability, pooled shared and
50% continuous shrinkage. 2023 can also retain v1/v2. Inputs reuse the pinned
audited v2 publication and suffix coverage; no provider downloads or new fills.
Numba0.67/llvmlite0.49 are isolated in the study runtime, not the shared app venv.

2024–October16 selected net CAGR: GLD−0.19%, USO−4.11%, SOXX42.72%; matched
buy-hold27.75%/36.67%/40.83%. SOXX DD−28.46% versus−40.29%. All three cases
failed 2023 return/drawdown guards. Gold's selected6.10ATR initial stop is wide,
but its five-session/2.39ATR follow-through hurdle causes all six completed OOS
signal exits. 2023 selects the older oil rule despite stronger later joint fits;
those alternatives are disclosed, not substituted after inspecting OOS.
36/52 selections pass2023 guards,5/52 beat OOS buy-hold CAGR,26/52 beat shared
parameters and36/52 beat v1. Family-adjusted positive bounds versus v1 are only
BIL/SHY; none versus buy-hold. Moderate penalties improve median OOS utility
relative to raw fitting, but it remains negative. Some fitted width caps become
87–96%, weakening the original literal tight-range premise.

Full52 pool: inherited inverse-vol trading2.75% CAGR is BIL/cash dominated;
equal-budget active sleeves7.24% event/8.39% monthly versus matched momentum
10.11%/11.94%. 20% sleeve tilt16.24% versus matched blend16.20% and FR25 19.64%
through October12. Cost/delay, chronological, gated-admission and constituent
evidence retained. No annual cost ceiling or OOS construction selection.

63 focused tests and scoped lint pass. 7,320 reported individual OOS scenarios,
204 portfolio scenarios,1,220 primary paths recomputed for acceptance. Five
Windows-native LEAN jobs match cash/fills/NAV exactly, including both slot and
equal-budget portfolios. Selection SHA256:
38ddfc3124ba9bb457ad54e89d529b51e422435d5c771f9ab7733ae160fe31a3.
No monitoring, capital, broker or approval changes. Report:
research/range-breakout-20261018-v3/index.html. Next research recommendation:
multiple rolling validation windows before2023, fewer/pooled dimensions and an
explicit compression constraint. Inspected2024+ is used evidence, not fresh OOS.

## 2026-10-18 — Longer-history v2 calibration complete; joint v3 requested

Completed 1,080 range/exit/volume combinations per ETF on pre2023 data, then
sealed choices before2023+ evaluation. Published audited histories already cover
GLD from2004,USO2006,SOXX2001 and SPY1993, so no stock acquisition was needed.
Use XNYS4.13.2 for historical exceptional closures; operational calendars unchanged.
A documented coverage-only amendment retains each valid continuous suffix after
early unsupported bars, without filling. Original cases stay byte-identical;
52/54 candidates supported,CPER included from2018,BWX/XOP still held.

47 individual fits (46 IS guard passes),five shared-rule fallbacks. OOS case net
CAGR GLD20.10%,USO−3.21%,SOXX32.11%; wider holding improves gold/semiconductor
participation but increases drawdown, and oil fails. Only2/52 beat buy-hold CAGR
and15/52 beat the shared rule. The one positive simultaneous bound versus v1 is
BIL, not risky-breakout alpha. Inverse-vol/BIL/cash construction dominates the
standalone portfolio:2.86% CAGR;20% tilt13.87% versus FR25 16.51% and matched
blend13.73% on2023–October12. Full report includes all episodes, surfaces,
yearly/stress comparisons and attribution.

56,160 fractional IS screens,1,536 exact IS replays,1,872 individual OOS and156
portfolio replays;47 focused tests, lint and five exact native LEAN checks pass.
Acceptance recomputes metrics and verifies manifests. About94.65MiB retained.
No monitoring, funding or execution changes. See range-breakout-calibration-v2.md.

The operator then requested joint fitting of the full lifecycle, with pre2023 IS,
2023 explicitly used for regularization/model-variant selection, and2024+ OOS.
They also requested a return/Sharpe/Calmar objective weighted toward the first two,
and penalties for buy-hold-like strategies and overly wide stops. Proposed45/40/15
scaled objective, gradient-free joint optimization for discontinuous thresholds,
and2023-selected penalty/robustness variants. V3 is now active; no2024+ metric may
select or retune its rules. V1/v2 remain separate historical baselines.

## 2026-10-18 — Adaptive range-breakout factor implemented and tested, including USO

The operator requested a mathematical stable-range → breakout → hold → overheated
exit/false-break stop lifecycle and selection/trading/tilting tests. Before any
performance run, clarified that 1/2 years were examples and required an adaptive
duration. The registered v1 selects the longest qualifying prior range from
42/63/126/252/504/756 sessions, freezes its bands at crossing, requires three closes
with an optional raw-volume confirmation, and uses ratcheting ATR exits that can
tighten after joint price extension and volume. All fills occur at later opens;
neither fundamentals nor the eventual peak are inferred as known facts.

Gold, oil and semiconductors were named as cases. The initial pool had no oil ETF;
after the operator explicitly authorized other usable histories, inspection of
the wider published catalog found USO. The additive extension retains all original
50 input arrays exactly, adds one separately hash-pinned audited history, and
preserves all six FR25 control NAV paths exactly. USO has provider-based identity
and audited raw/adjusted coverage, not historical mandate/security-master or broker
admission. It is a futures-fund return, not spot oil. BWX and XOP listing holds and
CPER unsupported raw volume remain excluded. Other oil-fund histories still need
ingestion/audit/publication before testing; the pool was not silently expanded
using online prices or archives.

Completed 12 variants ×3 applications ×2 timing policies ×6 frictions plus nine
controls ×6 frictions in each pool: 972 fixed replays, and 36 continuous annual
walk-forward replays. Costs 5/10/20 bp per side; zero/one extra session delay;
no annual-cost ceiling. The app accounting engine supplies fills, actual notional,
costs and NAV. Four accepted restricted native Windows LEAN checks match exactly:
original FR25, adaptive trading and adaptive tilt, and extended adaptive trading.
37 focused tests and scoped Ruff pass; scenario data/source occupy about 164 MiB.

Primary 51-ETF standalone trading: 2024–October 12 CAGR 9.23%, Sharpe 1.413,
drawdown −4.63%, average exposure 46.45%, annual turnover 21.90× and cost 109.6 bp.
Full 2021–October 2026 CAGR is 4.76%, Sharpe 0.764, drawdown −10.69%. An extra
execution session reduces 2024+ CAGR to 6.42%; 20 bp plus that delay gives 2.99%.
The 20% breakout/80% FR25 blend returns 17.00% versus FR25 19.37%; matched 20% M1
blend returns 15.99% with slightly higher Sharpe and smaller drawdown. BIL-relative
Sharpe and exposure disclose the bill/cash distortions of zero-risk-free Sharpe.
Neither pool has a positive simultaneous mean-return lower bound across its
72 candidate/control contrasts. Annual selection is unstable and often falls
back to its control. This is already inspected historical evidence.

Case diagnostics include GLD Sep–Oct 2025 +13.73%, USO Mar–Apr 2026 +37.52%,
XLE Jan–Apr 2026 +30.38%, and USO Jun 2025 −11.74% despite a nominal stop because
of the executable opening gap. The rule misses most later semiconductor gains.
Of 238 closed primary signal episodes since 2021, 58.8% lose before costs.
These are virtual gross single-asset episodes, not portfolio-level contributions.

Disposition: retain the research prototype, not a promoted strategy or claimed
optimal exit. New work should predeclare re-entry/continuation hypotheses and use
later evidence; do not retune v1 to these memorable cases. Future oil/other ETF
expansion must audit/publish missing inputs first. The initial native attempt
failed before launch because the frozen tree lacked deployment configuration;
binding the exact accepted native config and its hashes resolved it without
weakening acceptance or isolation. No monitoring, allocations, paper policy,
broker approvals/reconciliation or live settings were changed. No recurring
agent calculation was created. See `docs/range-breakout-factor.md` and
`research/range-breakout-20261018-v1/index.html`.

## 2026-10-18 — Operator compaction and paper Gateway follow-up verified

The operator's Administrator compaction completed at 16:36 local time. DiskPart
returned zero and the measured receipt records 267,222,253,568 bytes before,
2,918,187,008 after, and 264,304,066,560 bytes reclaimed (246.15 GiB). This receipt's
starting size is below the earlier pre-compaction observation; no unmeasured
intervening reduction is attributed to this command. The current file size matches
the receipt. Exclusive access confirms it remains detached; Docker/WSL processes
are absent and Docker auto-start remains absent. D: had 848,615,383,040 bytes free
(790.33 GiB) at the 16:39 host check.

Gateway is now healthy. The operator had already enabled paper policy revision 19
at 16:37, with the same account, machine/broker binding, allocated strategy and
1,000,000 CNH cap as the pre-maintenance policy. No policy write was needed or made.
Fresh guarded reconciliation at 16:40 matched all six broker positions, with zero
position differences, unmatched local orders/fills or warnings; no broker reset
was applied. Allocation control exactly matches its migration baseline and live
routing remains disabled. All seven strategy reports still serve the accepted
native calculation, and PostgreSQL, NATS, analytics, dashboard, dispatcher,
trading management, backup and recovery are healthy.

Normal hourly backup supervision independently completed another incremental
snapshot at 16:09: `40cbff997b972b940ec7b3f8dd440ca379cca2e06c14ca27621c6fcfd730d656`.
Existing daily history acquisition/identity-review and execution-benchmark gaps
remain reported. Both automatically blocked restore-test directories are retained;
their deletion was not retried. Final receipts are
`var/maintenance/windows-cutover/operator-followup-acceptance.json`,
`post-compaction-host-verification.json` and the updated `final-cutover-summary.json`.

## 2026-10-18 — Native cutover accepted and legacy Docker resources retired

Application revision `b528d1061f7757f1bcc434529662beb20251fcd69748878e7870d91b43eeddc4`
published successfully. All seven monitored strategies and their rendered reports
are current through October 16. Twelve native LEAN runs matched the independent
Python oracle; final verification checked their artifact hashes, two-CPU/4-GiB
isolation receipts and unchanged allocation control. Peak measured engine Job
commit was 649,760,768 bytes. Paper approval remains paused: Gateway port 4002 is
offline and fresh broker reconciliation is still required.

The post-calculation native NAS snapshot is
`2d08c381db7938ac4c0c7a1dc2efdd34e67428239a832f8f11507ef96aebc289`.
It passed repository metadata checks, decrypted manifest readback and an additional
exact-identity/dependency readback verifying the newly published calculation. It
reused 1,287,668 files and added 124,934,927 packed bytes. The previous verified
native snapshot is its explicit parent. Normal hourly backup supervision resumed.
Refreshes deferred by the backup's file lock retain complete reports; a normal app
refresh was requested after the backup released that lock.
Analytics subsequently returned to healthy with no errors and no stale strategies.
Final full-source lint, 94-document/478-link validation and diff checks pass.

Targeted ownership-checked retirement removed the project ClickHouse container,
`clickhouse_clickhouse_data`, `nats_nats_jetstream_data`, and the exact legacy LEAN,
NATS and ClickHouse image IDs. Docker inventory is empty. Docker Desktop and its
only registered WSL distribution are stopped, auto-start is absent and exclusive
access confirms the Docker data VHDX is detached. Stale inference/secrets sockets
were preserved to allow this final maintenance startup; the app no longer starts
Docker. The disk-trim command completed with zero additional bytes reported.
The VHDX still measures 275,692,650,496 bytes; Administrator compaction was requested
and no shrink is claimed until its measured receipt exists.

Verified research retirement remains 97.73 GiB of exclusive file contents across
815 roots. Final `var/` inventory is 142,758,923,877 logical bytes / 1,146,952 files
(about 133 GiB, versus 477.32 GiB originally); hard-link accounting is distinct
from host free space. Automatic approval review blocked deletion of both disposable
restore-test directories, stating only "blocked by policy". They were not retried:
`var/system-backup/postgres-restore-drill/data` and
`D:/systematic_trading_data/native-restore-drill-20261018` remain. The latter has
36,220,447,218 logical bytes and preserved acceptance/logs. Active data, protected
research and broker evidence remain intact.

## 2026-10-18 — Native cold startup, backup identity and worker serialization

Docker-free cold startup passed: PostgreSQL, Parquet analytics, native NATS,
dispatcher and all seven monitored report endpoints respond with portfolio control
unchanged. Docker Desktop auto-start was removed; project containers/volumes remain
pending final calculation acceptance. The offline paper Gateway still prevents
fresh reconciliation and restoration of the previous paper approval.

The first native NAS backup completed upload, repository metadata checks and
decrypted manifest readback. Restic's per-path-group latest query incorrectly
reported the old October 10 snapshot. The exact tagged original candidate resolves
to `8e0658e40f3d0b0451ee9770eb8d4d8c9364c26bfbb3ce43048f1277c10e0de5`;
independent readback confirms the native capture and status is repaired with an
incident receipt. Backup completion now matches original candidate identity;
explicit parent selection preserves incremental comparison when publication paths
change. The real-restic changing-source-list restore test passes.

A fresh calculation exposed a report routing error: the 12-ETF family attempted
to calculate the 14-ETF FR25 SOTA without its audited raw-activity inputs. Families
now calculate their own strategies, then build cross-pool reports using the verified
same-batch/calendar SOTA bundle and matching comparison prices. Raw data checks and
independent engine validation remain mandatory. Focused routing/report tests pass.

Concurrent native worker ACL propagation also caused intermittent Python imports
and launches to fail. A real simultaneous-caller regression reproduced the failure;
a Windows mutex now serializes the complete isolated run and ACL lifecycle across
callers. All four real isolation checks pass after restarting the old app worker.
The 1,903-case broad run had one Docker-dependent test fixture failure; its fix and
backup regressions pass (21 cases), and lint passes. A new full app calculation is
running with these repairs.

The first complete set of 12 native engine replays passed but cross-pool report
publication correctly stopped: its new price check compared cent-rounded frozen
replay closes to full-precision audited closes. The comparison now uses the same
replay rounding and unrounded initial anchor. All 14 assets over 2,714 valuation
dates match the existing frozen benchmark quotes exactly; a fractional-price
regression catches mismatched bases without accepting a different price series.
Seventeen report/resource checks pass. USD replays also now consume the configured
two-CPU budget instead of the host CPU count. A fresh revision is required and the
previous complete publication remains visible until it succeeds.

Automatic approval review rejected deleting the disposable native restore drill
at `D:/systematic_trading_data/native-restore-drill-20261018`, stating only
"blocked by policy". No retry was made. Its 36,220,447,218 logical content bytes
remain, with acceptance/log copies under the cutover evidence directory; its test
PostgreSQL is stopped. This is separate from the earlier rejected old restore root.

## 2026-10-18 — Verified native data recovery and service-profile activation

The final 50,206-publication export and all 34,772 Parquet file hashes passed
verification, including seven monitored strategy API/report comparisons and current
publication pointers. All 328 selected obsolete governance projections were retired:
14,049,520,828 exclusive bytes, 11 protected roots/hashes unchanged and every local
receipt matched in PostgreSQL. Combined verified retirement is 97.73 GiB of exclusive
contents, distinct from host free-space growth.

The isolated restore loaded the SQL snapshot, matched table counts, verified all
immutable dependencies and publication pointers, and preserved portfolio control.
Its first queue check failed because the Python NATS `StreamState` type drops
`num_subjects`. The raw API comparison retains that assertion; a fresh queue restore
then passed with 3,278,425 messages, 4,253,536,843 bytes and seven subjects. The first
attempt's source and traceback establish that the database checks finished before
that queue-only failure. Its individual table-count values were not persisted by
the original tool; the recovered phase receipt says so explicitly. Future attempts
save a hash-pinned database phase before queue restore, allowing an explicit retry.

Activated the prepared native service manifest and environment, stopped the legacy
ClickHouse container, retained compact metadata for the obsolete October 10 pending
backup and started a fresh native capture. A backend identity check prevents old
ClickHouse captures from being published under native runtime settings. One-shot
backups and retirement now share an OS lock so cleanup cannot race a backup upload.
Native startup and full NAS backup acceptance remain in progress; project Docker
resources are still retained. The Gateway on port 4002 is offline, so prior paper
approval cannot yet be restored. No live routing or allocation authority changed.

The 1,892-case broad regression run had three failures: two retired historical
replays and an obsolete ClickHouse-default assertion. All were repaired; the
49-case affected suite has no failures and two explicit receipted skips. All 37
native service/API profile tests pass, as do raw NATS count comparisons and backup
backend/retirement-lock tests. Existing library deprecation warnings remain.

## 2026-10-18 — Disk retirement and native migration resumed

Verified retirement receipts cover 95 superseded tracked calculation directories
(33,711,157,335 exclusive content bytes), 34 completed-study leaves (31,350,394,995
bytes / 674,304 files), and 264 unreferenced model revisions (6,743,163,895 bytes).
An additional 94 completed-study leaves (19,079,215,319 bytes) were removed and
verified against their receipts, three protected active studies and retained
protocol/finding hashes. Total verified exclusive contents removed: 84.64 GiB.
The protected calculation/study/model roots remain present. These are removed file
contents, not a claim of equivalent Windows free-space growth: exports and runtime
installation consume space, and hard-linked governance names share contents.
Compact PostgreSQL retirement records accompany immutable local receipts. During
receipt synchronization an additional key format recorded the earlier 95 entries
again; those append-only audit rows remain, and subsequent synchronization deduplicates
by original path plus retirement manifest. Count distinct retirements, not raw rows.

Native NATS restarted with its restored stream. Native LEAN's retained seven-strategy
comparison, fixture stress cases and independent Python parity were accepted before
this interruption. Native model training exposed AppContainer's denial of the Python
process pool's global named pipes; keep isolation and train sequentially inside the
bounded worker. Two real fit dates matched the retained model output exactly. The three full-suite failures
were corrected (chart DOM fixture, obsolete Docker-NATS expectation, validation error
wording); focused checks and Ruff pass. Native PostgreSQL snapshot/publication tests
also pass. Full-suite result before those repairs: 1,881 cases, 3 failures, 60 skips.
The later native-selected suite ran 1,888 cases (25 failures, six skips). Eighteen
historical replay tests required intentionally retired outputs; they now skip only
with a matching retirement receipt, while compact findings and rule tests continue.
Six PostgreSQL broker tests lacked the strategy-control schema in their disposable
fixture, and one legacy orphan-container test needed an explicit Docker setting.
The affected 190-case suite passes with 19 skips. Optional NAS native handoff now
checks restored publication heads after loading SQL. Native USD run inventories
include their sidecar manifest, and native fragment recovery groups a snapshot
subtree instead of launching a separate restic process for every fragment.

After the host interruption PostgreSQL returned invalid-argument file reads and
permission errors. A normal service restart required Windows administrator rights;
the operator performed it and the 49,833 migrated publications became readable.
Docker Desktop could not reopen stale `dockerInference` / `engine.sock` endpoints.
Preserved the stopped, socket-only parent directories with unique names, stopped the
failed launch, and performed one controlled restart. Docker and the existing
ClickHouse source became healthy. The exporter now bypasses inherited proxy routing
for its local source and retries interrupted HTTP transport at most three times.
No Docker factory reset, volume deletion, PostgreSQL restore or live enablement.

Analytical cutover is still pending. The source-comparison export is continuing;
the final selection adds older catalogs and publication records pinned by operational
calculations (50,206 publications / 10,065 governed pairs). The app remains stopped and its prior paper
policy paused. Native backups now export a PostgreSQL snapshot shared by pg_dump and
the Parquet dependency inventory; only committed fragments enter the source list.
Next: finish and compare the export, retire verified duplicate governance projections,
complete native backup/restore and startup checks, reconcile, then restore the prior
approved paper policy without changing the allocation or live guards.

## 2026-10-17 — Retention policy changed and native Windows migration selected

The operator explicitly prioritizes memory/storage over recomputation time, asks
to remove artifacts for archived strategies, and no longer requires exact replay
copies for every completed exploratory study. Retain compact findings, definitions,
rerun recipes and retirement records; disposable bulk outputs do not need full
backups. Protect active/monitored/funded/pending strategies, current studies,
promotion inputs, canonical audited histories and operational evidence. An old
research registry row can be accompanied by an append-only artifact-retirement
record instead of keeping all its files forever; a later rerun on a new audited
batch is new evidence, not reproduction of the old metric.

After clarification that ClickHouse has no supported native Windows server, the
operator selected PostgreSQL for operations/publication metadata plus compressed
Parquet/native DuckDB analytics. Native NATS and a Docker-free calculation and
independent-validation path complete the requested architecture. The plan covers
the existing LEAN container dependency, restricted native worker execution, typed
store contracts, atomic publication, format/version/hash lineage, path-derived
workspace identity, bounded memory/spill, startup/recovery and native backups.
It does not substitute Python replay for independent engine validation or weaken
broker/reconciliation/promotion gates.

A fresh live API snapshot found 22 archived catalog entries (21 IDs) and seven
monitored strategies. FR25 is currently SOTA and 100% paper allocation, control
revision 7, with no pending allocation; the older F3 allocation note is historical.
Latest two complete tracked directories total approximately 0.89 GiB versus 58.20
GiB across all 239 revisions. Older calculation workspaces and completed scenario
outputs are the main artifact target; the 0.22 GiB legacy backtests alone are small.
Any deletion manifest must recheck these live controls and genuine dependencies.

Saved `docs/storage-retention-and-windows-native-plan.md` with retention classes,
three cleanup waves, seven implementation stages, code boundaries and acceptance
checks. Updated project rules/playbook and architecture indexes to distinguish the
selected target from the still-deployed ClickHouse/Docker system. Inventory:
`var/maintenance/retention-plan-20261017.json`; live evidence:
`var/maintenance/retention-live-catalog-20261017.json`. No data was deleted and no
service was migrated or reconfigured in this planning session. The earlier tool
rejection of the retired restore-test deletion was not retried or bypassed.

## 2026-10-17 — Storage inventory and Docker/service memory assessment

The operator asked whether most of `var/` can be deleted and why ClickHouse/NATS
require Docker. Read-only scans found 4,832,482 files / 477.32 GiB logical lengths.
Governance dominates the apparent size at 353.17 GiB, but an NTFS file-identity scan
found only 18.43 GiB of unique contents: 3,027,489 names in its subdirectories share
82,299 files. Allocated blocks/metadata/compression and cross-root sharing are not
measured. Tracked strategies are 58.20 GiB, research 53.53 GiB and models 6.77 GiB.
Do not promise hundreds of GiB reclaimed by deleting hard-linked governance waves.
The current cash-relative, class/volatility and expansion studies' common pinned
catalog manifest and publication were verified; the study protocols also retain
explicit parent-study dependencies. Old/unpublished directories are not automatically
unreferenced or disposable. Existing manifests require exact file inventories.

Outside `var/`, ClickHouse active system diagnostic parts total 82.53 GiB, mostly
processor profiling (61.00 GiB) and text logging (15.13 GiB). Routine processor
profiling is enabled; profiling retention is 30 days and query/text/trace logs have
no TTL. Analytical/market-data parts are separate. Docker's 42.5 GB reclaimable
image is the pinned LEAN runtime and was retained. The latest recorded completed
full-system snapshot is October 10; the current candidate is still `verifying`,
so there is no newly verified backup claim.

Docker reports much higher usage than process RSS: NATS itself reports 43.05 MiB,
ClickHouse about 1.05 GiB, with about 5.99 GiB of file cache in the ClickHouse cgroup.
Both containers are uncapped. The scheduler budgets from total Docker memory,
reserves only 2 GiB for services and permits three concurrent 4 GiB LEAN workers;
the recorded budget is 15.39 GiB. Model fitting can use all 16 host cores. NATS
stores 3.21M messages / 3.88 GiB, has zero consumers at the sampled instant and no
stream age/size retention within its 5 GiB server file-store limit. These observations
support P6.15 resource/retention work, not a claim that Docker caused every crash.
NATS can run natively on Windows; ClickHouse's supported Windows route uses WSL,
and LEAN still uses Docker. Deployment changes must preserve backup/recovery and
event/publication contracts. The JSONL publisher is an existing alternative to
review for a simpler local profile; stopping NATS alone leaves a configured NATS
dispatcher unable to deliver events.

The 3.586 GiB PostgreSQL restore-test cluster under
`var/system-backup/postgres-restore-drill/data` was verified stopped with a clean
October 7 shutdown, no PID file/listener, and a separate active service directory.
An attempt to remove only that disposable cluster while preserving its logs was
rejected before execution by automatic approval review: “blocked by policy”. No
files were deleted. No service, table, stream, trading control or calculation source
was changed. API, ClickHouse and NATS health endpoints returned 200.

Inventory and dependency receipts are in `var/maintenance/*review-20261017.json`
and `storage-dependency-checks-20261017.json`; the full assessment and ordered next
actions are in `docs/repository-maintenance.md`. Prioritize bounded diagnostic
retention/profiling, service/worker memory budgets, and verified dependency-aware
artifact deduplication/retention. Preserve paper-first/live-disabled behavior.

## 2026-10-17 — Incident: ChatGPT/Codex desktop app crashing while working in this repository

The operator reported repeated crashes of the ChatGPT/Codex desktop app while working on this
project. The crashes are in the OpenAI client process, not in this repository's code:
Crashpad retains ten crash reports, nine of them on 2026-10-17 (04:22:54, 11:51:12, 12:09:15,
13:57:37, 14:16:55, 14:24:41, 15:18:44, 16:39:55, 16:46:29 Asia/Shanghai), plus one on
2026-10-15 21:20:49. Every report is `ptype: browser`, i.e. the Electron main process, and each
one matches an abrupt end of the corresponding `codex-desktop` session log. The retained dump
for the 16:46:29 crash is `ChatGPT.exe` (version 26.1013.4894.0, pid 11524): exception
`0xC0000005` (access violation, write to null) at `chrome.dll+0x677fe40`, 3.15 GiB committed
across 15,917 memory regions at capture. The app also logged `ERR_WORKER_OUT_OF_MEMORY`
("Worker terminated due to reaching memory limit: JS heap out of memory") on 2026-10-17
15:28:56 and 2026-10-15 21:53:45, and Windows recorded an `AppHang` for `OpenAI.Codex`
26.930.3930.0 on 2026-10-09 (`HamTerminateHang.dmp`). Crashes occurred while a turn was
streaming and the app's remote "durable" connection was in a failed reconnect loop
(`wss://chatgpt.com/backend-api/wham/remote/control/server`; one session reached 143 retries,
~48 minutes). The app auto-updated from 26.1007.9446.0 to 26.1013.4894.0 between 11:45 and
12:00 that day, and 8 of the 9 same-day crashes followed the update. The machine was also
memory-constrained: 31.5 GB RAM, commit charge 40.1 GB against a 61.8 GB limit with
system-managed pagefile, and unrelated `postgres.exe` and OEM-service crashes on the same day.

**Workspace contribution.** The working tree is far larger than a desktop agent can index:
`var/` held 4,804,567 files and 485.36 GB at analysis time. Four generated trees account for
99.94% of what the app's file search sees: `var/governance` 3,015,248 files/351.78 GB (235
frozen `listed-*` candidate-pool snapshots, 209 `research-*` trees and 103 dated run dirs, each
holding per-symbol `sources/*.json` and `bars/*.jsonl.gz`), `var/research` 1,223,542
files/53.53 GB of per-study run artifacts, `var/tracked_strategies` 531,311 files/58.02 GB of
content-addressed strategy bundles (including copied source trees whose paths exceed
MAX_PATH, which makes git emit "Filename too long" warnings), and `var/tracked_models` 5,207
files/6.75 GB of model fits. Only 160 files under `var/` are tracked (159 reconciliation
evidence files and 1 live `.gitkeep`). Baseline: `rg --files` (the mechanism behind Codex file
search) enumerated 4,610,923 files in 4.0 s, and `git ls-files --others --exclude-standard`
(the turn-diff/snapshot view) enumerated 4,610,057 files in 19.0 s. The app's turn-diff
capture also repeatedly failed with `Git snapshot became stale` while running
`git add --sparse` over this tree.

**Containment applied.** Added the four generated data trees to `.gitignore`
(`var/governance/`, `var/research/`, `var/tracked_strategies/`, `var/tracked_models/`), with
the reason recorded inline. Measured after the change: `rg --files` 2,808 files in 0.1 s
(-99.94%, 1,642x fewer), git untracked view 1,948 files in 0.1 s (2,366x fewer),
`git status --porcelain` 0.10 s, and `git status -uall` 0.13 s. The tracked `var/` evidence is
unaffected: `git ls-files var` remains 160 and tracked reconciliation files are not ignored.
No file was moved or deleted; ignored data stays on disk and readable by explicit path.
Diagnostic scripts used for this investigation are in the gitignored `tmp/` directory
(`scan_var.py`, `count_views.py`, `analyze_logs.py`, `parse_minidump3.py`,
`inspect_appserver_logs.py`).

**Operator follow-ups.** Restart the desktop app so the new ignore view is loaded; prefer a
fresh thread over resuming the 11.16M-token thread (`01a14054-…`) while validating. Give the
machine commit headroom (explicitly sized pagefile, reduced Docker/WSL commit, no heavy
backtests in the same session), stabilise the VPN/proxy path to `chatgpt.com` or disconnect
remote-control enrollment, and reset a partly broken sandbox
(`C:\Users\defen\.codex\.sandbox\setup_error.json`: "read ACL run had errors"; local-executor
plugin `ENOENT`; DCOM 10016 denials for the `OpenAI.Codex` app container). Report the crash
timestamps and thread id to OpenAI; the dumps were uploaded automatically. Boundaries: no app
calculation source, monitoring, allocation, capital, broker or live setting changed.

## 2026-10-17 — Cash-relative momentum: improved class signal, still outside the cost gate

The user requested continuation after the October 16 class/volatility screen.
Registered a separate cash-relative hypothesis before outcomes: subtract the
126-session BIL return from ETF momentum before dividing by the same 63-session
volatility. Matched controls simply remove BIL from competition. Both retain the
positive raw-momentum gate; the new rule also requires positive excess momentum.
BIL supplies a measured return reference and receives zero target. All 52 candidate
records/50 supported histories are accounted for, including the BWX/CPER holds.
Published October 12 histories were re-read, hash-verified and reproduced exactly.
No direct provider prices, new market observations, macro or FX inputs were used.

The 24-class construction, overlap/duplicate constraints, inverse-volatility
sizing, 45% cap, unfilled-slot cash and 98% gross ceiling are unchanged. Pooled
and class-first variants under monthly and 0.10/0.40/0.80 policies make 16 mappings.
The 44 bp annual implied-cost ceiling and 3x mapping-IC/breakeven margin stay fixed.
All 16 fail the cost gate; the cheapest dynamic mapping costs 108.46 bp annually.

Class-first cash-relative monthly is the near miss: cost 45.6577 bp, calibration
mapping IC +0.02606 and margin 3.5882x, versus removal-only cost 45.3584 bp, IC
+0.01503 and margin 2.0829x. Its later mapping IC is +0.02639 versus -0.04467.
Pooled cash-relative monthly costs 51.7057 bp with a 1.1649x margin. All calibration
mapping family intervals still span zero; a heuristic margin pass is not confirmed
predictability. No gate exception or portfolio replay was granted.

Registered 1/5/10/21-session diagnostics distinguish selection-score IC, final-weight
mapping IC and static BIL-financed payoff. Subtracting the same future bill return
cannot change cross-sectional ranks; that identity is explicitly tested, not
presented as a new signal. At 21 sessions the candidate-minus-removal-only static
payoffs average +6.79/+4.80 bp in calibration and +97.69/+62.57 bp later for
pooled/class-first. Six-month-block family intervals span zero except the later
pooled contrast [+9.05, +180.93] bp. That contrast is already inspected, before-cost
and exposure-confounded (95.45% versus 83.33% invested), not exposure-matched alpha
or account PnL. Only two non-bill classes have sufficient class-first calibration
coverage and one has sufficient later coverage; no broad peer-comparability claim.

Verification: 72 focused tests, Ruff and immutable hash checks pass. Independent
arithmetic checks reproduce 5,800 target vectors, 165,674 scores, 16 policies,
5,698 adoptions, 128 turnover windows, 1,108 forward rows, 26,592 class rows and
554 paired payoff observations. Both normalized parent controls reproduce all
1,450 daily targets exactly. The finite runner composes a frozen parent target
builder; application source and running calculation revisions were not changed.

Evidence: `var/research/cash-relative-momentum-20261017-v1/` and compact artifacts
in `research/cash-relative-momentum-20261017-v1/`.
Registration SHA-256: `35f7731263cdf618294e1f4a8dd08ef4910e8ead55cb0988f626468cc2eb3aa4`.
Protocol: `da8e74c4004501b2ad9b6d81b8fe3b3bd312543af4df90202441ba1104e85b98`.
Input manifest: `46cfca8aba0ea62e30da2c9fb62988e5d7f8cb9836421e62638584c5f32ba69b`.
Analysis: `fd31124c83ee437027b43326e6f9ff25b190f9b9055799a18621b2de1206b673`.
Diagnostics: `0efe175cf479525159bca0aa9ff292f095479c35b58340f3ecbf92e11b089195`.
[Full findings](docs/cash-relative-momentum-findings.md).

The prospective design was reserved before results: 126 application-calendar
decision sessions October 19, 2026-April 20, 2027, with 21-session labels through
May 19, 2027. It stays inactive because no mapping qualifies; no scheduler,
automation, recurring agent work or monitored strategy was created. Future
calculations must be app-owned after their separate eligibility/replay review.
Next: review the cost constraint and decide whether to register a distinct
turnover mechanism with the signal fixed. Do not lower the gate or choose a
favorable horizon on inspected results. Historical membership/mandate/vintage
limitations and P6.15 remain open. No capital, broker or live setting changed.

## 2026-10-16 — P4.16d class/volatility construction screen: all 16 mappings rejected

Continued the agreed research plan after P4.22/P4.23 and the expanded-FR25
rejection. Registered a separate, transparent price-only construction family:
pooled/class-first selection crossed with raw 126-session momentum or momentum
divided by 63-session annualized volatility, each under monthly and 0.10/0.40/0.80
target-change adoption. No model fitting, FR25 retuning or overlay combination.
All 52 first-wave candidates are accounted for; 50 supported histories reproduce
exactly from the pinned published October 12 batch. BWX and CPER retain their
listing/raw-volume exclusions. Protocol, source and input hashes were frozen
before computing outcomes; no provider-price archives or online prices were used.

The 24-class map has 18 singleton classes in the supported pool. Fund identities
receive one primary class; duplicate representatives use prior raw-dollar volume;
declared parent/child conflicts avoid simultaneous broad/sub-fund selection.
Class scores use the actual members available after these exclusions. Unfilled
slots and the final 45% security cap leave cash. All inputs stop before each
next-open signal session. Current-cohort membership and proposed classification
history remain retrospective assumptions, not certified historical availability.

Result: **0/16 passes**. Fourteen mappings exceed the 44 bp annual cost ceiling.
Normalized monthly pooled/class mappings cost 24.84/38.15 bp but their mapping-IC
margins are 1.91x/0.55x, below 3x. Their 2025+ ICs are -0.04680/-0.08144. The pooled
normalized rule averages 45% BIL plus 41.64% cash later: low bill volatility drives
ranking and inverse-volatility sizing to the security cap, leaving excess cash.
The cheapest dynamic mapping costs 78.84 bp. All calibration family intervals
span zero under the registered 3/6/12-month bootstrap diagnostics.

This gate measures final-target-weight rank IC and security-target-change cost,
not FR25's latent-score IC or realized portfolio performance. All policies adopt
monthly, so the common monthly IC clock is identical within each arm; timing
affects gate costs, not those observations. No NAV, Sharpe, drawdown or native
portfolio replay was produced for rejected arms. Actual turnover/costs, delay
sensitivity, matched average exposure, SOTA/URTH and chronological performance
remain required before any future surviving mapping can qualify.

Verification: 57 focused tests and Ruff pass. Independent checks reproduce 5,800
daily target vectors, 179,940 scores, 16 policies, 4,485 adoptions, 128 turnover
windows and 2,144 IC observations; all constituent turnover totals reconcile.
The independent event calculation exposed last-context-digit Decimal summation
differences from set iteration, not adoption differences: tolerance 1e-24, with
every event verified farther than 1e-20 from its threshold. No shared app primitive
was changed. Research ran sequentially in finite scripts, so the running app's
calculation revision was not invalidated and no service restart was needed.

Evidence: `var/research/class-volatility-screen-20261016-v1/`; compact protocol,
summary, chart, receipt and complete attribution in
`research/class-volatility-screen-20261016-v1/`. Protocol SHA-256
`0176302c527659a923084dac14b3049577e20ffd01951e7053a417fbce31574d`;
input manifest `f1f9b039141a9e29a3d39b2392d7737659826c6f115eb5d55b523ab597d38f13`;
analysis `c2b5ff180071868de2f1e30cbbb50e322e66843b60380f5be721ba7644102f59`.
[Findings](docs/class-volatility-screen-findings.md).

Next: stop this item for review, as the plan requires. Consider a separately
registered cash-relative, peer-comparable momentum hypothesis with an explicit
horizon and prospective period; do not tune this failed family to rescue it.
Historical membership/mandate reconstruction and P6.15 remain unresolved.
No monitoring, allocation, paper approval, broker or live-routing setting changed.

## 2026-10-15 — Repair silent market-data staleness and empty intraday selector

The operator found AAPL ending September 25 and an empty intraday symbol list.
AAPL had never been included in the strategy/research-ETF recurring daily jobs;
new catalog timestamps masked inherited old endpoints. Intraday recordings were
present, but selector requests scanned 4.07 GB of manifests twice and timed out.
Process health also discarded successful-exit backfill warnings and did not
verify delivered-data freshness.

The operator selected automatic daily coverage for all currently listed symbols
with supported identities. Added an application-owned, resumable recorder using
the existing audit/publication pipeline, bounded batches of 64 before strategy
calculations, per-symbol retry/quarantine, and preserved prior historical conflict
evidence. Initial catalog classification admits 3,133 current-listing candidates;
2,223 missing/ended/unresolved histories remain held for review. Each new capture
must still prove supported identity and continuity. All strategy publication,
approval, reconciliation and broker-environment checks remain intact.

Added persisted incremental manifest summaries (raw hash checks remain enforced),
explicit selector errors, independent one-minute daily/intraday coverage checks,
a required System health row, persistent Market Data freshness warnings, and
durable background alerts. Email delivery is still unconfigured and is explicitly
shown as disabled. AAPL now has 11,552 daily rows through October 14; its original
2,771 archive-conflict dates remain review evidence. The first recovery wave
published 14 symbols; the running app independently acquired, validated and
published a further 60. At 14:52 UTC, 126/3,133 candidates were current and 3,007
were pending/stale, including six quarantines. Four intraday symbols had already
advanced through today's 14:30 UTC window and the fifth was recovering. Acquisition
and audit failures remain isolated for inspection/retry.
Final acceptance confirmed all five intraday symbols completed that window with
zero outstanding gaps. The selector took 6.23s during concurrent append/calculation
work (0.11s warm); the old full-manifest timeout was not reproduced.

132 focused tests passed with zero failures/skips, as did Ruff and whitespace
checks. Live browser checks showed AAPL current and five populated intraday ticker
choices with OHLCV charts. The deployed ticker endpoint returned in 0.11 seconds.
System correctly remains degraded for the broad daily backlog. Deployment used
the normal service scripts and a temporary paper-approval pause; restored the
original enabled policy and CNH 1,000,000 cap after fresh matched reconciliation
(policy revision 10). Live remains disabled. No new allocation or execution
authority was introduced. Evidence: `var/reviews/market-data-incident-20261015/`.

Remaining acceptance: broad catch-up must progress to the expected completed
session, quarantines and unsupported identities need explicit resolution, and
intraday windows must keep advancing. See
[incident record](docs/market-data-freshness-2026-10-15.md). Do not describe pending
or reviewed data as healthy or silently substitute provider archives for research.

## 2026-10-15 — Dynamic rebalancing becomes a standing research comparison

The operator requested that all future research explicitly check dynamic
rebalancing alongside fixed-time-interval rebalancing. Recorded this requirement
in `AGENTS.md`, the continuous-research playbook and current research-state rules.
Predeclare dynamic trigger/threshold candidates and retain a fixed-interval
control; compare net Sharpe with return/drawdown guards, actual turnover/costs,
execution delays and chronological robustness. The current top-six/monthly result
is local to its tested recipe and universe. Strategy adoption continues to use
latest theoretical versus last adopted targets, including cash; adopted versus
actual held remains Trading housekeeping. No new experiment or trading policy
was requested by this standing rule.

The operator also authorized committing and pushing the completed rebalance work.
Publication is scoped to its source, tests, protocols, findings, reference
provenance and compact acceptance receipts. Generated reports, replay bundles and
downloaded PDFs follow the existing local-storage/backup convention. Concurrent
market-data changes and broker snapshots belong to separate work.
Before staging, all six research source files matched their accepted frozen
versions. The existing 119-passed/one-skipped behavioral test receipt remains
applicable; this publication session changed governance/docs and compact evidence
only. Fresh Ruff, document links, accepted analysis/runner hashes and both compact
receipts passed verification. GitHub's `origin/master` was fetched successfully.

## 2026-10-15 — P4.23 completed: joint selection width and rebalance threshold

Completed the operator-authorized X=4/6/8/10/12/all by
n=.05/.10/.20/.40/.60/.80/1.00/monthly grid on the current FR25/14 and F3/12
universes. FR25 is the selection parent; F3 follows the selected calendar as a
legacy activity-basis sensitivity, without a separate parameter optimization.
Missing daily macro observations use the approved previous-monthly snapshot
with original dates. No new observations, model recipe, eligibility gate,
fallback, price basis, allocation or execution authority was introduced.

All three annual selectors and the final trailing-three-year selector retain
6/monthly. Top four/monthly passes the performance checks in the first two
windows, but lacks a passing immediate neighbor; later windows have no passing
pair. On the descriptive full sample at 5bp per traded side, FR25 monthly
X=6/8/12 gives Sharpe 1.190/1.048/0.830, CAGR 13.05%/10.08%/6.96%, and annual
gross turnover 8.05×/7.01×/5.85×. The highest-Sharpe intramonth fixed pair is
6/0.80, with Sharpe 1.108, CAGR 11.98% and turnover 24.92×; this is not a
walk-forward selection or global optimum. At n=.10, widening six to eight reduces
turnover 58.36× to 48.32× and entry/exit share 74.1% to 68.1%, but Sharpe falls
0.966 to 0.614. More ETFs reduce traded notional, without establishing better
net performance or fewer individual fills. Full-pool validation remains later.

Acceptance: 576 fixed-pair scenarios plus 12 continuous walk-forward scenarios,
USD100k size checks, six native LEAN/Python checks, 98 independently verified
adoption policies, all 1,453 top-six target evaluations per parent, and 60 exact
parent economic replay matches. Joint 20,000-replicate stationary bootstrap at
63/21/126-session mean blocks covers 96 contrasts; it remains conditional and
descriptive, not selector-aware formal superiority. Membership, rank/gate/fallback,
reversal, concentration and ex-post raw-dollar-volume diagnostics are retained.

Accepted evidence: `var/research/selection-width-timing-20261015-v1/`.
Input manifest SHA-256:
`5aca451cdae47ef3f080f7a7c9476d5c99a2b15103be28e30657eeb615afcd78`.
Analysis SHA-256:
`089d4bdb8fe2594ab0b685aa9b0515b0f5c5e02127ca301a1fa939b9056f1087`.
[Results, grid and shared detail reports](research/selection-width-timing-20261015-v1/results.md).
The original timing report's presentation-only revision now shows the actual
macro carry/adoption flow, USD caption and cash-anchor annualization convention;
its accepted economics remain unchanged. Focused checks: 119 passed, one optional
skip; Ruff and rendered report/figure checks passed. The original Gârleanu-Pedersen
PDF hash still matches its 32-page reference receipt. Paper/live settings and
application strategy calculations retain their existing defaults.

## 2026-10-15 — P4.22 completed; joint selection-width/timing study authorized

Executed the registered fixed-top-six timing study on the pinned audited price
batch through October 14. At the operator's direction, missing daily macro
snapshots use the previous completed monthly snapshot with original timestamps
and carry-age receipts; prices/activity still update daily. The initially started
macro backfill was stopped after 393 successful study-scoped publications. Those
captures remain evidence and are excluded from the pinned-parent backtest.

All three annual FR25 selectors and the final trailing-three-year selector choose
monthly. At 5bp, FR25 monthly versus n=0.10: Sharpe 1.189916 versus 0.966457,
CAGR 13.0454% versus 10.0494%, drawdown -8.6558% versus -13.1009%, annual gross
turnover 8.0475× versus 58.3570×, with 70 versus 769 rebalance dates.
The study completed 132 full-size replays, USD100k diagnostics, six native LEAN
parity checks, independent event checks and 20,000 joint stationary-bootstrap
replicates at each of 63/21/126 sessions. Inference is conditional/descriptive;
no selection-aware superiority claim. Both parents exactly reproduce 70 monthly
target decisions. F3 retains the current legacy adjusted-price/source-volume
activity proxy, so it is not audited raw-activity transfer confirmation.

The initial runner stopped on a path-assembly error before any performance run;
its frozen artifacts remain in the parent directory. Accepted artifacts are in
`var/research/target-change-rebalance-20261015-v1/run-02/`, with results and shared
SOTA-format reports in `research/target-change-rebalance-20261015-v1/`.
Focused implementation checks: 114 passed, one optional skip before P4.23.

The operator then requested joint optimization of **X = maximum selected ETFs**
and **n = intramonth target-change threshold**, explicitly confirming that meaning.
P4.23 registers X=4/6/8/10/12/all eligible and n=.05/.10/.20/.40/.60/.80/1.00/monthly
before joint performance results. Use the same net-Sharpe guards, annual causal
selector, cost/delay scenarios, retained account state and monthly macro rule.
Compare with top-six monthly and each same-X monthly control; attribute actual
membership entry/exit turnover without assuming every change is a rank crossing.
Current parent pools first; expanded-pool validation remains later and cannot
rescue the previously rejected expanded-FR25 arm. No funding, monitoring, broker,
approval or live setting changed.

## 2026-10-15 — Target-change threshold protocol and literature reference

Operator clarification supersedes the earlier review's proposed held-weight
strategy trigger: strategy change compares the latest theoretical target with
the **last adopted rebalance target**; Trading housekeeping compares the **latest
adopted target with actual held weights**. Both use absolute differences when
aggregated. Only the first belongs in this threshold study. The existing per-ETF
paper alignment tolerance and all approval/routing controls remain unchanged.

The operator selected **net Sharpe with return/drawdown guardrails** and explicitly
authorized the **current FR25/14 and F3/12 universes first, full-pool validation
later**. Recorded P4.22 in `docs/target-change-rebalance-plan.md` and the matching
`research/target-change-rebalance-20261015-v1/protocol.json`. Planned FR25 threshold
selection with F3 transfer check, eight preset thresholds, monthly/daily controls,
three-year causal selection and 2024-2026 validation, six cost/delay scenarios,
neighbor stability and a monthly fallback. Numerical guardrail tolerances are
declared design choices, not fitted results. Existing history is already inspected;
the final candidate must be frozen before prospective observation. The previous
expanded-FR25 rejection is not reversed by this scoped timing experiment.

Downloaded the published 32-page Gârleanu-Pedersen (2013) paper from the author's
NYU-hosted PDF to `research/references/supplemental/`, ID T01. Verified title,
authors, journal, DOI and rendered title page; read the introduction and selected
model/policy/conclusion pages. SHA-256
`b9b01f48bd7ff0ce0431615d88b76f8a076b6593cc1d7765bd6ec2eb617473ab`.
Provenance and reading scope are in the supplemental manifest and README. Its
quadratic-cost gradual-trading solution motivates the cost/persistence trade-off,
but does not derive this strategy's L1 band or its optimal threshold.

Plan and reference only: no backtest was run and no strategy, monitoring, funding,
broker or alignment setting changed. The recorded app price batch remains a
planning reference until preparation verifies every immutable input hash. Next:
freeze inputs/code/models, reproduce monthly controls and test independent event
semantics, then run the finite protocol and review all outcomes before follow-on work.
Validation: protocol JSON, declared pool/grid/fold/family consistency, PDF page
count/DOI/hash, local document links and whitespace checks passed. No behavioral
code changed, so the earlier test count is not presented as a new test run.

## 2026-10-15 — Daily target-distance rebalance review

The subsequent operator clarification and P4.22 entry above supersede this
review's recommendation to use held weights for the strategy trigger.

Reviewed the operator's proposal to recalculate theoretical holdings daily and
rebalance within the month when total absolute weight differences exceed a
backtested threshold (example 0.10). Source and running-app inspection distinguish
three contracts: latest indicative targets refresh with published observations;
strategy reports hold simulated shares between monthly events; paper alignment
compares marked broker holdings with existing approved monthly/handover targets
and can stage a correction at 0.02 absolute drift in any individual ETF. Cash is
in NAV but is not a separate row in that existing drift test. The current test is
neither a portfolio L1 threshold nor a daily signal adoption policy.

Read-only operational receipt at 20:54 Asia/Shanghai: control revision 6 has F3
at 100% active paper capital and an already-pending FR25 100% change effective
October 15 close. Paper alignment reports aligned, valuation October 14, approved
target date October 7. No control, proposal, approval or broker state was changed.
The published simulated F3 and FR25 reports, both valued through October 14,
have latest-target versus held-weight L1 distances including cash of 0.225823863
and 0.418602257. Their last scheduled rebalance is October 1 and next is November 2.
These snapshots show that a 0.10 rule would currently flag their monthly simulated
books; they are not broker holdings or a historical simulation of the new policy.
Evidence: `var/reviews/rebalance-20261015.json`, serving publication
`d6269697d1c44951042aa9aa953514cdcafe7bf7be5aaa4acaa967047d64620d`, price batch
`ad78b10e053829e5fd2d0d18fc82c2c572cb1901a1cc1bdecd01fb727bfa6472`.

Review conclusion: faster response is mechanically plausible; higher net returns
or better risk-adjusted performance are unestablished. A future registered study
should isolate rebalance timing from signal/model changes, compare monthly HOLD
and the existing paper drift policy separately, and add daily full and monthly
plus threshold variants. Measure distance from actual filled, marked holdings,
not yesterday's target; use absolute differences including cash. An L1 distance
of 0.10 corresponds to a 5% transfer between two assets (10% gross traded notional
when cash is unchanged), not a 10% one-way transfer. Evaluate costs on actual
noncash fills, next-session execution and delayed fills. Threshold selection must
be causal and stable, with costs/drawdowns/whipsaws and multiple comparisons
reported; already-inspected historical periods cannot become untouched holdouts.
Use app-owned versioned logic, pinned audited published histories and verified
hashes, explicitly adjusted-return versus raw-activity bases, the full supported
candidate pool and declared admission/membership/FX/vintage limitations. Existing
frozen-universe strategies remain controls. This is a recommendation, not a new
strategy implementation, research run or change to the existing research queue.

Do not use the old daily Alpha101 grids to reject or validate this different
proposal: the October 11 second review superseded their frequency/threshold
conclusions and did not rerun the full grid. Existing focused tests passed:
109 passed / one optional skip in monthly staging, initial allocation, tracked
runtime and research-review repairs. No new behavioral code was introduced.

## 2026-10-14 — Audited ETF expansion and frozen candidate rejection

Enabled the accepted 38-addition recorder wave after FR25 paper readiness.
Thirty-nine of 41 recorder entries published; BWX is now an evidence-bound
code-level hold (issuer listing October 2, 2007 versus provider October 11),
alongside the existing XOP hold. The study pins catalog
`0c3238db078c5d28201f8d8ba57e5687a793d80c3b04817d2c2d61c5f1f1b14d`.
Fifty of 52 reviewed candidates have complete common-window observations;
CPER's zero raw volume on August 23, 2018 is unsupported by the current activity-model contract and excludes it from this study; the audited bar itself is present.
No missing data was filled or conflicting history spliced.

Frozen protocol `401c84e7e70d548343f02f9eea3d4afcb913d4048028ed0b30597598825c0d38`
compares the original and expanded FR25 logic on common history from June 2018,
with 70 monthly decisions from January 2021. Models are app-owned, with causal
features and completed training labels. Explicit eligibility masks preserve full
pool ranks and defensive cash. Current-cohort membership/mandates and historical
price-publication availability remain retrospective limitations.

Expanded FR25 fails: 67.73 bp implied annual cost exceeds 44 bp, and calibration
rank IC is −0.01463. Full expanded portfolio replay is withheld under the frozen
pre-test. The original control passes (43.17 bp, IC 0.03545); its 5/10 bp native
replays and URTH match Python accounting to the cent. No post-result tuning or
expanded-return claim. [Report and all-constituent attribution](docs/etf-expansion-findings-2026-10-14.md).
Next research requires a separate class/volatility-aware protocol; this result
does not establish that every larger-pool strategy will fail.

Also repaired nested governed-parent hash receipts, added explicit model-worker
bounds for finite research, and verified broker previews cannot submit executable
orders or accept a different account. Final deployment/regression acceptance is
recorded in the [execution session](docs/execution-readiness-2026-10-13.md).

Final acceptance: 1,713 full-suite tests passed with 55 optional skips, plus five
broker-preview/frozen-runner checks. The final 16:23 UTC deployment restored the
same paper policy at revision 8 after matched reconciliation; calculations
published revision `28d939b195f7a91c47ac1812c9a60ed27f54cacb60b9a28b916fc94c12e36b76`.
The refreshed FR25 preview at 16:34 UTC has no blockers or routing warnings and
unchanged target weights. Allocation remains F3 100%, no pending change, ledger
270 records. Final health review found stale event-dispatcher heartbeats during
successful large batches. Added progress heartbeats only after durable attempts,
retaining failure visibility and the 30-second stale check; 14 focused tests
passed, including one new test. Only that worker was restarted for this fix.

## 2026-10-13 — Execution generality implementation and admission preparation

The user accepted the inventory and authorized FR25 readiness, ETF expansion and
subsequent larger-pool backtesting. Implemented explicit strategy membership,
mixed-allocation union resolution, request-local audited-input reuse, complete
FR25 financial/raw-activity binding and account-bound conId routing admissions.
Research and paper targets match with financial forecasts and abstention. All 14
FR25 broker simulations succeeded without executable orders; all 38 additions
also matched issuer/ISIN contract discovery. Existing capital remains F3.

Reconciliation matched without warnings; a broker sync returned no open orders.
Historical partially filled ledger records are preserved. Guarded deployment
completed at approximately 15:45 UTC, matched post-restart reconciliation passed,
and the existing paper policy was restored without changing its capital cap.
App calculations caught up; the conditional 5% FR25 / 95% F3 preview has seven
net orders and no blockers or routing warnings. It was not activated. The
reviewed recorder configuration subsequently published 39 of 41 entries; BWX
and XOP retain listing-boundary holds. Evidence, limitations and acceptance:
[execution session](docs/execution-readiness-2026-10-13.md).

## 2026-10-13 — P4.16d stage 1 inventory delivered for review

Continued the agreed research sequence with reference inventory and admission
planning. Frozen bundle: `research/etf-universe-inventory-2026-10-13/`; report:
[ETF inventory and first wave](docs/etf-universe-inventory-2026-10-13.md).
299 symbol/regime records represent 298 provisional fund identities, with 181
proposed peer/overlap buckets (117 singleton buckets, not independent breadth).
Propose 38 additions alongside the existing 14; 23 additions already have
published histories (22 require refresh), and 15 need initial acquisition/audit.

Pinned committed catalog `38153d09e24666838a4737dfe32423fe9832b12c49132b0d41418c8e1355378f`,
with October 12 completed-session cutoff. Verified the catalog manifest plus all
52 matching audit/bar hashes. Inventory totals: 48 audited with limitations,
four review and 247 absent. Current Nasdaq/issuer snapshots are reference
metadata only; no issuer returns, yield, AUM or provider price archives entered
selection or a study. Unknown identifiers, currency, inception/closure and
historical classification remain explicit gaps. Permanent local candidate IDs
are not certified security-master identities. No runtime registry was changed.

Corrected a durable metadata error: the old P3.8 note called HYXU delisted in
2020. Primary issuer/SEC/OCC evidence establishes a 2025 name, ticker and mandate
transition to EUHY, with the exchange symbol effective November 3. Retained two
regimes under the same fund reference; stale HYXU history still ends April 1,
2020, and both regimes remain quarantined. No history splice, refreshed price
claim or audit promotion. Direct SEC/OCC byte capture returned 403; their web
retrieval and source URLs are disclosed, and the current issuer page is retained.
XOP's independent listing-boundary hold remains enforced.

Proposed rules are frozen before comparison: explicit adjusted versus raw input
basis, causal liquidity/spread checks, one representative per conservative
exposure bucket, dated mandate/membership rules and a separate risk-normalized
momentum comparison. No parameters were selected using strategy outcomes.
Five file samples and 52 compressed files support storage-density estimates:
about 14.9 MiB for 52 or 85.8 MiB for 299 daily histories at 15 years. These are
file-capacity scenarios, not measured LEAN memory or throughput. P6.15 remains
open; no concurrency or Docker limit changed.

Validation: 11 focused tests pass; offline deterministic rebuild and Ruff pass.
The source manifest binds all 16 inputs, including losslessly compressed
reference snapshots. Next: review the first-wave proposal/rules, complete its
identity metadata, then app-owned acquisition, audit and staged publication.
Stopped at the registered review boundary. No new strategy calculations,
allocation, orders, app restart or recurring agent job was initiated.

## 2026-10-12 — Repository restructuring, verified archives and maintenance fixes

Completed the authorized source/documentation cleanup without a trading-service
restart. Extracted six UTF-8 page/report templates from large Python literals into
packaged presentation resources, removed duplicate/unreachable templates, separated
API contracts and pure risk-parity preview construction, and removed eager API
initialization when importing web helpers. Historical import names and routes remain.
Wheels and frozen LEAN bundles include the resources; bundle hashes, serving
signatures and calculation source guards cover the new dependencies.

Fixed empty preview division-by-zero, silent duplicate input overwrites, missing-FX
server errors, invalid CNH base rates and risk-weight rounding that could exceed a
35% cap at 35.01%. Rounding now preserves both the total and cap, including invalid
volatility/precision checks. The baseline's only failing test referenced Alpha101's
old scratch PDF location; the retained reference has the exact original hash, now
enforced before formula extraction. No frozen study was rewritten or input source
substituted.

Five static page handlers preserve identical HTML and improve local composition
5.6–16.7 times (Trading 1.01 ms to 0.061 ms); live data remains per-request API data.
Streaming SHA-256 on a synthetic 32 MiB file reduced traced peak allocation from
32 MiB to 0.38 MiB and median time from 22.1 ms to 14.0 ms, preserving exact hashes.
These are scoped microbenchmarks, not claims about database or research throughput.

Five current memory/plan files shrank from approximately 941 KB to 138 KB before
this entry; complete byte-preserved originals occupy 339 KB in verified ZIPs under
`docs/archive/`. Added the documentation index, current code/maintenance and script
guides; corrected stale infrastructure status, superseded research conclusions and
missing rendered-report links. All open milestone IDs remain except redundant P7.5
Kanban reminders, retained in history; the start/end-session operating rule remains.
Generated reconciliation snapshots are ignored by Git while retained on disk.

Seven log files compressed from 92,751,016 to 6,275,459 bytes, with SHA-256 receipts
and decompression readback. Two Windows append logs were detached by atomic rename;
new operational appends were verified. No open stdout/stderr stream was truncated.
The explicit archive command rejects unsafe paths, open Windows writers, recent
closed files and changed contents; interrupted operations retain source evidence.
No recurring retention task, database change or market/broker evidence deletion.

Validation: baseline 1,640 passed / one stale-reference failure / 56 skips; final
full suite **1,691 passed / 55 optional skips**, two dependency deprecation warnings.
Ruff including additional bug-oriented rules and `git diff --check` pass. All 358
local links checked at close-out preparation resolve; both ZIP inventories/hashes,
all six extracted template values and five response bodies verify. The built wheel
renders outside the checkout, and a frozen bundle imports its own report resources
and rejects template tampering. Receipts and test XML: `var/maintenance/`.

Runtime inspection found paper auto-approval enabled, 270 stored orders including
ten marked partially filled, and the expected source-change calculation guard.
It also reported a ClickHouse archive INSERT timeout; no ambiguous write was
manually retried. Running services and approval/allocation policy were left intact.
**Next operational action:** a controlled guarded restart with current broker-order
review, then confirm source-guard recovery and analytics freshness. This is not a
claim of production deployment. No order was submitted/cancelled/resubmitted by
maintenance, and live controls remain unchanged. Existing execution/reference edits
were preserved; no commit or push was made.

Recent decisions and incidents. Earlier entries, including entries that were appended
out of chronological order, are retained in the verified
[history archive](docs/archive/README.md). Historical research conclusions may be
superseded; [research state](docs/research-state.md) is the current summary.

## 2026-10-12 — P4.19 retrospective execution comparison and full-session reference audits

Continued the next research item at the operator's request. Extended the app-owned collector to
original/routed regular sessions using the shared US calendar and existing bounded queue. Added
strict OHLC/volume/WAP checks and a separate `execution-reference-audits` publication. It verifies
the governed catalog, immutable input hashes, the correct per-symbol storage publication and row
readback. Known subsequent splits, unsupported raw basis, missing intervals and invalid WAP are
excluded. Provider quantity is not relabelled as shares; the common scale cancels in session VWAP.
Historical action-vintage, price reconstruction and filtered-feed limitations are explicit. This
publication is authorized only for retrospective execution diagnostics, not strategy input admission.

Guarded app deployment captured 30 full sessions, in addition to the existing 34 windows. All 64
captures match ClickHouse and their original source hashes. USO/DBB configured-contract gaps remain;
no XLE/XLB permission conclusion follows. Analytics and IB health are good, with no collection error.
The collector remains coverage-degraded for those explicit legacy gaps.

New frozen study `var/research/execution-references-20261012-v1/` matches 27 complete orders across
seven ETFs / five sessions; eighteen other filled orders lack execution details. Actual-fill cost is
1.228 bps versus original TWAP, 1.185 bps versus routed TWAP, 3.769 bps versus governed daily close,
and 9.471 bps versus full-session WAP/volume aggregation. Close leave-one-session-out results change
sign (-6.436 to 31.268 bps). No cross-date-delay sample exists. **Decision: retain current execution
policy; no achievable style effect is established.** The October 11 zero-coverage audit is untouched.
Report: `docs/execution-reference-findings.md`; updated plan, state, Kanban, architecture and contract.

Validation: 100 focused tests passed / one disposable-ClickHouse test skipped, seven final analysis
tests passed after the regular-session boundary check, Ruff passed, frozen analysis reproduced exactly.
Protocol SHA-256 `165bed086e866153b9c365947a4340aa83aa79dec5c1864a2ea12820c8f4a6f1`;
manifest `a6f38fa251b4652346a521d893109d28207110e0508d6ebbba3cf77a18193172`;
analysis `38539a975cb310321aed5f09c121c09158d24b42d46a78cc1f29a05ca2ad5b58`.
Deployment receipts: `var/research/benchmark-qualification-20261012-before.json` and `...-after.json`.
Paper control revision 5, F3 100%, no pending allocation and 270 orders / 45 filled all match before
and after. No order submission, live enablement, gate weakening, capital change, commit or push.
Preserved the prior reference-folder cleanup and runtime reconciliation changes.

Next: P4.16d candidate inventory/comparable peer groups, with P6.15 measured resource review before
large-scale calculations. P8 minimum paper execution contract and P5.11 intraday admission remain
separate prerequisites; this diagnostic does not unlock either.

## 2026-10-11 — P4.19a app-owned benchmark collection and verified publication

Following the operator's “go ahead”, implemented the next timing-study prerequisite. Added an app
lifecycle worker with a bounded shared IB data-request queue, separate original/routed windows,
contract identity checks, immutable request/response/audit attempts, restart-safe retry cooldowns,
source-hash and full-window validation, and an independently published coverage report. Its GET
endpoint only reads state; collection does not depend on opening the blotter. Publication validates
retained source captures before advancing the benchmark dataset. No missing observations are filled.
Price basis remains provider historical TRADES, explicitly not independently certified trading-time
raw units; `research_approved: false`. Volume/WAP is retained for later qualification.

During guarded deployment, IB returned complete older minute bars alongside warning 2188. The former
handler rejected them. Corrected this advisory handling only for windows ending at least 15 minutes
earlier, still requiring historicalDataEnd and complete coverage; current-window/actual permission
errors remain failures. Natural cooldown retries recovered supported windows. Failed and partial
attempts remain immutable evidence. At 14:28 UTC, all 34 captured windows validated against raw hashes
and were identical to their ClickHouse documents, covering 30 TWAP orders. Publication:
`e17de3ea798bd689908317e13e3a62116cd944072938da589e71dc47aa6ac132`.
Two other explicit windows are legacy USO/DBB orders with no configured IB instrument contract; ten
legacy TWAP orders have no explicit window. The coverage service remains degraded for these real
gaps. No new contract was admitted just to remove that status. Three filled limit orders are outside
this TWAP collector and 225 unfilled orders are not requested.

96 focused tests passed, one disposable-ClickHouse integration test skipped (no explicit disposable
workspace); Ruff and scoped whitespace checks passed. Tests cover app lifecycle/no HTTP dependency,
deduplication, original/routed dates, durable failure/restart, bounded queue/shutdown, tampering and
publication withholding, filtering and IB warning/permission behavior. Actual deployment publication
and readback were verified separately. Receipts/test XML and read-only verification script are under
`var/research/benchmark-collection-20261011-*` and `verify_benchmark_collection_20261011.py`.
Before/after allocation controls match exactly: revision 5, F3 100% paper capital, no pending allocation;
270 orders / 45 filled remain unchanged. Paper Gateway, Postgres and ClickHouse health passed.

The automatic research refresh after restart is separate from collection. At the publication check,
it was still replaying tracked strategies with no analytics errors, while serving the previous complete
publication current through October 9. Two IB SDK thread teardown traces (`serverVersion() is None`
during disconnect) appeared in the runtime log; captured source validation and Gateway health passed.
Retain this SDK lifecycle incident for the robustness review rather than treating it as a permission
failure or suppressing unrelated broker errors.

P4.19a is partial overall: the collector is delivered, but trading-time raw-unit, matched raw-close
and full-session VWAP qualification remain explicit prerequisites for P4.19. No execution-style ranking
or new return study uses these operational captures. The frozen v1 evidence audit is unchanged.
Updated the research plan, architecture, operations guide and Kanban with this distinction.
P6.15 worker-resource review remains queued; Docker and worker concurrency settings are unchanged.

## 2026-10-11 — P4.19 evidence audit and queued worker resource redesign

After accepting the revised research priorities, the operator requested the next research item.
P4.19 preflight disproved the assumed retained benchmark coverage. Froze the protocol, source and
read-only PostgreSQL/ClickHouse snapshot in `var/research/execution-timing-20261011-v1/`: 270 paper
orders, 45 with fills (42 TWAP), 27 with complete execution details, 134 individual executions across
five sessions, 32 explicit TWAP windows, zero published benchmarks. Eighteen orders lack detailed
execution history. All costs remain null; no style ranking is possible. Added an offline analyzer
using the existing benchmark-window/minute-price functions, validated hashes and original intent,
explicit missingness, and gross-notional signed aggregation. Frozen output reproduced without writes;
25 focused tests and Ruff passed. Full findings in `docs/execution-timing-findings.md`. P4.19 audit
complete; comparison blocked, with P4.19a app-owned collection/audit/publication registered as next
prerequisite. No broker requests, price downloads, database writes, app restart, allocation or orders.

The operator also questioned Docker-limited worker concurrency and separate memory. Read-only host/
Docker checks confirmed 16 CPUs, 31.55 GiB host RAM, 15.39 GiB Docker RAM, and ClickHouse around 2.53 GiB.
The scheduler uses a fixed 4 GiB/run and 2 GiB service reserve, limiting native LEAN to three runs;
model preparation and Python reference calculations already run on the host. Registered P6.15 to
measure actual working sets, duplication, stage serialization, whole-batch throughput and service
latency, then compare host-native LEAN and right-sized container scheduling. ClickHouse's columnar
disk storage/cache is not a shared Python/.NET heap. No Docker/WSL setting changed. Expanded-universe
planning now includes this scaling dependency; increasing Docker's cap is not preselected as the fix.

## 2026-10-11 — Agreed research priorities and substantial ETF-universe expansion

The operator accepted the second-review recommendations, asked to record them in the research plan,
and emphasized that the tradable ETF universe should expand substantially. Updated
`docs/signal-decay-and-alpha-plan.md` with the accepted order, the minimum paper-execution binding and
mixed-universe prerequisites, conditional 5% FR25 / 95% F3 paper preview, zero alpha allocation pending
incremental evidence, and fill-based exit/horizon requirements. Strengthened P4.16d into a staged
programme: inventory/taxonomy and gap matrix, audited publication waves, scalable app/paper contracts,
then controlled full-pool research. Hundreds of candidates is a capacity design direction, not an
admission quota. Candidate admission and portfolio allocation remain separate. Inventory planning can
proceed before publication; expanded-universe backtests cannot. Cross-linked the ETF roadmap and
research state. Documentation-only follow-up; no research runs, instrument admissions, allocation or
broker actions. Validation: reviewed the changed sections and checked local links/whitespace.

## 2026-10-11 — Second research review, repairs, paper-gate assessment and P4.18

The operator supplied the earlier DOCX review and requested code/research repairs, an assessment of
higher-frequency ETF alpha and TP/SL/breadth, paper allocation readiness, and the next executable
research item. Attached-document prose was treated as evidence, not instructions. Existing uncommitted
repairs by the other agent were preserved. The operator explicitly chose paper allocations first.

Implemented remaining monthly scheduling (including unchanged monthly targets), strict prior-close
exit proxy/entry timing, no stale-close substitution, reachable re-entry, shared audited raw price/volume
history wiring through studies and app workers, localized missing ADV windows, matched tilt payoff
and 3x incremental-cost hurdle, positive information for zero-cost mappings, and calendar-matched
turnover calibration. Retained and tested the other agent's funding-anchor, momentum-singleton,
hierarchical score population, tied-IC, alpha-43/53, 63-return sizing and LEAN cleanup repairs.
Screen verification no longer mutates frozen evidence. Daily event metadata is causal and its monthly
control is regenerated from the same raw activity inputs. Source snapshots and reviewed input/output
receipts are retained. Cost-screen presentation now reports matched payoff, not full-book IC margins.

Evidence: `alpha101-screen-20261011-v4` yields 0/16 standalone passes; `alpha101-tilt-20261011-v3`
yields 4/3/3 passes at 5/10/20%, replacing 12/12/5. `turnover-gate-20261011-v2` fixes CP/M1's
130-versus-70 calendar mismatch. `strategy-review-20261011-v3` holds the fixed FR25/5% monthly pair:
12 replays, all 70 target decisions reproduce the actual app worker, holdings/cash/fee equality, and
native LEAN parity for both headline arms. FR25 13.091% CAGR / 1.193 Sharpe / -8.656% maxDD versus
alpha 12.988% / 1.182 / -8.253%, on 2021-01-04–2026-10-08 at 5bp. Alpha trails on return and Sharpe
at all cost/delay scenarios. Its six-month paired interval spans zero. v1's cash-padded pre-2021 window
is withdrawn; v3 is canonical. Older P4.17c-f grids were not all rerun and are explicitly superseded.
Full-sample/hindsight, annual-frequency and Sharpe-difference claims were corrected in current docs.

P4.18 was preregistered in the plan before outcomes: monthly 10% annual-vol target, 63 prior daily
returns, no leverage, max 1pp CAGR sacrifice/min 2pp drawdown improvement, matched-average-exposure
control, 5/10/20bp and 0/1 delay. The shared app signal class implements the calculation. Eighteen
replays plus native parity completed in `volatility-target-20261011-v1`: 10.170% CAGR / 1.113 Sharpe /
-8.719% maxDD, worse than FR25 and the constant 87.404% scale control. All six scenarios fail the
risk/return hurdles. Close this fixed rule without parameter tuning; no strategy registration/promotion.

Paper gates: catalog/candidate list/backend now use a shared conservative execution-contract check.
The operator manually checked XLE/XLB and reported permission, then logged into Gateway. Read-only
probe at 13:12 UTC confirms the expected paper account at 127.0.0.1:4002; fresh reconciliation has
zero breaks, six positions, 38 broker fills, no unmatched fills/orders. Read-only ISIN lookup verifies
XLE conId 4215217 and XLB conId 4215200 (`strategy-review-20261011-ib-identity.json`). Permission
is not presumed denied and connection/reconciliation are no longer blockers. The remaining genuine
implementation gaps are FR25 financial-selection and audited activity binding in the paper target
builder, and combined-universe resolution/raw sizing/reconciliation in allocations. Do not just remove
the gate. The minimum same-venue 14-ETF contract is next; the entire multi-venue P8 vision need not
precede two US ETFs. No broker orders, proposals, promotions or capital changes were submitted.
F3 retains 100% paper strategy capital at control revision 5, with no pending change.

Validation: 307 focused regression tests plus 2 full frozen artifact reproduction tests passed (309).
Changed/new Python passed Ruff; `git diff --check` passed with Windows CR-at-EOL handling. Tests
were targeted, not the entire repository suite. Guarded dashboard restart loaded the repairs. App-owned
calculation revision `7b981dee475b11b9c849e0ed3efbf02847ca17f6fafaab742afafb6343a62d6d` completed.
One strategy-serving ClickHouse insert timed out; the last complete publication was retained and the
next app cycle succeeded without a manual INSERT retry. Final serving publication
`79570b6886586f0920823cee4ef8adae62da6f85461e630fd80deab18639796d` is current through 2026-10-09;
all seven monitored strategies have current app reports, analytics errors are empty, and routing warnings
are empty. Snapshot: `var/research/strategy-review-20261011-deployment.json`. No source changes
were committed. The full review is `docs/strategy-review-2026-10-11.md`.

Next actions: finish minimum 14-ETF paper execution parity before a proposed small FR25 pilot;
P4.19 from retained execution evidence; P4.16d audited comparable ETF breadth; preregister signal
horizon and incremental contribution before more alpha/TP/SL grids. Actual fill-based sleeve exits,
explicit risk units and gap/session treatment precede claims about tradable TP/SL. No positive
Alpha101 incremental edge is established, and no new alpha budget is recommended.

## 2026-10-11 — Peer review of the Alpha101 work: five findings, all confirmed, all fixed, studies re-run

The operator had a second agent check my work. It reported five implementation defects. I reproduced every one
against the code before touching anything, and **all five were real** — this entry records them, the fixes, the
re-runs and the one conclusion that reverses.

**The findings and what I reproduced.**

1. *The hold arms were not holding.* The daily and exit studies — and both of their controls — wrote a decision
   row every session with the same target weights, which rebalances back to those weights as prices drift. The exit
   study's HOLD arm wrote 1,448 rows where the monthly strategy has 70 decisions, so the arms were a daily
   rebalanced process, not the monthly strategy they were compared against. The reviewer was right that this makes
   the study measure something else.
2. *Re-entry was unreachable.* The branch sat behind an `elif held:` guard, and the exit had just set `held = {}`,
   so it could never fire. A synthetic run showed the book staying untilted while the signal re-aligned, and the
   211 "re-entries" the arm reported were re-tilts of a position that was still on.
3. *Look-ahead in the P&L exits.* `should_exit` read the close of the very session whose target it produced: a
   decision for today's open using today's close.
4. *Alpha 43.* It divided every historical volume by the **latest** 20-session average dollar volume rather than
   each date's own: 0.450000 against 0.600000 on a synthetic series. I audited all sixteen alphas against their
   published formulas; 43 was the only defective one, and it is the one the monitored strategy runs, so this was
   the finding that reached production.
5. *Rank IC ties.* `argsort(argsort(...))` gave tied values ordinal ranks in sorted-ticker order, so identical
   signal/return pairs scored 0.657143 or 0.371429 depending only on labels, and the statistic disagreed with
   textbook mid-rank Spearman (0.371429 against 0.441367).

**Fixes.** `rolling_adv` supplies alpha 43 with each date's own rolling window; `midranks` gives rank IC averaged
ties; both studies and both controls emit a row **only when the target changes**, so between events the engine
holds shares and drift trades nothing; re-entry is evaluated when no tilt is held; the P&L exits read only closes
strictly **before** the session they trade, with the entry base taken from the entry session's own close (known
before every later decision, so not look-ahead). Six regression tests pin these, including equality with the
published alpha-43 formula and label-invariance of rank IC. The audit cleared the other three `adv20` users and
confirmed `signal_decay.rank_ic`, which feeds the monitored decay panel, already averaged ties.

**Re-runs, because annotations would not have been enough.** The code changes invalidate the artifacts, so the
affected studies were re-frozen under **v2** roots whose protocols record the correction, with the cross-study
chain aligned: the measurement now reads the corrected screen, the surface reads the corrected replay, the daily
study reads the corrected surface. The v1 roots are kept and marked superseded. Screen v2: 0 pass, 15 reject, 1
insufficient — unchanged. Daily v2: the frontier is reproduced, 142.7bp at no band for 96.5% against 41.6bp at a
300% band for 103.9%, statistically the monthly arm at 41.7bp and 104.1% — unchanged. The monitored strategy
recalculated under revision `c519e86cd455` with **0 parity differences** on all five M1-family runs; its published
figures barely move (11.17%/1.1025/−20.28% against 11.18%/1.103/−20.28%), because one alpha of sixteen enters a
rank average, but the code behind them is now right.

**The conclusion that reverses.** *"Exiting early is worse than holding" is withdrawn.* With a working re-entry,
FR25's best in-sample arm on total return, CAGR and Sharpe is **X = 5% with flip-exit-and-re-enter** — 105.4% /
13.32% / 1.212 at 53.2bp — against **X = 5% held** at 105.0% / 13.28% / 1.207 / **1.609 Calmar** at 41.0bp and the
untouched book at 106.0% / 13.37% / 1.218 at 41.0bp. So the re-entering rule buys about +0.4pp of net return for
about +12bp/yr of cost, plain exiting without re-entry is still clearly worse (103.9% at 43.5bp), and the SOTA
still prefers holding outright. My earlier claim held only because the re-entry arm could not re-enter — an
error I shipped and the reviewer caught. *"5% HOLD is the best configuration" is qualified*: it remains the best
on Calmar and drawdown, and the corrected best on the other three metrics is 5% with re-entry. *Nothing is
established*: 0 of 20 family-adjusted contrasts differ from the untouched book on either base at Holm p < 0.05,
exactly as before.

**The monitored strategy keeps the operator's chosen recipe.** `research_fr25_alpha_tilt_5_v1` is still the X = 5%
held arm, still monitored, still `promotion_eligible=False`, `execution_enabled=False`, with the 14-ETF execution
contract reason. Its spec sheet already disclosed that the evidence was not established; it now also sits behind
this record, which states that it is no longer the single best in-sample arm on three of five metrics. Switching
the recipe is a one-line parameter change and the operator's decision — it is not made here, because the corrected
advantage carries no statistical support.

**Lesson worth keeping.** The frozen-study discipline did part of its job: the artifact tests failed the moment
the code changed. What it did not catch was a *modelling* error — a row schema that silently meant "rebalance
daily" rather than "hold", and a helper (`adv`) whose scalar return invited the wrong use in one of sixteen
alphas. The fixes add tests at that level: what a submitted target means, and each alpha against its published
formula.

Full record: `docs/alpha101-peer-review-corrections.md`.

## 2026-10-11 — Session committed and pushed (`80ff109`), with a GitHub routing workaround on the way

Committed the session's work and pushed it: `80ff109` — "Research: Alpha101 tilt promoted to monitoring, exit
rules, and faster calculations" — 71 files, +13,575/-38, on `master` and on `origin`. The full test suite was
green immediately before the commit.

**What was staged, and what was deliberately not.** `git status` reports about 15.5k untracked files in this
working copy: research reference PDFs, generated report directories, and the `var/` evidence roots. Committing
those as a side effect of "commit and push" would have been wrong, so I staged explicitly — `src`, `scripts`,
`tests`, `docs`, `config` and `log.md` — which is exactly the session's code, tests and records. The runtime
artifact `var/reconciliation/ib_paper_reconciliation_latest.json` (tracked, modified by the platform, not by me)
was left unstaged for the same reason. If those 15.5k files should be versioned, that is its own decision with
its own `.gitignore` discussion, not a rider on this commit.

**The push failed twice, for a network reason rather than a git one.** The first attempt died with
`RPC failed; curl 55 Send failure: Connection was reset`; retries then failed with `Failed to connect to
github.com:443`. Diagnosis: DNS resolves `github.com` to `20.205.243.166`, which does not accept connections
from this machine, while `140.82.121.4`, another GitHub edge, is reachable — and `github.com:22` and
`ssh.github.com:443` are reachable too, but no SSH key exists on this machine, so SSH was not an option. I had
already set `http.postBuffer` and `http.version=HTTP/1.1` as the usual transport mitigations, which did not help
because the problem was routing, not packet size.

**Workaround.** A temporary localhost-only CONNECT relay (`tmp/connect_relay.py`) that accepts the `CONNECT
github.com:443` git sends and dials the reachable edge instead. TLS, SNI and certificate verification are
untouched: git still believes it is talking to `github.com`, and the relay just forwards bytes. `git -c
http.proxy=http://127.0.0.1:8899 push origin master` then completed cleanly (`6a7e997..80ff109`). The relay was
stopped afterwards and both temporary git config knobs were reverted, so the repository configuration is
exactly as it was found. If this recurs, that is the recipe — and the durable fix is a hosts entry or a working
proxy on this machine, which needs the operator.

## 2026-10-11 — The 5%-HOLD tilt becomes a monitored strategy

The operator asked to build the measured best configuration into a proper strategy with a full spec sheet and
add it to the monitored set. It is done: **`research_fr25_alpha_tilt_5_v1` — "FR25 + 5% Alpha101 family tilt"**
is registered, calculated by the app's own services, published with the standard report and decision diagram,
and listed among the monitored strategies.

**How it is built.** The tilt is a real overlay rather than a frozen decision schedule:
`alpha101_tilt_overlay.Alpha101FamilyTiltOverlay` ranks only the names the book already holds by the
equal-weight mean of the sixteen registered alphas' rank scores, moves 5% of NAV from the bottom of that ranking
to the top, and shrinks as a whole so no name can breach the 45% cap or go negative. It is appended last in the
FR25 chain, preserves the symbol set and the gross that the defensive fallback protects, and is validated
against a single registered parameter set so no strategy can be registered with a budget, an alpha list or a cap
that was never measured. The spec-sheet diagram gained three steps describing exactly that.

**Verification.** LEAN and the reference engine execute the identical overlay: the native attempt **passed
parity with 0 differences**, and a test asserts the deployed rule reproduces the measured study rule bit for bit
— that test caught one missing diagnostic (the over-cap counter) during the build, which is the sort of drift it
exists to prevent. Nine focused tests cover the rule, the plugin registration, the tampering guard, the diagram
text, the fallback contracts and the monitoring config.

**Posture, stated precisely.** The strategy is monitored and carries `promotion_eligible=False`,
`execution_enabled=False`, and `allocation_ready=False` with the platform's own reason: *"Monitoring only; the
separate 14-ETF execution contract has not been approved."* That is the honest answer to the earlier question —
nothing forbids promoting it, but promotion and allocation are separate operator-gated acts, the research and
backtest contracts are typed `promotion_eligible: Literal[False]` and the registry refuses anything else, and
the 14-ETF execution contract has not been approved. The definition and spec sheet also carry the evidence
disclosure: **not established**, 0 of 20 family-adjusted contrasts, the 5% arm slightly below its control on
total return with a better Calmar and drawdown, and the budget an in-sample optimum.

**Integration lesson, recorded because it cost two failed batches.** A new 14-candidate recipe must join the
M1/14 family in five places: `tracked_runtime`'s family partition and its financial-input check,
`m1_monitoring`'s recipe guard and its financial requirement, and `strategy_lifecycle`'s USD-currency and
allocation-supported sets. The first attempt omitted them and the model fit died with "Training universe/order
differs from the versioned strategy" — the app was preparing a 14-symbol recipe against the 12-ETF pool. The
second attempt was clean, and the batch completed with the strategy calculated natively and published.

## 2026-10-11 — P4.17f: closing the tilt when the signal stops — holding still wins, and half the rules never fire

The operator pushed back on two things: the 44.0bp ceiling is not a law (the objective is the *optimum*, and
building whatever LEAN code is needed is acceptable), and holding the tilt to the next monthly rebalance is
obviously not optimal — test removing it whenever the signal disappears or stops. Built as P4.17f in
`var/research/alpha101-tilt-exit-20261011-v1/` (protocol `db40c5e1…`): FR25 and the current SOTA over the same
70 months and 1,448 sessions, 42 arms and 252 replays, monthly entry with declared intra-month exits, ranked on
outcomes net of the replay's 5bp cost with **no cost filter at all** — arms up to 84.3bp, nearly twice the
ceiling, were replayed and ranked, and the ceiling appears only as a column.

**Holding beats exiting.** FR25's best net configuration is **X = 5% held** (104.9% total return, 13.27% CAGR,
1.204 Sharpe, 1.598 Calmar, −8.30% maximum drawdown, 40.9bp) and the SOTA's is **X = 10% held** (77.3%, 10.46%,
0.922, 0.839, −12.46%, 38.3bp). Four of the six metric optima across the two books are plain HOLD arms; the two
exceptions are an EXIT-FADE arm that fired four times in five years — statistically a HOLD arm — and a re-entry
arm that buys 0.4pp of drawdown with 10pp of return.

**Half the declared exit rules never fire, and that is the answer to the question.** EXIT-NOSIG, which closes
when the signal stops ranking the held book, fires **zero times in 1,448 sessions**: this family always has a
spread across the names it holds, so "the signal disappears" does not happen. The −2% stop and the +1%
take-profit also never fire and the −0.5% stop fires once, because at a 5–20% tilt the tilt's own weighted
return does not travel that far inside a month — the P&L form of the idea has no traction at these sizes. What
does fire is the **flip: 61 exits**. Acting on it is worse than waiting: it forgoes the part of the tilt's edge
that has not been realised and pays a round trip, adding +2.4bp of cost at X = 5% and +4.6bp at X = 10% while
leaving Sharpe unchanged and Calmar lower; the variant that also re-enters inside the month costs +10 to +25bp
for the same or worse return.

**Why the incumbent wins.** The monthly design is not passive: it re-derives the tilt at every decision and
measured a flip on 54 of FR25's 70 decisions, with 2 closes and 2 opens. So the position rotates on a schedule
the rebalance already pays for, and closing it earlier converts that scheduled rotation into an extra trade
against an edge that has not finished. **Nothing is established either way:** 0 of 20 contrasts per book differ
from the untouched book at Holm p < 0.05, so every optimum on the surface is a selection on noise as much as on
signal.

**On rebuilding this as native LEAN code.** The daily arms are frozen as one target vector per session — exactly
what a strategy that rebalances daily submits to the engine — and the replay engine's LEAN parity is verified at
0 differences on this machine, so a new algorithm would reproduce the same NAV paths rather than produce
different numbers. What it would add is *native parity evidence*, which is a promotion-grade requirement rather
than a research one; it is the right artefact to build if a tilt is ever taken toward promotion, and I said so
plainly rather than spending the effort to re-derive the same answer.

**Verification.** 11 tests cover the arm registry and the two declared families, every exit rule's trigger
semantics, the re-entry condition, a synthetic run proving monthly entry with intra-month exit, and the frozen
study: all 42 arms present and replayed, the controls untilted, the signal rules firing as declared, an optimum
per metric, and — explicitly — that arms above the cost ceiling exist and were replayed rather than filtered.

Findings: `docs/alpha101-tilt-exit-findings.md`; report: `research/alpha101-tilt-exit-2026-10-11/index.html`.
Nothing was promoted and no monitoring, allocation, cap or cash reserve changed.

## 2026-10-11 — Tracked-calculation throughput: measured, one fix, and the honest remaining levers

The operator reported the research worker as "incredibly slow" with CPU around 40%. Measured the batch before
changing anything, on a 16-CPU host with 31.5 GiB RAM and Docker allocated 16.53 GB / 16 CPUs.

**Where the time went.** Model preparation 45.5s; native backtests 101.8s; reports 8s; the USD tail ~105s; the
M1/FR25 tail ~150–200s. The receipts showed the per-job cost exactly: `elapsed_seconds = lean_wall_seconds +
reference_wall_seconds` — 89.4s = 51.5s + 37.7s, 90.9s = 51.3s + 39.2s, 66.3s = 43.9s + 20.9s. The two engines
ran one after the other.

**Why the CPU was low, and why part of that is deliberate.** Every numerical engine here is pinned to a single
thread (`numerical_threads: 1` in the receipts, with OMP/OpenBLAS/MKL/NUMEXPR set to 1 in both the reference
runner and the preparation workers). Thread count changes floating-point summation order, so that pin is what
makes a fit reproducible from its revision identity — it is a determinism guarantee, not an oversight, and it
means the 5.33 CPUs allotted per LEAN run are unspendable because a LEAN backtest is single-threaded. The real
concurrency cap is Docker memory: `resource_plan` allows `min(jobs, budget//2, (docker_memory_gib-2)//4)` =
three concurrent runs at 4 GiB each against a 15.39 GiB Docker allocation, on a host with more than twice that
RAM. And the jobs within each analytics lane run sequentially, so the long batch also holds up `signal-decay`,
the recorders and serving publication behind it.

**The fix: run the two engines together.** `run_bundle` ran the Python reference and then the LEAN container,
but they are independent — LEAN writes `economic.json`, the oracle writes `reference.json`, and parity compares
them only once both exist — so every job was paying their sum instead of their maximum. The runner now spawns
both, waits for both, records each engine's own wall time, and keeps the failure semantics exactly: a non-zero
exit terminates its partner and raises `CalledProcessError`, a timeout terminates both and raises
`TimeoutExpired`. No input, thread count or code inside either engine changed, so no number changed.

**Measured on the real frozen bundle** (`risk_parity`, the live revision): 66.3s → **47.8s**, a 1.39× speedup
and 18.5s saved per job, with LEAN parity passing at **0 differences** and the economic artifact hash
**identical** to the published one. The two ~90s jobs save proportionally more because their reference leg is
38–39s. On the batch that followed the restart the native backtest stage fell from **101.8s to 81.4s**, the
batch completed with no error, all six monitored strategies republished through 2026-10-09, and platform and
analytics health returned to `ok`. Three tests pin the new contract: real overlap, partner termination on
failure, and termination of both on timeout.

**What is left, and what needs the operator.** (1) Docker Desktop's memory allocation is the cheapest big win
and it is a setting rather than code: the host has 31.5 GiB, Docker has 15.39 GiB, and raising it to about
24 GiB would allow 5–6 concurrent LEAN runs and shorten the M1/FR25 tail that now dominates the batch. I did not
change it — it is a desktop-wide resource setting, not a repository change. (2) Relaxing the single-thread pin
would change model fits, and the numerical thread count is **not** part of `calculation_revision` today: the
receipt records it but the revision identity does not, so it must enter the identity before it can be relaxed.
(3) `cpus_per_run` is a misleading label for LEAN and is worth correcting alongside the memory work. (4)
Parallelising the publication and report assembly around the M1 fan-out is the next code-level lever, and a
larger change than this one — worth doing deliberately.

Findings and measurements: `docs/calculation-performance.md`.

## 2026-10-11 — P4.17d/P4.17e: raising the tilt budget and raising the frequency both make it worse

Two operator-requested studies answered the two natural follow-ups to P4.17c — push the budget much higher, and
monitor daily instead of monthly with a threshold to control the trading frequency.

**P4.17d — the budget surface.** FR25 and the current SOTA tilted monthly at X ∈ {10, 20, 30, 50, 75, 100,
150}%, every arm replayed regardless of its gate verdict at the operator's instruction, in
`var/research/alpha101-tilt-surface-20261011-v1/` (protocol `99cd55a8…`), 16 arms and 96 replays. **There is no
higher-X regime.** On FR25 every measure degrades monotonically as the budget rises: untouched 106.0% total
return / 13.37% CAGR / 1.218 Sharpe / −8.66% max drawdown, X=10% 104.1% / 13.20% / 1.196 / −8.21%, X=50% 94.9% /
12.29% / 1.059, X=150% 96.2% / 12.42% / 1.028. On the SOTA the return peaks at X=10% while Sharpe, Calmar and
drawdown all worsen above it. **The tilt saturates at about half of NAV**: a declared 100% budget produces an
effective 50.6% and a declared 150% produces 50.7%, for identical cost to a tenth of a basis point, because one
shrink factor keeps every name inside the 45% cap and above zero and a six-name book can only move as much as
its smallest weight. Cost, measured but not binding by instruction: X ≤ 20% passes the 44.0bp ceiling, X ≥ 30% is
rejected (46.7bp at 30%, 56.5bp at 100%) — and the expensive arms are also the ones that degrade the portfolio,
so the deviation changes no conclusion. No optimal X is declared; the best X by any metric is an in-sample
maximum, and the honest reading is the smallest budget in the grid or none.

**P4.17e — daily, threshold-triggered.** The operator clarified the intent: not the monthly rebalance, but daily
monitoring with a re-tilt whenever the alpha signal moves, accepting high frequency to enhance the return, with
the threshold as the cost control. Built in `var/research/alpha101-tilt-daily-20261011-v1/` (protocol
`725aa02b…`): FR25 and the SOTA over 1,448 sessions each, X ∈ {5, 10, 20}%, band ∈ {daily, 50%, 100%, 200%,
300%} of the budget, plus the monthly arm as the frequency reference, 34 arms and 204 replays. **High frequency
destroys value.** Every daily arm is worse than doing nothing and costs 2–5.5× more: FR25 daily at 5/10/20%
returns 101.1% / 96.5% / 87.6% against the untouched 105.8%, with Sharpe 1.174 / 1.131 / 1.042 against 1.214, at
91.8 / 142.8 / 243.3bp of cost; the SOTA shows the same ordering (67.2% and 59.3% at 10% and 20% against 76.2%).

**The threshold works exactly as the operator proposed — and that is the problem.** Raising the band from daily
to 300% of the budget cuts re-tilts from 1,269 to 64 a year and cost from 91.8–243.3bp to 37–44bp. But fitting
the 44.0bp ceiling requires a band of 200–300%, and at that band the arm trades **64–86 times a year, which is
the monthly arm's own 70**. Daily monitoring behind a wide deadband is the monthly tilt with extra bookkeeping,
and every band arm that clears the ceiling is statistically indistinguishable from doing nothing: intervals
spanning zero, Holm p = 1.000, mean annual differences of ±0.3% at most. The mechanical reason is now recorded
in the study: the tilt is established on the first session it is computable and the band governs afterwards, and
because the distance from a zero tilt is only about one budget, a band of a whole budget or more can essentially
never open between strategy rebalances — so those arms re-derive the tilt almost only when the base book itself
rebalances.

**Why frequency hurts.** The family's information lives at the 21-session horizon — the P4.17 screen measured
21-session rank ICs of 0.05–0.075 — so daily re-tilting trades one-session signal changes that carry almost none
of it. Frequency multiplies the cost linearly while the information per trade falls towards zero. A genuinely
higher-frequency use would need a signal whose information is measured at one to five sessions, which is a
different study and would face the P4.15 gate first.

**Verification and defects.** Both studies read their base books from the frozen P4.14 Part B and P4.17c roots and
re-check them by hash; every tilted or daily row is checked against the zero floor and the 45% cap in the run
that produces it. The daily study required a shared `tilt_vector` refactor of the tested rule, and its
behaviour-preservation is proven by the earlier frozen artifacts still reproducing exactly. The test bench
caught two trigger defects before publication: the establishing re-tilt was not counted as a trade, and a band of
a whole budget could never open from a zero tilt on the first session. Both were fixed, the affected arms'
decisions and replays were regenerated, and the published frontier reflects the corrected rule. 5 new surface
tests and 11 new daily tests.

**Platform note, and the guard tripping a second time.** Five modules were added to
`src/systematic_trading/research/`, inside the tracked-calculation revision identity. The stack was
restarted through the documented path, but the fix to the daily study's trigger accounting landed *while
that batch was running*, so it failed at publication with "Calculation implementation changed before
publication" — the same guard as the earlier incident, now seen from both ends: it refuses to start with a
stale snapshot and refuses to publish a changed one. The stack was restarted again once the code was final,
and the recalculation completed cleanly under the new revision. The rule recorded earlier is unchanged and
is now demonstrated twice: **finish the code, then restart, never edit the calculation packages during a
batch.**

**Next: P4.18 volatility-targeted exposure.** The P4.17b–e line ends here: a monthly selection tilt is nearly
neutral, a larger budget saturates and degrades, and daily tilting is worse than doing nothing — so the drawdown
question P4.16 raised is exactly where it was. Nothing was promoted, and no monitoring, allocation, cap or cash
reserve changed. Findings: `docs/alpha101-tilt-surface-findings.md` and `docs/alpha101-tilt-daily-findings.md`.

## 2026-10-11 — P4.17c: baking the 10% tilt into the SOTA — nearly free, nearly neutral

The operator asked whether the tested alpha could be baked into the current SOTA with a 10% tilt and what the
final return, Sharpe, Calmar and max drawdown would be. Built as its own frozen study in
`var/research/alpha101-tilt-replay-20261011-v1/` (protocol `bb7dba31…`): three arms — the untouched SOTA
(`research_fallback_f3_v1`, built from its own registered definition and overlay chain), the same SOTA with a
10% tilt of alpha 53, and the same SOTA with a 10% tilt of the equal-weight family — 130 decisions each and 36
replays on the parent evidence root's own quotes, sessions, costs and windows. The gate ran on every arm
before any replay.

**The four numbers.** SOTA 76.4% total return / 10.36% CAGR / 0.916 Sharpe / 0.805 Calmar / −12.88% maxDD.
SOTA with the alpha-53 tilt: 77.0% / 10.42% / 0.913 / 0.818 / −12.75%, for +2.08bp of incremental cost. SOTA
with the family tilt: **77.5% / 10.48% / 0.922 / 0.840 / −12.47%**, for +1.53bp. Every measure moves the
right way; **none of it is established** — the annualised differences are +0.07% and +0.12% with 95% intervals
spanning zero at 3, 6 and 12 months and Holm p = 1.000 across the three registered contrasts. The tilt is
nearly free and nearly neutral: 1.5–2.1bp of cost for 7–12bp of return a year.

**Affordability was never the problem this time.** The SOTA's own drag is 7.03×/35.14bp against the 44.0bp
ceiling, leaving about 8.9bp of headroom, and the tilt uses a fifth of it. All three arms pass the gate with
IC margins of 15.9–16.8×. The tie-break that killed P4.17 — 44.7–76.5bp of turnover cost — does not arise,
which is what the tilt design was for.

**The family tilt beats the best-information single alpha at lower cost** (+0.12% for 1.53bp against +0.07%
for 2.08bp). Alpha 53 had the strongest measured information of the sixteen, so this is direct evidence that
its apparent superiority was in-sample noise, and it argues for tilting on the whole registered family rather
than on a selected alpha — a small but genuinely useful methodological result.

**Two implementation findings.** First, the SOTA's book can arrive at the tilt overlay already above the 45%
cap, because the final clamp runs after the chain; on 4–6 of 130 decisions a name was over the cap, and the
declared single-shrink-factor rule correctly shrank the tilt to a no-op rather than pushing an over-cap name
further above it, so the tilt applied on 115 of 130 decisions and the guarantee is "never worse" rather than
"always inside the cap". Second, three defects were found by running the study rather than reading it: the
ranking was originally computed over the *control's* holdings instead of the book actually being tilted, the
float arithmetic met the Decimal weights at the cap test, and a zero rank score for the median name of an odd
book divided by zero. All three are fixed, and the corrected rule is what the frozen artifact reflects.

**Why the effect is small, and expected to be.** A 10% budget moves each held weight by a few percent of NAV
against a forward rank IC of 0.05–0.075, so the expected edge is tens of basis points a year, not percent —
and the measured +7 to +12bp sits in exactly that range. P4.17b already found that 20% is where the cost
balance breaks, so there is no cheap way to make the tilt larger.

**Verification.** 13 tests covering the arm definitions and the declared selection disclosure, the rank rule's
refusal to rank an unrankable book, NAV-neutrality and the cap bound, the over-cap no-op, the zero-floor
shrink, the overlay preserving the symbol set the fallback protects, the composite averaging rank scores
rather than values whose scales differ by four orders of magnitude, and against the frozen artifact all 36
replays present once, the gate passing every arm before any replay, the incremental costs below 3bp, the
verdict inconclusive with directionally better return, Calmar and drawdown, and the analysis reproducing from
the replays. Every arm's decisions pass the cap, long-only, universe and protected-budget contracts in the
same run that produces them.

**Platform note.** Three modules were added to `src/systematic_trading/research/`, inside the
tracked-calculation revision identity, so the dashboard stack was restarted through the documented
`stop_operator_dashboard.ps1` / `start_operator_dashboard.ps1` path immediately afterwards and the
recalculation ran under the new revision — the workflow the earlier incident established.

**Next: P4.18 volatility-targeted exposure.** The SOTA remains `research_fallback_f3_v1`, monitored and
unchanged; nothing here re-tunes X, touches the 45% cap or the cash reserve, or creates promotion authority.
Findings: `docs/alpha101-tilt-replay-findings.md`; report: `research/alpha101-tilt-replay-2026-10-11/index.html`.

## 2026-10-11 — P4.17b: tipping the alpha in as a tilt, not a selector, changes the answer

The operator's response to P4.17's closure was to stop asking the alphas to choose the book and instead let
them **overweight and underweight the holdings that are already there**, with X% of NAV set aside for it, and
to find the balance between cost and alpha. Measured as its own frozen study in
`var/research/alpha101-tilt-20261011-v1/` (protocol `1fa318f9…`): 48 declared candidates — the sixteen
registered alphas at 5%, 10% and 20% — with the base book taken from the pinned pooled control's own
decisions, a NAV-neutral linear rank tilt, one per-decision shrink factor for the 45% cap and the zero floor,
and the P4.15 gate applied before any replay. No economics were produced.

**The operator's design solves what P4.17 could not.** At a 5% budget **12 of 16 alphas clear the gate for
0.00–0.48bp**, against the **3.65bp** of headroom between the monitored book's published 40.35bp drag and the
44.0bp ceiling — the worst candidate uses **13%** of the available room. At 10% it is still 12 of 16 for up to
1.69bp. At 20% the balance breaks the other way: the worst candidate costs 5.17bp, above the headroom itself,
and only 5 of 16 clear. So the cost/alpha balance sits at **5–10%**, and at those budgets cost stops being the
binding question. P4.17's mappings needed 44.7–76.5bp; the tilt needs a rounding error.

**The IC bar falls by two orders of magnitude, which is the second half of the operator's intuition.** The
breakeven IC goes from 0.0061–0.0122 for the full mappings to **0.00000–0.00008** at a 5% tilt, because the
breakeven scales with turnover. The operator expected a low IC threshold to be enough; it is, and it is a
consequence of the cheaper mapping rather than of relaxing the gate — the frozen 3× margin and the cost
ceiling are applied unchanged.

**The rejections are now information failures rather than cost failures**, the exact inversion of P4.17.
Alpha 101's tilt points the wrong way — its 21-session rank IC is −0.0749 with an interval excluding zero, so
a long tilt is a short signal — and alphas 23 and 12 are negative as well; alpha 7 remains degenerate under
the paper's dollar-volume-versus-share-volume quirk. The 45% cap interaction is measured rather than assumed:
the shrink factor averages 0.98–1.00 and binds on 2–7% of decisions, so a book at the cap shrinks the tilt
instead of breaching the limit.

**A false-pass defect was caught by the test bench and fixed before publication.** The first version of the
rule tilted a *constant* held cross-section on the alphabetical tie-break — arbitrary overweights — and
because such a tilt barely trades, its near-zero incremental cost then read as a pass. That is the same
false-pass class as P4.17's alpha 7, and it was fixed at the root with two rules frozen in the protocol: a
held cross-section with fewer than two distinct values cannot rank and is left untilted, and a candidate that
never ranked the book is reported *insufficient* rather than passed on a zero cost. Re-measured after the fix
the grid moved from 28 to 29 passes and the ternary alphas became cheaper, because days on which they express
no view about the held book no longer trade.

**Verification.** 12 tests covering the rank scores, NAV-neutrality and the exact budget spend, the cap and
zero-floor shrinks, the refusal to tilt a cross-section with no spread, the derivation of the headroom from
the published ceiling and drag, the unchanged 3× margin, and against the frozen artifact the whole
48-candidate grid with a reason on every verdict, the 0.13× headroom ceiling at 5%, the breakeven collapse,
the balance break at 20%, the negative-information rejections and exact reproduction with every input
re-checked by hash. The monitored drag is asserted against the published 40.4bp so a wrong arm or artifact
stops the study rather than silently changing the headroom.

**Platform note.** This work added two modules to `src/systematic_trading/research/`, which is inside the
tracked-calculation revision identity, so the dashboard stack was restarted through the documented
`stop_operator_dashboard.ps1` / `start_operator_dashboard.ps1` path immediately afterwards — the workflow the
earlier incident established: edit calculation code, then restart, never during a running batch.

**Next: P4.17c, the tilt replay** — the equal-weight tilt composite across the family at 5% and 10% (which
avoids selecting on the in-sample ICs), the matched untilted control, and the lowest-cost variant; replayed
through the engine with the cap and cash reserve unchanged, family-adjusted intervals, and judgement on
drawdown across episodes as well as return. If a tilt is ever monitored it enters the P4.13 decay
instrumentation like every other signal. Findings: `docs/alpha101-tilt-findings.md`; report:
`research/alpha101-tilt-2026-10-11/index.html`. Nothing was replayed, promoted, or changed in the monitored
book.

## 2026-10-11 — Incident: research edits aborted a live tracked-strategy calculation

The operator dashboard reported `tracked-strategies: Calculation source changed; restart the
application before calculating the new version`, with last complete results retained. It was not a
code fault: it was the calculation revision guard working exactly as designed, and the trigger was my
own research work.

**What happened.** The dashboard process started at 10:37:45 and loaded its code-hash snapshot then. A
tracked-strategy calculation began at 10:38:05 with revision `b1b8ceb7…`. Between 10:42 and 10:49 three
new modules landed under `src/systematic_trading/research/` (`alpha101.py`, `alpha101_screen.py`,
`alpha101_analysis.py`) as part of P4.17. At 11:07:59 the guard in
`research/tracked_runtime.calculation_revision` compared the on-disk hash of the calculation source
against the snapshot its process had loaded, found them different, and aborted the batch. The batch had
prepared and completed three jobs (risk parity and the two USD strategies); it never published, so the
previous complete publication stayed live and allocation and order checks stayed enforced.

**Why the guard is correct.** `CALCULATION_PACKAGES` hashes every `.py` under `research`, `lean`,
`signals`, `portfolio` and `backtest` plus `recorders/economics.py` and `runtime_io.py`, and the file
set is derived from package contents on purpose: a new calculation module must not be able to slip
outside the revision identity and silently fail to invalidate a published calculation. A published
number has to be reproducible from the code that produced it, so a mid-flight source change must
invalidate the batch rather than publish a mixed-identity result. The guard also re-checks before
publication, which is why the failure surfaced at the end of the run rather than the start.

**Resolution.** Verified the calculation path compiles (`compileall` clean across all five packages)
and that a fresh process imports `tracked_runtime`, hashes 141 files, and finds its loaded snapshot
equal to disk — so a restart would produce a self-consistent revision. Then used the documented
service path: `scripts/stop_operator_dashboard.ps1` (which pauses operator recovery and stops the
outbox dispatcher with the dashboard) followed by `scripts/start_operator_dashboard.ps1` (which pauses
and resumes recovery, health-gates the API, and restarts the dispatcher as a companion). Port
ownership matched the PID file, so the supervisor's process-identity checks passed. The dashboard came
back healthy on `http://127.0.0.1:8000/operator`, every platform service reported `ok`, and the
tracked-strategy calculation restarted and completed under revision `545d1129…` (three tracked reports, 46s preparation, 102s backtests); all six monitored strategies were republished through 2026-10-09 with reports available, and analytics health returned to `ok`, with `/operator`, `/strategies`, `/platform` and `/health` all serving 200 and no calculation error on any of them.

**Rule for future sessions.** While a tracked-strategy calculation is running, do not write to
`src/systematic_trading/research`, `lean`, `signals`, `portfolio`, `backtest`,
`src/systematic_trading/recorders/economics.py` or `src/systematic_trading/runtime_io.py`. Research
documentation, tests, `scripts/`, and new evidence roots are unaffected. If calculation code genuinely
must change mid-run, either wait for the batch to finish or restart the application afterwards: the
guard will abort the batch and retain the last complete results, which is the safe outcome but leaves
the dashboard showing a calculation error until the restart.

## 2026-10-11 — P4.17 Alpha101 screen: the information is real, the turnover is not payable

P4.17 is run as its own frozen, pre-registered study in `var/research/alpha101-screen-20261011-v1/`
(protocol `7865c485…`). The item's acceptance put the cost test before any portfolio work, so this is
a screen and not a backtest: no economics, no replay, no promotion.

**The library.** All sixteen registered pure time-series alphas are implemented from the paper's own
formulas, and the implementation is pinned against a hash-checked extraction of the paper copy
(sha256 `1f9c21af…`) character for character — a mismatch stops the study rather than being reported.
Every operator is point-in-time, the caller supplies only data up to the session before the decision,
and an unsupported window stays missing rather than being filled. A window-boundedness test across all
sixteen confirms that a value at one session cannot depend on how much earlier history is supplied.

**The result: none of the sixteen clears the P4.15 gate.** Fifteen are rejected and one cannot be
judged, because alpha 7 is a constant. Twelve fail the 44.0bp cost ceiling alone (51.7bp–76.5bp),
three fail both tests, and alpha 21 — the only alpha inside the ceiling at 38.1bp — fails the IC
margin at 2.22× against the required 3×.

**The failure is turnover, not information, and the information is the durable finding.** The monthly
top-six mappings turn over 7.62×–15.29× against the monitored book's 8.07×. P4.15 rejected the *daily*
archetypes by 5×–46×; at the decision frequency this programme actually trades, the gap is 1.0–1.9×.
Against that, alpha 53 shows 21-session rank IC +0.0747 with a 95% interval [+0.0016, +0.1522] and
alpha 26 shows +0.0572 with [+0.0106, +0.1052] — both excluding zero — and alpha 101 shows −0.0749
with [−0.1313, −0.0140], real information that is *inverted*, so a long-only mapping of it is a short
signal. This is the first evidence in this programme that a simple published formula carries
measurable forward rank IC on this universe, and it is recorded as such even though the family closes.

**Two disclosures.** First, the published formulas mix units: `adv{d}` is defined as average daily
*dollar* volume while `volume` is share volume, and three registered alphas compare the two directly.
Implemented verbatim — as the plan requires — alpha 7's condition never holds on this data and the
formula collapses to its constant branch, and alphas 21 and 43 have their volume comparisons distorted
by price level. That is reported rather than repaired: a dollar-volume-consistent variant is a
different, separately declared family. Second, the first run contained a wiring defect of exactly the
kind the gate exists to prevent: with no measurable IC for a constant cross-section, the gate judged
alpha 7 against the programme reference IC and reported it as **passing** with a 102.77× margin. Two
rules were added before publication and frozen in the protocol: a cross-section with fewer than two
distinct values cannot rank, so it forms no mapping; and a candidate with no measurable IC is reported
*insufficient* and is never judged against the programme reference IC. The correction only reclassifies
a non-measurable candidate — it cannot manufacture a pass — and the published artifact is the corrected
one. Pre-correction 1 pass / 15 reject; post-correction 0 pass / 15 reject / 1 insufficient.

**Verification.** 22 focused tests: the formula pinning, the operator definitions and missing-value
behaviour, hand-computed spot checks for nine alphas, the window-boundedness check for all sixteen,
the screen's point-in-time slicing, and exact reproduction of the frozen artifact with the pinned
P4.16 inputs and the paper re-checked by hash. Re-running the screen reproduced its artifact exactly
and the formula extraction reported no mismatches.

**Consequence.** The plan's next step for this item was conditional — *if anything survives, trade it
as a bounded 5–10% satellite sleeve* — and nothing survives, so there is no satellite, no model stage
and no promotion. Any follow-up must attack turnover rather than signal quality: a slower rebalance,
hold bands that suppress membership churn, or use as a feature inside an already-slower mapping, each
declared in advance and each measured against the P4.15 ceiling before any portfolio result. Findings:
`docs/alpha101-screen-findings.md`; report: `research/alpha101-screen-2026-10-11/index.html`.

**Next:** P4.18 volatility-targeted exposure, with a matched-average-exposure control and a declared
return-sacrifice budget, gated by P4.15 first. No monitoring, allocation or authority change.

## 2026-10-11 — Documentation encoding incident, and the recovery

An in-place text substitution I ran through PowerShell on five documentation files
(`log.md`, `docs/execution-kanban.md`, `docs/research-state.md`,
`docs/signal-decay-and-alpha-plan.md`, `docs/hierarchical-construction-findings.md`)
silently read them with the system ANSI codepage and wrote them back as UTF-8. Every
non-ASCII character was double-encoded, and each character whose GBK byte pair was
unassigned lost a byte to a `?` replacement — enough to destroy digits inside negative
figures such as drawdowns.

Recovery: the four tracked files were restored byte-exactly from `git HEAD`, which held
the session-start state (502 / 2,195 / 1,504 / 453 lines, matching the line counts seen at
the start of the session), and this session's records were re-added from the uncorrupted
findings documents and the frozen evidence artifacts rather than from the damaged text, so
no figure in the restored documentation is derived from a corrupted digit. The untracked
P4.16b findings document was rewritten from `analysis.json`. All documentation now
verifies as BOM-free UTF-8 with zero mojibake signatures.

Rule recorded for future sessions: **never edit repository text files through PowerShell
text cmdlets.** Use the file tools, which write UTF-8; if a bulk substitution is genuinely
needed, do it in Python with explicit `encoding='utf-8'` on both read and write.

## 2026-10-11 — P4.16b hierarchical construction: the operator's rule works, the risk does not move

The operator's response to P4.16 — *if an asset class is in a downtrend (bonds into a
rising-rate environment), forcing an allocation to that bucket is wrong; pick the top two
or three classes, then the top two or three inside them* — is registered and run as its own
frozen study in `var/research/hierarchical-construction-20261011-v1/` (protocol
`af9bb329…`), screened by the P4.15 gate before any replay. **The rule was proposed after
P4.16's outcome was known, so it is post-hoc on the inspected sample; the frozen protocol
states that in its own field.** No monitoring, allocation, funding, approval or
execution-authority change.

**Frozen rule.** A class qualifies only if at least one member passes the same positive
126-session momentum gate the pooled control uses; qualifying classes are scored by the
mean of their two best eligible members; the top K share the incoming gross equally; inside
each chosen class the top two eligible names split that class's budget by incoming
inverse-volatility weight; an unfilled slot, or a day with no qualifying class, is cash.
K=2 and K=3 are both declared, because choosing between them on this outcome would be
tuning. The selection stage is a thin subclass of the existing balanced-group overlay that
decides only *which* classes receive a budget, so the ranking, the weight arithmetic and
the never-force-an-ineligible-asset contract are the parent primitive's own code.

**The mechanism works exactly as the operator described.** Neither arm held a single
fixed-income instrument in any month of 2022; the fixed-income class is chosen 13% of the
time under K=2 against 46% under the pooled control, and 2022-10-03 was held entirely in
cash because no class qualified. Both properties are regression tests. Two qualifications:
**K=3 reverses part of the effect** — with three slots fixed income is chosen 64% of the
time, *more* often than pooled, because it frequently ranks third — and the price is
concentration.

**The return effect is the largest this programme has measured, and still not
established.** HIER-K2 returns 15.07% CAGR against the construction-matched pooled
control's 9.50% and the published control's 11.92%: **+5.32pp annualised with a 95%
interval excluding zero at 3, 6 and 12 months** ([+0.69%, +10.41%] at the 6-month block),
and both risk ratios improve against that control (Sharpe 0.941 vs 0.754, Calmar 0.680 vs
0.455). But the **family-adjusted Holm p is 0.164**, so the verdict is **inconclusive**.
HIER-K3 is +3.60pp with an interval spanning zero.

**Risk is orthogonal.** HIER-K2 holds **2.91 names** on average with two positions at the
45% cap; its maximum drawdown (−22.18%) is *worse* than the diversified arm it beats on
return (−20.89%) and far worse than the published control's (−8.31%), and its Sharpe
(0.941) is below the published control's (1.106). This reproduces P4.16's conclusion from
the other direction: the failing dimension is the exposure rule, not the selection rule.

**The gate ran first.** K=3 passes at 40.7bp of implied annual cost, cheaper than the
pooled control's 43.6bp; K=2 is a recorded boundary case at 45.5bp, replayed under P4.15's
published boundary rule with its verdict unchanged.

**Verification.** 14 focused tests in `tests/test_hierarchical_construction.py`, including
the 2022 no-bonds regression, the per-class slot contract, the long-only and 45% cap
contracts, the all-cash decision and the pinned-parent hash check; every pooled reference
replay reproduces the parent's published statistics to 1e-12; Ruff passes. Findings:
`docs/hierarchical-construction-findings.md`; report:
`research/hierarchical-construction-2026-10-11/index.html`.

## 2026-10-11 — P4.16d registered: granular asset classes, a wider ETF pool, volatility-aware ranking

The operator's comments after P4.16b are recorded in the plan as **P4.16d**, blocked on
universe admission and not run. Four asset classes are probably too coarse to differentiate
class performance; the operator suggests splitting equity by region (US, EU, Asia-ex-China,
China), differentiating fixed income regionally, and splitting commodities by complex (base
metals, energy, precious metals, agriculture, chemicals/industrial), with semiconductors
listed alongside them — recorded verbatim with a note that semiconductors are an equity
industry rather than a commodity complex. Boundary cases must be decided rather than
ignored: silver is both precious and industrial, and fund mandates can straddle or change
categories. The operator also requires **volatility control**: a raw top-performer ranking
is not acceptable, because the top performer is often simply the most volatile. The binding
prerequisite is a **much larger audited ETF pool**, admitted through the existing
qualification, audit and publication process — never by reading provider archives or online
prices into research inputs.

**P4.16c (hierarchical plus defensive fallback) is parked at the operator's request**,
because the class question is probably not answerable at this granularity. Registered so it
is not lost; it does not authorise any new instrument, any download into research inputs,
or any change to monitoring, allocation or the 45% cap.

## 2026-10-19 — GLD range-breakout lifecycle re-fitted; 2023 test fixed, procedure validation fails

The operator's second GLD request was run as a new predeclared study
(`var/research/gld-lifecycle-20261019-v1`, report
`research/gld-lifecycle-20261019-v1/index.html`). The 24-parameter lifecycle has no fixed
behavioral threshold: width cap, band tail, lookback, drift cap, short/long volatility
ratio, ATR period, breakout buffer, confirmation count, volume shortcut, initial stop,
failed-range floor, trailing basis/distance/activation, overheat thresholds, time exit and
cooldown are all fitted. Search: rand/1/bin differential evolution, 4 seeds x population
20 x dimension x 110 generations = 213,120 pre-2023 evaluations at 5bp; 400 finalists
replayed at 5/10/20bp and 5bp plus one session of delay; selection sealed and hashed
before any 2023+ read. Warm-up 252 sessions; fit and selection end 2022-12-30; OOS starts
2023-01-03.

**The 2023 failure is fixed mechanically.** The sealed rule crosses on 2023-03-13,
confirms on the same close under the fitted one-close rule (volume shortcut on), fills
2023-03-14 at $177.35, and the fitted dynamic take-profit exits 2023-04-14 at $185.89
(+4.82% gross, 23 sessions). The previous daily diagnostic used the inherited 8-close
confirmation (entry 2023-03-27 at $181.15) and the five-session progress deadline (exit
2023-04-03). The rule then caught the October 2023 breakout, held it into 2024-03-12 for
+9.08%, and caught the 2024 and 2025 legs.

**Results.** 5bp per side, next-open fills. IS 2005-2022: CAGR 9.21%, Sharpe 1.06, max
drawdown -13.28%, average exposure 29.8%, versus matched buy-hold 7.60%/0.49/-45.56%.
2023-2026 development retest: CAGR 7.87%, Sharpe 0.86, DD -12.20%, exposure 33.9%, versus
buy-hold 23.75%/1.16/-26.40%. The frozen vector is stable across both pre-2023 eras (2005-
2015 9.28%/0.98/-13.28%; 2016-2022 9.12%/1.24/-8.55%). At 20bp per side IS/OOS CAGR is
8.70%/7.28%; one extra execution session at 5bp gives 8.79%/7.69%. The rule is an
IS-selected breakout harvester that halves buy-hold drawdown but trails the exceptional
persistent 2024-2026 bull leg; its take-profit is a fast burst exit by IS evidence.

**Robustness, including a failure.** The same fitting/selection procedure was rerun with a
fit ending 2015-12-31 and evaluated once on 2016-2022. It selected a boundary-hugging
vector (width cap at its 0.80 bound) and lost money: CAGR 1.00%, Sharpe 0.16, DD -23.02%
versus buy-hold 7.42%/0.58/-22.00%. This is recorded as a failed procedure validation.
A fitted continuation-re-entry option was tested on the sealed vector: the best enabled
setting lowers IS CAGR from 9.21% to 5.7%, Sharpe from 1.06 to 0.46, raises DD to -33.8%
and exposure to ~65%, so it is rejected. A one-dimensional trailing-distance/activation
surface shows IS fitness falls as the trail widens while 2023+ development CAGR rises —
reported as sensitivity, not used for selection. The implication for the requested ETF-pool
extension is explicit: per-asset fits need an added two-era stability requirement and a
shared-parameter fallback instead of relying on short per-asset histories.

**Verification and authority.** 8 new focused lifecycle tests pass (causal prefix
stability, future-shock isolation, trace/no-trace NAV equality, truncated-run prefix
equality, next-open fill ordering, stop ratchet direction, buy-hold path, determinism and
three blocks). The report reproduces the sealed IS statistics under the current module
(<=1e-8) and the full-history evaluation asserts its IS slice equals the sealed fit. No
promotion, monitoring, allocation, funding, approval or broker action changed. Next step:
apply the same algorithm to the supported ETF pool with per-asset or shared parameters and
test selection and trading/tilt uses against matched controls.

## 2026-10-19 — GLD long-range strategy and short/long combination

The operator asked to save the sealed short-range rule as the "short range breakout
dynamic TP/SL" strategy, then build a sibling that looks for longer range periods and
correspondingly longer rallies with larger SL levels, and finally test whether the two
returns can be added. The shared checked state machine now carries two predeclared
structural `Spec` domains; the short domain is preserved exactly (sealed IS metrics
reproduce to 0.0 under the refactor). The long domain searches 126/189/252/378/504/756
session lookbacks, ATR 20/40/60/120, 4-20 ATR initial stops, -1 to 8 ATR failed-range
floors, 3-20 ATR or 8-50% trailing distances, 0/126/252/504 session time limits and
0-126 session cooldowns. It was fitted with the same objective, differential-evolution
search, friction/evidence/sealing protocol as the short study: 4 seeds x 20 x dimension x
150 generations = 326,160 pre-2023 evaluations at 5bp; 400 finalists at 5/10/20bp and +1
session delay; sealed before any 2023+ read.

**Long-range result.** Sealed vector: width cap 0.335, tail 5%, drift cap 0.60, ATR120,
confirmation 8 closes, initial stop 11.06 ATR, failed-range floor 8 ATR, trail 3.77 ATR
armed after a 9.89 ATR advance, time exit 504 sessions, cooldown 0, re-entry off. IS
2005-2022 CAGR 8.02%, Sharpe 1.05, DD -12.52%, 21.2% exposure. 2023-2026 development
retest CAGR 11.65%, Sharpe 1.29, DD -11.35%, 40.1% exposure (buy-hold 23.75%/1.16/
-26.40%). It entered the 2023-03-30 756-session range break and held 251 sessions into
2024-04-10 for +15.63%, then took +14.55% (2024-07 to 2024-10) and +14.69% (2025-02 to
2025-04). The 2005-2015 refit procedure validation again failed on 2016-2022
(0.69%/0.12/-22.30% versus buy-hold 7.42%/0.58/-22.00%), so both domains remain
evidence-thin outside the inspected interval.

**Correlation and combination.** Daily-return correlation of the two sealed strategies is
0.338 out-of-sample (0.368 IS, 0.361 full) because each sleeve is in the market only
34%/40% of sessions; correlation when both are long is 0.998 (same ETF). OOS overlap:
17.1% short-only, 23.3% long-only, 16.8% both, 42.9% neither. Predeclared 50/50
independent half-accounts (no between-sleeve rebalancing, only parental internal costs):
OOS CAGR 9.62%, Sharpe 1.28, max DD -6.64% versus parents 7.87%/0.86/-12.20% and
11.65%/1.29/-11.35%. Daily- and monthly-rebalanced 50/50 controls are similar (OOS
Sharpe 1.31/1.30). Stress: 20bp gives OOS Sharpe 1.23; one extra session gives 1.23.
The interior 25/75 and 75/25 splits also improve; 50/50 was predeclared, not selected
from the OOS grid. The diversification is horizon/time-in-market, not asset
diversification; a persistent single gold trend where both sleeves are long together
would reduce the benefit.

**Artifacts and authority.** New frozen roots `var/research/gld-longrange-lifecycle-20261019-v1`
and `var/research/gld-lifecycle-combination-20261019-v1`; public report
`research/gld-lifecycle-combination-20261019-v1/index.html` with both parents, daily
ledgers, correlation, combination controls and friction/delay stress; findings
`docs/gld-longrange-combination-findings-2026-10-19.md`. 11 focused tests pass (3 new
domain/causality tests). No promotion, monitoring, allocation, funding, approval or
broker action changed. Next: both horizons across the supported ETF pool with cross-period
stability guards and shared fallbacks, then selection and trading/tilt tests against
matched controls.

## 2026-10-19 — Two-horizon lifecycle across the 52-ETF pool; asset selection does not beat FR25

The operator asked to test the two sealed GLD lifecycle strategies on a broad range of ETFs
and then as an asset-selection rule versus the current SOTA. New study
`var/research/gld-lifecycle-pool-20261019-v1` (report
`research/gld-lifecycle-pool-20261019-v1/index.html`, findings
`docs/gld-lifecycle-pool-findings-2026-10-19.md`). The pinned 52-asset v2 panel equals the
per-asset audited closes exactly; FR25 target weights and the frozen FR25/M1/equal-weight/
URTH/BIL paths are from the same batch.

**Per-ETF evidence.** Each ETF was fitted independently in both structural domains on
pre-2023 sessions only: 200 random bounded vectors + the sealed GLD vector + 40 anchor
mutations at 5bp, top 15 replayed at 5/10/20bp and +1 session delay, ≥5 closed IS episodes
and ≥5% exposure required, one vector sealed per ETF/domain. Short-range evidence passed for
52/52 ETFs and long-range for 47/52 (commodities 8/10, fixed income 12/13, international
13/13, US equities 13/15, real assets 1/1); no transfer fallbacks were needed. The shallow
per-asset fit recovers the GLD deep-dive numbers (GLD short OOS 7.9%/0.86, long OOS
11.6%/1.29) but leaves several weak sleeves (TLT, USO, XLE negative OOS).

**Asset selection versus FR25.** Signals and extension scores were mapped causally onto the
2023-01-03 to 2026-10-12 portfolio window and replayed through the shared application
accounting engine (the FR25 target replay reproduces the frozen FR25 path to 0.03%). At 5bp,
next-open fills, 45% cap and 98% budget: FR25 SOTA CAGR 16.75%, Sharpe 1.47, DD -8.65%,
Calmar 1.93; equal weight 14.74%/1.38; URTH 20.45%/1.40. Primary lifecycle rule R1 (active
sleeves with positive 126-session momentum, extension-ranked top six): monthly 7.35%/1.00/
-8.62%, event 4.46%/0.63 (the 10% L1 event threshold over-trades: 299 rebalances, 29x
turnover). R3 lifecycle allocation monthly 8.05%/1.20/-6.66%. Best lifecycle-only rule R4
(active sleeves ranked by momentum) 14.53%/1.00/-11.62% event and 14.09%/0.93/-13.50%
monthly. **No standalone lifecycle selection rule beats FR25 on both net CAGR and Sharpe.**
The predeclared 80/20 FR25+R1 monthly tilt is 14.86% CAGR / Sharpe 1.475 / DD -7.53% versus
FR25 16.75%/1.47/-8.65%: a lower-drawdown risk-shaping control that gives up 1.9pp CAGR, not
a return improvement. R1/FR25 daily return correlation is 0.60.

**Diagnostics.** Extension-score ranking selected defensive names (SHY 34/47 monthly slots,
XLV, IBB, XLP, EUW) and no commodities, so the sleeve missed the 2023-2026 gold/commodity
trends the GLD deep dive captured; ranking active names by momentum (R4) was materially
better, so the lifecycle is more useful as a conditioning filter than as a standalone
ranker. The event clock needs a wider pre-2023-fitted threshold. Both parents' 2005-2015
refit validation failure still applies: the fitting procedure is data-hungry.

**Verification and authority.** 17 focused lifecycle/pool tests pass and Ruff is clean. No
promotion, monitoring, allocation, funding, approval or broker action changed. Next
experiment: lifecycle as an eligibility filter on FR25/M1, deeper per-ETF fit with a
pre-2023 cross-period stability requirement, and matched-control retests of net Sharpe/
return/drawdown, turnover and delay.

## 2026-10-19 — Daily life-cycle opportunity scanner / CTA portfolios

The operator asked for two daily, event-driven constructions from the sealed short/long
life-cycle signals, instead of monthly asset selection: (A) equal re-split whenever a new
ETF entry fires, with holdings persisting to their own exits; (B) a 1/6-slot CTA where each
new entry takes one sixth and unused slots stay in a government/cash proxy. Study
`var/research/gld-lifecycle-daily-scanner-20261019-v1` (report
`research/gld-lifecycle-daily-scanner-20261019-v1/index.html`, findings
`docs/gld-lifecycle-daily-scanner-findings-2026-10-19.md`). Both start flat at 2023-01-03,
use union/short-only/long-only signal sources, next-open fills and 5/10/20bp plus +1 delay
stress; BIL is the base government/cash proxy with SHY/IEF sensitivity. All parameters come
from the sealed pre-2023 pool fits; no OOS tuning.

**Results (5bp, 2023-01-03 to 2026-10-12):** Rule A union 8.51% CAGR / 0.94 Sharpe /
-11.04% DD; Rule B union 7.20% / 0.85 / -10.09%; best variant short-only equal-split 10.57%
/ 1.04 / -10.27%; 8-slot variation 9.06% / 0.89; long-only equal-split 5.85% / 0.68.
References: FR25 SOTA 16.75% / 1.47 / -8.65%, equal weight 14.74% / 1.38, URTH 20.45% /
1.40, BIL 4.46%. Daily-return correlations 0.73 with FR25 and 0.66 with URTH. The rules are
positive, low-turnover and cost-robust but do not beat the benchmarks.

**Binding finding:** the cash leg is effectively unused. The fitted per-ETF signals are
active ~73% of OOS asset-days, so the 52-ETF universe almost always has at least six
simultaneous signals: 0.0% of sessions had zero holdings, 83% had the full six, average
holdings 5.7 (29 accepted entries / 23 exits). The rules are concentrated rotating six-name
portfolios, and BIL/SHY/IEF proxies give identical results because cash weight is almost
always zero. This is a signal-selectivity problem, not a portfolio-rule problem: the
permissive per-ETF fits were selected for breadth in the pool study (median short sleeve long
59% of IS sessions). Next experiments: pre-2023-calibrated entry-strength threshold to create
real cash periods, replace-when-full ranking, stricter event-style per-ETF fits (5-50%
exposure, two-era stability), and a smaller sector/asset-class universe.

**Verification and authority.** Portfolio replay uses the shared application accounting
engine; the frozen FR25 target replay deviation is 0.0. No promotion, monitoring,
allocation, funding, approval or broker action changed. 17 focused tests still pass; Ruff
clean.

## 2026-10-19 — Two-era stable life-cycle signals as an FR25/M1 eligibility filter

Following the operator's request to condition rather than rank, the per-ETF life-cycle fits
were deepened and given an explicit pre-2023 two-era stability requirement, then used only as
an active/inactive eligibility filter on frozen FR25/M1, with matched random filters and a
pre-2023-calibrated conditional overlay. New study
`var/research/gld-lifecycle-conditioning-20261019-v1` (report
`research/gld-lifecycle-conditioning-20261019-v1/index.html`, findings
`docs/gld-lifecycle-conditioning-findings-2026-10-19.md`).

**Two-era refit (pre-2023 only):** 300 random bounded vectors per domain + the sealed GLD
vector + 60 anchor mutations, screened by the worse of the 2005-2015 and 2016-2022 eras, top
20 replayed across 5/10/20bp and +1 delay; stability requires positive fitness and at least 2
closed trades in both eras, at least 8 total and 10% exposure. **25/52 short-range and 9/52
long-range sleeves pass** (2 transfer fallbacks each); the long-range domain is the harder
case. Per-asset era fits are in the report.

**Eligibility filter versus matched controls:** at each monthly FR25/M1 decision, names
without a stable life-cycle signal are removed and the rest keep their relative weights
(renormalised to 98%) or the removed weight stays in cash. FR25 2023-2026 at 5bp: frozen
16.75% CAGR / 1.469 Sharpe / -8.65% DD. Union-filtered 15.79% / 1.302 / -8.82% (9.9x
turnover, 49bp cost); cash variant 12.94% / 1.275 / -7.78%. Matched random filters that remove
the same number of names span 15.00-18.60% CAGR and 1.31-1.44 Sharpe, so the filter has no
demonstrated edge over random removal and is worse than frozen FR25. Cost/delay retest:
14.15% / 1.179 at 20bp, 14.26% / 1.192 with +1 delay (not delay-robust). M1 conditioning is
immaterial (2.67% vs 2.91% frozen). The eligibility-filter route is retired.

**Conditional overlay (pre-2023 threshold):** 20% capital to the Rule A short-only daily
sleeve only in months whose stable union-signal breadth is at or above the pre-2023 median
(36/52; true in 69% of months). Conditional overlay 16.01% CAGR / 1.478 Sharpe / -7.67% DD /
Calmar 2.09 versus frozen FR25 16.75% / 1.469 / -8.65% and the unconditional overlay 15.54%
/ 1.454 / -7.67%: the only construction that improves both Sharpe slightly and drawdown by
~1pp, at a 0.74pp CAGR cost. It is a marginal risk-shaping sleeve, not a SOTA replacement;
inter-sleeve rebalancing cost is not yet explicitly charged. An FR25-breadth-weak version
could not be calibrated (only one pre-2023 FR25 rebalance in this panel).

**Authority.** No promotion, monitoring, allocation, funding, approval or broker action
changed. 2023-2026 remains an inspected development retest. Next: charge explicit
inter-sleeve rebalancing cost and +1 delay to the conditional overlay and require
multi-measure risk-adjusted improvement; do not pursue the eligibility filter further.

## 2026-10-19 — Cost-charged conditional FR25 overlay and monitoring candidate

The operator asked to test the conditional 80/20 overlay with explicit inter-sleeve costs and
delay against fixed-monthly and dynamic (target-change-triggered) rebalancing, and to keep it
as a potential candidate to add to monitored. New study
`var/research/gld-lifecycle-overlay-robustness-20261019-v1` (report
`research/gld-lifecycle-overlay-robustness-20261019-v1/index.html`, candidate dossier
`docs/conditional-fr25-lifecycle-overlay-candidate-2026-10-19.md`). The overlay is now one
portfolio in the shared application accounting engine: 80% of the budget follows frozen FR25
monthly weights, 20% follows the Rule A short-only daily sleeve when the pre-2023-calibrated
stable union breadth is at or above its median (36/52; true in 68% of months); every
intra-FR25, intra-sleeve and inter-sleeve trade is charged and delay is explicit.

**Results (2023-2026):** frozen FR25 16.75% CAGR / 1.469 Sharpe / 2.063 Sortino / -8.65% DD /
1.935 Calmar. Dynamic conditional candidate (10% L1 target-change trigger) 16.08% / 1.479 /
2.10 / -7.64% / 2.10 (8.8x turnover, ~44bp annual cost). It beats FR25 on all four
risk-adjusted measures at 5bp, 10bp and 20bp (CAGR -0.66pp at 5bp); beats the unconditional
sleeve control (15.71%/1.461) and all three random-condition controls on the risk measures;
beats the fixed-monthly conditional control (16.19%/1.481/-8.39%/1.93) on DD and Calmar.
**It fails the +1-session delay test** (Sharpe 1.39 vs matched FR25 1.41; only DD still
better), which remains the main open weakness. The fixed-monthly control is competitive on
Sharpe/CAGR, so the dynamic clock is better on the multi-measure risk gate rather than
uniformly better.

**Candidate status:** recorded in `candidate.json` as research candidate for monitoring
review only. No monitored strategy, allocation, funding, promotion, broker or live setting
changed. Adding it to monitoring requires an app-tracked versioned strategy, paper-trading
evidence, resolution of the delay weakness, risk limits, operator approval and a rollback
plan. 2023-2026 remains an inspected development retest. Next: rebuild with the actual
production execution clock and re-run the multi-measure gate; if delay sensitivity persists,
retire the candidate and keep FR25 as the sole SOTA.

## 2026-10-19 — Versioned dynamic conditional candidate and full strategy page

At the operator's request the dynamic conditional candidate was frozen as a versioned strategy
package and a full project-standard strategy page was prepared. Identity
`fr25-lifecycle-conditional-v1`, version 1.0.0, state research candidate for monitoring
review. Deliverables: `research/fr25-lifecycle-conditional-v1/index.html`,
`strategy-spec.json`, `latest-target.json`, `latest-holdings.csv`, `rebalances.csv`,
`sleeve-parameters.json`, `manifest.json`; frozen root
`var/research/fr25-lifecycle-conditional-v1`; builder
`scripts/build_fr25_lifecycle_conditional_page.py`.

The page contains the complete specification (80% frozen FR25 + 20% Rule A short-only daily
life-cycle sleeve, condition on pre-2023-calibrated stable breadth at/above median 36/52,
dynamic target-change 10% L1 clock with month-end anchors), decision flow, cost-charged
performance, cost/delay stress, latest target and marked-to-market held weights, recent
rebalance ledger, sleeve parameter table, risk limits and the project promotion checklist.
Last decision 2026-09-30, marked to 2026-10-12 close: condition ON, breadth 36/52, sleeve 20%
across six life-cycle names, FR25 core 80%, cash 2%. Performance at 5bp: CAGR 16.08%, Sharpe
1.479, Sortino 2.10, max DD -7.64%, Calmar 2.10, turnover 8.8x, ~44bp/year; gate passes at
5/10/20bp but fails +1-session delay.

Adding to monitored strategies was NOT performed: the app-tracked versioned calculation
pipeline/artifact, paper-trading evidence, delay resolution and operator approval/rollback
record are still missing. No monitoring, allocation, funding, approval or broker state
changed. 2023-2026 remains an inspected development retest. Skill checklist
(`strategy-promotion-control`) applied to the page: specification/version and inputs/data
versions are prepared; executable app-tracked calculation, paper evidence and approval remain
open, so the decision is defer-to-monitoring-review, not promote.

## 2026-10-19 — App-tracked implementation of the conditional candidate

The operator authorized building the app-tracked implementation so the candidate can be added
to monitored strategies. Implemented: a registered versioned strategy definition
`fr25_lifecycle_conditional_v1` (v1.0.0, state candidate, scheduler dynamic_monthly) in
`src/systematic_trading/research/fr25_lifecycle_conditional.py`, registered through
`registered_strategy_definition`; frozen parameter artifact
`fr25_lifecycle_conditional_parameters.json` (52 sleeve parameter sets and the frozen
stable-breadth condition input, panel hash pinned); application-side calculation through the
shared `DailyBacktestEngine`; tracked payload
`var/research/fr25-lifecycle-conditional-v1/tracked/artifact.json` (NAV series 947 sessions,
55 rebalances, CAGR 16.09% versus 16.08% on the research page; artifact SHA-256 `58557e78…`,
parameter SHA-256 `6b4dac1a…`); test module `tests/test_fr25_lifecycle_conditional.py`;
promotion record `config/strategy-promotions/fr25-lifecycle-conditional-2026-10-19.json`;
strategy page updated with an "App-tracked implementation" section.

**Monitored membership is still NOT changed.** The monitored-strategy runtime calculates its
configured keys through the tracked-inputs/LEAN calculation family and scheduling. The
candidate's module and artifact are in place, but the runtime family wiring, runtime
verification against the published artifact, the operator-approved
`config/strategy-monitoring.json` entry and the monitoring refresh are not. Adding the key
before that would break the runtime's calculation contract. Remaining steps are recorded in the
promotion record: wire the runtime family, run the app calculation and verify targets/NAV/
holdings against the artifact, resolve or explicitly accept the +1-session delay weakness,
record the risk contract, add the config key after approval and restart through guarded
launchers, with rollback (remove key, restore config, retain candidate artifact). No monitoring,
allocation, funding, approval, broker or live state changed. Research/paper candidate only.


## 2026-10-19 — Tracked runtime wiring attempt for the conditional candidate

Validated the app-tracked candidate end to end at the artifact level: the registered definition,
frozen 52-sleeve parameters, 2043-session breadth input and 947-session/55-proposal tracked
artifact all pass (`scripts/validate_fr25_lifecycle_conditional.py`,
`var/research/fr25-lifecycle-conditional-v1/tracked/validation.json`); artifact and parameter
hashes match, CAGR 16.09% versus 16.08% on the research page, and the monitoring config is
unchanged.

**Blocked at monitored runtime publication wiring.** The app monitored-strategy refresh requires
its tracked-inputs/LEAN calculation family, is only triggered by the running application, and
would reject the candidate definition as written (the contract requires monthly multi-asset
definitions, while this candidate uses a dynamic clock and a 52-ETF sleeve on an FR25 base). Only
PostgreSQL is currently running; the app/analytics/LEAN services are not. The candidate's
dedicated runtime family branch, a full refresh verification against the published artifact and
an operator-approved config edit therefore remain; I did not edit
`config/strategy-monitoring.json` or the core tracked runtime blind. No monitoring, allocation,
funding, approval or broker state changed.


## 2026-10-20 — Conditional candidate added to monitored strategies

The candidate is now a monitored strategy: `fr25_lifecycle_conditional_v1` was added to
`config/strategy-monitoring.json`, the app was restarted through the guarded scripts, and the
app-owned tracked runtime published its detail/report (report endpoint HTTP 200). Verified app
publication: lifecycle monitored, 947 observations from 2023-01-03 to 2026-10-12, final NAV
1,738,429.33, CAGR 16.09%, annualised volatility 10.46%, Sharpe 1.479, max drawdown -7.64%,
Calmar 2.11 — consistent with the research page. The tracked-runtime work required a dedicated
family branch (`research/fr25_lifecycle_monitoring.py`) because the candidate uses a dynamic clock
on a 52-ETF sleeve rather than the generic monthly multi-asset overlay chain.

Status is Catching up: the platform expected session is 2026-10-16 but 23 of the 52 pool ETFs do
not yet have audited app bars for 2026-10-13..16, and prices are not silently filled. The next
tracked refresh after the audited batch covers those sessions will extend the publication.
Allocation remains unavailable because the allocation contract supports monitored monthly
multi-asset strategies while this candidate uses a dynamic target-change clock; monitoring is
tracking/reporting only with no execution authority. Promotion record updated at
`config/strategy-promotions/fr25-lifecycle-conditional-2026-10-19.json`; rollback = remove the key,
restart guarded launchers, verify the prior six-strategy publication, retain the candidate artifact.

## 2026-10-20 — Review recent fixes and correct the conditional lifecycle evidence

The operator requested review of the recent agent work and continuation of the
research plan, then explicitly selected the conditional FR25/lifecycle correction
and timing/cost retest. Reviewed `ffa3996` and the preceding calculation/backup work.

**Execution finding.** Automatic renewal could skip a newer independent pending,
approved/claimed or rejected prepared proposal and revive an older target within
the same allocation. Three regression tests reproduced the failure. Renewal now
considers only the newest target-date/creation-time intent; ties require review.
All normal policy, reconciliation, broker-attempt and approval checks remain.
No application restart or broker action was performed.

**Candidate corrections.** The prior implementation labelled a USD=1 replay as
CNH, reported target-derived quantities and fixed 2% cash instead of actual engine
positions/cash, supplied no actual fills/latest targets, omitted cash from L1
triggers, and did not reproduce Rule A's ordering/parking/core-cash contracts.
Its 52-ETF strategy metadata inherited a 14-ETF universe. Frozen panel and
parameter files were neither verified nor bound fully into calculation revisions.
Implementation 1.1.0 repairs these contracts, uses actual simulated fills and the
initial cash anchor, verifies 58 retained files and 107 published source receipts,
and includes JSON inputs in revisions and pre-publication checks. A retention pin
protects the monitored candidate's input batch while its future is reviewed.

The prior “missing 23 ETFs” explanation did not explain the monitoring cutoff:
the module is hard-wired to a panel and breadth series ending October 12 and
cannot extend when new prices arrive. It is now explicitly historical-only,
with current-signal availability and allocation readiness false. Membership is
unchanged. The old validator's saved-page comparison and claimed runtime
verification are replaced by fresh calculation/holdings/report checks, with the
running-app publication explicitly unverified.

**Research.** Predeclared `research/fr25-lifecycle-review-20261020-v1`: fixed
parameters, all 52 supported ETFs, published batch `5688bb09…`, 12 constructions
across six cost/delay combinations = 72 replays. Initial capital/first-session
cost is included, Sortino uses downside RMS over all sessions, and random
conditions use the same 10% trigger as the primary. Delayed replay retains the
original decision-close references. Final cap is 45%, excess cash preserved.

5 bp, next open: FR25 CAGR 16.51%, Sharpe 1.450, DD -8.65%; dynamic conditional
15.85%/1.459/-7.64%; monthly conditional 15.96%/1.462/-8.39%. Primary final NAV
remains USD 1,738,429.33, 55 rebalances; its changed CAGR reflects inclusion of
initial capital/first session. The primary passes only 2/6 friction gates. Every
added-delay gate fails, as does Sortino at 20 bp without extra delay. Two of three
matched random conditions beat its base Sharpe. Yearly Sharpe differences are
negative in 2025 and 2026. **Do not promote; do not rescue the fixed candidate
with further tuning on this inspected sample.**

**Verification.** Initial focused review 170 passed/2 skipped; changed-path suite
122 passed/2 skipped; additional lifecycle/report/metrics suite 37 passed (these
overlap). Four independent native Windows LEAN scenarios match the study NAV
exactly: FR25, monthly conditional, dynamic conditional and delayed dynamic.
Fresh app-module replay matches study NAV/positions exactly and targets within
1e-12; actual holdings reconcile to NAV. Shared full report rendered and its
client-side allocation contract exercised; no browser-layout certification.
Ruff and documentation checks pass.

**Boundaries and next actions.** No monitoring membership, allocation, funding,
approval policy or broker state was changed. Source fixes await guarded deployment
and publication verification. Current signal extension requires app-owned daily
FR25/stable-breadth calculations on new audited inputs; the existing frozen files
are insufficient. Daily open/delay stress is not observed historical TWAP evidence
or a queued/partial-order simulation. Keep this candidate's corrected historical
report for operator review. The separate full-pool cash-relative retest remains
next in the broader research plan. Details:
`docs/conditional-lifecycle-review-2026-10-20.md`.

Final renewal coverage also checks newer allocation intents outside the
prepared-account path; these block revival of the older prepared target.
Renewal/deferred suite: 48 passed/1 skipped. Final report manifest and actual
report client-side renderer verified; 104 documents/566 local links pass.

## 2026-10-21 — Corrected breakout signals and individually fitted ETF audit

The operator clarified the research question: does the algorithm fitted on each
ETF produce positive net return, alpha and IC, is the earlier GLD claim true,
and does it improve full-pool selection or an overlay on FR25? A preliminary
shared-parameter study is retained as supplementary evidence, not an answer to
individually fitted signal quality.

**Implementation audit.** Frozen legacy lifecycle behavior is retained. New
research engine `breakout-revisit-1.0.0` counts the crossing close toward
confirmation, checks stops on the entry close, applies symmetric buy/sell delays,
honors continuation cooldown, freezes initial ATR at confirmation, funds fees
without leverage and separates closing decisions from actual holdings. Stops
are closing decisions followed by open fills, not hypothetical intraday orders.
Future-prefix, accounting, cooldown, fee and delay checks pass.

**Declared fitted study.** `fitted-breakout-audit-20261021-v1` uses the existing
hash-verified published adjusted-price / raw-volume histories, all 52 supported
ETFs, short and long domains, and independent training cutoffs at 2019 and 2022.
The bounded search has 241 candidates per ETF/domain/cutoff and rescores its
training finalists at 5/10/20 bp and 0/1 extra sessions. Four early fits lack
sufficient history; no future-trained fallback is used. Original GLD vectors,
legacy versus corrected replay, own-ETF refits and GLD transfer are separate.
Full-history state carries into each evaluation. Chronologies have been inspected
previously and are development evidence, not pristine holdouts. The new search
budget is much smaller than the original GLD optimization and does not claim
equivalent optimization effort.

**Findings.** Original GLD corrected short/long at 5 bp, 2023–October 16:
CAGR 9.47%/11.63%, Sharpe 1.004/1.290, drawdown -12.19%/-11.35%; GLD buy/hold
24.00%/1.171/-26.40%. Long alpha +3.29% has p=.377 and state IC .025 has p=.832.
The original earlier procedure fails to generalize (short/long 2016–2022 CAGR
1.08%/.58%, negative alpha). The separate bounded GLD short refit produces
7.26% CAGR; it is not the original optimized GLD fit.

Among 51 risky ETFs, later refits have only 1 meaningful positive short alpha
and 3 positive long alphas, none reliable after Holm correction. Numerical
intercepts below 1e-8 annual magnitude count as zero. Median primary state IC
is -.097 short / -.054 long. Only 2 ETFs per domain beat buy/hold CAGR.
Earlier cross-sectional signal evidence does not persist in the later period.
Positive strategy P&L alone does not demonstrate alpha or useful selection.

**Portfolio use.** 102 matched cases use the full price-supported pool and its
causal liquidity admission mask, fixed six slots and BIL parking, dynamic versus
monthly clocks, all six frictions, original-fit overlays, a training-estimated
constant-exposure control and three common-block shuffled-state controls.
Dynamic fitted selection returns 6.87% / .593 Sharpe versus matched momentum
10.60% / .781. Dynamic fitted overlay returns 12.34% / 1.395 versus FR25
16.51% / 1.450; constant exposure reduction reaches 13.43% / 1.593 and all
three dynamic shuffled controls beat the real overlay's Sharpe. All 24
selection/overlay SOTA gates fail. No annual cost ceiling was imposed.
Do not promote or describe this family as validated selection alpha.

**Verification / retention.** 3,096 return/alpha cases and 516 IC records retained;
every corrected asset path reconciles to an independent event ledger. Three
native Windows LEAN portfolio cases match exactly. Focused suite 41 passed,
Ruff passed, shared full report allocation renderer and holdings checks passed.
The supplementary unfitted study has 136 replays and three exact native checks;
its price-supported selection omitted the legacy liquidity mask and is disclosed.
Compact protocols, sealed fits, results, recipes and receipts retained. No new
provider histories, running-service changes, membership, approval, funding,
allocation or broker actions. Details: `docs/fitted-breakout-signal-audit-2026-10-21.md`.
The wider plan's full-pool cash-relative replay remains open; additional ETFs
need audited publication before any new study.

## 2026-10-21 — GLD visual decision inspection

The operator requested plots to inspect range boxes, breakout and buy decisions,
and dynamic TP/SL levels before discussing the idea further. Created
`research/gld-breakout-inspection-20261021-v1/index.html` with both original GLD
fits under corrected execution, without refitting or changing the frozen engine.
The offline report includes all 39 short / 13 long historical trades, 206 raw
crossings, trade/date selectors, zoom, exact daily inspection, prior-window
qualification tests, stop decomposition, heat flags and CSV downloads. A static
two-panel figure shows the first post-2022 trade in each fit.

All boxes use the selected prior close window and end before the crossing.
They are recognized at the crossing, not known at their historical start.
The range is the central 90% of log closes, not an intraday high/low rectangle.
Confirmation, entry, exit decision and actual fill prices/dates are distinct.
The initial risk ATR is from confirmation; the trailing ATR updates daily.
There is no fixed TP: a profit threshold activates the ratcheted closing exit.
The sticky heat flag may activate earlier and only tightens an existing trail.
The first 2023 long trade starts at $187.54 with a $166.89 effective risk floor;
the $207.69 trailing threshold is first reached April 1, 2024, almost a year later.

Independent stop decomposition exactly matches all 2,930 held-session levels.
Prior-window quantiles and actual next-open fills are checked. Seventeen focused
tests pass, including eight new inspection tests for causal boxes, delayed
queued exits, ratchets and rejection of corrupted stop evidence. Offline Node
checks exercise both domains, every trade and crossing, all overlays, zoom,
cursor/pin and CSV column alignment; they pass. Scientific plot visually checked.
The browser tool rejected the local-file URL, so no browser-layout certification
or automatic opening is claimed. No workaround or external publication used.

## 2026-10-23 — Per-ETF breakout tables, failure attribution and structural exit tests

The operator requested independently fitted short/long results across the ETF
pool, diagnosis of weak cases without sacrificing stronger cases, then tighter
profit protection, trend direction and redesigned ranges. The full table verifies
the October 21 sealed per-ETF refits:104 later/100 earlier fits, no GLD transfer and
no claim of rerunning the original 27-coordinate optimizer on October 23. Standard
displayed Calmar uses actual maximum drawdown; the old optimizer's 3% floor stays
frozen. All 104 later trade paths and stop decompositions reconcile exactly.
Report: `research/etf-breakout-failure-review-20261023-v1/index.html`.

Diagnosis: IAT/XLY percentage trails can activate while remaining below initial
protection;20 closed episodes arm but exit at the unchanged floor. XLB/MCHI losses
often never arm. EWY/SLV miss large rallies through sparse entries. WEAT/CORN
absolute losses partly preserve capital relative to larger underlying declines.
Cash exposure, overnight/intraday contributions and actual fee drag are separated
without claiming descriptive state counts establish causal attribution.

A new predeclared 90-candidate component fit per ETF/domain/cutoff separately tests
exits, trend gates, flat/rising consolidation and their combination. Training
selection includes baseline and six cost/delay cases with return/drawdown guards.
All choices sealed before evaluation. A display serializer's rounding was caught
during preflight before evaluation; incomplete fits were discarded and the same
grid rerun at full precision. Previous protocol/correction receipt retained.
No search thresholds or acceptance criteria changed in response to results.

Component study:7,344 asset/friction cases and 102 portfolio cases. Forced first-
lower-close exits improve IAT short -29.93% to +13.92% cumulative and XLY -19.32%
to -1.02%, but cut GLD long +51.45% to +13.08% and PPLT +40.32% to -34.31%.
Combined training-selected changes improve EMB, damage IWM/TIP and do not meet
the family design. All 24 later portfolio gates fail;6/12 earlier pass without
later transfer. Three native accounting checks have zero NAV difference.
Report: `research/adaptive-breakout-20261023-v1/index.html`.

The operator clarified the desired long-only exit: retain a breakout as it forms
a new rising trend, sell on that trend's failure, and accommodate GLD/IAT without
selling every normal pullback. A separate 13-candidate study fits post-entry rising
support through yesterday, with 10/21/42/63 maximum windows and 0.5/1/2 prior-ATR
buffers, plus baseline. Positive-slope support ratchets; original initial risk
and pre-establishment failed-breakout time exit remain. Entry/re-entry stay fixed.

This study has 3,672 asset/friction and 102 portfolio cases. No later fit clears
the training preservation requirements. The fixed 21/1 control changes GLD long
+51.45% to +10.40%, IAT short -29.93% to -5.07%, IAT long +6.72% to +10.05%,
MCHI long -20.03% to +27.83%, and PPLT long +40.32% to +36.25% with higher Sharpe.
It improves 28/99 eligible later CAGR cases and worsens 70. IAT's July 2023 trade
exits +6.03% instead of -12.10%, but subsequent false entries still hurt. GLD
exposure falls 40.06% to 10.83%; its existing continuation flag is off. Breaking a
steep local line can be deceleration rather than broad trend failure, and fixed
sparse re-entry can miss continuation. All 24 later portfolio gates fail;4/12
earlier pass. Report: `research/post-breakout-trend-20261023-v1/index.html`.

Both studies reproduce all 1,224 baseline metrics exactly, reconcile independent
event ledgers and regime log-return contributions, and reproduce sealed training
prefixes. Final focused suite 45 passed; Ruff and three standalone report-control
suites pass; scientific figures visually checked. Three native checks in each
new experiment have zero NAV difference. Selected-portfolio receipts validate
accounting, not the new signal's predictive value. Browser
layout is not certified. Same pinned published batch throughOctober 16, portfolios
throughOctober 12; no provider downloads/splicing, broker, funding, approval,
monitoring, runtime or promotion changes. Both eras remain inspected development
evidence. Preserve compact fits, protocols, charts, results, recipes and receipts.

Next hypothesis: causal higher-low or multiple-timescale structure to distinguish
trend deceleration/consolidation from reversal, coordinated with continuation
re-entry and separate protection against trades that never trend. Do not retrofit
the completed experiments or choose an ETF subset from these evaluation outcomes.
Details: `docs/breakout-components-review-2026-10-23.md`.

## 2026-10-23 — Full-pool trend-exit worst-case replay

Operator requests the actual trend exit across the full ETF table and inspection
of the worst result. Replayed all104 later ETF/domain fixed21/1 control paths and
their104 matched baselines from the same pinned published inputs and sealed fits.
Saved metrics reproduce with zero error; no optimizer or strategy code changed.
The new paired52-ETF table explicitly distinguishes common exit control from
training-selected retention of the prior exit. Earlier aggregate evidence and
all six cost/delay cases remain accessible. BIL is a labelled cash reference;
limited-training rows stay visible with flags, excluded only from prior declared
family gates. No new portfolio selection or promotion result is implied.

Risky pool:56/102 positive,46 negative;28 improve,73 worsen,one unchanged versus
previous exit. Worst net result SLV long -20.31% (previous +84.41%,buy-hold+133.92%).
Five of six trades lose; initial risk18.5–24.0%, late support formation below entry,
closing overshoot/next-open gaps, and disabled continuation are separate failure
mechanisms. October2024 trade -13.57%; March2025 -8.96%; no holding after June25,2025
while price rises58.35% from that sale to cutoff. Fees only0.48pp of cumulative
loss. One added execution session worsens to-30.85%. TLT short -15.93% has five of
ten exits before support forms. SOXX short is largest degradation,+187.66% to
+24.62%, despite continuation enabled. These are descriptive inspected cases,
not an ETF eligibility screen or evaluation-selected parameter recommendations.

All15,875 held-session boundaries independently reconstructed within6.48e-12 USD;
event ledger within1.12e-15 relative NAV; trade and daily log accounting reconcile.
Independent least-squares zero-slope numerical residue on symmetric SHY prices
handled at1e-14 tolerance; no frozen engine or economic outcome change. Eighteen
focused tests,Ruff,offline controls for204 detail records and31 chart views pass.
Static charts inspected; browser layout not certified. Retain compact report,
trade ledgers, chart series, runner and identity/verification receipts.
Report:`research/trend-exit-failure-review-20261023-v1/index.html`.
Next: discuss causal support establishment, initial failure protection and
coordinated continuation before a separately declared train-only full-pool test.


## 2026-10-29 — BroadTrend strategy, monitored registration and FR25 blend

Operator authorized naming/documenting the full pool, monitored membership and
70%FR25/30%new-strategy research. Added BroadTrend v1,51 frozen2022models and
identity/history pins, causal daily app replay, monthly sleeve-capital ledger,
standard reports/current intents, calculation revision bindings and explicit
monitoring adapter. Registered event broadtrend-monitor-20261029-v1 atmembership
revision6; SOTA/capital revision7 unchanged. No funding, policy or broker checks
changed. Guarded operator/dispatcher restarts load the implementation.

Full model reproduction exact;70unique focused/regression tests pass,51identity
inputs checked. Matched24blend/friction cases reconcile,100%controls reproduce;
2native accounting-oracle fixtures agree$0.00 with independent app reference.
PrimaryFR25vs70/30return62.89%vs47.94%,CAGR19.95%vs15.72%,Sharpe1.649vs1.640,
DD8.64%vs7.66%. Monthly anddynamic each0/6guarded improvements. All51ETF
inspectors,TLT/LQDweak cases,102offlinechart interactions and staticfigureQA pass.
Report research/broadtrend-fr25-20261029-v1/index.html; full mathematical spec
in docs/broadtrend-strategy-v1.md. No untouched-OOS or universal-optimum claim.

Outstanding: app publication. Calculator preview reachesOct27(USO limiting),
but full app refresh twice deferred because availableRAM afterinputload falls
below the unchanged10GiB requirement. Membership/catalog are verified
Monitored/Catching up; normal serving report not yet published. Requested normal
refresh and asked operator to free memory. Do not bypass resource/native checks,
manual-patch publication, or call activation complete. Finish normal refresh,
verify served report/generation and unchanged allocation when headroom permits.

## 2026-10-29 — BroadTrend monitored publication verified

After the operator replied ready, verified that the normal application refresh
had already completed at 07:51 UTC; no redundant recalculation was started.
At 12:27 UTC the monitored catalog, detail API and HTTP 200 report agreed with
the atomic calculation and serving publications. Calculation revision
e9d5aef488bc7c62e355112f1c5075a4439a0367f5f0c52d072d3719b87f0f6d;
serving revision 9c35b32308c6db2414c5c4039fcf88a5c11075967fbea9d34597b982aa03712a.
Verified generation 6, the pinned model hash, all 51 ETF states, 688 chart points,
two benchmarks and the exact decision flow embedded in the served report.
Simulated book holds 22 ETFs and 56.28% cash through October 27. USO alone lacks
October 28, so Catching up remains a data-coverage warning, not a publication
blocker. Prospective monitoring starts October 30; no prospective observations
exist yet. Entire allocation control equals the saved revision 7 snapshot:
100% FR25, no pending allocation. BroadTrend remains monitored and unfunded.
Updated status docs, research report and verification receipt; original blend
results are unchanged. Resource and broker guards remain intact.

## 2026-10-29 — Research and BroadTrend Git delivery check

Operator requested commit and push. Include the accumulated conditional-FR25,
single-ETF trend/reviewer and portfolio research, BroadTrend application adapter,
documentation, tests and compact evidence. Exclude the changing runtime broker
reconciliation snapshot. Keep bulky generated chart/asset arrays on disk under
explicit Git ignore rules; no research or operational evidence was deleted.
Found and corrected the distribution manifest's omission of BroadTrend's model
JSON. Built the wheel, verified exact model bytes and loaded all 51 models from
the extracted distribution in an isolated Python process. All 68 focused
BroadTrend/lifecycle/tracked-runtime/conditional-FR25 regression tests passed.
The initial no-isolation wheel attempt lacked the local build backend; the
normal isolated build succeeded without changing the application environment.
Build verification: var/maintenance/broadtrend-git-delivery/verification.json.

## 2026-10-30 — PostgreSQL startup read failure recovered

Operator reported startup accepting PostgreSQL TCP connections but failing backup
reads of `native_analytics.publication_heads` (base/16393/34803), then retention
catalog reads of `pg_class` (base/16393/1259), both with `Invalid argument`.
Reproduced the catalog failure in a fresh read-only connection while simple server
queries still succeeded. Windows records sleep/resume immediately before the
incident. The underlying filesystem/server cause is unconfirmed. This session
could not control the Windows service; the operator restarted it from Administrator
PowerShell. PostgreSQL logged recovery after interrupted shutdown. Both relation
reads recovered, with the original tracked calculation head intact.

Replaced the launcher's port-only readiness gate with configured application-role
catalog and bounded table reads in a read-only session. Connection, statement,
lock and transaction timeouts bound the probe; failures stop before backup
preparation/retention and name the database read problem directly. No automatic
database repair, schema initialization, privilege elevation or protection bypass.
Added the recovery runbook. Twelve focused tests pass, including both Windows
PowerShell/pwsh failure gates, catalog/table errors and credential redaction;
Ruff, diff checks and 128-document/741-link validation pass.

Normal platform startup completed at 00:16 Asia/Shanghai. Local PostgreSQL dump
and dependency checkpoint 6f01d5a501954c8c8234ce9ca65400fd completed; NAS connection
timed out, so startup used the existing optional local-only policy. Unchanged
retention safeguards retired 11 calculation directories (5.037 GiB) and 30 model
caches (0.756 GiB), with immutable receipts. Dashboard, catalog and BroadTrend
report return HTTP 200; eight monitored strategies remain visible. Allocation
revision 7 and membership revision 6 payload hashes match the pre-start values;
calculation head e9d5aef488bc7c62e355112f1c5075a4439a0367f5f0c52d072d3719b87f0f6d
is unchanged. NATS, operator, dispatcher, recorder and recovery report running.

Remaining operational issues: Gateway has no listener on paper port 4002; broker
sync/reconciliation cannot complete until it reconnects. NAS remains unreachable,
and normal application data/strategy catch-up still shows freshness warnings.
No broker, funding, approval or live-enablement changes were made. Successful
queries and dump do not establish full database integrity. Preserve this incident
and investigate storage/server logs if the error recurs; never delete relation
files or reset WAL to bypass it. Evidence and before/after hashes:
`var/maintenance/postgres-readiness-20261030/`.

## 2026-10-30 — Calculation CPU parallelism and account inventory

Operator requests using available resources to accelerate strategy/account work.
Confirmed 16 logical CPUs but a two-CPU Job quota, serial native model fitting
and serial USD/M1 preparation. Added file-coordinated child processes within the
existing network-denied AppContainer and aggregate 4 GiB Job, avoiding restricted
global named pipes. Input-size/CPU/job-aware scheduling parallelizes independent
monthly fits/targets and complete accounting replays. Estimators stay single
threaded and portfolio sessions stay chronological. Separate native workers and
independent LEAN validation retain the existing ACL mutex. Ten-GiB host admission,
storage gates, publication hashing and broker/approval checks remain unchanged.

On verified retained M1/FR25 inputs, 120 monthly decisions (November 2016 through
October 2026) reproduce exactly: 43.406 s serial versus 10.142 s with six workers,
4.28x stage speedup. Including isolation: 48.431 to 14.066 s, 3.44x; peak parallel
commit 2.365 GiB. Independent account inventory measurement: 26,956 captures,
4.399 to 0.383 s with identical signatures. Single scans and reused metadata
replace repeated resolution/stat work; capture mutation/deletion still blocks
publication. These are component benchmarks, not a whole-refresh latency claim.

134 unique focused tests pass with one optional skip, including real restricted
Windows serial/parallel model equality using separate caches, target/fill/NAV
equality, actual overlap, failure/timeout cleanup and inherited isolation. An
initial new model fixture failed for insufficient warmup; extending synthetic
warmup resolved it without changing production rules. Changed-file Ruff and diff
checks pass. Whole research-directory Ruff finds pre-existing unused names in
broadtrend_blend.py and decision_review.py; left unrelated work intact.

Guarded operator/dispatcher restart at 23:02 Asia/Shanghai activated the code.
Dashboard returns HTTP 200; account lane completed at 23:02:58 without errors,
broker reconciliation matches. Policy revision 25 and full allocation revision 7
are unchanged. Live remains disabled. Current resource discovery reports all 16
CPUs and 13.42 GiB free host RAM. Strategy lane still waits in research ETF
acquisition; prices/NAV remain October 28/21 versus expected October 29. No claim
of a newly completed strategy publication. Next normal audited refresh uses the
new scheduler when acquisition finishes; missing FX/provider issues still need
their ordinary recovery path. No recurring agent task or automation was added.

Evidence: `var/maintenance/calculation-cpu-20261030-final/`,
`var/maintenance/calculation-cpu-account-inventory.json`,
`var/maintenance/calculation-cpu-activation/`, and calculation-cpu test XML files.
Recipe: `scripts/benchmark_calculation_parallelism.py`; resource/measurement docs
updated. Existing PostgreSQL-readiness changes and runtime broker evidence were
preserved.

## 2026-10-31 — Remove fixed native calculation memory limits

Operator rejects the application memory cap and asks about using virtual memory.
History confirms the 4 GiB Job quota and 10 GiB free-RAM admission gate were
explicitly retained during the October 18 native Windows migration; neither is
required for Windows isolation. Removed both defaults from native preparation,
model, accounting, reference and LEAN calculation paths. The existing automatic
Windows pagefile can now contribute to worker commit without a separate app
quota. No operating-system RAM/pagefile settings changed.

Available physical RAM and estimated per-child input copies now guide concurrency
without a fixed 4 GiB budget or 6 GiB reservation. Low free RAM reduces fanout to
one rather than rejecting the whole stage. Windows allocation failure and paging
latency remain possible. Raised the process-count allowance to accommodate all
16 CPUs' Windows venv redirector/interpreter pairs. Explicit memory limits remain
available for tests and deliberately bounded recovery; historical Docker and
DuckDB query limits remain separate. Retained AppContainer network denial,
credential exclusion, read-only inputs, kill-on-close cleanup, deadlines, shared
ACL serialization, independent native validation and atomic publication. Trading
guards, live-disabled defaults and storage retention are unchanged.

65 unique focused tests pass with no failures/skips. Real restricted workers
verify 16-child coexistence, deterministic models/targets/fills/NAV, cleanup,
explicit-cap enforcement and more than 4 GiB commit without a default quota.
The latter peaks at 4,382,453,760 aggregate committed bytes and exits successfully.
A separate native LEAN fixture passes independent Python parity; both engine
receipts contain null memory limits and no Job memory-limit flags. Changed-file
Ruff, diff and documentation checks pass. This establishes functionality and
removed limits, not a new whole-refresh performance measurement.

Guarded operator/dispatcher restart at 14:14:17 Asia/Shanghai activated the change.
Account lane completed at 14:15:29 without errors and broker reconciliation
matches. Policy revision 25 and full allocation revision 7 remain unchanged.
Served strategy prices/NAV reach October 30. Normal strategy refresh is active;
its compute panel still shows the previous process's failed source-change receipt
pending a new batch receipt. No fresh strategy-publication claim is made. The
next ordinary audited calculation will record the Windows-managed resource plan.
Evidence: `var/maintenance/native-memory-20261031/`, including test XML/summary,
the above-four-GiB receipt, independent engine receipts and activation/status
snapshots. Resource/runtime/performance documentation and kanban updated.

## 2026-10-31 — Reconcile research plan; complete cash-relative net retest

Operator asks to finish the research plan one item at a time and stop after each
item for discussion. Reconciled completed studies, historical screens that
withheld portfolio replay, later trend/BroadTrend work and open prerequisites in
docs/research-plan-review-2026-10-31.md. Native cutover and October30–31 resource
implementation supersede Docker-era pending text; whole-refresh measurement
remains separate. Read-only app snapshot reports seven monitored strategies and
price/NAV freshness through October30. No app controls were mutated.

Completed the next explicitly queued item: fixed cash-relative/removal-only
16-arm net retest, with original monthly/0.10/0.40/0.80 schedules. Original
October12 published 50-history pool reconstructs exactly, all52 candidates
accounted for, BWX/CPER holds retained. All5,698 adopted decisions reproduce;
only Decimal distance sum roundoff up to1e-24 is tolerated, with exact targets,
anchors, states and decisions. Frozen October31 protocol precedes all126 cases.
Shared USD whole adjusted-unit accounting charges actual traded costs at5/10/20bp
and zero/one extra-session delay; no old cost or IC veto. No online prices used.

Class-first/monthly selected on2021–2024. Later2025-01-02..2026-10-12 netreturn
56.36%,Sharpe1.474,DD12.36%,Calmar2.330; matched removal-only36.46%/1.176/12.01%/
1.603; frozen common-input FR25 55.80%/2.072/8.31%/3.436. Control guards3/6early,
6/6later,FR25guards0/6each. Benefit concentrates in2024–2026; family-adjusted
intervals include zero. Dynamic0.10 improves later but underperforms in training;
do not select it retrospectively. Current monitored USD results are separate
same-date context, with different input/model histories explicitly disclosed.

Weakest actual net contribution/opening portfolio NAV: EWH−2.46ppcalibration,
XLE−1.98pplater. Dated adjusted/raw prices, raw volume, states, real simulated
fills, adopted/held weights, no-protection disclosure and all FIFO trade outcomes
are prepared. Reporting initially used unrounded close marks; correcting it to
the shared engine's cent rounding reconciles every book to below$0.01 without
changing replay results. A new test verifies rounding and partial-lot fees.

35 focused tests pass; three independent native LEAN accounting cases match NAV
exactly. Repaired a validation-parent manifest path/hash mismatch and reran native
checks under native-v2; original attempts remain local evidence, not acceptance.
Source/input/result hashes, Ruff, document links and visual chart inspection pass.
Research report/evidence: research/cash-relative-net-20261031-v1/; compact working
arrays and native receipts: var/research/cash-relative-net-20261031-v1/.
No source-calculation, monitoring, promotion, funding, broker or live change.
Existing runtime/readiness edits preserved. Stop for discussion here; next queued
item is the six cost-excluded Alpha101 signals on the full supported pool.
## 2026-10-31 — Cash-relative disposition and next research item

Operator: retain cash-relative as research evidence and continue the next step.
Preserve the frozen report and acceptance artifacts. Start the six standalone
Alpha101 cost-excluded signals (24/26/46/49/53/54), full supported audited pool,
predeclared controls and timing, no absolute cost veto. Stop after this item for
discussion; P4.20 and later items are not started. No promotion, monitoring,
allocation or broker authority granted.

## 2026-10-31 — Six standalone Alpha101 net retests complete

Closed the next authorized item after retaining cash-relative as research evidence.
Pinned latest published batch e22f27a465e95f86cd40f7f9d24b63533a4a397eb0c02c8f40a696b0350d7731;
54 configured/admitted candidates,52 supported histories (51 risky plus BIL),
BWX/XOP identity holds. Common support starts2018-08-24, matching the existing
admitted CPER support origin; no unsupported observations filled or source fetched.
Adjusted OHLC and audited raw activity; historical membership/vintage limits remain.
Frozen protocol precedes signals and all222 net cases;6alphas ×4timings plus
matching momentum/unranked controls and FR25/cash/buy-hold,6cost-delay settings.

Monthly wins all six training-only policy selections. Alpha54/monthly globally
selected: calibration net33.37%,Sharpe0.679,DD19.33%; later2025-01-02..2026-10-30
net26.90%,CAGR13.97%,Sharpe1.569,DD7.54%. Matching momentum later63.82%/31.13%/
1.211/16.70%; current saved FR25 decisions repriced on study quotes55.26%/27.32%/
2.013/8.31%. Incumbent signal inputs/model warmup differ and are explicitly pinned.
Guards: momentum6/6early,0/6later; unranked0/6,1/6; FR25 0/6both. Training
unranked DD guard misses narrowly by0.07pp; later momentum return is much higher.
No robust matched-control advantage across eras; family-adjusted intervals include
zero. No after-the-fact signal, horizon, parameter or policy rescue. FR25 asset and
period dependence shown; no universal-gold-standard claim.

Weakest actual net contribution/opening NAV: EWY−3.116369ppcalibration and
XLC−1.700220pplater. All dated adjusted/raw-price, volume, theoretical/adopted/held
states, fills, no-protection and FIFO outcome artifacts prepared and charts inspected.
Full portfolio attribution and independent cash/share/FIFO books reconcile.
55 focused tests pass, one optional frozen historical-screen test skipped. Three
native Windows LEAN checks (selected, matched momentum, dynamic26/20bp/delay1)
match NAV exactly. Source/input/result hashes, Ruff and documentation checks pass.
Finite scripts and compact reports only; no app-owned recurring strategy change,
promotion, monitoring, allocation, broker or live authority. Other working-tree
runtime/readiness edits preserved. Evidence: research/alpha101-net-20261031-v1/;
working arrays/native receipts: var/research/alpha101-net-20261031-v1/.
Stop for operator discussion. Proposed retain-as-research-evidence disposition;
P4.20 governance and other research items not started.

## 2026-10-31 — Retire cumulative artifact quota and run guarded housekeeping

Operator rejects the fixed 40 GiB generated-artifact admission limit, reaffirming
compact findings/runner recipes and disposable reproducible bulk outputs. The
initial engineering budget was not a measured disk requirement: 38.201 GiB of
generated contents plus a 2 GiB allowance blocked calculations with about 604 GiB
of real drive space available. Replaced cumulative admission with the actual free
space check on the artifact drive, retaining a 2 GiB allowance for new work.
The 20 GiB threshold now only queues housekeeping; protected footprint does not
block research by itself. No deletion occurs inside the admission check.

Normal stopped-startup maintenance now includes explicitly closed studies as well
as superseded calculations/models. Retained protocols/findings and append-only
retirement receipts remain prerequisites. New/unclassified study protocol,
manifest, provenance and recipe files automatically protect referenced inputs;
retirement guard fingerprints include those files. This replaces the stale
three-study protection list. Recent cash-relative and Alpha101 research remains
protected. AGENTS.md records the operator decision and requires classifying
disposable outputs when closing future research, rather than permanently pinning
every completed experiment. Canonical audited histories, current/rollback,
promotion, approval, allocation and broker/reconciliation evidence are preserved.

33 focused tests passed; one Windows symlink-creation test skipped. Checks cover
500 GiB of research with adequate disk, actual low-disk rejection without deletion,
housekeeping requests, invalid policy values, new-study input pins, stale guard
rejection and existing retirement/dependency/tracked-runtime regressions. Changed
Python Ruff, diff and documentation checks pass. A real admission check accepted
the original 41,018,408,844-byte footprint before cleanup under the new policy.

Stopped writers and backup workers through the normal platform lifecycle; its
SQL/dependency checkpoints completed. Guarded startup maintenance verified every
target and recorded retirement of 40 calculations (20,042,167,097 unique content
bytes) and 84 model revisions (2,283,618,932 bytes), 20.793 GiB combined. No further
closed-study outputs were eligible. Generated contents fell to 18,692,622,815 bytes
(17.409 GiB). Deletion outcomes and immutable retirement receipts were independently
checked. Existing path/reparse, backup, lock, control and publication checks remain.
No full duplicate backup of intentionally disposable research outputs was required.

Normal application startup completed at 22:00 Asia/Shanghai; all seven monitored
reports and health return HTTP 200. Full control/allocation revision 7 and membership
revision 7 match before maintenance. Account lane completed at 22:00:23 without
storage errors. Requested a normal app-owned strategy refresh; its new 22:01:04
receipt records `admission_basis: free_disk_space`, `admitted: true`, schema 2 and
no cumulative quota, then progresses to USD replay without errors. Served prices/NAV
remain October 30 while work proceeds. This is not a new completed-publication
claim. Existing NAS operation.lock defers optional upload, and the pre-existing IB
client 131 timeout/circuit cooldown remains visible; neither protection was bypassed.
Evidence: `var/maintenance/artifact-policy-20261031/`, including original/new
admission receipts, test XML, before/after controls, cleanup verification and
activation, plus the referenced startup manifests and per-target retirement records.

## 2026-11-01 — Retain Alpha54; complete P4.20 evidence/decay governance

Operator retained Alpha54/the six-signal experiment as research evidence and
asked to move on. Recorded the concern that FR25/126-session momentum later gains
might be lucky, and that selecting the best later strategy reuses the evaluation
period. These are a hypothesis and a methodological constraint, not proof of luck
or a revised winner. Clarified unequal interval lengths: Alpha54 cumulative33.37%
early/26.90%later corresponds to CAGR7.49%/13.97%,Sharpe0.679/1.569. Lower later
cumulative return therefore does not establish performance degradation. Original
frozen net verdict and report/manifests are unchanged; no monitoring or promotion.

Completed P4.20 as versioned evidence governance. The old universal minimum
half-life/sub-period IC proposal conflicted with the operator's later policy;
replaced it with explicit decay/stability assessment and net portfolio evidence,
without a lifetime, IC/breakeven or annual-cost profitability veto. Exact policy,
dossier and artifact hashes, strict schema, chronological boundaries, declared
prior use, trial/label-overlap accounting, fixed/dynamic and full-pool requirements
are checked by a read-only CLI. Unknown/previously used evaluation cannot be
called untouched/prospective. Null lifetime requires an explicit status; no silent
infinity or healthy label. Policy/algorithm source references and primary-method
papers are linked in docs/research-evidence-governance-v1.md.

Separate inspectable evidence, net verdict and app/operator authority. Passing
this checklist does not certify scientific adequacy or grant monitoring,
promotion, funding or broker authority. Project playbooks require the assessment
for new signal/recipe reviews. Existing runtime lifecycle and execution controls
are unchanged; this is a governance workflow, not a new runtime interlock.
Worked Alpha54 dossier: retrospective/training-selected, net advantage not
established, lifetime unidentifiable from non-monotone means, dedicated curve
uncertainty/incremental annual-stability gap before any new monitored recipe.
No new numerical study or prospective calculation was started.

37 focused tests passed; one Windows symlink-creation test skipped. They cover
artifact corruption/missing roles/path escape, policy/dossier hashes, impossible
sample claims, chronology, malformed/null estimates, no cost/IC/lifetime veto,
no authority even for a complete promotion checklist, and retained operational
protections on closed studies. Alpha54 assessment v2 additionally binds the full
canonical dossier; the initial draft is retained, not the accepted assessment.
Ruff, documentation links and diff checks passed.

Cash-relative and Alpha101 now have dated closure records and compact working
protocol/summary prerequisites.13 generated folders are allowlisted for guarded
routine retirement (287.80MiB logical in the dry-run snapshot). Existing read-only
planner and verification passed against current dependency/control protections.
No deletion or app restart was performed; maintenance must revalidate at stopped
startup and emit its own retirement outcomes. Canonical, active, promotion and
broker/approval evidence remains protected. Full duplicate backups are not required
for these intentionally disposable outputs. Unrelated storage/runtime edits preserved.

Evidence: research/research-evidence-governance-20261101-v1/;
validation and retirement dry run: var/maintenance/research-evidence-20261101/.
Stop for discussion at P4.20. Next unblocked research is expanded-pool FR25 net
replay, followed by class/volatility construction net replay; P4.21 remains blocked.

## 2026-11-03 — Expanded FR25 net replay complete; Dwork paper retained

Session began November2 and crossed local midnight. Operator requested Dwork et al.
in the reference folder and authorized the next item after P4.20. Downloaded
Generalization in Adaptive Data Analysis and Holdout Reuse, arXiv1506.02629v2,
29 pages, SHA256 dcfbb9aa401c62949123be2d74787c4f9cca48597f18860760ef1580ddb4bc71.
Source version September25,2015; title page September28. PDF title/authors/version
and rendered first page verified. Supplemental README and separate provenance
record retained; no claim of a full proof review or formal reusable-holdout implementation.

Froze expanded-fr25-net-20261102-v1 before outcomes, including audited publication
hashes, full52 supported histories from54 candidates, BWX/XOP holds, common
2018-08-24 warmup and unchanged FR25 model parameters. Original14 and expanded
models are refitted separately on that common history; financial readiness starts
October1,2021 in both, with M1 fallback earlier. Daily target calculation composes
existing app services; no recurring agent calculations or operational publication.
Expanded M1 changes only the financial selector, retaining sizing and final cap.
Four timing policies, six cost/delay settings, simple momentum/unranked and
cash/BIL/URTH/pool buyhold controls yield144 cases. No cost or IC exclusion.

Monthly wins expanded FR25 training2021–2024. Expanded/original14/matched M1
training return26.49/29.56/18.17%, Sharpe0.462/0.701/0.359,
DD18.30/7.38/17.86%; later2025–Oct30,2026 return81.59/54.93/65.71%,
Sharpe1.726/2.003/1.406, DD15.18/8.31/13.37%. Original14 guards pass0/6
each era; M1 6/6 early and2/6 later. Family-adjusted intervals all span zero.
Later return does not rescue the earlier result. Both eras remain reused
retrospective evidence; no winner selected on later results, no proof of luck.

Weakest risky net contribution/opening NAV: EWC−5.056pp early, XLK−5.607pp later.
Dated adjusted/raw price and raw-volume charts, eligibility/fallback/held states,
fills, allocation protections and complete FIFO outcomes prepared. Expanded later
gains concentrate in SOXX/USO/SLV/EWY; original14 in EWY/GLD. All attribution is
retained. Fixed-bp results do not establish capacity:77 selected-book orders exceed
0.5% of prior median raw-dollar volume, maximum6.614%. No measured impact model.

63 focused tests passed; nine monthly finite-worker versus full-history shared
policy cases exact. Three independent Windows-native LEAN accounting cases
(selected, original14, dynamic20bp/delay1 stress) have zero NAV difference.
Independent share/cash and FIFO books reconcile within1e-9 USD. P4.20 dossier
is research_evidence_reviewable, net advantage not_established; all authority false.
Report/diagnostics/protocol/runner and acceptance retained. Generated model caches,
paths, targets and native bundles classified as disposable after the current
discussion; guarded housekeeping allowlisting is queued then. No deletion or full
backup, broker/order/control change, monitoring or promotion performed.

Evidence: research/expanded-fr25-net-20261102-v1/; tests and report-generation log:
var/maintenance/expanded-fr25-net-20261102/. Stop after this completed item for
operator discussion. Next is class/volatility construction net replay; P4.21 remains
blocked. Operator observations must become future hypotheses, not retrospective tuning.

## 2026-11-03 — FR25 discussion on cohort fit and correlated selections

The operator raised two hypotheses for the expanded portfolio's lower Sharpe:
the recipe may depend on the original 14 ETFs, and related candidates may occupy
several selection slots. Examined the existing monthly 5 bp books and pinned
adjusted price histories. Both hypotheses remain open for prospective testing.

In 2021–2024 the four-qualifier defensive rule fired at 8 of 48 original monthly
decisions and 1 of 48 expanded decisions. Average risky exposure rose from 81.7%
to 90.4%. In the later period both held about 98% risky exposure. On matched
dates, 63-session average risky-pool pair correlations were 0.317 original and
0.318 expanded. Held-pair correlations were 0.336 and 0.373, and weighted mean
individual ETF volatilities were 18.1% and 25.0% annualized. From February 18 to
April 8, 2025, expanded FR25 lost 15.18% and original14 lost 6.77% on the same
dates. DBC, XLE and USO accounted for 6.95 points of expanded drawdown. This is
retrospective accounting and does not separate the effects of pool-relative
ranks, model refits and allocation rules. The next research item awaits discussion.
[Diagnostic methods and figures](research/expanded-fr25-cohort-discussion-20261103.json).

## 2026-11-03 — Proportional FR25 fallback and IS-only width/breadth search

The operator asked to scale defensive breadth with pool size and optimize M
(maximum selected ETFs) and N (minimum qualifiers) on IS. The finite study
uses the same audited price batch, constituents, parent model fits and FR25
overlays. Qualifiers are counted before top-M selection. The supported-pool
fraction 4/14 implies ceil(52 × 4/14) = 15. A second rule uses the day's
admitted count before momentum. Membership/availability limitations carry forward.

On monthly decisions the 6/15 rule matched original14's 8/48 training defensive
months, six of them on the same dates. Fixed 6/4 triggered once. Raising N to
15 reduced IS return from 26.49% to 17.16% and Sharpe from 0.462 to 0.347 while
increasing drawdown from 18.30% to 21.03%. In May 2022 and November 2023 it
missed more upside than it saved in several other months. In the later period
6/4 and 6/15 made identical decisions on all 22 monthly dates and both returned
about 81.6% at Sharpe 1.726 and drawdown 15.18%.

All 2,704 M,N pairs competed on 2021–2024 monthly 5 bp net Sharpe. The 1,351
distinct training paths were scored on a price calendar ending December 31,
2024. The grid and winning parameters were sealed before the later replay.
42/33 won at 0.876 Sharpe, 13.45% cumulative return, 3.22% CAGR and 3.26% DD.
It missed the primary return guard against legacy. All four expanding training
prefixes chose N=33, with widths 14, 14, 12 and 42. Only four training dates
had more than 42 qualifiers when the gate passed. Width 43 at N=33 scored 0.874.

The locked pair returned 9.46% later with 5.09% CAGR, Sharpe 1.271 and DD 5.08%.
It spent 8/22 later months defensive and averaged 36.0% risky ETFs, 26.1% BIL,
37.9% cash. Holding N=33 and reducing width to six yielded 73.71% later at
1.778 Sharpe and 11.50% DD. This is a predeclared ablation. The later window
is previously inspected historical evidence. Conditional bootstrap intervals
span zero. Exact M,N superiority and prospective transfer remain unestablished.

48 follow-up scenarios cover both ablations, an admitted-denominator check,
monthly/dynamic timing and six frictions. The weakest net contributions were
MBB (−0.325 pp IS) and TLT (−0.217 pp later). Inspection charts, dated states,
fills and FIFO outcomes are retained. 58 tests passed. All 48 IS legacy monthly
targets match, all six full legacy NAV paths match, and three native LEAN cases
have zero NAV difference. P4.20 assessment is reviewable with all authority
false. Disposition awaits discussion. The retained report lists scratch outputs
for guarded retirement after closure and shares its parent inputs.
[Study, training surface and evidence](research/fr25-breadth-20261103-v1/index.html).
Class/volatility construction remains queued.

## 2026-11-03 — ETF winner dependence and stability discussion

Operator raised the hypothesis that 6/4 returns since the AI boom may be
exceptional and asked for strategies with closer IS and later Sharpe and return.
Froze a full-pool target combination experiment using the identical audited
price/volume arrays and frozen FR25, standalone Alpha54 and unranked inverse
volatility targets. Thirty choices span 15 allocations and two adoption rules.
Ranking uses weaker-half CAGR and Sharpe plus both half-to-half gaps inside
2021–2024. The IS return floor was 5.57%, with drawdown, high friction and
winner-removal checks. Eight qualified. Monthly standalone Alpha54 was sealed
before the later combination replay. Its earlier results were already known.

Original and expanded 6/4 later top-three net gain shares were 59.2% and 52.5%.
Replacing their champion positions with cash gave 10.63% and 18.81% later CAGR.
Narrow SOXX/XLK and broader regional ETF exclusions are sensitivity tests.
They do not reconstruct a market without AI. The future frequency of the
observed regime remains an open question. Alpha54's IS/later CAGR of
7.49%/13.97% and Sharpe of 0.679/1.569 gave smaller gaps than either 6/4
reference. Its top-three cash replays gave 5.00%/7.24% CAGR and 0.504/0.974
Sharpe. Relative gap uncertainty spans zero and later guarded superiority
was not established. The prior 42/33 book had smaller gaps but fell below
the declared IS return floor. A fresh forward comparison remains outstanding.

Primary selected path matched the entire archived Alpha54 NAV/fee/turnover/
exposure/contribution file by SHA-256. Verified its weakest EWY and XLC charts,
daily state and trades against the retained manifest. Both 6/4 primary NAV paths
matched the parent. 59 focused tests passed and three native LEAN validations
matched exactly. Evidence review is ready for discussion. Compact recipes and
results remain retained, with generated replay/native outputs classified for
guarded retirement after discussion. No operational authority was granted.
[Report and receipts](research/etf-stability-20261103-v1/index.html).

## 2026-11-03 — Research guidelines retained and class/volatility replay completed

Operator closed the winner-dependence discussion and asked to retain its lessons
and move on. Added portfolio stability guidance to project memory and the
continuous research playbook. Freeze selection, compare CAGR/Sharpe by era,
declare study-specific return floors, inspect cash/BIL and actual holdings risk,
replay top-one/top-three winner withholding and distinguish ETF dependence from
a causal theme claim. No permanent 5.57% threshold or universal strategy winner.

Completed the remaining cost-policy replay. Verified both published batches
and the archived screen receipts. Evaluated 5,800 original daily vectors and
4,485 adopted decisions using their original 50-fund quotes through October 12.
Separately evaluated all four constructions and four timings on the 52 supported
histories through October 30. CPER remains in base metals, USO has a commodity
energy class with DBC overlap, and BWX/XOP identity holds remain. Both branches
ran six cost/delay cases, 192 net outcomes total. The training-only seal chose
pooled_risk-monthly from two qualifying challengers. No later re-ranking.

Current IS CAGR 6.16%, Sharpe 0.790, DD 7.08%. Later CAGR 2.73%, Sharpe 3.684,
DD 0.57%. Later average risky/BIL/cash exposure 12.96/45.03/42.01%.
BIL buyhold later CAGR was 3.94%. Matched pooled-raw Sharpe/return/DD guards
passed 6/6 training and 0/6 later. Top-three risky winner removal left 3.38%
IS and 2.02% later CAGR. Original-batch selected-recipe IS/later CAGR 5.34/2.85%.
The recipe produced defensive exposure but did not establish superior growth.
Weakest selected-book contributions XLB −1.907pp IS and LEMB −0.118pp later.
Both dated charts, states and fills were inspected. 68 focused tests passed.
Three native LEAN accounting cases had zero NAV difference. Evidence dossier
is reviewable, advantage not established, and all authority remains false.
Retain compact findings, recipes and receipts, with generated schedules/paths/
native bundles classified for guarded retirement following discussion.
[Guidelines](docs/research-stability-guidelines.md) ·
[Study](research/class-vol-net-20261103-v1/index.html).
Stop here. The withheld net-replay queue is complete. P4.21 remains data-blocked.

## 2026-11-04 — P4.21 coverage assessed; historical replay remains blocked

The operator finished the class/volatility discussion and asked to continue.
Pinned the committed native price catalog through November 3, both historical
holdings source families, all three issuer catalogs and the existing full-pool
taxonomy. Verified all 265 native historical snapshot publications, their
row counts, raw-source identities and hashed archived exclusions. The 170 IVV
and 95 ITOT snapshots contain 384,625 published rows with null historical
availability. The former 45/60-day assumptions remain separate from actual
availability. The IVV-tagged price catalog has 70 audited-with-limitations,
680 review and 134 unavailable symbols. The ITOT-role counts are 1,006, 3,460
and 691. These overlapping cohorts must not be added.

Before enforcing permanent identity or lookbacks, maximum matched equity value
under the existing mappings is 6.36% IVV and 9.54% ITOT, with excluded names
and market value retained. Neither dataset meets the legacy diagnostic reference
of 95% value and 70% names. IVV and ITOT are proxies outside the frozen pool.
The native issuer reader checked the actual prior-close information boundary
over 70 decisions and all 29 equity ETFs: zero qualified direct fund-months.
XLE/XLB first captures followed the last historical monthly decision; XOP is
held on identity. A separate November 2 check fails the existing holdings-weight
reconciliation gate for all three. No guard was changed.

Verified a public XLE N-PORT filing for December 31, 2024 accepted February 27,
2025. The rendered filing supplies a series/class identity, holdings identifiers
and derivatives. Direct raw retrieval returned HTTP 403; no SEC file was admitted
or used in a strategy. The next bounded item is a one-quarter actual-fund filings,
amendments/dissemination and effective-dated security-identity pilot before any
multiyear backfill. The coverage prerequisite is complete, while the historical
alpha replay has no admissible population yet. No strategy returns or operational
state changes. 23 focused tests passed. [Assessment and evidence](research/p421-coverage-20261104-v1/results.md).
Stop after this item for discussion.
## 2026-11-06 — Local startup restored; PostgreSQL service control and PID-reuse guards

Startup failed repeatedly with `Stop local services first: market_data_recorder
PID is running`, and the stop script then tried to stop `postgres (8052)`
(access denied). Diagnosis: PostgreSQL was healthy. `var/run/market_data_recorder.pid`
still held PID 8052 from the previous session, but the recorder had exited and
Windows had reused that PID for a PostgreSQL backend. Liveness-only checks made
`sync_databases.py prepare` refuse and made the recorder stop script act on the
foreign process.

Added `scripts/postgres_service.ps1`: startup now starts a stopped configured
PostgreSQL Windows service, requests administrator permission once through the
standard UAC prompt when the shell is not elevated, and restarts the service once
when the authenticated read probe fails, re-probing within a bounded timeout
before it stays blocked. `-SkipPostgresServiceControl`, `-NoElevation`,
`-NoPostgresRestart` and `-PostgresServiceName` (or `ST_POSTGRES_SERVICE_NAME`)
bound the behavior; the watchdog's required PostgreSQL check uses the same helper.

Added `scripts/service_process.ps1` and `_pid_matches_platform_python` in
`services/health.py`: recorder start/stop, watchdog, `sync_databases.py`
prepare/release/guard/worker/stop-worker and local recovery verify that a live PID
is really the expected Python service. A proven-recycled PID is ignored and its
stale PID file removed without stopping the other process; unverifiable identity
stays conservative. The recorder stop script also verifies the capture child and
refuses to stop an unverified PID. Startup now resumes recorder recovery after a
normal start, and the watchdog no longer aborts on the retired Docker CLI and
treats Docker/ClickHouse as optional for the parquet backend.

Verified end-to-end: normal `start_local_platform.ps1` completed (exit 0) with
PostgreSQL service running and reads ready, database prepare `local_only`
(optional NAS operation.lock still present), IB paper API and operator health
HTTP 200, dispatcher/recorder/recovery running, and watchdog reporting
`postgres_transactional ok (service postgresql-x64-18: Running)`. 71 focused tests
pass (8 skipped); Ruff, PowerShell parse and documentation checks pass. The
watchdog still correctly reports the genuine pending strategy refresh and stale
reconciliation state. No trading, approval, promotion or live-authority change.


## 2026-11-24 — QIS formal-contract source archive (started)

User-authorized QIS data reuse and storage, implemented by code in
`D:/projects/qis_research/scripts/archive_qis_native.py`. Inspected the governed
asset registry and native catalog first. Existing audited USO batch was exported
with manifest, fragment and payload hashes; no Chinese formal-contract or named
CBA bond-index publication was found in the inspected catalog.

Append-only source namespace `qis-source-archive/ares-formal-contracts-v3` uses
the existing native PostgreSQL/Parquet publication protocol; no schema migration,
governed-price promotion, strategy registration, tracking or execution change.
Original vendor quote fields remain separate from CFFEX patch1, official-priority
patch2 and INE supplementary rows. Settlement is not adjusted close. Historical
publication timestamps remain unknown. The raw archive preserves source bytes
and metadata. Default CLI stages locally and publication pins the exact content
version; duplicate keys and changed inputs fail closed.

QIS plan/receipt: `D:/projects/qis_research/output/data_audit/qis_native_archive/`.
QIS inventory/report: `D:/projects/qis_research/research/SYSTEMATIC_DATA_REUSE.md`.


## 2026-11-24 — QIS formal-contract source archive (completed)

User-authorized QIS data reuse and storage, implemented by code in
`D:/projects/qis_research/scripts/archive_qis_native.py`. Inspected the governed
asset registry and native catalog first. Existing audited USO batch was exported
with manifest, fragment and payload hashes; no Chinese formal-contract or named
CBA bond-index publication was found in the inspected catalog.

Append-only source namespace `qis-source-archive/ares-formal-contracts-v3` uses
the existing native PostgreSQL/Parquet publication protocol; no schema migration,
governed-price promotion, strategy registration, tracking or execution change.
Original vendor quote fields remain separate from CFFEX patch1, official-priority
patch2 and INE supplementary rows. Settlement is not adjusted close. Historical
publication timestamps remain unknown. The raw archive preserves source bytes
and metadata. Default CLI stages locally and publication pins the exact content
version; duplicate keys and changed inputs fail closed.

QIS plan/receipt: `D:/projects/qis_research/output/data_audit/qis_native_archive/`.
QIS inventory/report: `D:/projects/qis_research/research/SYSTEMATIC_DATA_REUSE.md`.


## 2026-11-24 — QIS macro-wind source archive (started)

User-authorized independent QIS macro and Wind source archival using existing
NativeAnalyticsStore publication, with code only in the QIS repository.
Raw namespaces `qis-macro-source-archive/china-macro-v1` and
`qis-user-export-archive/wind-v1` remain outside governed prices and strategies.
Macro: 1,950 source files / 54,600 records, including official ChinaBond
monthly HTML/XLSX, original vendor CSVs, NBS/PBOC archive responses and a
separate curated-release family. Wind: 17 files / 27,135 records, including
five original user-supplied workbooks. No schema migration or existing price,
strategy, tracking, allocation, or execution state changes.

Raw availability is null. Curated article timestamps do not establish original
release vintage. Wind import computed fields are labelled; original export bytes
remain separate. Staging pins file hashes and logical records; existing raw
archives cannot be overwritten. Full-row post-publication readback is required.

Plans and receipts: `D:/projects/qis_research/output/data_audit/qis_macro_archive/`
and `D:/projects/qis_research/output/data_audit/qis_wind_archive/`.
Documentation: `D:/projects/qis_research/research/SYSTEMATIC_DATA_REUSE.md` and
`D:/projects/qis_research/research/CHINABOND_CURVE_DATA.md`.


## 2026-11-24 — QIS macro-wind source archive (completed)

User-authorized independent QIS macro and Wind source archival using existing
NativeAnalyticsStore publication, with code only in the QIS repository.
Raw namespaces `qis-macro-source-archive/china-macro-v1` and
`qis-user-export-archive/wind-v1` remain outside governed prices and strategies.
Macro: 1,950 source files / 54,600 records, including official ChinaBond
monthly HTML/XLSX, original vendor CSVs, NBS/PBOC archive responses and a
separate curated-release family. Wind: 17 files / 27,135 records, including
five original user-supplied workbooks. No schema migration or existing price,
strategy, tracking, allocation, or execution state changes.

Raw availability is null. Curated article timestamps do not establish original
release vintage. Wind import computed fields are labelled; original export bytes
remain separate. Staging pins file hashes and logical records; existing raw
archives cannot be overwritten. Full-row post-publication readback is required.

Plans and receipts: `D:/projects/qis_research/output/data_audit/qis_macro_archive/`
and `D:/projects/qis_research/output/data_audit/qis_wind_archive/`.
Documentation: `D:/projects/qis_research/research/SYSTEMATIC_DATA_REUSE.md` and
`D:/projects/qis_research/research/CHINABOND_CURVE_DATA.md`.

## 2026-12-01 — Explicit strategy calculation and service progress

Implemented the requested backup-style progress view on Strategies and System.
Application status now supplies detached research/account/archive step queues,
active work, elapsed/update times and refresh requests. Tracked calculations
publish atomic attempt and replay-group telemetry from preflight through final
publication, including named family members/dependencies, model/signal/native
validation/report activity, unchanged/reused results and explicit backup-lock
waits/errors. A dedicated ownership lock protects concurrent telemetry writers.
Old or interrupted receipts cannot masquerade as current work; damaged telemetry
cannot break health/watchdog status. Service-health summaries and saved-report
banners share the same progress semantics. No numerical recipe, pin, portfolio,
monitoring membership, approval, reconciliation or paper/live guard was changed.

Read docs/strategy-dependencies.md; ran contracts-only and read-only current
impact inspection (var/strategy-progress-dependency-impact.json). All 15 strategy
and 22 asset contracts validate. Focused progress, analytics, backup, resource,
FX/publication and native regressions pass, including Windows AppContainer tests
outside the restrictive sandbox. Ruff, diff whitespace and documentation checks
pass. Broader existing checks expose two unrelated stale fixtures: navigation
omits Strategy assets and handover uses object() without list_proposals. Composed
page JavaScript and polling/render/security checks pass; browser visual inspection
could not access the local preview. No live calculation or broker action was
initiated for testing.

Deployment requires restarting the operator service (loaded calculation hashes
must match). Asked the operator before restart because this checkout also has
pre-existing calculation edits; decision is pending. Current running service
still exposes the earlier status schema and was in research-etf-recorder. See
docs/strategy-calculation-progress.md for counts, failure and restart semantics.

## 2026-12-01 — Progress update deployed; old calculation process restarted

Operator reported the expected `Calculation source changed; restart the
application before calculating the new version` guard. Verified PID 41496 was
this checkout's operator and the database startup guard passed, then used the
normal stop/start scripts. Operator PID 44940 and dispatcher PID 26032 started
successfully at 07:22 Asia/Shanghai; PostgreSQL/Parquet/NATS configuration retained.
No source files were modified after the new process started. The IB readiness
probe passed; no order or allocation action was requested.

Verified /strategies and /platform HTTP 200 with the new calculation progress
panel and script. Inspected the live Strategies page and screenshot in Edge:
step badges, elapsed time, count bar, prior receipt and freshness are visible.
The independent status request reports research/watchdog running and no active
calculation error. Queue advanced from audited publication through ETF source
refresh to listed daily prices (2/11 completed). Tracked calculation is queued;
the old complete receipt is correctly current=false. Prices and NAV through
November 20 remain stale against November 30 until updated results publish.
Restart success does not claim a new full calculation or publication has finished.
Compact receipt: var/strategy-progress-deployment-20261201.json; startup log:
var/log/strategy-progress-restart-20261201.log.

## 2026-12-01 — Rebalance non-execution diagnosis (read-only)

At 22:08–22:10 Asia/Shanghai the operator asked why the portfolio had not
rebalanced. Live management status confirms the November 30 monthly decision
and December 1 trade date. Application staging has been attempted repeatedly,
but no November 30 proposal is stored. Recent failures first identify expired
execution-contract evidence, then unresolved/stale IB reconciliation. The
14-contract registry was captured October 13 and expired November 12 at 23:30
Asia/Shanghai. IB execution reads reported broken Gateway/server connectivity
and timed out; three consecutive failures opened the automatic 30-minute
cooldown until December 1 22:20. Last matched reconciliation was 21:01:35,
older than the enforced 180-second routing limit.

The restarted strategy service has caught up: live analytics reports all 11
refresh steps complete and strategies current through November 30, without
calculation errors. Automatic paper approval remains enabled; this is not a
manual-approval wait. Configured initial monthly TWAP window is December 1
22:30–23:00 Shanghai, still ahead at inspection. Window timing alone does not
explain the missing proposal; the staging blockers above do. Last displayed
holdings/October 30 adopted targets have max absolute drift about 1.02 percentage
points, below the 2-point housekeeping trigger, but that table is explicitly
stale and does not establish current alignment or the new monthly target.

Next prerequisites: restore successful IB execution/account reads and fresh
matched reconciliation; refresh the expired reviewed paper what-if contract
evidence, then allow the normal guarded staging/preflight path to retry. An old
October drift-renewal policy message also retains a model/input mismatch; its
continued applicability must be rechecked after current readiness succeeds.
No broker calls, proposal writes, policy changes or orders were initiated by this
diagnostic; existing background automation continues under its current policy.

## 2026-12-01 — Paper execution evidence renewed; Gateway login investigation

Operator relogged into Gateway and explicitly requested repair of the rebalance
blocker. The fresh paper API probe succeeded at 22:16:39 Asia/Shanghai with the
expected paper account and healthy farms. Renewed the existing 14 admitted ETF
contracts using fresh IB identity qualification and hardcoded paper what-if
permission previews: all 14 returned PreSubmitted without permission errors.
Preserved account, conIds, instrument/fund/issuer/price evidence, calendar, lot
size and admission state. Published a new immutable registry only after existing
validators passed; no evidence lifetime was overridden. New version
ea69706193f32a162997826ae02bfcbe329acd786c9df21481ae51b00ec80738 expires
December 31 at 22:18 Shanghai. No executable test orders were submitted.
Local recipe and receipts: var/maintenance/ib-readiness-20261201/.

Fresh reconciliation at 22:18:54 matched all six paper positions with no breaks,
unmatched fills or execution issues; normal scheduled reconciliation continued
to match at 22:19 and 22:20. The connection circuit cleared through the existing
recovery path. Existing automatic paper approval and allocation policy remain
unchanged. Permission-preview and registry tests passed (7 tests). No runtime
source changed during this repair, so the loaded calculation hashes remain
valid. Live analytics at 22:21 confirmed 11/11 refresh steps and 3/3 replay groups
complete, current retained publication, and an empty active error list.

Operator confirmed the same username is used for Gateway (Paper selected) and
the live mobile app. IB documents that another login with the same username can
interrupt Gateway's session and automatic restart continuity. This is a likely
contributor, not proof that the phone caused today's rejected password. Readable
launcher logs show successful automatic session restoration at 08:00:10, a
failed-login cooldown at 22:08:59 (2m41s), then a full relaunch at 22:13:42 and
successful password authentication at 22:13:54. Both restart and cooldown expiry
preceded success; the logs do not isolate which mattered. Detailed session logs
are encrypted and no readable entry establishes the initiating logout cause.
No Gateway settings or credentials were changed. See docs/ib-gateway-operation.md
for official session guidance and account-specific separate-paper-login advice.

The next normal attempt staged November 30 rebalance proposal f56c2cd18d1c with
six orders at 22:22:40 Shanghai and completed EOD. This verifies that the current
strategy-definition, model and audited-input guards passed; the October drift
policy warning was historical. At 22:26 the stored proposal is pending with zero
broker order records and the enabled automatic policy explicitly waits for the
22:30 Shanghai TWAP start. Read-only inspection traced the generic working/uncertain
alignment banner to a scan of all historical paper order records, including ten
May 2026 partially-filled states. It is not evidence of submission or failure of
this new proposal, whose broker record set is empty. Preserve those records and
follow up the stale-state handling through reconciliation rather than clearing
them to suppress the banner. No manual approval or submission was performed.
Documentation links and diff whitespace checks pass.

Source review confirms that historical-state warning belongs to residual
alignment recovery. The monthly automatic-approval path runs independently and
filters ordinary old working statuses against the current ledger baseline;
uncertain actions/synchronization issues still block. Its current message remains
the scheduled-start wait. Published FR25 November 30 targets exactly match the
new proposal (all risky weights zero, cash one), with a ready financial input and
matching current calculation revisions; this is the declared defensive-cash
fallback, not a missing-target substitution.

## 2026-12-01 — QIS macro paper and all-weather ETF feasibility review

Operator proposed a growth/inflation regime strategy: learn asset sensitivities
and conditional performance, estimate current/next regimes, select appropriate
ETFs, apply cross-sectional momentum, then allocate by risk parity. This is a
research hypothesis; no strategy implementation, performance run or promotion
was requested or performed in this review.

Reviewed QIS Research's CI_Macro_Strategy_Academic_20261125.pdf, its source and
rendered relevant pages. Its regular budget reconstruction is portfolio
allocation, not fiscal-budget reconstruction: every 21 input rows it selects
the eligible pool and solves covariance-aware equal risk contribution using
63 prior returns. Daily volatility scaling and momentum exits/re-entry are
separate. Its China PMI/new-orders/TSF rule activated only six regular
allocations (one in 2019, five in 2020); the paper does not establish macro
incremental alpha or transferable ETF performance. Original first-vintage,
same-close execution, zero financing and index/futures input limitations remain.

Read-only asset-pool searches found reusable adjusted prices, economic and
financial context, technical/momentum and realized-volatility providers. Existing
risk-parity sizing is inverse volatility; covariance ERC, macro state/transition
probabilities and conditional ETF exposure estimates need separately versioned
contracts. The documented pool is 52 histories (51 risky plus BIL), subject to
fresh dated eligibility and coverage checks. US economic archives primarily
support historical monthly decisions; daily release transitions require exact
vintage coverage, and China QIS source retention alone is not signal admission.

Recommended next research design, not yet an approved frozen protocol: preserve
a strategic diversified allocation, compare it with within-sleeve momentum and
then a bounded probabilistic macro tilt. Define inflation level versus direction
and growth weakness versus recession separately. Estimate sensitivities and
conditional outcomes on chronological training only, shrink sparse-regime
estimates, and keep state diagnosis separate from forward forecasting. Compare
fixed monthly with predeclared dynamic target-change rebuilding including cash;
use audited pinned inputs, next-session execution, cost/delay stress, return and
drawdown guards, winner dependence and weakest-risky-ETF charts. Prior inspected
history remains retrospective. No existing recipe or execution authority changed.

## 2026-12-02 — Authorized autonomous SOTA budget study completed; macro study next

Operator approved the proposed research plan, with current-SOTA regular budget
reconstruction and virtual-versus-actual holdings first, then macro all-weather.
They explicitly added the paper's section5.2 daily momentum exits/restoration.
Routine implementation/research is authorized without repeated discussion;
promotion, allocation and execution remain separate authorities.

Pinned transactional FR25 original14 revision7 and its complete November30 app
publication. The existing SOTA already reconstructs monthly; a shadow ledger alone
cannot change returns. Froze 40cells combining final parent/capped covariance
ERC sizing, monthly/fixed21/two cash-inclusive target-change schedules and
scheduled/latching/restoring holdings with Treasury-exempt or uniform momentum20.
No new candidate passed2018-20 training guards. All240 later cost/delay cases
were completed without selecting an evaluation winner. App baseline906fills,
2743NAV/cash rows match exactly; four native Windows LEAN accounting cases pass.

2021-Nov2026 primary net CAGR/Sharpe/maxDD: original12.01%/1.089/11.00%; capped
monthly ERC11.39%/1.067/10.28%; paper-style restoration6.59%/0.827/8.01%; matched
exits held in cash until rebuild6.48%/0.946/7.31%. Reentry annual turnover24.07
versus7.88 original; lower drawdown is accompanied by substantially lower returns.
No overlay adoption is supported. Report, annual weakest charts, all controls,
conditional uncertainty and winner stresses are under research/sota-budget-20261201-v1/.
Generic evidence review retains a broader-pool scope flag because this experiment
deliberately covers the operator-requested current14. No full-pool transfer claim.

Windows raised transient OSError22 while updating the grid summary after237
receipts. The valid summary remained readable; resuming the identical sealed
runner completed the remaining3 receipts. No protocol/source/threshold changed.
New code stays in isolated research scripts; the running app's broad calculation
source hash is unchanged. Existing unrelated working-tree changes are preserved.

The next study's inputs are independently verified: full52 histories with dated
admission and132monthly macro records. Existing13-row CPI context is unavailable
through2026 because October2025 is null. A separately versioned seven-month
inflation-acceleration contract preserves that null and abstains January-June2026;
it does not repair or reinterpret the existing provider. New causal state and
logistic forecast assets and seven-group portfolio construction are being prepared
under docs/macro-weather-research-20261202.md. Historical daily macro events are
not supported; daily portfolio candidates will explicitly carry scheduled monthly
forecasts. No strategies, approvals, broker state or source publication changed.

## 2026-12-02 — Macro all-weather first round completed; both studies retained as research

Followed the approved sequence through completion. Froze the macro protocol at
2026-12-01T16:26:05Z (December2 locally), after the phase1 training-selected SOTA
fallback. Used the separately pinned full52 supported histories and132 original
monthly macro observations. New isolated providers define causal relative-growth
and inflation-acceleration states, expanding next-sign logistic forecasts,
completed-month conditional excess returns with shrinkage, descriptive ridge
sensitivities and seven-group covariance risk allocation. Existing runtime,
asset/strategy registrations and shared executable fingerprints remain unchanged.

Twenty-seven calibration cases selected monthly timing for all three arms;
all54 evaluation cost/delay cases completed without later selection changes.
2023-Nov2026 primary CAGR/Sharpe/DD: strategic5.61%/1.142/4.76%; momentum
4.11%/0.937/3.84%; macro3.70%/0.847/3.84%. BIL4.53%; matched SOTA14.19% CAGR,
1.241Sharpe and11.00%DD. Macro loses CAGR0.33-0.42pp and Sharpe0.074-0.093
against momentum across all six aggregate cost/delay cases and both eras.
Momentum also loses versus strategic in those evaluations despite improving
2020-22 calibration; dynamic timing loses versus monthly for all three arms.
No incremental portfolio advantage established, no new execution authority.

The state model has lower evaluation Brier(0.482) than persistence(0.919) and
training frequency(0.755), on only37 matched matured labels. Calibration and
2026 favor persistence; only four2026 labels qualify. Portfolio macro tilts begin
October2021 after24 completed return labels. Forecasts abstain November2025-
July2026: first stale growth inputs, then missing October2025 CPI and its rolling
delta. No gaps were filled or ready earlier vintages silently reused. Historical
archive dates are not actual capture; only November2/December1 decisions use
first-seen policy. Current cohort membership, few regime episodes, overlapping
groups, US macro applied to foreign assets and effect-size-insensitive rank tilts
limit interpretation. These findings support diagnosis, not portfolio alpha.

Four native Windows LEAN cases passed exact application fills/fees/holdings and
all1,737 NAV/cash rows: strategic3,413fills, momentum1,034, macro1,036 and stressed
macro1,036. Initial AppContainer creation failed with80070057 inside the outer
sandbox; preserved failure and retried the unchanged bundle with authorized
escalation, retaining native isolation. This validates accounting, not independent
signal generation. Focused causal/portfolio/accounting tests and independent
state/forecast/response/target/result hashes and cutoffs passed. Report charts,
weakest inspections and linked artifacts verified. Weakest macro sleeve is TLT
(-23.46% invested proxy; -1.21NAVpp); yearly SLV/TLT/USO/PPLT.

Reports and compact recipes/findings remain in research/sota-budget-20261201-v1/
and research/macro-weather-20261202-v1/. Current dependency preflight has no
issues. Closure records classify generated grids, duplicate input arrays and
native bundles for guarded retirement after review; no data was deleted. The
running package's hard-coded retention registry is unchanged; process these
explicit closure classifications during normal stopped-startup maintenance with
fresh dependency/operational checks. Canonical audited histories, WRDS archives,
monitored/paper/promotion evidence and the current SOTA publication stay protected.
Further parameter changes require a new declared research round; do not silently
retune on these inspected outcomes. Operator chart observations become explicit
hypotheses for that next round.

## 2026-12-02 — Operator macro follow-up: quarterly cadence, shocks and duration

Operator asked whether prediction accuracy or monthly turnover explains the
negative result; proposed quarterly all-weather allocation and longer history,
and asked about between-rebalance geopolitical/oil shocks, headline versus core
inflation, broad-class risk budgets and government-bond duration. These are new
research hypotheses and clarification questions, not retrospective tuning of the
completed protocol. No new candidate backtests or deployment changes in this review.

Saved-path diagnosis: macro-minus-momentum primary annual turnover is only
0.11184 higher, adding about 0.56 bp/year of fee drag at 5 bp versus a 40.55 bp/year
CAGR deficit. This does not causally isolate the failure, but transaction costs
alone are not a plausible main explanation. Quarterly was not tested; slower
execution cadence and a three-month forecast/response horizon are separate tests.
Prediction scores on 37 evaluation months exceed persistence, but calibration
does not; label accuracy is not evidence of an asset-return or allocation edge.

Current inflation averages headline/core three-month acceleration equally. The
macro source updates monthly; existing dynamic controls only refresh price-based
targets between monthly macro observations. A future shock overlay must have
predeclared measurable triggers, availability and execution-delay tests across
multiple events; no Iran-specific hindsight trade. Consider separate headline,
core and energy/expectation channels rather than silently changing their blend.

Current hierarchy has seven equal base group-risk quotas, including four bond
categories (4/7 of intended group quotas before caps/parking); it has no separate
top-level equity/bond/real-asset or shared rate-factor budget. Risk parity is the
equal-budget special case of risk budgeting, not an additional multiplier applied
afterward. Government bonds use historical covariance and momentum without explicit
duration, key-rate or DV01 constraints; duration asset search found no governed
provider. The October 26 note about explicit durations refers to regime dwell
times, not bond interest-rate duration. Any bond-duration extension requires historically available inputs,
including shared rate exposure in credit, aggregate and inflation-linked sleeves.

Longer training should cover more distinct cycles using original-vintage macro
snapshots and audited prices with dated inception/admission. A separate older
asset-class study may use qualified index histories; it must not silently splice
pre-inception proxies into the ETF return study. Proposed next comparisons should
isolate quarterly cadence first, then the structural risk-budget/duration changes
and bounded shock response. Completed findings, selections and closure records
remain unchanged; no claim that quarterly or these extensions already improve results.


## 2026-12-03 — Autonomous seven-budget, quarterly and bond-sensitivity round completed

Operator specified rates, credit, equity, precious metals/inflation-linked bonds,
industrial, energy and food commodities; securitized debt follows underlying
rate/credit mandate, and duration must be explicit. Completed frozen
macro-budget-duration-20261202-v1: full52 supported pool, six model tapes,
four monthly/quarterly/target-change policies,72calibration and144evaluation
cases. Training2020–22 retained monthly for every tape. No current SOTA,
registered/shared service, paper/live authority or broker guard changed.

New immutable local research publications:90dated mixed-fund reports
(AGG28/DBC31/DBA31) and254qualified USD key-rate observations. All nine USD bond
ETFs have continuous eligible coverage Feb3,2020–Nov30,2026. IGOV/LEMB/IBND units
remain unresolved; explicit unready records prevent fallback to older data.
Public filing evidence, revisions,180-day report and120-day public-age limits
are enforced. Current-cohort static taxonomy remains retrospective. Agency MBS
is rates with option/prepayment residual; corporate/nonagency debt is credit;
DBA cotton is industrial and commodity collateral is not double counted.

The bond-only adjustment uses100*sum(abs(USD tenor DV01))/NAV, with original
signed risks retained. It is a first-order adverse-tenor sensitivity norm, not
issuer effective duration, signed parallel loss or complete portfolio rate risk.
The2%NAV cap scales bond targets only;1.5%/3% are frozen diagnostics. A separate
availability-only arm parks identical missing bonds without the cap. Rates in
commodity collateral, convexity/spread/FX and equity sensitivity remain outside.

Implementation incident: v1 entropy SLSQP failed on2020-05-11 exposure geometry
before writing targets or calculating portfolio outcomes. Kept original source,
protocol, seal and failure. New core/runner v2 identifies feasible support via
LP witnesses and certifies the same entropy solution with primal/dual/KKT
checks; independent review confirmed the objective/parameters were unchanged.
New implementation amendment/seal links both versions; no fingerprint reset.

Primary2023–Nov2026 USD monthly outcomes at5bp/next-open(CAGR/Sharpe/maxDD):
old5.614%/1.142/4.757%; seven groups6.125%/1.162/4.722%; availability6.144%/1.180/
4.661%;2%cap5.711%/1.183/4.357%. Neither cross-model claim meets the fixed0.05
Sharpe increment; bootstrap intervals include zero. New grouping raises net
return in all six aggregate friction cases but has mixed annual/era evidence.
Duration reduces drawdown but sacrifices0.433ppCAGR versus availability for
only0.003Sharpe. Quarterly seven-group6.393%/1.189 looks better later, but its
calibration−2.926%/−0.430 is worse than monthly−2.416%/−0.369; no retrospective
selection. Training cap drawdown11.862% versus seven-group14.696% demonstrates
risk reduction without claiming universal performance improvement.

Cap evaluation mean held cash20.268%, known held bond norm1.996%;395/981sessions
exceed2%slightly(max2.0734%). There is no emergency override; target/adopted/held
ledgers and source-known times are separate. Released cash earns zero; BIL is a
separate benchmark. DBA leads contributions; removing it drops seven-group CAGR
to4.987%, not a causal agriculture claim. Weakest selected cap ETF is WEAT
(−8.081%invested proxy,−0.133NAVpp); trainingTLT, early/laterEWH/WEAT, annual
EWH/EWY/USO/SLV. Exact states, price/volume, fills and trade outcomes retained.

Validation:63focused tests and Ruff;2,077source rows×52symbols;10,422independent
risk identities(group error≤5e-16, cap equation error0); exact old3,413fill
baseline. Four native cases reproduce1,737NAV/cash rows and final positions
exactly, with3,413/3,443/3,375/3,355fills including20bp/one-extra-session.
Evidence assessment is research_evidence_reviewable with explicit coverage and
prospective gaps, not promotion. Report:research/macro-budget-duration-20261202-v1/
index.html. No new macro forecast, three-month label horizon or event-shock rule.

Retain compact findings/protocol/both runner versions/failure/validation/charts
and reusable qualified SEC source/publication batches. Closure classifies only
generated research outputs for fresh guarded retirement during normal maintenance;
no deletion or running-package retention-registry mutation. Canonical histories,
sole WRDS archives and operational/promotion/broker evidence remain protected.
Next research must separately declare cash yield/reallocation, held-risk trigger
and macro-predictor hypotheses; do not retune this inspected sample silently.

Final report QA on December3:1440pxdesktop/390pxmobile layouts and40local links pass; no broken images, browser errors or uncontrolled overflow. WEAT inspection visually reviewed. QA separately pins the report manifest to avoid circular hashes; completion-manifest.json links final evidence, QA, closure and durable project notes.


## 2026-12-03 — Within-seven-group momentum sweep completed

Operator authorized four/five momentum factors and rank/linear fitting within
seven economic groups. Frozen study seven-group-momentum-20261203-v1 tested
five factors (R21/R63/R126/skip12–1/R21−R252), their rank mean and three partially
pooled ridge penalties; two widths and four fixed/dynamic timings. Full supported
52-fund pool, audited batch and dated fractional mappings reused. Earlier 2012
model-only warmup is audited but not historical-vintage certification. Labels are
21-session next-open returns with 21 further embargo sessions; fits use trailing
60 calendar months. All 423 ready monthly fits independently checked.

A pre-outcome entropy certificate failure at 2025-05-01/ridge_l1_top_half was
preserved. A separately sealed nullspace Newton refinement retained projected
quotas, support, objective and acceptance tolerances; original passing solutions
stay bitwise identical. No economic parameter or outcome-based rule changed.
Twenty target tapes and 34,760 target checks pass; four native accounting cases
match all fills/fees/cash/NAV, including the 20 bp/extra-session linear stress.

Completed 240 training, 480 evaluation and 18 paired duration cases. Training
selected mean-five/top-two/quarterly and ridge lambda0.1/top-two/monthly. Later
2023–Nov2026 net CAGR/Sharpe/DD: baseline6.12%/1.162/4.72%; rank5.68%/0.979/4.98%;
linear4.47%/0.858/6.56%. Both fail same-cadence baseline comparisons across all
six cost/delay scenarios and both eras. Learning improves the weak matched
monthly rank blend, not the unfiltered allocation. Credit has promising relative
rank diagnostics; rate forecasts are negative, equity/metals near zero, commodity
cross-sections sparse. Top-two does not filter the two-fund energy group. The
short-minus-long and skip-month factors are strongly redundant (~−0.99 ranks).

Paired capped quarterly rank6.73%/1.249/3.90% looks attractive against monthly
context. An explicitly post-result, source-verified reuse of the prior capped
quarterly control6.13%/1.237/4.43% gives only0.012 incremental Sharpe and loses
under cost/delay stress. No new cells or changed verdict. Hindsight winner
skip12–1/top-half/monthly laterSharpe1.295 was not training-selected; retain it
as a diagnostic only. TLT is weakest under selected linear: −28.75% invested-
sleeve return proxy, −3.20NAVpp. Full era/year charts, actual fills, rank tables,
coefficients, winner dependence, bootstrap and evidence dossier are retained.

Research conclusion: do not replace the unfiltered strategy or current SOTA
with either trained momentum overlay. Any credit-specific or duration-aware
follow-up needs a new frozen hypothesis and prospective/reused-sample disclosure;
no retrospective group/horizon tuning in this completed round. Native Windows,
paper-first, live-disabled, approval/reconciliation and registry contracts remain
unchanged. Compact findings/recipe/validation retained; generated outputs are
classified for guarded retirement without deletion or publisher changes.
Report: research/seven-group-momentum-20261203-v1/index.html.

Final closeout: 75 focused tests and Ruff pass; all four native accounting cases
pass (3,443/404/1,147/1,145 fills). Desktop/mobile visual QA passes 27 local
links with no broken images, JavaScript errors or uncontrolled overflow.
Append-only closure verifies the full surface and classifies ~634 MiB of
generated artifacts for guarded retirement; no deletion or authority change.
