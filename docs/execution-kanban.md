# Execution Kanban

## Fix startup IB Paper Gateway auto-launch & operator dashboard timeout — December 13, 2026 (completed)

- Fixed platform startup timeout and missing IB Paper Gateway launch:
  - **`scripts/start_local_platform.ps1`**: Added optional `-SkipIbGatewayAutoLaunch` switch; updated Stage 06 (`Update-IbTwsHealthState`) so when the initial IB API probe fails and `ST_IB_GATEWAY_AUTO_RELOAD_ENABLED=true`, startup automatically invokes `scripts/start_ib_paper_gateway.py --reload` and re-probes before proceeding; passed `-SkipIbProbe` to `start_operator_dashboard.ps1` in Stage 08 to eliminate a redundant 12s failing probe.
  - **`scripts/start_operator_dashboard.ps1`**: Added `-SkipIbProbe` and `-HealthTimeoutSeconds` (default `45`, probe `-TimeoutSec 5`), fixed `Start-AnalyticsWorker` to match `$AnalyticsPidPath` child PID rather than the `.venv` shim PID (eliminating a guaranteed 5s stall), added timeout error-detail reporting (`$lastHealthError`), and added `Get-ServiceProcessState`-guarded cleanup of any spawned child `serve_operator_dashboard.py` PID alongside the shim PID.
  - **`scripts/serve_operator_dashboard.py`**: Added a flushed startup banner before `uvicorn.run(...)` so `operator_dashboard.out.log` captures the bound PID and URL immediately.
  - **`tests/test_operator_scripts.py`**: Added script contract assertions covering `start_ib_paper_gateway.py`, `--reload`, `SkipIbGatewayAutoLaunch`, `-SkipIbProbe`, `HealthTimeoutSeconds`, and `Get-ServiceProcessState`.

Verification: PowerShell AST check (`0` parse errors on both scripts), `pytest` (`17 passed, 8 skipped` across `test_operator_scripts.py`, `test_startup_console.py`, `test_ib_paper_gateway.py`), `ruff check` (`exit 0`), `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` (`exit 0`), and `start_ib_paper_gateway.py --check` (`ready_to_reload: true`). Next: stop half-started processes and run a clean restart (`stop_local_platform.ps1` -> `start_local_platform.ps1`).

## Fix `phase3_r3_core_mf_ensemble_v1` allocation zero-volume rejection — December 13, 2026 (completed)

- Fixed `Unsupported audited observation: ('CPER', '2012-01-09')` during allocation preview/handover for `phase3_r3_core_mf_ensemble_v1`:
  - **`src/systematic_trading/portfolio/decision_inputs.py`**: Added `_audited_bar_allow_zero_volume(row, *, raw=False)` (requiring finite `> 0` OHLC and finite integral `raw_volume >= 0`) and `allow_zero_volume=False` on `DecisionInputSession.load(..., raw_activity=..., allow_zero_volume=...)` with cache key `(symbol, raw_activity, allow_zero_volume)`, leaving `candidate_pool.audited_bar` strictly fail-closed for legacy `audited_etf_activity` strategies.
  - **`src/systematic_trading/live/sota.py`**: Enabled `allow_zero_volume=True` only when `core_mf_ensemble_58` overlays are present without `audited_etf_activity`.
  - **`tests/test_core_mf_strategy_integration.py`**: Added `test_decision_input_session_and_live_rebalance_allow_zero_volume_for_core_mf_58` verifying fail-closed `allow_zero_volume=False`, valid zero-volume loading and malformed-bar rejection under `allow_zero_volume=True`, and end-to-end `build_sota_live_rebalance_plan` execution.

Verification: unpatched live `build_allocated_plan` dry-run against catalog `924292bb5094` succeeded (`16` orders, `validation_issues: []`); `pytest` across 6 suites (`108 passed, 2 skipped` in `92.26s`, Postgres-bin skips); `ruff check` (`exit 0`); `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` (`exit 0`). Next: restart the local platform cleanly (`stop_local_platform.ps1` -> `start_local_platform.ps1`) so live allocation previews pick up the fix along with commit `a6245d5`.

## Remediate 4 degraded health-check services — December 13, 2026 (completed)

- **`market_data_recorder`** (`src/systematic_trading/market_data/backfill.py`, `__init__.py`, `scripts/backfill_clickhouse_daily_bars.py`, `tests/test_golden_market_data.py`): Added `RETIRED_SERVING_SYMBOLS` (`HYXU` → `EUHY`, lineage `hyxu-euhy-2025`, last bar `2026-05-22`) and filtered retired symbols from default `_resolve_symbols()` queries while preserving historical `daily_bars` rows and explicit `--symbols` CLI overrides.
- **`system_backup`** (`src/systematic_trading/storage/system_backup.py`, `tests/test_system_backup.py`): Added `PendingSourceMissingError(FileNotFoundError)` with missing-path diagnostics in `publish()`; when `once()` resumes a deferred `pending.json` whose superseded governance source was retired while offline, it unlinks only the stale `pending.json`, recaptures fresh live state from PostgreSQL, and publishes it while still failing closed if a fresh capture lacks any source.
- **`execution_benchmarks`** (`src/systematic_trading/execution/benchmark_archive.py`, `tests/test_benchmark_collection.py`): Separated `error_streak` from cumulative `attempt_count` in `capture()` so local `IB Gateway handshake cooldown active` deferrals schedule a 60s retry without inflating `attempt_count` or triggering a 3,600s backoff, and transitioning to a new error class resets `error_streak` to `1` (300s initial retry) while preserving historical `attempt_count`. Preserved honest `unavailable` disclosure for the 10 legacy pre-window May 2026 partial orders.
- **`catalog_backfill_coverage`** (`src/systematic_trading/recorders/listed_daily.py`, `tests/test_listed_daily.py`): Replaced flat 6h infinite retries for quarantined non-core catalog symbols with per-symbol exponential backoff (`quarantine_streak`: `6h → 12h → 24h → 48h → 96h → 168h` cap) on identical repeated quarantine errors while preserving fail-closed `validate_revision()` and `listing_boundary` gates (`58/58` active pool ETFs already `ok`).

Verification: `pytest` across all 8 targeted modules (`91 passed` in `90.29s`), `ruff check` (`exit 0`), `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` (`exit 0`). Next: restart the local platform cleanly (`stop_local_platform.ps1` -> `start_local_platform.ps1`) so the running services pick up the fixes.

## Phase 4: Paper-only IB Gateway keyring vault, IBC auto-reload, and readiness control plane — December 13, 2026 (completed)

- **OS Keyring Paper Credential Vault** (`src/systematic_trading/execution/ib_credentials.py`, `scripts/manage_ib_paper_credentials.py`, `pyproject.toml`): added `"keyring>=25.0.0"` under `[project.optional-dependencies] ib` (installed `keyring-25.7.0`), storing passwords under service `systematic-trading-ib-paper` via OS vault (`WinVaultKeyring` on Windows / Keychain on macOS) with interactive `getpass` CLI (`set`/`status`/`delete`) and non-secret masked status.
- **Paper-Only IBC Gateway Auto-Launcher & Reload Guard** (`src/systematic_trading/execution/ib_gateway_launcher.py`, `scripts/start_ib_paper_gateway.py`, `src/systematic_trading/config.py`): added strict `OrderEnvironment.PAPER` + live-port (`7496`/`4001`) + non-`DU*` account guards, cross-platform Gateway (`C:\Jts\ibgateway\1050` / `~/Jts` / `/Applications`) & IBC discovery, zero-retention ephemeral `TradingMode=paper` `config.ini` (restricted ACLs + zero-fill/unlink on exit), and bounded reload cooldown/hourly cap.
- **Monitor, Control-Plane API & Watchdog Integration** (`src/systematic_trading/services/broker_monitor.py`, `app.py`, `web/platform_actions.py`, `experiments/ledger.py`, `scripts/watch_local_platform.ps1`): opt-in 3-failure `BrokerHealthMonitor` auto-reload + Gmail alerts (`ST_IB_GATEWAY_AUTO_RELOAD_ENABLED`, off by default), guarded `ib_tws_api` service restart action, `GET /api/v1/broker/gateway-status`, `GET /api/v1/experiments/ledger`, and `watch_local_platform.ps1 -Repair` reload hook.
- **Readiness CLI & Portable Setup Runbook** (`scripts/check_phase4_readiness.py`, `docs/ib-paper-gateway-automation.md`): read-only 6-point paper readiness checklist + Windows / Mac mini setup instructions.

Verification: `pytest` across 6 modules (`54 passed`), `PowerShell AST` (`0 errors`), `ruff check` (`exit 0`), `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` (`exit 0`). Live host `check_phase4_readiness.py --account DU8959779`: `[PASS]` IB Gateway API + reconciliation, Postgres `008_experiment_ledger.sql` (`runs=0`), and Gmail alerts; `[PEND]` interactive keyring password (`manage_ib_paper_credentials.py set`), IBC extract to `C:\IBC`, and `admit_paper_execution_registry.py --account DU8959779` (`14/58` admitted).

## Optimize strategy calculations, signal decay, and listed daily price refreshes (#1–#5) — December 13, 2026 (completed)

- **#1 Native Windows LEAN validation parallelization** (`src/systematic_trading/lean/windows_worker.py`, `src/systematic_trading/research/compute.py`, `src/systematic_trading/lean/native_runner.py`): narrowed `worker_slot` mutex strictly to ACL mutations (`icacls`), scaled native Windows workers by CPUs and available RAM (`max(1, min(jobs, host//2, ram_slots, 6))`, `cpus_per_run = max(2, host // native_workers)`), and ran the Python reference oracle alongside native LEAN concurrently (`engines='parallel'`).
- **#2 Signal-decay short-circuit & parallel bootstrap** (`src/systematic_trading/research/signal_decay_job.py`): added `_input_fingerprint` check on `signal-decay/report` provenance to skip unchanged batches in `<0.1s`, and parallelized per-signal `summarise_signal` across `ThreadPoolExecutor`.
- **#3 Cross-family `GovernedInputs` cache, prefetch & verification** (`src/systematic_trading/research/governed_inputs.py`, `tracked_inputs.py`, `usd_monitored.py`, `m1_monitoring.py`, `broadtrend.py`, `core_mf_strategy.py`, `tracked_runtime.py`): added thread-safe `RLock`, `fork()`, `prefetch()`, `verify_used_files()`, and digest-checked row/audit caches so overlapping ETFs decompress once across 8 threads per calculation and `validate_publication` verifies SHA-256 checksums without re-gunzipping 109 files.
- **#4 Concurrent bounded `listed_daily` & `governed_refresh`** (`src/systematic_trading/recorders/listed_daily.py`, `src/systematic_trading/research/governed_refresh.py`): bounded `listed_daily` (`fetch_workers=8`, `acquisition_budget_seconds=45`) with 1-symbol probe + concurrent chunks, and parallelized symbol preparation and manifest SHA-256 hashing in `_build_publish`.
- **#5 Concurrent tail families & hoisted report builders** (`src/systematic_trading/research/tracked_runtime.py`, `src/systematic_trading/research/usd_monitored.py`): ran `complete_cross_pool_reports`, `broadtrend`, and `core_mf_58` concurrently via `ThreadPoolExecutor`, and hoisted `PriceBar` validation, date parsing, and `cnh_bridge` verification outside the `build_reports` loop.

Verification: `160 passed, 7 skipped` (DB/Docker gated; 11 AppContainer-spawning tests deselected inside nested agent sandbox while `test_acl_mutations_serialize_while_worker_execution_overlaps` and `test_run_native_bundle_executes_oracle_and_lean_in_parallel` passed), `ruff check` exit `0`, `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` exit `0`. Next: restart local platform cleanly (`stop_local_platform.ps1` -> `start_local_platform.ps1`) and move to Phase 4 (`keyring` IBKR paper password storage + IBC auto-login/reload).

## Optimize platform startup & guarded storage retention (single-pass scan + smart startup gate) — December 13, 2026 (completed)

- Collapse 8 serial PostgreSQL JSONB full-table scans into one concurrent single-pass scan (`plan-all` in `scripts/retire_research_artifacts.py`), gate redundant startup retention on `research-retention.pending.json` / 24h cooldown / 40 GiB free headroom in `scripts/maintain_research_storage.ps1`, and expose `-SkipRetention` / `-ForceRetention` in `scripts/start_local_platform.ps1`.

## Platform stability bug fixes (API JSON errors, NATS 5GB cap, outbox log spam, SMTP TLS) — December 13, 2026 (completed)

- Harden `/api/*` JSON error handling (`app.py`, `strategy_control.py`, `strategy_control_ui.py`), enforce NATS JetStream retention caps (`scripts/configure_nats_stream.py`), compact & back off outbox dispatcher logs (`scripts/dispatch_event_outbox.py`), and harden Gmail SMTP TLS/retries (`config.py`, `live/alerts.py`).

## Register phase3_r3_core_mf_ensemble_v1 as full allocatable tracked strategy — December 12, 2026 (completed)

- Promote `phase3_r3_core_mf_ensemble_v1` (`r3_ens_50_25_25__monthly_fixed`) from Phase 3 exploratory research into a full, app-calculated, capital-allocatable tracked strategy (`core-mf-58-inputs`, `core-mf-ensemble-58-signals-v1`, full SOTA-format report, paper `ExecutionRegistry` admission CLI `scripts/admit_paper_execution_registry.py`, and integration tests).

## Phase 3 Round 3: 58-ETF Core-Satellite + Managed Futures alpha study — December 12, 2026 (completed)

Completed Phase 3 Round 3 across the newly published audited 58-ETF pool (`var/governance/research-2026-12-11-24c90deb68e0`, SHA-256 `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255`) including `CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, and `USMV`:
- Added optional `fallback_sweep_symbol` fallback to `risk_free_slice` in `src/systematic_trading/experiments/metrics.py` (`SGOV` -> `BIL` prior to mid-2020 admission).
- Implemented 4 causal unlevered sleeves in `src/systematic_trading/experiments/core_mf_sleeves.py` (`core_satellite_mf_v1`, `canary_mf_dual_momentum_v1`, `risk_balanced_mf_all_weather_v1`, `core_mf_ensemble_v1`), registered in `signals.py`, plus 4 declarative specs (`config/experiments/phase3_r3_*.toml`) and `scripts/run_phase3_r3_58etf_tournament.py`.
- Retained compact report + weakest-ETF PNG charts in `research/phase3-r3-58etf-core-mf-20261212-v1/` (4.04 MB, 39 files), keeping bulky outputs in disposable `var/experiments/phase3_r3/`.
- Key empirical findings (`$150k` tiered-ADV friction, expanding WF 2013-02-14..2025-05-30, reused 2025-06-02..2026-12-07 later evaluation):
  - All 4 Round 3 sleeves **passed** the `<= 25%` OOS max drawdown gate (`18.51%–21.11%`).
  - Top full-OOS sleeve `phase3_r3_core_satellite_mf_v1` achieved **`0.667` OOS Excess Sharpe (`0.816` raw), `7.66%` CAGR, `20.93%` Max DD, `2.36x/yr` turnover** (holding `0.644` ExSh at 2.0× costs and `0.559` Ex-Top1, worst OOS ETF `DBMF` `-1.23 pp`), vs `60/40 SPY/IEF` (`0.746` / `8.73%` / `20.98%` DD), `100% SPY` (`0.744` / `13.50%` / `33.41%` DD), and `58-ETF Equal-Weight` (`0.454` / `6.34%` / `28.00%` DD).
  - In the **Managed-Futures-Active Era (2020-06-01..2025-05-30)** where `DBMF`/`KMLM`/`CTA`/`SGOV` are live, `phase3_r3_core_mf_ensemble_v1` delivered **`0.670` Excess Sharpe / `9.90%` CAGR / `12.54%` Max DD**, `phase3_r3_all_weather_mf_v1` **`0.631` / `9.46%` / `11.22%` DD**, and `phase3_r3_core_satellite_mf_v1` **`0.629` / `8.89%` / `11.44%` DD** — all three outperforming `60/40` (`0.523` / `8.09%` / `20.96%` DD) and `Equal-Weight` (`0.559` / `8.92%` / `19.13%` DD) with nearly half the drawdown.

Verification: 15 pytest tests passed (`test_phase3_r3_core_mf.py`, `test_phase3_alpha_sleeves.py`, `test_experiments_math_and_sim.py`, `test_experiments_pipeline_and_ledger.py`), Ruff exit 0, `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` exit 0. Next: Option 2 / Phase 4 (Python `keyring` + IBC paper-only IB Gateway launcher, automated paper-shadow tracking, PostgreSQL migration `008_experiment_ledger.sql`, and mini-PC/Mac mini migration readiness).

## Orthogonal unlevered ETF onboarding (DBMF, KMLM, CTA, SGOV, USMV, QUAL) — December 12, 2026 (completed)

Onboarded six unlevered orthogonal ETFs (`CTA`, `DBMF`, `KMLM`, `QUAL`, `SGOV`, `USMV`) through `config/research-etf-recorders.json` and `src/systematic_trading/recorders/research_etfs.py`:
- Added SEC EDGAR Fair-Access `User-Agent` handling (`ST_SEC_USER_AGENT` for `*.sec.gov`) and optional `symbols` filter in `src/systematic_trading/recorders/research_etfs.py`.
- Registered all six live-verified ETFs in `config/research-etf-recorders.json` (`research-etf-recorders-v4`, 47 configured funds total) while preserving `BWX` and `XOP` admission holds.
- Created `scripts/onboard_research_etfs.py` supporting offline-from-Postgres `--dry-run` preflight verification (`validate_admission` + live issuer tokens) and targeted live `governance/catalog` publication.
- Added `ORTHOGONAL_ONBOARDED_6_ETFS` and `SUPPORTED_58_ETF_POOL` in `src/systematic_trading/experiments/spec.py` plus cluster mappings (`managed_futures`, `cash_sweep`, `us_equities`) in `src/systematic_trading/experiments/alpha_sleeves.py`.

Verification: `scripts/onboard_research_etfs.py --dry-run` passed all 6 funds (`CTA` 1,197 rows, `DBMF` 1,911 rows, `KMLM` 1,514 rows, `QUAL` 3,372 rows, `SGOV` 1,643 rows, `USMV` 3,808 rows through `2026-12-11`, `0` gaps, `0` distribution-audit errors); 63 pytest tests passed (`test_research_etf_recorder.py`, `test_http_acquisition.py`, `test_phase3_alpha_sleeves.py`, `test_experiments_math_and_sim.py`, `test_experiments_pipeline_and_ledger.py`); Ruff exit 0; `check_strategy_dependencies.py --contracts-only` and `check_strategy_assets.py --contracts-only` exit 0. Next: run `.\.venv\Scripts\python.exe scripts\onboard_research_etfs.py` on host with live Postgres to publish immediately into `governance/catalog` and run Phase 3 Round 3 (`SUPPORTED_58_ETF_POOL` Core-Satellite + Managed Futures).

## Phase 3 unlevered ETF alpha discovery & web UI pagination/scroll polish — December 12, 2026 (completed)

Completed Track B Phase 3 alpha research and Web UI scroll/pagination polish following startup hotfix (`404a02e`):
- Track 1 (Web UI Polish):
  - Added shared `src/systematic_trading/web/ui_polish.py` wired into `web/shell.py` (`with_app_shell`) implementing unified navigation headers, bounded scrollable tables (`max-height:440px` / `#service-cards:620px`) with sticky `thead th`, bounded `<pre>` blocks (`max-height:320px`), non-destructive `MutationObserver` pagination + search bars (`.st-pager-bar`, preserving open `<details>` across 15s polling and exact table columns for all Node `.cjs` VM checks), and sticky `.st-quick-jump` navigation with `Compact view` toggle.
  - Removed conflicting local header overrides in `web/trading_workspace.py` and `web/market_history_ui.py`; reordered `web/operator.py` (`_strategy_portal_html`) so Strategy Registry appears first above diagnostics; added search + `Prev 100` to `web/governed_panel.py`; added `First page` + top-250 `<datalist>` cap to `web/research_archive_panel.py`.
  - Updated `EXPECTED_HEADER_LINKS` and added `test_ui_polish_injects_scroll_and_pagination_contracts` in `tests/test_operator_ui.py`; updated `tests/test_signal_decay.py` to inspect `AnalyticsService._refresh`.
- Track 2 (Phase 3 Unlevered Long-Only ETF Alpha Discovery):
  - Extended `src/systematic_trading/experiments/data.py` with strictly causal `compute_causal_carry_and_session_returns` (`trailing_carry_256` filtering splits while extracting audited cash distributions, `overnight_returns`, `intraday_returns`).
  - Fixed benchmark-control single-name cap bug in `src/systematic_trading/experiments/diagnostics.py` (`max_single_risky_weight=1.0` for `SPY`/`60-40` controls so `SPY` is genuinely 100% SPY and `60/40` is 60% SPY / 40% IEF).
  - Implemented 8 causal unlevered sleeves in `src/systematic_trading/experiments/alpha_sleeves.py` (Round 1 `1/vol`: `cluster_dual_tsmom_v1`, `cross_asset_carry_trend_v1`, `structural_overnight_drift_v1`, `multi_sleeve_core_satellite_v1`; Round 2 macro-budgeted/canary/hysteresis: `canary_dual_momentum_v1`, `all_weather_cluster_trend_v1`, `damped_momentum_carry_v1`, `macro_multi_sleeve_v2`), 8 declarative specs under `config/experiments/phase3_*.toml`, and `scripts/run_phase3_alpha_tournament.py`.
  - Executed the full 18-year audited 52-ETF expanding walk-forward tournament (`2008-01-02` to `2026-12-07`, OOS `2013-02-14..2025-05-30`, untouched holdout `2025-06-02..2026-12-07`, batch `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`), retaining compact findings and all 40 weakest-risky-ETF inspection PNG charts in `research/phase3-alpha-discovery-20261209-v1/` (8.66 MB) while keeping bulky daily outputs in disposable `var/experiments/phase3/`.
  - Key findings: Round 1 `1/vol` sleeves all passed the <=25% DD gate (`0.21–0.32` OOS ExSh, `2.6–3.4%` CAGR) but suffered from low-vol bond domination. Round 2 `phase3_canary_dual_momentum_v1` jumped to `0.508` OOS ExSh / `6.93%` CAGR (beating `52-ETF Equal-Weight` `0.444` / `6.21%`, staying **positive `+4.59%`** in 2022 rate shock, and delivering **`0.926` ExSh / `23.82%` CAGR** on the untouched holdout vs `SPY` `0.823` / `14.90%` and `60/40` `0.681` / `9.46%`), while honestly failing the 25% DD gate at `26.51%` (vs `SPY` `33.41%`). Full 2013–2025 OOS still trailed true `100% SPY` (`0.744` / `13.50%`) and `60/40` (`0.746` / `8.73%`), motivating next-cycle audited onboarding of unlevered orthogonal managed-futures/factor ETFs (`DBMF`, `KMLM`, `CTA`, `SGOV`, `USMV`, `QUAL`) plus permanent core + Canary satellite structure.

Verification: 13 test suites passed (`test_phase3_alpha_sleeves.py`, `test_experiments_math_and_sim.py`, `test_experiments_pipeline_and_ledger.py`, plus all 10 web UI/presentation/contract test suites), `ruff check` exit 0 across all touched Python files, and `check_strategy_dependencies.py --contracts-only` & `check_strategy_assets.py --contracts-only` exit 0. Next: Phase 4 auto-trading control plane, audited onboarding of `DBMF`/`KMLM`/`CTA`/`SGOV`/`USMV`/`QUAL`, and mini-PC/Mac mini migration readiness.

## Startup hotfix: external-worker `/health` & `governance/catalog` head protection — December 9, 2026 (completed)

Resolved startup failure in `start_operator_dashboard.ps1` following the first Phase 1B + full storage-retention restart:
- Initialized `AutomationAlertNotifier` on `RemoteAnalyticsServiceProxy` in `src/systematic_trading/research/analytics_service.py` and guarded `getattr(s, "alert_notifier", None) is not None` in `src/systematic_trading/app.py` (`/health` previously threw `AttributeError: 'NoneType' object has no attribute 'delivery_status'`).
- Updated `scripts/start_operator_dashboard.ps1` to stop its newly spawned dashboard process and remove `operator_dashboard.pid` if `/health` times out, and lowered `scripts/maintain_research_storage.ps1` default startup cap from `-MaxCandidatesPerScope 200` to `25` (`-Full` remains unlimited).
- Protected `analytics.latest('governance/catalog')` plus the two latest live on-disk catalog publications in `scripts/retire_research_artifacts.py` (`ancillary_protection`), filtered receipted retired direct references (e.g. alert event mentions of already-retired directories) out of `protected`/`protected_governance_manifests` while keeping unreceipted missing directories fail-closed, fast-pathed empty candidate plans in `scripts/maintain_research_storage.ps1` + hardened PID identity checks in `scripts/apply_research_retention.ps1`, and added `NativeAnalyticsStore._heal_retired_governed_head` in `src/systematic_trading/market_data/native_analytics.py` so a previously retired head with a verified retirement receipt advances cleanly to the newest intact `GovernedInputs` publication.
- Stopped the half-started processes via `stop_local_platform.ps1` and verified `pytest tests/test_analytics_worker_split.py tests/test_artifact_retention.py tests/test_parquet_lake.py tests/test_operator_scripts.py` (`25 passed, 1 skipped` + `17 passed, 1 skipped`), Ruff (`exit 0`), and PowerShell AST (`0` parse errors).

## Phase 2 quant engine math & declarative auto-research pipeline — December 8, 2026 (completed)

Completed Track B Phase 2 following Track A completion (`158b82e`):
- Added opt-in `compute_excess_sharpe`, `compute_excess_sortino`, and `risk_free_returns_by_date` support (`excessSharpe`, `excessSortino`) in `src/systematic_trading/backtest/reporting.py` while keeping legacy payloads unchanged when omitted.
- Implemented Phase 2A core quant math modules in `src/systematic_trading/experiments/`:
  - `spec.py`: Pydantic v2 `ExperimentSpec` (`P4.1`) with strict long-only unlevered caps, leveraged/inverse ETF blocklist, full 52-ETF pool enforcement (unless rationalized subset), and mandatory fixed-vs-dynamic rebalancing controls (`tomllib`/JSON/optional YAML).
  - `data.py`: `load_governed_panel` reading SHA-256 verified `GovernedInputs` batches without silent splicing/filling, respecting `admission_hold` quarantines, and precomputing causal volatility and raw dollar volume liquidity masks.
  - `cash_sweep.py`: `apply_long_only_and_cash_sweep` projecting weights to unlevered caps, sweeping idle cash into `BIL` (with `SGOV` fallback), and `targets_to_allocation_targets` for paper/live alignment.
  - `rebalance.py` & `simulator.py`: dynamic target-change vs fixed-interval schedulers (comparing cash too) and unified USD next-open+ simulation with causal tiered ADV half-spread + square-root impact costs, integer shares, and sells-before-buys non-negative cash enforcement.
  - `metrics.py` & `signals.py`: excess-over-RF Sharpe/Sortino/CAGR, paired circular block bootstrap, guardrail-constrained selector, and causal signal registry (`bil_cash`, `spy_buy_and_hold`, `sixty_forty_spy_ief`, `equal_weight_pool`, `vol_scaled_tsmom_v1`).
- Implemented Phase 2B auto-research pipeline, inspection, and promotion ledger:
  - `walk_forward.py` & `diagnostics.py`: purged expanding/rolling walk-forward folds, stitched OOS replay, matched fixed-interval and zero-cash-sweep ablations, cost/delay sensitivity matrix, chronological eras, benchmark controls, top-1/top-3 winner-withholding, and mandatory weakest-risky-ETF 5-panel inspection charts/CSV/JSON.
  - `deploy/postgres/migrations/008_experiment_ledger.sql` & `ledger.py`: immutable `ops.experiment_runs` + compare-and-swap `ops.strategy_promotion_state`/`events` (`candidate -> wf_pass -> lean_verified -> paper_shadow -> paper_funded -> live_ready`) on PostgreSQL & SQLite.
  - `runner.py`, `scripts/run_experiment.py`, & `config/experiments/baseline_tsmom_pool_v1.toml`: CLI (`validate-spec`, `run`, `list`, `promote`), Markdown/JSON reports, and `export_lean_usd_decisions_and_quotes`.

Verification: 30 focused tests passed (`tests/test_experiments_math_and_sim.py`, `tests/test_experiments_pipeline_and_ledger.py`, `test_backtest_reporting.py`, `test_backtest_engine.py`, `test_tracked_runtime.py`; 1 nested-sandbox AppContainer test deselected), Ruff passed (exit 0), `check_strategy_dependencies.py --contracts-only` and `check_strategy_assets.py --contracts-only` passed (exit 0). Next: run baseline & Phase 3 unlevered ETF alpha studies once `maintain_research_storage.ps1` finishes (plus apply Postgres migration `008_experiment_ledger.sql`).

## Phase 1B process split, IBKR gate, sleep recovery & retention — December 8, 2026 (completed)

Completed Phase 1B stabilization following Phase 1A (`2ff1b0f`):
- Verified Gmail SMTP alert configuration (`AutomationAlertNotifier(AppSettings()).email_configured() == True`).
- Split heavy `AnalyticsService` compute into standalone `scripts/run_analytics_worker.py` (`ST_ANALYTICS_WORKER_MODE=external`) and `RemoteAnalyticsServiceProxy` in FastAPI (`var/run/analytics_worker.state.json`, `var/run/analytics_refresh_request.json`), preserving `"embedded"` default in `AppSettings`.
- Raised `DOCUMENT_QUERY_SLOTS` from `1` to `3`, set `native_pool` `max_size=6` with `check=ConnectionPool.check_connection` in `storage/parquet_lake.py`, and retained last verified `_performance_payload` on transient `dashboard-serving` exceptions in `research/analytics_service.py`.
- Added `safe_ib_run` (preventing `ibapi` `NoneType >= int` crashes on aborted handshakes) and per-endpoint handshake serialization + 25s cooldown gate (`ib_check_gate_and_connect`, `ib_record_handshake`, `IbGatewayCooldownError`) in `execution/ib_compat.py`, wired across all IBKR clients with `bypass_cooldown=True` on `ib_health.py` recovery probes.
- Added portable `resolve_external_data_path` (`ST_EXTERNAL_DATA_ROOT`) in `research/tracked_inputs.py` and `research/usd_monitored.py`, and created isolated `src/systematic_trading/experiments/__init__.py` outside `CALCULATION_PACKAGES`.
- Expanded `CLOSED_STUDIES` in `storage/artifact_retention.py`, added `--max-candidates` to `scripts/retire_research_artifacts.py`, and hardened `scripts/maintain_research_storage.ps1` with PID-identity checks, `'governance'` scope, and bounded `-MaxCandidatesPerScope 200` (`-Full` for unlimited).
- Fixed recycled-PID verification via `Get-ServiceProcessState` in `scripts/stop_operator_dashboard.ps1` and `scripts/start_operator_dashboard.ps1` (plus `analytics_worker` guard in `scripts/sync_databases.py`) after stale `event_outbox_dispatcher` PID reuse hit a `postgres` backend process, and verified `scripts/stop_local_platform.ps1` cleanly leaves non-matching processes untouched (`tests/test_operator_scripts.py` + AST + Ruff pass).

Verification: 165 focused tests passed (4 skipped for absent `ST_TEST_POSTGRES_BIN`; 1 deselected AppContainer test `test_python_engine_runs_frozen_definition_without_native_claim` failed inside the nested agent sandbox due to `_ctypes` DLL load), `ruff check` passed across all modified/new Python files (exit 0), `check_strategy_dependencies.py --contracts-only` and `check_strategy_assets.py --contracts-only` passed (exit 0), and PowerShell syntax checks passed with 0 parse errors. Next: Track B Phase 2A (honest unlevered long-only quant math & declarative auto-research pipeline).

## Phase 1A platform stabilization — December 8, 2026 (completed)

Started Track A stabilization after checkpointing Nov 22–Dec 3 research/runtime
work (`1e5ffe3`) and discarding the opt-in Rust/PyO3 experiment. Durable operator
directions: strictly 100% long-only unlevered non-leveraged ETFs (unlevered
managed-futures and low-fee orthogonal active ETFs allowed in Phase 3 research),
Windows laptop first with portable paths for future mini-PC/Mac mini migration,
separate IB paper trading username, and Gmail alerts to `defeng.wu@gmail.com`.

Completed Phase 1A fixes:
- Fixed `economic_models.predict_tree` float32-vs-float64 threshold comparison under
  NumPy 2.x NEP 50 (`ValueError: Frozen tree differs from fitted prediction`).
- Added bounded `PermissionError` retry/backoff to `atomic_json` in `runtime_io.py`
  and batched `listed-daily-state.json` flushes in `recorders/listed_daily.py`
  (every 16 symbols or 10s, plus end-of-loop/publication flush).
- Separated core active ETF freshness (`required=True`) from background
  3,133-symbol catalog backfill and intraday 5s recovery (`required=False`) in
  `services/market_data_health.py` and `app.py`.
- Added 20 MiB × 5 size-based log rotation to `services/operational_log.py` and
  increased default outbox dispatcher heartbeat log interval from 12 to 120
  iterations in `scripts/dispatch_event_outbox.py` and `start_operator_dashboard.ps1`.
- Removed obsolete `docker ps` checks from `scripts/watch_local_platform.ps1`.
- Configured non-secret Gmail SMTP settings (`defeng.wu@gmail.com`) in ignored
  `.env`, required `ST_AUTOMATION_ALERT_SMTP_PASSWORD` in `live/alerts.py` when
  SMTP username is set (operator only needs to paste a Gmail App Password), and
  hardened `LocalDatabases.pg` Windows subprocess flags (`CREATE_NO_WINDOW |
  CREATE_NEW_PROCESS_GROUP`) and credential-safe stderr diagnostics.

Verification: 188 focused tests passed (4 skipped for absent
`ST_TEST_POSTGRES_BIN`; 1 deselected AppContainer test
`test_python_engine_runs_frozen_definition_without_native_claim` failed inside the
nested agent sandbox due to `_ctypes` DLL load), Ruff passed across all modified
Python files, `check_strategy_dependencies.py --contracts-only` and
`check_strategy_assets.py --contracts-only` passed (exit 0), and PowerShell
syntax checks passed with 0 parse errors. Next: Phase 1B (process split +
single IB Gateway connection layer + sleep/wake & backup drill).

## Within-group momentum factors and overfit audit — December 3, 2026 (completed)

Operator authorized a bounded sweep of four or five1–12month momentum factors,
rank combinations and linear fitting within the seven economic budget groups.
New study `seven-group-momentum-20261203-v1`; primary comparison isolates
selection on the uncapped seven-group allocator, with fixed2%bond sensitivity
as a paired diagnostic. Preserve prior studies, deployed calculation code,
registries and all approval/broker controls. Full supported pool, dated mixed-
fund exposures and audited input hashes remain required.

Completed the frozen 80-cell sweep: five momentum factors, equal-rank blend,
three partially pooled ridge penalties, two selection widths and four fixed/
dynamic timings. Reused the same audited batch for model-only 2012 warmup;
21-session forward labels, 21-session post-maturity embargo, rolling 60-month
fits and historically qualified fractional groups. All 423 ready fits and
34,760 active target checks passed independent reconstruction. A preserved
pre-outcome entropy certificate failure required a separately sealed numerical
refinement; original successful solutions and every economic choice stayed fixed.

Training selected mean-five/top-two/quarterly and ridge lambda 0.1/top-two/monthly.
2023–November 2026 net CAGR/Sharpe/maxDD: baseline 6.12%/1.162/4.72%, rank
5.68%/0.979/4.98%, linear 4.47%/0.858/6.56%. Both lose to same-cadence controls
across all six cost/delay cases and both eras. Linear improves the matched
monthly rank blend but does not improve the unfiltered strategy. Credit has the
clearest positive ranking diagnostic; rates are negative, equities/metals near
zero, commodity samples small. Top-two retains both energy funds, so selected
policies do not establish energy-selection value. The reversal factor is almost
the negative of skip-month momentum; five factors are not independent breadth.

The paired capped quarterly rank variant reaches 6.73%/1.249/3.90%, but a clearly
labeled post-result reuse of the prior capped quarterly control gives only
0.012 additional Sharpe and loses that gain under cost/delay stress. No revised
primary verdict. Hindsight winner skip12–1/top-half/monthly reaches Sharpe 1.295;
it was not training-selected and is retained only as a selection-optimism example.
Weakest linear-policy ETF is TLT: −28.75% invested-sleeve proxy, −3.20 NAV points.
Full attribution, era/year inspection charts, ranks/coefficients, winner stress,
uncertainty and four independent native accounting cases complete. No promotion,
runtime or strategy-registry changes. [Report](../research/seven-group-momentum-20261203-v1/index.html).
Final 75 focused tests, Ruff, four native accounting cases and desktop/mobile
visual QA pass; 27 local links resolve with no broken images or overflow.
Append-only closure classifies approximately 634 MiB of generated outputs for
guarded retirement; no deletion performed. Compact evidence and canonical
audited/source archives remain retained.

## Economic budgets, quarterly cadence and bond duration — 2026-12-02 (completed December 3)

Operator authorized an autonomous next research round with seven sleeves:
rates, credit, equity, precious metals/inflation-linked bonds, industrial
commodities, energy commodities and food commodities. Securitized bonds must
follow underlying rate/credit exposure. Explicit bond-duration adjustment is
required; current factsheet durations cannot be backfilled into history.

Inspect governed asset reuse, mixed-fund look-through and historical duration
availability before freezing the new protocol. Preserve all prior results and
runtime/registry contracts. Compare monthly and quarterly fixed controls plus
predeclared quarterly target-change triggers; isolate classification and duration
effects. New study: `macro-budget-duration-20261202-v1`. Prior study input pins
needed by this active round remain protected despite their earlier output-closure
classification. Initial preparation preceded all new candidate outcomes.

Completed24cells,72training and144evaluation cases. All training-selected timings
remain monthly. New seven-group monthly CAGR/Sharpe/DD6.12%/1.162/4.72% versus
old5.61%/1.142/4.76% in2023–November2026; matched availability6.14%/1.180/4.66%,
2%bond-sensitivity cap5.71%/1.183/4.36%. Both cross-model improvements miss the
predeclared0.05 primary Sharpe increment. Quarterly looks better in evaluation
but worse in training; no retrospective switch. Cap reduces rate exposure and
drawdown while increasing mean cash to20.27%; it is a target constraint with
small held breaches, not continuous protection or total economic-factor hedging.

Published90mixed-fund mappings and254USD bond-risk observations with strict
historical filing/age checks; three foreign-bond units remain unqualified and
have a matched missingness control. Preserved a pre-outcome optimizer failure
and introduced a reviewed, separately sealed numerical v2 without changing
allocation mathematics or choices.63focused tests/Ruff, exact old baseline,
10,422risk identities and four independent native accounting cases pass.
Full attribution, annual/era weakest charts, cost/delay, uncertainty, winner and
mixed-fund withholding complete. No deployed source, registry or authority
change. [Report](../research/macro-budget-duration-20261202-v1/index.html).
Final desktop/mobile visual QA passes all40local links with no broken images
or uncontrolled overflow; all sealed research/runtime sources remain unchanged.
Generated exploratory outputs are classified for governed retirement after
fresh dependency/operational checks; compact evidence and reusable audited
source/publication batches stay retained. No deletion performed.

## SOTA budget reconstruction, then macro all-weather research — 2026-12-02 (complete)

Operator authorized autonomous research in this order: first test regular
portfolio-budget reconstruction and virtual-budget/actual-holding separation on
the current SOTA with matched controls; then pursue the macro-state, momentum
and diversified risk-allocation hypothesis discussed in the QIS paper review.
Verify current role, pinned dependencies, asset reuse and audited input coverage
before freezing the finite protocol. Preserve deployed recipes and paper/live
authority. Chronological selection, dynamic/fixed timing, net costs/delay,
return/drawdown guards, winner dependence and weakest-risky-ETF charts required.
No promotion is implied. Existing unrelated working-tree changes are preserved.

Phase 1 completed December 2: user additionally prioritized paper section 5.2.
Frozen 40-cell study, 120 training cases and 240 later cost/delay cases; no
challenger qualified on training, so both selectors retained monthly SOTA.
Exact baseline matches 906 fills and 2,743 NAV/cash rows; four independent native
accounting cases pass. At5bp/next-open, 2021-Nov2026 SOTA CAGR/Sharpe/DD are
12.01%/1.089/11.00%; paper-style restoration 6.59%/0.827/8.01%; matched exits
latched until rebuild 6.48%/0.946/7.31%. Monthly capped ERC 11.39%/1.067/10.28%.
No overlay adopted. Full attribution, annual weakest inspections, uncertainties
and winner stresses: [report](../research/sota-budget-20261201-v1/index.html).
The generic evidence validator retains its broader-pool scope flag; this first
round intentionally tests all 14 members of the operator-requested current SOTA.

Phase 2 completed: full52 supported histories, causal state/forecast/conditional
response components, seven-group risk budgets and three portfolio arms. Frozen
27 calibration and54 evaluation cases; all timing selectors retained monthly.
2023-Nov2026 at5bp/next-open strategic/momentum/macro CAGR are5.61%/4.11%/3.70%,
Sharpe1.142/0.937/0.847 and DD4.76%/3.84%/3.84%. Macro loses versus momentum in
all six aggregate cost/delay cases and both evaluation eras. BIL CAGR is4.53%.
Forecast evaluation has37 matched months: model Brier0.482 versus persistence
0.919, but better state prediction does not establish portfolio benefit.
Macro tilts first activate October2021; missing/stale features cause forecast
abstention November2025-July2026. Historical daily macro responsiveness is not
claimed. Four native accounting cases pass with zero NAV/cash differences;
the initial nested-sandbox AppContainer failure and unchanged-bundle retry are
retained. Focused tests, full result integrity, weak-ETF charts and report QA pass.
[Macro report](../research/macro-weather-20261202-v1/index.html).

Both finite studies are closed as retained research evidence; no promotion,
monitoring or allocation change. Compact recipes/findings and closure records
remain; generated workspaces are classified for guarded retirement at normal
maintenance, subject to fresh dependencies and operational checks. Deployed
source and retention registry were not edited during the running session.

## IB paper readiness and Gateway disconnect diagnosis — 2026-12-01 (readiness restored)

Paper API recovered after operator login; fresh reconciliation matches six
positions and the automatic connection circuit cleared. Renewed the existing
14-contract registry with fresh paper identity/what-if evidence, valid through
December 31. Preserved all governed identity/input fields, approvals and broker
guards; seven focused permission/registry tests pass, no executable test orders.
Normal retry staged November 30 proposal f56c2cd18d1c (six orders) at 22:22 and
completed EOD. At 22:26 it is pending with zero broker records; the unchanged
automatic policy explicitly waits for the 22:30 Shanghai TWAP start. The generic
alignment warning also sees historical stored order states; it is not evidence
that this new proposal has submitted or failed orders.

User confirmed one username for paper Gateway/live Mobile. Official IB guidance
identifies competing logins as a session interruption path. Local logs show daily
restart success at 08:00, failed-login cooldown at 22:08 and successful full
relaunch at 22:13; they do not establish the initial disconnect or password-error
cause. Documented conditional separate-paper-login guidance and weekly auth in
[Gateway operations](ib-gateway-operation.md). No credentials/settings changed.
Receipts and one-session repair recipe: var/maintenance/ib-readiness-20261201/.

## Strategy calculation progress — 2026-12-01 (deployed)

Implemented shared Strategies/System progress panels with five-second status
polling, ordered refresh steps, named replay groups/dependencies, family stages,
elapsed/update times and explicit waits/failures. Health messages and saved report
banners use the same summary. Old attempts cannot appear active after restart;
malformed receipts and concurrent writers are covered. Freshness and all
publication, approval and execution guards remain independent.

Read-only current dependency impact inspected; all 15 strategy and 22 asset pins
validate. Focused progress/analytics/backup/resource/native regressions, lint and
documentation checks pass. Broader checks retain two unrelated existing test
failures (header fixture omits Strategy assets; handover fixture supplies a bare
object without list_proposals). Browser preview was blocked by local URL access;
composed page scripts and polling/render transitions pass automated checks.
Operator reported the old-process calculation-source guard in follow-up. Restarted
the identity-verified operator and dispatcher at 07:22 Asia/Shanghai; new operator
PID 44940, dispatcher 26032. Both pages return HTTP 200 with the new panel, and
the live Strategies layout/polling was verified in Edge. Research/watchdog are
running, the active error list is empty and no source file changed after startup.
Initial deployment verification reached 2/11 steps (listed daily prices). At
22:21 Asia/Shanghai the live queue has completed all 11/11 refresh steps and 3/3
replay groups; the current publication is through November 30 and no calculation
errors remain. Repeated refreshes retain the verified unchanged publication.
Receipt: `var/strategy-progress-deployment-20261201.json`.
[Contract](strategy-calculation-progress.md).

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
[Findings](../research/p424-data-gates-20261122-v1/report.md).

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
[Findings](../research/p424-listing-cases-20261122-v1/report.md).

## P4.24 global historical identifier capture — 2026-11-22 (complete)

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
[Findings](../research/p424-global-identity-20261122-v3/report.md).

## P4.24 identity refresh and global source discovery — 2026-11-22 (complete)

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
[Findings](../research/p424-identity-capture-20261122-v2/report.md).

## P4.24 bounded identity/schema capture — 2026-11-22 (awaiting WRDS login)

Froze the next 3,904-CUSIP / 40-batch identity capture and bounded global/CRSP
metadata discovery. The connection failed before any query; the saved WRDS
login file is absent, and the existing proxy route to WRDS was separately
verified. Retained the incomplete attempt and source hashes unchanged. No new
coverage, entitlement or return evidence was obtained. Offline capture/audit
guards are prepared; no publication or strategy change. Next: restore the local
WRDS login, then make an explicitly versioned capture with the same scope.
[Attempt and resume instructions](../research/p424-identity-capture-20261122-v1/report.md).

## P4.24 stock-source and identity qualification — 2026-11-22 (complete)

Verified all eight retained WRDS archive manifests and 74 payloads; checked all
232 original holdings snapshots across 29 funds against dated retained CRSP IDs.
Public source demand: 3,904 checksum-valid CUSIPs and 3,559 non-US ISINs, with
foreign, missing and conflicting cases preserved. No retained broad long CRSP
return panel: the broad extract is 64 raw-price sessions; the full-field pilot
has 11 securities and no positive delisting example. The older governed catalog
has 1,071 audited-with-limitations / 3,482 review / 803 unavailable entries and
requires a separate identity/return/action audit. It is not a certified total-
return or historical-availability panel.

Independent VGK pooled-series review passes eight sources while preserving the
old single-class exclusion and pooled NAV semantics. IWM June 2026 has one
checksum-valid but conflicting Marqeta CUSIP/ISIN, retained for event review.
67 focused tests and Ruff pass. Prepared exact bounded identity/schema refresh
and CIZ return/event rules; no downloads, licensed-row exports, publication or
performance test. Next: execute that bounded metadata/identity capture, then
qualify long return and action histories. [Findings](../research/p424-stock-sources-20261122-v1/report.md).

## P4.24 full equity-cohort holdings extension — 2026-11-22 (complete with VGK exclusion)

Operator authorized the next prerequisite. Freeze all 235 inventory filings
across 29 equity funds and eight report dates per fund; reuse retained source
bytes and the completed amendment/identity checks. Acquire missing original XML,
filing-index and public-day evidence with bounded serial SEC requests. Audit
identity, balances, unnormalized positions, vintage ordering and coverage;
retain exceptions and non-equity instruments explicitly. No price download,
portfolio backtest, publication or strategy change is part of this source gate.
Next separate gate remains long stock-return/action/delisting qualification.

Completed all 235 XMLs, 235 filing indexes and 50 public daily indexes (520
unique sources): 57 reused by reference and 463 newly captured, about 8.97 MiB.
One TLS EOF recovered on a separately recorded, single transport retry; no
HTTP-denial retry or certificate bypass. All prior manifests remain unchanged.
227 filings across 28 funds pass identity/accounting checks with zero balance
residuals. VGK's eight pooled-series filings remain withheld under the unchanged
single-class contract; the ETF class is present among corroborated sibling classes.
Three original snapshots contain small common-equity identifier gaps, retained
explicitly. Conditional vintage selection never lets a late old-report amendment
replace a newer eligible report. Historical runtime availability remains null.
52 focused tests, all 15 strategy / 22 asset contracts and Ruff pass. Next:
long stock-return/action/delisting qualification, with a separate versioned VGK
pooled-series contract and older holdings availability still required before
performance research. [Findings](../research/p424-holdings-20261122-v1/report.md).

## SEC contact declaration and P4.24 XML qualification — 2026-11-22 (complete)

Operator supplied the contact address for SEC request headers. Set the ignored
local ST_SEC_USER_AGENT, verify effective settings, and probe one frozen XML
before resuming the outstanding filing qualification. Preserve previous failed
receipts and frozen research manifests; no service restart or trading change.

Completed: configured the operator-authorized contact in ignored local .env;
one-file HTTP 200 probe allowed the nine-file frozen capture to resume in v2.
All nine XMLs/indexes and five public daily indexes now verify. Exact comparisons
show unchanged shares, values and weights in all three amendment pairs; only
lending disclosures, explanatory notes and amendment headers change. Lending
corrections affect 184 IBB, 975 IWM and 10 SOXX positions. All nine balance and
weight checks pass; original XML corroborates the three dated SPY controls.
Public-day evidence gives separate conservative original/amended decision dates;
historical runtime availability remains null, with no source publication.
41 focused tests and Ruff pass. Prior evidence is unchanged and v2 is sealed.
Next: broader full-cohort holdings and long stock-return/action qualification;
P4.24 strategy remains deferred. [Completed check](../research/p424-filings-20261122-v2/report.md).

## P4.24 filing amendments and SPY identity — 2026-11-22 (earlier partial checkpoint; resolved above)

Operator authorized the next prerequisite step. Freeze the three September 2025
IBB/IWM/SOXX original/amended pairs and the two SPY trust-name exceptions from
the retained inventory. Capture original XML, acceptance and public dissemination
evidence, compare positions and fund balances without replacing old vintages,
and qualify the dated SPY identity only to the extent primary documents support.
Retain raw responses and hashes; no price ingestion, backtest or strategy change.

SPY's January 26, 2026 name change is corroborated by retained sponsor/NYSE
notices and all three dated CIK/file/LEI controls. All nine SEC metadata records
verify; fund-information fields match for each amendment pair except accession,
and all balance residuals are zero. IBB's rendered note identifies lending-value
corrections; complete holdings equality and the other two amendment reasons are
not established. Original filings precede amendments by 229 days.
All 27 raw archive attempts returned HTTP 403; rendered pages and a bounded ZIP
probe did not supply original XML/daily dissemination evidence. Keep that gate
open, with all historical available_at values null. 21 focused tests and Ruff
pass. [Findings and remaining gate](../research/p424-filings-20261122-v1/report.md).
No backtest, publication, registered strategy or allocation change.

Subsequent diagnosis: saved 403 bodies identify an undeclared automated tool.
Effective ST_SEC_USER_AGENT is the project default without a contact address.
Correct that declaration with a real authorized contact, then probe one file;
IP-level filtering remains untested. This runner's recorded cadence was below
the published 10 requests/second limit. See the November 22 diagnosis in log.md.

## Research-plan resumption — 2026-11-22 (bounded inventory complete)

Operator asked where the research plan stopped and requested continuation.
Reconcile stale queue summaries against completed studies and closed operator
decisions, then inspect retained inputs and reusable contracts for P4.24's
direct-stock momentum prerequisites. Produce a bounded, hash-bound readiness
inventory and the next data-qualification step. Preserve the Alpha33 and stop
study dispositions; no performance search, registered strategy change or
allocation action is part of this prerequisite check.

Completed: verified eight retained SEC metadata prefixes, the prior filing
artifact manifest and both referenced WRDS archives (36 query responses). Found
235 SEC filings / 232 fund-report dates across all 29 equity funds, including
three amendments; two SPY trust-name mismatches remain withheld. Only 16 complete
XML snapshots are retained and the broad stock panel remains 64 raw open/close
sessions. No P4.24-ready fund is established; the strategy remains deferred.
All 15 executable pins, nine new inventory regressions and focused Ruff pass.
Documentation verification passes: 141 documents, 977 local links, zero errors;
all seven compact artifact hashes verify.
Reconciled current priorities/work order with closed studies. Next data task:
original/amendment and dated SPY identity evidence, then broader holdings and
stock return/action qualification. [Inventory](../research/p424-readiness-20261122-v1/report.md).

## Conditional FR25 review and archival — 2026-11-22 (complete)

Inspect the requested 80/20 conditional life-cycle strategy against the current
SOTA on matched dates, verify retained evidence, attribute gains/risk changes by
ETF and period, and trace current allocation blockers. Operator subsequently
requested removal from active monitoring because archiving incorrectly rejects
this historical-only strategy. Fix the lifecycle gate, verify retirement impact,
and archive through the guarded membership service; retain the frozen recipe and
research evidence. No retuning or allocation change.

Completed: the displayed comparison used different periods (conditional history
ends October 12; current SOTA reaches November 20). The corrected matched study
shows lower CAGR, a small Sharpe/drawdown improvement, and only 2/6 friction gates
passed; see the October 20 review. Current signal extension and the dynamic
allocation contract remain unsupported. Operator directed archival rather than
continued investigation or implementation of that strategy.

Fixed the shared lifecycle gate: replay support is required for monitoring or
restore, not archive. All role, dependency, retirement-review and concurrency
guards remain. Dependency preflight allowed archive with no downstream strategy
consumers; 20 shared assets continue, only conditional-snapshot-v1 becomes idle.
Guarded dashboard restart and the normal monitoring API archived the candidate
at membership revision 8. It is absent from Monitored; frozen report remains
HTTP 200 with the paused banner; allocation/SOTA control state is identical.
Restore remains blocked. 53 lifecycle/dependency/asset tests and focused Ruff
passed. Audit event: archive-fr25-conditional-20261122; local receipt:
var/audit/fr25-conditional-archive-20261122.json.

## FR25 per-holding trailing-stop rotation — 2026-11-22 (closed after operator review)

Operator reviewed the findings and closed this round on November 22. Retain the
compact evidence; no further research or deployment is scheduled. Allocated FR25
remains unchanged. Any follow-up awaits a new operator request and declared test.

Operator requests a research-only test of daily-close trailing stops, next-open
replacement using refreshed rankings, and exclusion until the next monthly
selection. Inspect pinned FR25/assets and audited coverage; predeclare fixed and
1m/3m/12m/5y adaptive thresholds, chronological selection, costs/delays and winner
dependence. Preserve allocated FR25 and all broker controls. Deliver a replayable
study with full-pool scope/coverage, matched controls and weakest-ETF inspection.

Completed on all 14 allocated-recipe candidates, audited through November 20;
no broader-pool portability claim. 107 monthly target decisions match exactly.
Eighteen stop candidates, chronological annual selection, cost/delay scenarios,
cash-exit ablations, buyhold/simple momentum controls, winner withholding and six
annual weakest-ETF inspections are retained. Selected adaptive CAGR/Sharpe is
10.54%/1.006 versus monthly 11.17%/1.023; no robust improvement established.
Tight stops help the recent correction by moving to cash, at substantial longer-run
return cost. Independent native checks and synthetic event/accounting regressions
cover the corrected cent-price and month-boundary pending-order conventions.
See [findings](../research/fr25-stops-20261122-v1/findings.md). No allocation change;
Operator disposition is recorded above; any new risk-budget hypothesis must be
declared separately. Generated exploratory paths are classified for routine retirement.
Final validation: 39 focused tests and Ruff pass; three native LEAN cases match
fills/fees/cash/NAV exactly. The P4.20 assessment deliberately retains its broader
supported-pool gap (`incomplete_evidence`); this scoped 14-member test cannot be
used as a larger-pool or promotion acceptance.

## Startup CLI progress — 2026-11-22 (Windows complete; Linux path needed)

Implemented ten numbered stages, native progress/activity indicators, elapsed
time and ten-second heartbeats during foreground commands, timestamped/color-coded
output, explicit warning/skip/failure results, and a final timing summary.
Plain logs append to `var/log/platform_startup.log`; `-StartupLogPath`, `-NoColor`
and `-NoProgress` control presentation. Percentages count stages, not predicted
time remaining; startup completion is distinct from analytics freshness.

28 focused tests pass, including isolated launcher runs in Windows PowerShell
5.1 and PowerShell 7, database/retention/operator failure boundaries, nonfatal
broker failures, silent commands, argument quoting, output draining and detached
pipe handling. Ruff and whitespace checks pass. Launch order, existing JSONL
events, service permissions and broker guards are preserved; no production
services were restarted or storage maintenance executed for validation.
No Linux/shell launcher exists in this checkout; its location was requested
before extending the same presentation there.

## Analytics sleep/resume recovery — 2026-11-19 (complete; deployed)

Investigate the 7,008-second monitoring interruption and distinguish automatic
post-resume verification from a failed calculation. Verify actual worker progress,
correct recovery state/message handling, and cover deferred/failed refreshes in
regressions without weakening freshness, publication or broker checks. Preserve
the existing feature-workspace changes and unrelated reconciliation output.

The captured incident was automatic verification in progress: operations/archive
lanes had recovered, research was publishing governed inputs, and strategy data
was current. Healthy post-resume verification now has an explicit warning banner
with pending/verified lanes and automatic-retry guidance. Real errors, stopped or
overdue workers, unknown worker state and stale strategy data remain errors;
health stays degraded until verification finishes. Deferred jobs cannot clear an
interruption, and the first recovery timestamp remains stable across later cycles.

96 focused tests passed (one explicit legacy ClickHouse integration test skipped),
Ruff and all 15 unchanged executable pins passed. Restarted the native operator
and dispatcher, then followed the new source-bound calculation through all nine
successful native LEAN validations, artifact checks and publication. Final served
readiness is OK, analytics errors are empty, all three lanes completed fresh
cycles and daily strategies are current through 2026-11-18. Receipts:
`var/maintenance/analytics-resume-20261119/`. The separate intermittent HTTP
timeout below remains open.

## Intermittent status timeout — 2026-11-18 (open; measured during refresh)

The shared-feature deployment's complete request log caught three simultaneous
20-second timeouts out of 225 requests during M1 report assembly: strategy
control, catalog and signals. Analytics status stayed available. The next round
recovered and post-publication checks passed 25/25. Shared document-query waiting,
SQL checkout and report serialization/CPU contention need timed/stack evidence
before selecting a fix. The single document-query slot and shared application
process are candidates, not proven causes. Keep freshness, hashes and broker
guards intact. See [incident and measurements](shared-feature-implementation-20261118.md).

## Shared-feature workspace implementation — 2026-11-18 (complete; deployed)

Operator approved production implementation of the measured bounded reuse.
Introduce an explicit per-decision workspace for technical features, trend
volatility ratios, base volatility and audited activity. Preserve arithmetic,
PIT/raw-adjusted contracts, all 15 strategy pins and independent native validation.
Verify exact historical/latest-target and portfolio parity, memory/cleanup and
disabled-reuse rollback; measure the native calculation path and deployed refresh.

Implemented bounded, explicit per-decision reuse with copied outputs, exact
window/parameter/Decimal keys, cleanup and uncached rollback. Serial A/B/B/A
mean fell 29.483 to 13.564 seconds (54.0%); all 655 historical targets and five
latest indicative targets matched. Four-worker native preparation fell 19.317
to 14.300 seconds, with all five full portfolio results identical. 143 focused
tests, Ruff, 15 unchanged executable pins and nine production native LEAN runs
passed. Fresh publication is served with six daily strategies current through
2026-11-17 and the existing conditional historical-only report preserved.
Full compute took 391.805 seconds versus the earlier 397.608 seconds; this is
an uncontrolled observation, not evidence of a large whole-refresh improvement.
The HTTP timeout above remains open. Benchmark copies are classified disposable;
automatic approval review blocked their cleanup (301 MB retained). See the
[implementation, validation and rollback contract](shared-feature-implementation-20261118.md).

## Shared-feature duplication profile — 2026-11-18 (complete; isolated prototype)

Trace repeated feature/provider calls across consumers on the verified published
120-date worker workload. Measure duplicate counts and exclusive timing, then
test calculation-scoped reuse in an isolated diagnostic process with exact output
parity and bounded memory. Preserve Decimal/PIT/input contracts and all pinned
definitions. No production deployment is part of this profiling session.

Found 10,080 technical requests for 1,680 unique inputs (sixfold), eightfold
trend-ratio reuse, fourfold audited-activity reuse and fivefold base-volatility
reuse. A/B/C/C/B/A trials averaged 62.19 seconds baseline, 45.04 seconds technical
reuse and 28.93 seconds four-provider reuse: 27.6%/53.5% reductions in serial
targets. Every run matched all 600 frozen decisions; exhaustive comparisons also
preserved Decimal flags. Broader reuse holds 43 results/~2.30 MiB per decision,
then clears its references. Source and strategy contracts remain unchanged.
All 86 focused tests, Ruff and the 15 pinned executable contracts passed. A
follow-up baseline control found timing drift in the plain path too, with
unchanged call counts and correctly restored diagnostic hooks.
Next implementation priority: an explicit bounded feature workspace shared by
strategy consumers, followed by full portfolio/native validation and actual
parallel-refresh timing. See [profile and reproducible trials](shared-feature-profile-20261118.md).

## Rust/PyO3 calculation experiment — 2026-11-18 (complete; retained opt-in)

Operator authorized a focused Rust/PyO3 experiment. Reprofile the remaining
numerical hotspots, select an explicit batched boundary, and compare native
outputs, elapsed time and memory against the existing Python reference on
verified published inputs. Keep the prototype opt-in and outside the deployed
calculation path until numerical parity, whole-workload value and the native
Windows isolation/lineage contract justify a migration. Preserve all strategy
pins, financial arithmetic, point-in-time semantics and independent validation.

Built a native Windows Rust/PyO3 relative-activity smoothing kernel. All 480 real
feature calculations and 600 strategy-date results matched exactly. The small
kernel benchmark is 11.8× faster including conversion, but serial target ABBA
means are 28.106 seconds Python versus 27.928 seconds Rust (0.63%, below observed
variation). No full-refresh benefit is demonstrated, so no production integration
was made. 71 experiment tests, three Rust tests and 54 related regressions passed;
Ruff/Clippy/format checks and all 15 executable pins passed. Next: bounded shared
technical-feature preparation and fresh full-refresh critical-path profiling.
(Opt-in Rust/PyO3 experiment files were discarded on 2026-12-07 per operator decision.)

## Measured platform optimizations — 2026-11-18 (complete)

Implemented dependency-scoped numerical reuse with fresh revalidation lineage,
compact latest/daily account views and startup migration ordering, bounded
operational connection pooling, optional small status/catalog responses,
coalesced dashboard requests, hidden-tab polling suppression, and per-decision
Alpha101/year-calendar reuse. Full APIs, pinned artifacts, availability timestamps,
native validation, paper defaults and execution checks remain intact.

Reloaded the native app and verified 72 concurrent endpoint probes without a
timeout. During calculation, median status/catalog/holdings/performance reads
were 1.50/1.29/1.71/0.12 seconds; holdings previously exceeded 30 seconds.
Status/catalog payloads are approximately 83/49 KB. All 33,733 capture hashes
verified; the compact path reproduced all 43 account NAV points and reset/tracking
boundaries. All 15 strategy pins passed. Targeted suites, including isolated
PostgreSQL transaction/recovery checks and JavaScript coalescing, passed.

First full optimized publication `5ea96d8...` completed in 397.61 seconds
(previously 482.29). All seven monitored strategy NAVs, benchmarks, allocations
and metrics exactly match the prior result on equivalent consumed inputs.
A read-only reuse rehearsal preserved 51,228 observations and all original
native evidence; the first live identity-only refresh timing remains unmeasured.
Final analytics errors are empty and strategy freshness is current.

No Rust/C++ dependency was added: the measured parallel target stages represented
only 3.9% of the former compute interval. Broader feature sharing, native-worker
setup amortization, process separation and a compiled-kernel experiment remain
follow-up options subject to measured end-to-end benefit. See the
[implementation results](platform-performance-profile-20261118.md).

## Platform profiling and optimization assessment — 2026-11-17/18 (complete; discussion)

Completed live wall/GIL sampling, approximately 130 seconds of telemetry, six
HTTP probe rounds, handler profiles and pinned calculation benchmarks. Report:
[platform performance profile](platform-performance-profile-20261118.md).
Evidence/diagnostic recipes: `var/maintenance/platform-profile-20261117/`.

Highest-impact finding: repeated complete calculations with unchanged consumed
file hashes/configuration and, in the latest comparison, unchanged frozen source;
only enclosing catalog batch identities changed. The latest recorded compute
interval was 482 seconds, 542 seconds including observed upfront preparation.
Holdings still timed out at 30 seconds reading full account history. Operational
PostgreSQL connection setup dominated warm performance-handler time; status and
catalog responses carried about 962 KB and 1.48 MB.

Five-recipe target benchmarks exactly matched 600 committed targets per run.
A process-local Alpha101 history-reuse prototype reduced mean serial target time
from 46.51 to 33.37 seconds (28.2%) in baseline/reuse/reuse/baseline order. FR25's
2,734-session accounting matched committed results in 0.45 seconds unprofiled;
51-ETF BroadTrend signals took 2.60 seconds with identical arrays and 701-session
NAV. No native-kernel or whole-refresh speedup claim. Cold model fits and browser
rendering remain unprofiled; short-lived restricted worker sampling was incomplete.

Discuss dependency-scoped reuse, compact account projections, bounded operational
pooling, smaller/single-flight UI reads, shared feature/calendar work, worker
separation and only then a small parity-tested Rust feature kernel. No additional
production code, strategy, worker settings, publication or broker-state changes.
Sampling/profiler outputs are disposable diagnostic artifacts after this compact
report and recipes are retained; they do not pin source bundles or model outputs.

## Strategy status timeout and performance — 2026-11-17 (deployed and verified)

Stack sampling proved full account-history reads (33,661 publications) occupied
both bulk DuckDB slots, blocking strategy status, signals and the analytics
watchdog. Added one independently bounded document slot (256 MB / one thread),
retaining manifest/hash/version verification. Catalog profiling also found 1,197
definition rebuilds and 174 retirement-directory scans per request. Read-only
catalog renders now use one verified definition inventory and one targeted
receipt scan; later requests and lifecycle writes still revalidate. Retirement
lookup for 31 paths fell from 4.45 seconds to 0.02 seconds in isolated profiling.

Guarded dashboard/dispatcher reload completed. Three concurrent-request rounds
under background refresh returned HTTP 200 throughout: allocation status
4.69–5.85 seconds (previously timed out after 25 seconds), catalog 3.64–4.91
seconds (previously exceeded 20 seconds), signals 3.36–3.72 seconds and allocation
attribution 1.14–1.74 seconds. Published strategies are current through November
16; worker-startup readiness remains visible. No timeout was extended.

Validation: storage/lifecycle/analytics suite 129 passed, eight environment skips;
final definition-scope/catalog/dependency suite 85 passed, including cross-thread,
changed-pack and exception cleanup checks. Reserved-lane regression holds both
bulk slots while verifying a real pinned Parquet document. Scoped Ruff and all
15 executable pins pass. Dependency/stack/served receipts:
`var/maintenance/strategy-latency-20261117/`. Existing local changes retained.

Next performance work: replace full-history scans for latest-account display
with a verified compact projection, then profile complete calculation phases.
No Rust/C++ rewrite or full-recalculation speedup is claimed by this repair.
Paper/live, approval, reconciliation and executable contracts remain unchanged.

## Actual PnL incident — 2026-11-10 (deployed and verified)

November 9 New York account history is missing because IB Gateway lost server
connectivity (2110), execution reads timed out and account-summary capture failed.
No valid account observation exists for that date. On November 10 reconciliation
recovered and EOD stored-price accounting caught up through November 9; its
cumulative CNH PnL is -47,253.29, separate from actual account NAV.

Fixed silent account-history gaps: the API reports missing capture versus missing
valuation per completed session, the chart shows the latest missing date/reason,
and account lines cannot bridge missing sessions, including a provisional live
endpoint. Endpoint NAV change remains available; path-dependent risk statistics
are withheld across gaps. Historical observations remain unchanged. A versioned
dashboard projection triggers republication. 61 focused tests pass, one explicit
legacy ClickHouse test is skipped; Ruff and all 15 strategy pins pass. Dashboard
and dispatcher reloaded with normal guarded scripts; final publication check is
passed with November 9 explicitly reported as missing. Evidence:
`var/maintenance/pnl-20261109/`. Operator then requested at least the latest
actual chart point. Fixed the incorrect dependency on strategy-preview readiness:
the account has its own validated cash/holdings/FX basis. Fresh marks produce a
live provisional point; same-session marks up to ten minutes old produce an
explicitly stale point timestamped by its oldest callback. Older marks, stale
cash, account/quantity/currency mismatch and missing FX still block valuation.
Strategy and execution guards remain intact.

Final validation: 88 tests passed, one legacy ClickHouse skip; Ruff, documentation
links and all strategy pins pass. Guarded reload completed. Verified the served
HTML/JavaScript with the actual API payload: November 10 account dot rendered,
NAV 816,511.61 CNH / comparison PnL -47,748.56 CNH at verification, explicitly
provisional/stale with oldest callback 23:42:26 Shanghai. Values update with
subsequent callbacks. November 9 stays missing; no historical NAV was fabricated.
Receipt: `var/maintenance/pnl-20261109/chart-verified.json`.

## Recovery backup checkpoint — 2026-11-10 (packaged and verified)

Operator requested commit and push of the completed recovery-only NAS transition,
startup fix, restore verification, retention guards and storage audit. Reviewed
the source/configuration/documentation/test changes and confirmed the recorded
96 passing tests with four skips; scoped Ruff passes again. Publish this verified
checkpoint on the existing master branch. The generated paper-reconciliation
snapshot is unrelated runtime output and remains outside this checkpoint.

## NAS recovery pruning — 2026-11-09 (NAS complete; local test-copy cleanup blocked)

Recovery-only capture and bounded retention are deployed. The final NAS inventory
at 01:36 Shanghai contains 83,588,643,997 bytes (83.59 GB), with an empty project
recycle subtree. Measured volume free space increased by 844,657,397,760 bytes
(844.66 GB), to 1,027,281,301,504 bytes. Retired 145 old restic snapshots and
2,148 redundant SQL generations, then purged the recognized retired backup files
from the NAS recycle share. Live repository checks passed with zero errors.

The replacement profile passed actual isolated NAS restoration on November8 at
23:01: 729,885 dependency hashes, 24 SQL table counts, portfolio controls, all
publication heads, 86 current report documents and NATS state. The first hourly
successor completed November9 at 00:35 and automatic retention kept one complete
snapshot, `249445d75c708a6bb14164edded50085ab38d363e49cf6fa1da2c9418ab8693a`.
It protects 162.94 GB of logical source; the update added 88.26 MB packed data.
The scheduler resumed at 01:37 and began its next routine capture. The recovery
key and acceptance receipt are hash-verified beside the NAS repository.

The startup hang came from synchronous SQL checkpoint/NAS preparation after a
maintenance writer pause. Platform services recovered at 19:21; the exact startup
command passed in seven seconds at 19:44. Recovery-only startup now performs only
the local interrupted-restore safety check. Backup IO stays in the background.
The served backup panel correctly identifies the retired SQL lane as included in
application recovery. Production is online; existing data/report warnings remain.

Validation: 96 focused tests passed, four environment-dependent skips, scoped
Ruff passed, all 15 strategy dependency contracts passed. The final narrow NAS
duplicate-lease pattern change also passed its three focused retention tests.
Evidence: `var/maintenance/recovery-pruning-20261108/`, especially `acceptance.json`,
`fresh-complete.json`, `nas-final.json`, the recycle retirement receipts and
`served-final.json`. Protected data, strategy pins and broker guards remain intact.

The disposable local test copy at
`D:/systematic_trading_data/recovery-pruning-restore-20261108` remains. Its services
are stopped and verification evidence is saved. The operator explicitly approved
deletion, but automatic approval review still rejected native PowerShell removal
before execution with "blocked by policy". Do not request approval again.

## NAS/storage audit — 2026-11-08 (complete; recovery transition completed above)

Operator clarified that NAS exists for laptop disaster recovery, with code from
Git, not the full research replay history. Measured 922.18 GB of NAS backup files:
764.53 GB across 2,146 SQL generations and 157.65 GB restic. The 3.76 TB processed
counter is largely 3.60 TB of repeated governance file names/hard links. Current
PostgreSQL is 10.42 GB and analytical Parquet 74.75 GB. Guarded plans identified
26.69 GB of superseded strategy/model files; no deletion occurred. Closed-study
planning respected the application's busy retention lock. All 15 dependency
contracts pass. [Audit, evidence and recovery contract](storage-audit-2026-11-08.md).

The recovery-only transition above supersedes the stale October19 SQL handoff
lane and broad research backup coverage. Local superseded models, old restore
workspaces, governance attempts and historical projections remain separate review
opportunities; the 26.69 GB planner result is not a local reclaimed-space claim.

## Research checkpoint — 2026-11-08 (packaged and verified)

Operator requested commit and push. Package the dated-identity findings, both
preserved Alpha33 pilots and their compact reports/charts, the decision to set
Alpha33 aside, and deferred P4.24 direct-stock momentum scope. Include versioned
runners/tests and hash-preserving attributes. Retain licensed WRDS source rows,
credentials and bulky replay bundles locally; exclude the generated paper-broker
reconciliation snapshot. All 35 focused tests pass. The 53 compact artifact hashes,
registered contracts and exact staged bytes for 72 new files verify. The package
contains 77 files, with approximately 2.30 MB of new retained evidence/recipes.
Existing Windows line endings are preserved for pinned runners. Commit/push this
verified package on the existing master branch.

## Direct-stock constituent momentum — 2026-11-08 (scoping complete; P4.24 deferred)

Operator set Alpha33 aside and proposed overweighting strong-momentum stocks and
underweighting weak stocks relative to an ETF's disclosed constituent weights.
Clarified that the intended portfolio holds stocks directly. Operator permits
deferring this idea until direct-stock research is ready. Recorded P4.24 in the
[research plan](signal-decay-and-alpha-plan.md#p424--direct-stock-constituent-momentum-tilt-deferred-prerequisites-first):
ETF-relative stock momentum tilt; actual ETF / untilted stock clone / tilted clone
comparisons; fixed/dynamic timing, cost/delay and winner-dependence checks.

The broad Alpha33 input is only 64 sessions of raw open/close, not an admitted
multi-month stock total-return/action history. Longer dated holdings and adjusted
returns, direct-share corporate actions/delistings and basket cost/replication
contracts must qualify first. Existing stock representations and backtest services
can be reused; no blanket claim that stock research needs live-trading readiness.
All 15 registered strategy contracts pass; no Alpha33 registered asset or strategy
consumer exists. Set Alpha33 research aside without deleting its evidence or
stopping shared publications. No new backtest or runtime change in this session.
[Decision receipt](../research/constituent-momentum-roadmap-20261108-v1/decision-and-reuse.json).

## P4.21 first constituent-alpha backtest — 2026-11-08 (complete; strategy discussion)

Operator explicitly instructed continuation through a new backtest, without
stopping at plumbing milestones. Prioritize inputs actually consumed by a
bounded price-only constituent-rank pilot using the retained, publicly dated
December 2024 SEC filings. Preserve unsupported holdings in coverage denominators;
no retrospective WRDS receipt-date availability assumption. Freeze protocol,
audit/publish required fields, run matched net controls and dynamic-rebalance
sensitivity, validate independently and prepare the weakest-ETF inspection.
Do not choose rules on pilot returns or claim fresh out-of-sample confirmation.
Discuss strategy results/choices after the backtest, not routine data checkpoints.

Frozen pilot: original cross-sectional Alpha33 (`rank(open/close - 1)`),
December 2024 public SEC holdings, March 3–May 30, 2025 evaluation. Compare
constituent aggregation with ETF-level Alpha33, 126-session momentum and unranked
controls on identical daily coverage. Monthly primary; daily and strict 0.40
target-change sensitivities; 5/10/20 bp with next-open/one-extra-session delays.
No training search, sign tuning, retrospective coverage relaxation or pristine
OOS claim. Price-only input qualification is separate from unresolved volume
governance; existing full-history audit verdicts stay unchanged.
Protocol: `research/p421-alpha33-pilot-20261107-v1/protocol.json`.

Completed the requested new backtesting. The first projection admitted only five
ETFs, so its top-six policies correctly remained in cash. Preserved that run;
no coverage gate or portfolio-size relaxation. A separately frozen data-only
amendment qualified and published one CRSP raw open/close panel keyed by permanent
security ID. This adds missing histories without splicing providers. The same-day
open/close ratio is invariant to a common split/dividend adjustment; ETF returns
still use the pinned adjusted histories. Of 173,702 admitted stock observations,
144,312 have corroborated overlaps and 29,390 are explicitly single-source audited;
496 conflicting overlaps and 61 non-trade closes remain excluded. All WRDS
responses remain local. Original catalog and registered asset versions unchanged.

The amended study supports 14 ETFs and completes 108 non-optimized net cases plus
one frozen-weight winner-removal diagnostic. March 3–May 30, 2025, primary 5 bp /
next-open: constituent Alpha33 monthly **−2.37%, Sharpe −0.286, DD 13.93%**;
ETF Alpha33 **−3.86%, −0.468, 14.58%**; matched momentum **−2.51%, −0.267,
15.15%**. Covered-pool buy-and-hold returns −2.35%; FR25 reference −0.50%.
Daily / target-change constituent policies return −3.95% / −4.10%, with much
higher turnover. All six primary cost/delay cases lose money; one extra execution
session materially changes the loss. These 63 reused sessions are development
evidence, not fresh OOS or a stable-Sharpe finding.

MDY is weakest over the full window (−1.38 pp contribution); monthly weakest
cases are IAT, MDY, XLV. Dated charts, states, fills and FIFO outcomes are prepared.
ITA contributes +1.96 pp; replacing its frozen weights with cash gives −4.34%.
Three independent native LEAN cases have zero daily NAV difference. Fifteen new
focused tests and thirteen identity regressions pass. No promotion or execution
change. Pause here for strategy discussion, as requested; do not tune this quarter.
[Report](../research/p421-alpha33-pilot-20261108-v2/index.html).

## MDY dated identifiers and receipt groups — 2026-11-07 (complete; gaps retained)

Following checkpoint push 18061ce, inspect dated CRSP security records for the
19 unmatched equity candidates in the December 2024 MDY control. Preserve the
cash row separately. Diagnose the VNOM CUSIP disagreement and seek retained
foreign-identifier evidence without ticker-only substitution. Assess mixed
receipt groups across the existing 29-fund coverage extract; no source admission
or historical-availability assumption follows from this diagnostic.

Corroborated VNOM's 2023 conversion with the Nasdaq notice and dated CRSP CUSIP
transition, preserving the stale identifier in the original holdings row. Eight
additional Bermuda/Cayman/BVI ISIN bridges pass documented numbering rules,
checksums and dated security identity. All nine new share/value pairs match the
filing exactly: 391 of 401 equity positions now have identity corroboration, with
ten foreign bridges still open. No source rewrite or strategy-input admission.

The selected VGK January 2022 control has 1,367 rows at the earliest receipt and
four later-dated rows spanning 45 days, representing approximately 0.25% of NAV.
Counts and weight sums reconcile exactly. No exact duplicate rows; 38 missing
CUSIPs remain missing. Twenty-four focused tests and Ruff pass. Next: remaining
foreign identifiers and independently supported dissemination/revision timing,
then portfolio completeness and broader price/activity qualification.
[Report](../research/p421-holdings-identity-20261107-v1/results.md).

## Research checkpoint and continuation — 2026-11-07 (committed and pushed)

Operator requested commit/push before continuing. Package completed P4.21 source
qualification, retention guidance, recipes and tests; preserve exact receipt
bytes across checkout. Keep credentials, licensed raw extracts and the generated
paper-reconciliation snapshot local. After push, resume the dated identifier and
holdings-completeness checks without changing strategy or execution authority.

Checkpoint validation: 140 focused tests, Ruff and all 88 artifact hashes pass.
The 153 new compact files total approximately 0.71 MB. Exact-byte Git attributes
protect hashed receipts and recipes; credential scanning found no matches.
Commit 18061ce was pushed successfully to origin/master before research resumed.

## WRDS holdings coverage — 2026-11-07 (complete; qualification remains open)

Freeze a bounded discovery/coverage extract for the existing 29 equity ETFs,
using dated fund identifiers and fund/portfolio mappings. Inspect report dates,
vendor receipt dates, weights and duplicate ranks; retain full source results
locally. Compare one December 2024 MDY snapshot with the already-retained filing.
No inferred historical publication date or strategy replay.

All 29 fund candidates have dated vendor mappings and holdings coverage: 2,012
portfolio/report dates, December 2020–September 2026, across 2,518 receipt groups.
There are 18 absent snapshots in the 29-by-70 report grid. MDY's December 2024
control has 382 unique identifier matches to the retained filing; every matched
share count and market value agrees exactly. Eighteen foreign identifier bridges,
one US CUSIP mismatch (VNOM), and the additional CRSP cash row remain explicit.
Multiple receipt dates, rank ties and vendor-vintage availability still require
qualification. Fifteen focused holdings tests and Ruff pass; all raw extracts
stay local. [Report](../research/p421-wrds-holdings-coverage-20261107-v1/results.md).

Next pipework: resolve those dated identifiers, verify portfolio completeness
across receipt groups and establish vendor dissemination/revision semantics.
Existing daily volume discrepancies and broader price/lookback qualification
remain separate gates. No constituent-alpha replay or investment decision.

## WRDS historical holdings access — 2026-11-07 (complete)

Continue pipework by inspecting the already-visible CRSP mutual-fund schema,
actual read access and report/effective-date fields. Reuse the saved read-only
TLS connection and retain every query/response locally. Scope any subsequent
fund lookup to the existing 29-equity-fund cohort. No portfolio data is admitted
from a holdings date alone; preserve vendor receipt and publication distinctions.

Actual reads pass for holdings, dated fund names, fund headers, fund summary and
dated fund/portfolio mappings. Retained eight query responses including 29 table
descriptions and 399 column descriptions; no holdings rows extracted in this
access check. Four scope/constant-query tests and Ruff pass.

## FIX missing-minute diagnosis — 2026-11-07 (complete)

All three direct minute queries reproduce the original Alpaca record multisets
exactly. IBKR has 6,359 additional shares on February 7 and 3,118 on February 4;
CRSP agrees with both IBKR daily totals. Full-day pagination does not explain the
gaps. Their upstream cause remains unknown; no source replacement or tolerance
change. [Report](../research/p421-fix-minute-gaps-20261107-v1/results.md).

## Early-close CRSP/SIP discrepancy — 2026-11-07 (complete)

UTHR July 3, 2024 has exact Alpaca/IBKR agreement: 7,635 eligible trades, 281,294
shares, matching price/size/condition multisets and every clock bucket using the
actual 13:00 New York close. CRSP differs. One diagnosed outlier does not qualify
either source generally. Isolated native evidence publication/readback passed.
[Report](../research/p421-crsp-early-close-20261107-v1/results.md).

## System health incident — 2026-11-07 (repairs deployed; catch-up/evidence gaps open)

Investigate the operator-reported degraded System services using the robustness
review playbook. Capture current health, dependency/worker failures, queue,
broker reconciliation, backup and disk evidence; repair authorized operational
faults and verify the served health after recovery. Preserve ongoing research,
pinned contracts, data-quality exclusions and paper/live execution safeguards.

Scope extended by the operator: inspect calculation invalidation against the
actual strategy-consumed historical symbols, fields and dates. Distinguish
append-only observations, revisions to consumed history, unrelated catalog/code
changes and material model inputs. Preserve provenance and fail-closed trading
readiness while reviewing unnecessary full recalculation.

Deployed typed transient-acquisition retries, a 120-second acquisition budget
before strategy work, and explanatory benchmark health. Restarted the guarded
operator and requeued 82 old transport failures with retained receipts. Native
infrastructure and paper API are healthy; reconciliation matched. Daily coverage
advanced from 2,644 to 2,728 of 3,133 candidates. Source-change failure cleared;
the application's conservative replay is still running and trading's common-batch
gate remains closed until publication. HYXU, historical benchmark evidence,
quarantined histories and email configuration remain unresolved.
[Incident record](system-health-2026-11-07.md).

## Calculation invalidation — 2026-11-07 (review complete; redesign pending)

Verified 441 catalog changes with unchanged recorded base/M1/BroadTrend input
files. The only source delta in the prior FR25 model request was the independent
SIP-volume pilot; all 131 prior monthly fits were reused, but schedule/replay work
still repeated. Added `scripts/audit_calculation_invalidation.py` and four focused
tests. Independently pinned scopes are disclosed separately. Next: shadow-tested
exact-input compatibility receipts shared by calculation/publication/trading,
then append-only continuation and revision-directed replay. Do not remove current
batch checks or introduce arbitrary numerical tolerances.
[Design, migration and acceptance](calculation-invalidation-review-2026-11-07.md).

## CRSP dated-identity and daily comparison — 2026-11-07 (complete with exclusion)

Retained 2,783 daily rows locally. Nine dated security matches cover 2,277 sessions;
253 WSO Class B rows remain separate and 253 FLEX rows remain unjoined pending a
retained CUSIP/ISIN bridge. The SEC bridge download returned 403. All matched
closes meet the existing half-cent diagnostic and all 24 dividend dates/amounts
agree. Volume disagrees on 798 days versus SIP. Licensed raw rows stay outside
Git. Isolated native publication/readback passed; historical available_at is null.
[Report](../research/p421-crsp-qualification-20261107-v1/results.md).

## Five large SIP-volume discrepancies — 2026-11-07 (complete)

The five frozen cases have complete Alpaca trade reconstruction and independent
IBKR tick controls, including terminal pages and exact backward-tail checks.
Alpaca/IBKR volumes agree for RPM April 29 and UTHR June 21/25; the two FIX cases
disagree. All five Alpaca trade totals equal their daily bars. Source archives
and the initial unavailable-Gateway receipt remain local. Isolated native
publication/readback passed. [Report](../research/p421-large-volume-20261107-v1/results.md).

The operator then clarified the stopping rule: continue data acquisition,
reconciliation and database preparation autonomously; stop for investment
decisions or new strategy discoveries. Ask only for access or other required
decisions that cannot be resolved from existing authorization and evidence.

Across these four checks, 41 focused tests and Ruff pass. No active catalog
admission, registered input migration, historical-availability invention or
strategy replay. P4.21 remains data-blocked: field-specific volume discrepancies,
the FLEX identifier bridge, historical holdings/membership, decision-time
availability and qualified lookback coverage are still open. Next pipework is
the remaining identifier/holdings evidence and source-definition resolution;
these checks do not authorize a blanket source swap or another strategy search.

## Ten-stock SIP-volume pilot — 2026-11-07 (complete)

The ten-stock SIP-volume pilot is complete for February 27, 2024–February 28,
2025: 2,530 stock-days, with 2,480 newly captured daily bars and 50 prior rows
reused with original hashes/timestamps. All sessions are present; no fill or
source replacement. The native analytical store contains a separate, versioned
field-audit publication with every observation/document hash verified. It is not
admitted to the active history catalog or any strategy input.

Median absolute volume difference versus the pinned history is 0.006888%, but
five observations differ by more than 1%: RPM April 29 (+11.1644%), UTHR June 25
(+7.4032%) and June 21 (+2.8303%), FIX February 7 (−1.5548%) and February 4
(−1.0672%). Only 21 of 2,530 volumes match exactly. These are descriptive
comparisons, not acceptance tolerances; which source is correct remains open.
The wider window therefore does not inherit the five-day sample's small residuals.

All closes are within $0.005 of prior IBKR RTH bars; 2,529 are within that
diagnostic versus published raw closes. FLEX October 18 retains a
−$0.005001525878906 published residual, without widening the threshold.
All split multipliers are one; 24 retained dividend records and no split records
appear in the window. This does not independently certify action completeness.
Current broker identities match, but historical identity and availability reviews
remain open. Historical available_at stays null for all 2,530 observations.

32 focused tests, Ruff and dependency preflight pass. Two failed transport receipts
and the one successful new response remain local. Existing catalog, registered
assets, consumers and paper/live guards remain unchanged. No strategy replay.

**Stop for discussion.** Proposed next item: freeze the five largest percentage
volume discrepancies above for Alpaca trade reconstruction and independent IBKR
full-day tick controls. This is a diagnostic selection after the pilot, not random
validation or a new qualification threshold. P4.21 remains in data qualification;
its constituent-alpha backtest has not started. Historical holdings/membership,
dated identity and decision-time availability are separate remaining gates.
[Pilot report](../research/p421-sip-volume-pilot-20261107-v1/results.md).

## Fourteen volume-rounding exceptions — 2026-11-07

The 14 preidentified volume-rounding exceptions are now fully compared. Across
seven stocks, 307,092 Alpaca trade/reference records reproduce all 14 archived
daily volumes and all 4,289 returned minute volumes exactly. The 1,916 absent
minutes contain 550,359 eligible shares but no price-eligible trade. Tape-specific
NYSE/Nasdaq rules and update states were declared before acquisition. No update
flags appeared; historical correction/publication timing remains uncertified.

Three preselected independent IBKR controls also agree exactly on full-day
volume and condition-size multisets: CSL February 26 (249,124 shares), FIX February
25 (889,484), and MANH February 27 (464,873). Backward boundary checks pass. These
three controls do not independently qualify the other eleven stock-days. Regular-
hours clock buckets differ by 2,538 shares for CSL and 100 for FIX across the
16:00 boundary; whole-day totals agree and source clocks remain unchanged.

All 14 published-history residuals remain 52–184 shares, at most 0.049799%, with
no exact or nearest-100 match. Their cause remains unproven; no truncation rule,
fitted multiplier or acceptance tolerance was introduced. Existing data was not
overwritten. Ninety-two new payloads, 18 prior payloads and pinned published inputs
verify; 17 focused tests, Ruff and whitespace checks pass. Source responses and
failed-request receipts remain local. No new publication or strategy replay.

**Stop for discussion.** Recommend a versioned, audited SIP-volume pilot for the
frozen ten-stock history, preserving the old series and its residuals. Declare
full-day eligibility, corporate-action basis and decision-time availability before
admission; regular-session inputs need a separate clock contract. This is a
proposed next item, not automatic qualification or publication.
[Fourteen-case report](../research/p421-volume-exceptions-20261107-v1/results.md).

## CSL full-day trade reconciliation — 2026-11-07

The full-day CSL trade reconciliation is complete for February 24, 2025. Alpaca
eligible SIP trades and IBKR historical ticks each contain 14,669 trading records
and 413,821 shares; Alpaca's daily bar matches exactly. Published daily history is
413,800, a 21-share residual compatible with nearest-100 rounding on this day.

IBKR's 223,314-share all-hours bar total equals its ticks after excluding vendor-
flagged activity: 162,920 odd-lot shares, 6,501 average-price shares and 21,086
extended-hours prior-reference-price shares. Every one of its 931 minute bars
matches the corresponding unflagged ticks. This refines the earlier short sample:
71 flagged records are not odd lots. Alpaca's 242 returned minutes all match trade
volume; 205 omitted minutes have 36,439 shares but no price-eligible trade. Their
volume explains the entire minute-to-daily gap. Do not fill absent prices or
replace published activity with filtered IBKR bar volume.

All clock-bin volumes and condition-size multisets match across sources. Exact
second/price/size comparison retains 164 differences: exploratory diagnostics find
153 one-second shifts and 11 price differences of $0.0001. Source values remain
unchanged; these are not a new tolerance or unique trade-identity proof. No update
flags appear in Alpaca's snapshot, which does not prove historical corrections or
publication availability were absent.

Twenty-two new payloads, 18 prior payloads, runner hashes, pinned publication
inputs and an independent 1,001-tick backward boundary check verify. Twenty-three
focused tests and Ruff pass. An IBKR farm interruption resumed from verified
completed seconds; Alpaca's initial overly strict zero-size marker check was
corrected and saved responses revalidated. All failures and raw source responses
remain local. No publications, strategy replay, subscriptions or orders.

**Stop for operator discussion.** Proposed next item: apply the same declared
activity checks to the original sample's 14 stock-days unexplained by nearest-100
rounding, retaining exact residuals and no fitted tolerance before deciding
field-specific qualification. The wider history remains unqualified.
[Full-day report](../research/p421-csl-trades-20261107-v1/results.md).

## Alpaca historical SIP sample qualification — 2026-11-07

The authorized Alpaca/IBKR source comparison is complete. Credentials were read
from the operator's ignored `.env`; no secret values were displayed or copied.
The frozen ten-stock/five-session SIP sample returned 50 daily bars and 13,878
minute bars. All 50 closes match the pinned published histories within half a
cent; daily-volume residuals have median 0.006373% and maximum 0.049799%, with no
exact matches. Nearest-100 rounding is compatible with 36/50 only. This is source
inspection evidence, not a new volume acceptance threshold or publication.

IBKR older history also works: 1,004 CSL ticks, five regular-hours daily bars,
five all-hours daily bars and 931 minute bars returned to completion. In the
33 complete minutes of the tick sample, IBKR minute volume equals tick volume
excluding its flagged odd lots (12,918 shares versus 24,441 total). Alpaca volumes
match all 23 common minutes exactly; its ten absent minutes contain only flagged
odd-lot ticks. This supports an aggregation/eligibility explanation in this
interval, not full-day certification. Current MANH/SPY frozen quotes explicitly
require additional API permission (10089); billing packages remain uninspected.
The earlier session/IP errors did not recur; operator reports no other live
session and the reason for recovery is unknown.

All 18 payload hashes across ten attempts and pinned comparison inputs verify;
35 focused tests, Ruff and whitespace checks pass. Raw responses remain locally
archived outside Git, with replayable inspection runners. No shared provider,
strategy, order, subscription or publication changed. Volume qualification remains
open. Proposed next item is a predeclared full-day CSL trade-level reconciliation
for February 24, 2025, including conditions/corrections and session boundaries.
**Stop for the operator discussion before that acquisition or database expansion.**
[Completed source comparison](../research/p421-alpaca-access-20261107-v1/results.md).

## Consolidated U.S. source alternatives — 2026-11-07

Complete. Reviewed official vendor documentation. Recommend a bounded Alpaca
historical SIP test: its FAQ permits queries ending at least 15 minutes ago on
the free plan, with history since 2016. Set `feed=sip` explicitly and verify actual
access. Massive Developer ($79/month individual plan, ten years of trades) is the
paid fallback. AlgoSeek's daily product exposes full-day, market-hours and FINRA
volume, but the exact small extract needs pricing; its advertised $1,500/month
full TAQ product is unnecessary for the initial check. Account access, corrections
and delivered data quality remain unverified. Retained the sourced shortlist and
reused the frozen 50-stock-day request. No accounts, purchases, vendor contacts,
new market data or publications. Stop for source discussion before acquisition.
[Source shortlist](../research/p421-source-alternatives-20261107-v1/results.md).

## Tushare U.S. volume source assessment — 2026-11-07

Complete. Official U.S. daily endpoints expose OHLC, volume, amount and VWAP;
the reviewed U.S. catalog provides no documented trade-level consolidated
venue/sale-condition/session contract. Current token returned all five CSL dates
(February 24–28, 2025) from `us_daily`. The next request explicitly hit a one-call-
per-minute limit; `us_daily_adj` explicitly denied permission. Stopped on those
responses. An initial HTTPS transport failure is retained separately.

Kept the five source rows, API errors and query/hash receipts locally. Existing
token reader and HTTPS reader reused; bounded Windows HTTPS POST passed the token
only via stdin. Ten tests, Ruff and all source/runner hashes pass. No shared
service/asset changes, new publications or strategy use. Tushare is a limited
daily cross-check candidate, not an established TAQ substitute. Stop for
discussion; the bounded CRSP comparison remains next.
[Assessment](../research/p421-tushare-access-20261107-v1/results.md).

## WRDS local connection and source access — 2026-11-07

Complete; verified November 7 at 17:12 Asia/Shanghai. The operator completed
phone authentication. Saved the standard Windows password file outside Git and
verified read-only reconnects through the existing local HTTP proxy, with
end-to-end certificate verification. Initial/reconnect failures are retained;
credentials were not printed and runtime dependencies were not changed.
CRSP annual `dsf_v2`, `dsenames` and `stksecurityinfohist` actual reads pass.
TAQ 2024/2025 raw-schema usage is absent; both February 24, 2025 consolidated
trade/master view reads explicitly fail with insufficient privilege (42501).
Fourteen focused tests and Ruff pass. Nine source metadata/result payloads and
two denied-query receipts are archived locally and their hashes verified.

The operator also requires local retention of every WRDS extract. Prepared
`D:\systematic_trading_data\source-archives\wrds` and recorded query/hash/version
receipt requirements and protection of the sole retained source copy. No market
data downloaded, qualified or published. Stop for discussion. Next: the frozen
50-stock-day CRSP comparison and field definitions; TAQ session decomposition
needs additional source access. [Setup record](../research/p421-wrds-access-20261107-v1/results.md).

## P4.21 volume/session contract and source qualification — 2026-11-07

Complete. Verified 2,530 matched rows: split multipliers are one and published
raw volume equals source volume. Fixed 0.01/1/100 scaling cannot reconcile the
series; per-name fitted constants still leave 43.6%–77.7% 99th-percentile errors.
The 759 all-hours controls remain below published volume. Defined a proposed
consolidated activity contract with explicit volume eligibility and session/
publication/capture cutoffs; same-day after-hours volume fails a close cutoff.
Four bounded historical Nasdaq requests returned zero rows; the recent control
returned three. Asset-pool reuse review and dependency preflight are retained;
no registered inputs/shared services changed. Prepared a 50-stock-day matching
source request, pending source access. Thirty-two focused tests pass. Stop for
discussion; zero new publications and prior reviews remain in force.
[Definition and source report](../research/p421-volume-contract-20261107-v1/results.md).

## Economic and EIA recorder transport recovery — 2026-11-07

**Complete; verified November 7 at 14:23 Asia/Shanghai.** Economic and EIA
recorders now share bounded transient retries and verified Windows fallback.
105 focused tests, dependency preflight and all nine native checks passed.
All 16 missing November 6 economic snapshots passed audit (2,592/2,592 total);
both EIA products are clear, with unchanged petroleum contents retaining their
original first-seen boundary. Calculation
`21e223e286c5d7a4c4199eec9f3a025d2f8d48d5b23e587e1aaa6d2d4c45d1a6`
and serving `433baec48a7dbd6f58c82f7b22cbad70e28c96ceb1d98ecff006d0b1e11c3d63`
are published. All ten retained NAV arrays and current allocations equal the
preceding publication. Normal launcher restarted dashboard/dispatcher; served
errors are empty, strategy freshness is current, and price/NAV/allocation
comparison dates reach November 6. Exact source identity, raw captures,
vintage/first-seen semantics and publication/broker guards remain enforced.
Evidence: `var/maintenance/recorder-transport-20261107/`.

## Governed strategy assets and mandatory retirement checks — 2026-11-07

**Complete; verified November 7 at 13:08 Asia/Shanghai.** The 22-asset catalog maps
all 15 composites, validates pinned inputs and recorded reuse reviews, and derives
signal monitoring from demand. BroadTrend publishes its separately computed daily
signal history; legacy diagnostic gaps are explicit. Archive/retirement impact,
asset lifecycle CAS/idempotency, catalog/API and future development rules are in
place. 201 tests passed (one existing optional integration skip); Ruff and page
scripts pass. All nine native checks passed on attempt 1. Calculation
`77c285cc44f96e270295198ee2ac00636c074c0851e986a0a30c4d1c2da232d7` and serving
`6c5c6e6547f34a8223f84cf6f5329dfce8a2daa36641ba3003da0fb56fc9cdc8` are published.
All ten retained reports' full NAV and current allocations match the preceding
publication exactly. API/browser verify 21 required assets, 14 automatic signal
entries, BroadTrend through November 6 and its 260-session GLD inspection. The
retirement blocker and archive dialog (19 continuing/two idle) work; preview was
cancelled without saving. Membership remains 7 and asset lifecycle 0. No reported
calculation errors; allocation comparison remains November 6. Dashboard/dispatcher
PIDs 23940/31428 run normally; operations warmed, research/archive startup continues.
Evidence: `var/maintenance/strategy-assets-20261107/`. Paper/broker authority is
unchanged. Legacy missing diagnostics and BroadTrend's insufficient prospective
effectiveness evidence remain explicit, not silently classified healthy.

## Strategy dependency and retirement safeguards — 2026-11-07

**Complete; verified November 7 at 12:23 Asia/Shanghai.** The application now
registers all 15 executable contracts, recipe ancestry, shared services, required
benchmarks, continuing-monitoring dependencies and optional comparisons. Pinned
definition checks, dependency preflight and lifecycle CAS guards fail closed;
calculation publications retain their registry snapshot and resolved receipt.
M1/FR25 schedules its internal USD reference replay even after the older reports
are archived, preserving their archived reports and monitoring state. The new
Strategies panel/API and CLI show active and archived transitive consumers and
archive/modification/recipe-removal impact. No funding or execution authority is
added, and disposable generated artifacts remain governed by selective retention.

235 focused tests passed (two existing optional integration skips), Ruff and
assembled page scripts pass. Nine native cases passed; M1 required one bounded
retry on its identical frozen manifest after the recurring LEAN cloning error.
Failed evidence is retained; engine/cache investigation is a separate reliability
follow-up. Calculation `7a167fe9eac3de655e649ab20edda5bfd5d985833266b1ea85b5e2d29b4eeded`
and serving `58c4eeb7c93064d59dbe2299c30742fe25a1c62f95b7513002e4723df6cd350a`
are published. Browser/API verify the legacy-base retirement blocker covers five
protected and six archived consumers. No dependency/calculation errors; prices,
NAV and the allocation chart remain November 6 with `strategy_stale=false`.
Dashboard PID 2704 and dispatcher PID 30160 are running. Operations warmed;
research/listed acquisition and archive startup work are still initializing.
Evidence: `var/maintenance/strategy-dependencies-20261107/`.

## Operator alert rendering and allocation NAV cutoff — 2026-11-07

**Complete; verified November 7 at 11:56 Asia/Shanghai.** Alert JavaScript is now
inside its script tag. The USD-only calculation path independently publishes
audited observed FX; M1-only revisions also track FX and reject a changed FX
publication during replay. A truncated CNH conversion now has an explicit warning.
148 focused tests passed (one legacy ClickHouse integration test skipped), Ruff
passed and all four assembled scripts compile. Nine native parity cases passed
without differences. Calculation `24baa3fe16ef1eed388863161a948642afe3c261b80ec8d1f9a69bb6269df211`
and serving `cf1e2605ae3a735a015ec0a98441af6148047e1e0cb2b77961405c954e0243fa`
are published. After guarded restart, API and browser both show the allocation
chart/FR25 period through November 6; no visible JavaScript and no calculation
errors. Dashboard PID 25628 and dispatcher PID 6848 are running. Evidence:
`var/maintenance/operator-display-20261107/`. Allocation and execution authority
are unchanged. Broader dependency safeguards continue in the item above.

## November 6 strategy update timeout — 2026-11-07

**Complete; verified November 7.** The USD factor's separate ALFRED acquisition
timed out before replay. Added bounded retries, explicit DTWEXBGS/vintage error
context and one same-URL native Windows HTTPS fallback after transient retry
exhaustion. Native curl/Schannel succeeded where repeated urllib probes failed.
Both transports preserve configured proxy routing and certificate checks;
partial/oversized output is rejected before raw capture. Vintage audits and
publication hashes remain enforced. 41 focused tests and Ruff pass.

USD vintage November 5 was published for the November 6 signal close; its latest
underlying observation remains October 30 under the unchanged freshness rule.
Application revision `883587fa22171fb80760e0782b919043f4d2cf851e6f60496293d7b690dd9805`
completed with nine successful native parity cases. After guarded restart,
served version `3ccd28723c611180ae07e734031ad5a88db753d7e96b4c169021799a3bb327ed`
reports expected/prices/NAV November 6, `strategy_stale=false`, and no calculation
errors. Dashboard and dispatcher are running; normal app-owned acquisition resumes.
Evidence: `var/maintenance/strategy-timeout-20261107/`. No strategy, allocation,
approval, reconciliation or broker-environment guard changes. All six current
reports, including BroadTrend, now reach November 6. Conditional FR25 remains
October 12 historical-only; the broader stock-coverage backlog is separate.

## Strategy daily refresh incident — 2026-11-06

**Complete; verified 2026-11-07 00:26 Asia/Shanghai.** Added bounded verified-TLS
HTTP retries for issuer/economic reads and fixed the shared price publisher
dropping issuer admission metadata. Refreshes revalidate the original contract;
current prices cannot hide a missing published admission. XLE was reacquired,
audited and published; the M1/14 loader accepts all constituents through November 5.
Economic coverage is 2576/2576 with no recorder failures. 113 tests and Ruff pass.

Application calculation `61c94f2f35e4815b529ffac7b6dcc43effd374818468a3d8d773768b03f96a7e`
completed; all nine native cases pass parity. One LEAN risk-parity attempt failed
in `ObjectActivator.Clone`'s concurrent dictionary cache; its distinct bounded
retry passed 2727 NAV observations, 1823 fills and 131 decisions without differences.
The failed receipt remains intact; engine binaries and completeness gates unchanged.
Investigate that engine cache race separately if it recurs.

After guarded dashboard/dispatcher restart, served version
`853ba4a8949f87fccfec220152d23c394e12619f0a84fca3b636431e10ab8f3e` reports no
calculation errors, expected/prices/NAV November 5 and `strategy_stale=false`.
Five current strategy reports advanced to November 5. BroadTrend remains November 3
on its separate catch-up path; conditional FR25 remains an explicit October 12
historical-only report. Broad listed-stock coverage remains degraded and continues
normal acquisition; this is not whole-platform health acceptance. Evidence:
`var/maintenance/strategy-refresh-20261106/`. No allocation, approval, reconciliation
or broker-environment guard change.

## P4.21 independent broker history reconciliation — 2026-11-06

Complete. Restored access returned 20 complete primary series (ten stocks,
253 matched sessions each) and three all-hours controls. 2,529 of 2,530 closes
agree within half a cent; MANH differs by one cent on June 24, 2024. Maximum
adjusted daily-return difference is 0.414 bp. Broker regular-hours volume is
31.5%–68.7% of published volume at the per-stock median; all-hours controls
reduce but do not resolve the gap. Preserve volume and opening-price definition
reviews, historical continuity and earlier source dispositions. Zero new
publications. Twenty-six focused tests pass. Stop for discussion; next item is
field-specific volume/session qualification, with closing-price evidence retained.
[Reconciliation report](../research/p421-ibkr-reconcile-20261106-v1/index.html).

Checkpoint packaging verified: retain compact evidence, runners and tests in
Git with byte-preserving attributes for hashed files. Rendered reports and raw
broker/private receipts retain their existing local-storage policy.

## Local startup repair: PostgreSQL service control and recycled PIDs — 2026-11-06

**Complete.** Startup failed three times with "Stop local services first:
market_data_recorder PID is running", and the stop script then tried to stop
`postgres (8052)` (access denied). Root cause was PID reuse, not PostgreSQL
unavailability: `var/run/market_data_recorder.pid` still held PID 8052 from the
previous session, which by then belonged to a `postgres.exe` backend. Liveness-only
checks treated it as a running recorder.

Startup now manages the PostgreSQL Windows service as a dependency:
`postgres_service.ps1` starts a stopped service, asks Windows for administrator
permission once through the standard UAC prompt when the shell is not elevated,
and after a failed authenticated read probe restarts the configured service once
within a bounded timeout before startup stays blocked. New `service_process.ps1`
proves process identity from process name and, when readable, the command line;
recorder start/stop, the watchdog, NAS-sync guards, database-sync worker lifecycle
and local recovery ignore proven-recycled PIDs, remove their stale PID files and
refuse to stop unverified processes. Startup also resumes recorder recovery after
a normal start. The watchdog reports a native PostgreSQL service detail, treats
Docker/ClickHouse as optional for the parquet backend, and no longer aborts on the
retired Docker CLI.

Verified end-to-end: `start_local_platform.ps1` completed (exit 0) with the
PostgreSQL service running and reads ready, database prepare `local_only`
(optional NAS `operation.lock` still present), IB paper API and operator health
HTTP 200, dispatcher, recorder and recovery running, and the watchdog reporting
`postgres_transactional ok (service postgresql-x64-18: Running)`. 71 focused tests
pass (8 skipped); Ruff, PowerShell parse and documentation-link checks pass. The
watchdog still correctly reports the genuine pending strategy refresh and stale
reconciliation state, not a startup defect. No trading, approval, promotion or
live-authority change. Evidence: `scripts/postgres_service.ps1`,
`scripts/service_process.ps1`, `var/log/platform_operations.jsonl`
(`postgres_service_running`, `postgres_ready`),
`var/run/local_platform_watchdog.state.json`.

## P4.21 ten-holding qualification pilot — 2026-11-06

Evidence checks complete. All ten pass filing anchors, current broker ISIN
matching, full-window completeness and the December valuation check. Zero new
histories qualified. IBKR historical data returned error 162 about a trading
session connected from another IP. Public Nasdaq queries returned no required
history. Restore historical-data access and run the prepared ten-stock extract
before resolving prior reviews or publishing. Stop for discussion.
[Pilot report](../research/p421-ten-qualification-20261106-v1/results.md).

## P4.21 remaining MDY coverage assessment — 2026-11-05

Complete. Of the 329 positions, 295 have full published windows and account
for 71.84% of MDY equity value. Six have complete comparison candidates
(0.87%), four have documented later-ticker candidates (0.68%), and 24 lack
window records in the checked publications (5.12%). Existing reviews remain
in force. Discuss a ten-holding qualification pilot from the complete group.
[Weighted inventory](../research/p421-mdy-inventory-20261105-v1/results.md).

## P4.21 MDY constituent price audit — 2026-11-04

Complete. The four original tickers WSM, ILMN, EME and IBKR have all 253
sessions. PSTG has a complete candidate window under the later P ticker,
which requires dated identity reconciliation. The diagnosis isolated an
omitted EMCOR special dividend and Illumina's spin-off encoded as a split.
Keep the published reviews. Discuss classifying the remaining 320 MDY review
positions and nine unavailable names before a broader historical purchase.
[Five-holding report](../research/p421-mdy-audit-20261104-v1/results.md).

## P4.21 December 2024 filings pilot — 2026-11-04

Complete. All 29 funds mapped. Sixteen have December public holdings first
available for the March 3 decision. Across 3,629 equity lines, 315 have a
dated candidate ticker and complete audited window. Zero have certified
price-side identity across the lookback. MDY reports all 401 equity tickers,
yet complete windows cover 17.92% of equity value. Hold the replay and discuss
whether to inspect MDY's price audits before expanding the holdings history.
[Pilot report](../research/p421-quarter-20261104-v1/results.md).

## P4.21 constituent coverage assessment — 2026-11-04

Coverage assessment complete. Verified the November 3 native price catalog,
265 historical IVV/ITOT snapshot publications and all three direct issuer
catalogs. For 29 equity funds over 70 monthly dates, 0/2,030 direct fund-months
have an available issuer snapshot. The IVV role has 70 price-status matches,
680 in review and 134 unavailable. Under the existing mappings at most 6.36%
of historical IVV equity value matches admissible price status, before lookback
and identity checks. Both historical holdings datasets lack original availability
timestamps. The [report](../research/p421-coverage-20261104-v1/results.md)
sets out the next one-quarter SEC filing and security-identity pilot. The alpha
replay remains blocked. Stop for discussion after this coverage item.

## Class and volatility construction net replay — 2026-11-03

Complete. The operator retained the [research guidelines](research-stability-guidelines.md).
All 16 constructions/timings received six net cost/delay replays on both
the original 50-history batch and the current 52-history comparison, 192 cases.
Pooled volatility-adjusted monthly ranked first among two qualifying challengers
using 2021–2024 only. Later CAGR 2.73%, Sharpe 3.68, drawdown 0.57%, average
45.03% BIL and 42.01% cash. BIL alone earned 3.94% CAGR. Selected versus
matched raw guards passed 6/6 IS and 0/6 later. 68 tests and three exact native
checks passed. [Full report](../research/class-vol-net-20261103-v1/index.html).
Stop for discussion. The withheld net-replay queue is complete. P4.21 still
requires adequate point-in-time constituent holdings and membership.

## ETF winner dependence and return stability — 2026-11-03

Complete. The top three ETFs supplied 59.2% of later net gains for original14
and 52.5% for expanded 6/4. With those weights in cash the books still earned
10.63% and 18.81% later CAGR. A 30-candidate training-only consistency search
selected monthly Alpha54. Its IS/later CAGR gap was 6.48 pp and Sharpe gap
0.890, smaller than either 6/4 book. Uncertainty in those relative gaps spans
zero. Alpha54 still earned 5.00% IS and 7.24% later CAGR after removing each
era's top three. 59 tests passed and three native NAV comparisons matched
exactly. [Report](../research/etf-stability-20261103-v1/index.html).
Stop for discussion. Class/volatility construction remains queued.

## FR25 proportional breadth and selection width — 2026-11-03

Complete. The proportional 6/15 rule restored 8/48 training fallback months
versus 1/48 for 6/4. IS Sharpe fell from 0.462 to 0.347 and maximum drawdown
rose from 18.30% to 21.03%. Both rules passed the gate on all 22 later dates.
The 2,704-pair training-only search selected 42/33 at 0.876 IS Sharpe. Later
return was 9.46%, Sharpe 1.271 and drawdown 5.08%, with 36.0% average risky
ETF exposure. The width-only and breadth-only controls separate the two effects.
58 tests passed. Six legacy NAV paths and three native accounting cases match
exactly. The dossier is reviewable. [Report](../research/fr25-breadth-20261103-v1/index.html).
Stop for discussion before the queued class/volatility study.

## Expanded-pool FR25 net replay — 2026-11-02

**Done November 3 local time — stop for discussion.** Saved Dwork et al.,
arXiv1506.02629v2, in the supplemental reference library with verified title page,
29-page count, source and SHA-256. Completed 144 net cases on 52 supported
histories (BWX/XOP held): original14 FR25, expanded FR25, matched expanded M1,
simple momentum/unranked controls and cash/buyhold references. Models share the
2018-08-24 warmup; original monthly policy parity is exact at nine checked cases.
Monthly wins expanded FR25's 2021–2024 selection; later data remain reused evidence.

Expanded/original14 training Sharpe0.462/0.701, DD18.30%/7.38%; later
return81.59%/54.93%, Sharpe1.726/2.003, DD15.18%/8.31%. Higher later return does
not meet the declared risk/return comparison: original14 guards pass0/6 in each
era; family intervals span zero. Weakest actual net portfolio contributors are
EWC−5.06pp early and XLK−5.61pp later; dated inspection charts/trades retained.
63 tests pass; three native LEAN accounting cases match exactly. P4.20 dossier
is reviewable, advantage not established, with no operational authority.
Generated fits/paths/native bundles are classified as disposable after the current
discussion closes; guarded housekeeping classification is queued, no deletion.
[Full report and evidence](../research/expanded-fr25-net-20261102-v1/index.html).
Next is class/volatility construction net replay, after discussion; P4.21 remains blocked.

## Pending approval unavailable — 2026-11-02

**Recovered and verified.** Pending proposal `9350e7454cc8` (November 2, seven
orders) remained visible in the browser after the dashboard stopped. Execution
record reads failed, correctly disabling approval. PostgreSQL read readiness and
paper Gateway probes passed; the normal guarded launcher restored dashboard PID
10524 and dispatcher PID 28588. Fresh reconciliation matched; the browser now
shows Ready for review and the approval button is enabled. Proposal remains
pending with no broker records. Paper policy revision 25, account/binding/cap and
broker guards are unchanged; no approval, reset or order submission performed.
No source behavior change or new test required. The reason the prior process
stopped is unconfirmed; separate host-interruption/analytics and recorder health
warnings remain. Evidence: `var/maintenance/approval-unavailable-20261102/`.

## P4.20 evidence and decay governance — 2026-11-01

**Done — stop for discussion.** Operator retained Alpha54/the six-signal experiment
as research evidence. Recorded concern about reused evaluation/luck as a hypothesis,
with the annualized comparison clarified: Alpha54 CAGR7.49%early/13.97%later;
unequal-length cumulative returns do not establish deterioration. Frozen findings
remain unchanged. Replaced the obsolete universal half-life/IC gate with versioned
evidence/decay review, a strict hash-bound dossier and read-only validator. Reused
evaluation cannot claim untouched/prospective status; no numerical proxy veto or
automatic authority. Worked Alpha54 review retains evidence and exposes missing
decay-curve uncertainty before any new monitored recipe.

37 tests pass, one Windows symlink test skipped; changed-file Ruff and docs checks
pass. Cash-relative/Alpha101 compact reports, protocols/runners and closure records
retained;13 generated folders (287.80MiB logical) classified and dry-run planned
for guarded routine retirement. No deletion, monitoring, promotion or broker change.
[Policy, worked assessment and limits](research-evidence-governance-v1.md).
Next unblocked research: expanded-pool FR25 net replay, then class/volatility net
replay. P4.21 stays blocked on constituent/holdings/membership evidence. Do not
start another item before discussion.

## Artifact retention instead of fixed storage admission — 2026-10-31

**Implemented, cleaned and activated.** Removed the cumulative 40 GiB quota.
Admission now checks actual artifact-drive free space (2 GiB for new work);
20 GiB of generated contents only queues housekeeping. Routine stopped-startup
retention also processes eligible explicitly closed study output folders. New
studies' compact protocol/lineage metadata protects dependencies without a fixed
list of active study names; closure still requires findings/recipe retention.

Guarded maintenance retired 40 superseded calculations (18.666 GiB) and 84 model
revisions (2.127 GiB), with immutable receipts; no additional closed-study output
was eligible. Generated contents fell 38.201 to 17.409 GiB. Current/rollback and
operationally pinned evidence, canonical histories and recent research remain.
The new policy admitted the original 38.2 GiB footprint before any cleanup.
33 focused tests pass, one Windows symlink test skips; Ruff/diff/docs checks pass.

Normal startup completed at 22:00 Asia/Shanghai. All seven monitored reports
return HTTP 200; complete allocation/control and membership revision 7 payloads
are unchanged. Account refresh completed and storage errors cleared; a fresh
22:01:04 calculation receipt admits work by actual free disk and progresses to
USD replay, with served prices/NAV still through October 30. No new
completed-publication claim. Existing optional NAS-lock and IB client 131 circuit
issues remain separate. Evidence: `var/maintenance/artifact-policy-20261031/` and
the referenced startup retirement manifests/receipts.

## Six standalone Alpha101 net retests — 2026-10-31

**Done — retained as research evidence November 1.** Operator retained cash-relative as research
evidence. Completed the next item: 24/26/46/49/53/54, all 52 supported published
histories (51 risky plus BIL; BWX/XOP held), 222 net cases, monthly and three dynamic
thresholds, six cost/delay cases. Monthly wins each training-only timing choice;
Alpha54/monthly has the highest training Sharpe. Later return26.90%/Sharpe1.569/
DD7.54%, versus momentum63.82%/1.211/16.70% and FR25 55.26%/2.013/8.31%.
Selected policy passes momentum guards6/6early,0/6later; unranked0/6,1/6;
FR25 0/6each. No robust matched-control advantage across eras. Family-adjusted
intervals include zero. Weakest actual net contributors EWYearly−3.12pp and
XLClater−1.70pp, with dated inspections and trade ledgers. 55 tests pass, one
optional historical-artifact test skipped; three native LEAN checks match $0.00.
[Illustrated report](../research/alpha101-net-20261031-v1/index.html).
No promotion, monitoring or execution change. Operator retained Alpha54/the study
and authorized P4.20, now completed above; withheld full-pool net studies remain open.

## Research-plan reconciliation and cash-relative net retest — 2026-10-31

**Done — retained as research evidence by operator October 31.** Reconciled completed,
withheld and blocked plan items in the [October 31 review](research-plan-review-2026-10-31.md).
Closed the fixed 16-arm cash-relative net retest: 126 cases, exact original
published-pool reconstruction, 5,698 reproduced adoptions, 35 focused tests and
three native LEAN accounting checks with $0.00 NAV difference. Class/monthly
selected on2021–2024; later return56.36%/Sharpe1.474/DD12.36%, removal-only
36.46%/1.176/12.01%, frozen FR25 55.80%/2.072/8.31%. Control guards3/6early,
6/6later; FR25guards0/6each. Family-adjusted intervals include zero. Weakest
actual net contributors EWHearly−2.46pp/XLElater−1.98pp; both dated inspections
and all FIFO outcomes ready. Current seven monitored USD reports are descriptive
context, with different input/model histories disclosed. [Results](../research/cash-relative-net-20261031-v1/results.md).
No parameter rescue, promotion, monitoring, allocation, broker or app-calculation
change. Existing runtime/resource work preserved. The operator subsequently
authorized the six Alpha101 signals, completed above; governance remains pending.

Current work and unresolved acceptance gates, consolidated 2026-10-12. Update at the
start and end of each implementation session. Completed rows and historical sessions
are preserved byte-for-byte in the [history archive](archive/README.md).
Use [research state](research-state.md) for accepted conclusions and the
[research plan](signal-decay-and-alpha-plan.md) for the ordered research programme.

## Native calculation memory policy — 2026-10-31

**Implemented and activated.** Removed the default 4 GiB process/Job quota and
10 GiB free-RAM admission gate from normal native calculations. Windows manages
RAM and paging. Available RAM and estimated input copies guide worker fanout,
with a minimum of one worker and no fixed reservation or running-worker ceiling.
Explicit bounded tests/recovery and historical Docker quotas remain supported.
Windows isolation, independent validation, atomic publication, storage retention
and broker/approval controls remain enforced; DuckDB query budgets are separate.

65 unique focused tests pass, including 16 concurrent restricted children,
low-RAM admission, explicit-cap enforcement, cleanup and native parity. A real
restricted worker committed 4.08 GiB without a quota; a separate native LEAN
fixture and Python reference both passed with Windows-managed memory. Changed-file
Ruff, diff and documentation checks pass. Evidence:
`var/maintenance/native-memory-20261031/`.

Guarded operator/dispatcher restart at 14:14:17 Asia/Shanghai loaded the policy.
Account refresh completed at 14:15:29 without errors; broker reconciliation
matches. Policy revision 25 and complete allocation revision 7 are unchanged.
Served strategy prices/NAV reach October 30. Normal strategy refresh is active;
the compute panel still contains the previous process's failed source-change
receipt until a new batch writes its receipt. This is not a completed new
strategy-publication or whole-batch speedup claim.

## Calculation CPU utilization — 2026-10-30

**Implemented and activated.** Removed the two-CPU quota from native model and
USD/M1 preparation. File-coordinated subprocesses parallelize independent fits,
targets and complete replays inside the existing restricted 4 GiB Job; memory
estimates bound duplicated inputs. Separate AppContainers/LEAN validation retain
the ACL mutex, and every portfolio stays chronological. Account capture scans
reuse one directory inventory while retaining pre-publication change checks.

On identical pinned M1/FR25 inputs, 120 monthly decisions take 43.41 to 10.14 s
with six workers (4.28x; including isolation 48.43 to 14.07 s), peak commit 2.37 GiB.
Targets are identical. Account inventory: 26,956 captures, 4.40 to 0.38 s, identical
signatures. 134 unique focused tests pass, one optional skip; real Windows tests
verify parallel model/target/fill/NAV equality, inherited isolation and cleanup.
Changed-file Ruff, diff and documentation checks pass. Full research-directory
Ruff also reports two pre-existing unrelated unused variables/imports.

Guarded dashboard/dispatcher restart at 23:02 Asia/Shanghai loaded the changes.
Dashboard responds HTTP 200; account refresh completed at 23:02:58 without errors.
Fresh broker reconciliation matches; paper policy revision 25 and complete
allocation revision 7 are unchanged. The new local resource plan admits 16 CPUs;
prior compute status remains the last completed receipt until a new batch runs.
Market-data acquisition still precedes strategy catch-up, so this is not a
completed fresh-publication or whole-batch speedup claim. Memory/storage gates,
approvals and live-disabled defaults remain.
Evidence: `var/maintenance/calculation-cpu-20261030-final/`,
`var/maintenance/calculation-cpu-account-inventory.json`,
`var/maintenance/calculation-cpu-activation/`;
[measurements and limits](calculation-performance.md).

## PostgreSQL read failure at startup — 2026-10-30

**Startup recovered and readiness guard repaired.** The operator restarted
`postgresql-x64-18` after this session's service-control access was denied.
Previously failing reads of `pg_class` and `native_analytics.publication_heads`
now pass. Sleep/resume preceded the incident; the underlying cause remains
unconfirmed. Startup now requires bounded, authenticated, read-only catalog and
application-table probes before database preparation and retention. Twelve
focused tests, Ruff, PowerShell gate checks and documentation links pass.

Normal startup completed October 30 at 00:16 Asia/Shanghai. The local SQL dump
and dependency checkpoint completed; NAS upload timed out and remains optional.
Guarded retention retired 11 superseded calculations and 30 model caches
(5.793 GiB of unique contents), preserving its protection checks and receipts.
Dashboard, strategy catalog and BroadTrend report return HTTP 200; eight monitored
strategies, allocation revision 7, membership revision 6 and calculation head
remain unchanged. NATS, dispatcher, recorder and recovery report running.
IB Gateway is not listening on paper port 4002; login/reconnection, fresh broker
reconciliation and normal data/calculation catch-up remain required for trading.
This is readiness/recovery evidence, not a full database integrity certification.
Evidence: `var/maintenance/postgres-readiness-20261030/`.

## BroadTrend strategy registration, monitoring and FR25 70/30 — 2026-10-29

Delivery check passed: 68 focused regression tests and an isolated import from
the built distribution, including the exact pinned 51-ETF model pack. Prepared
the operator-requested Git checkpoint with preceding research and compact
evidence; bulky generated chart arrays and runtime broker snapshots stay local.

**Complete — strategy implemented, monitored report published and verified.**
Named `broadtrend_full_pool_v1` (BroadTrend), pinned 51 per-ETF models, full
math/flow docs, dedicated app-owned daily-signal/monthly-capital calculator and
standard report/current intents. Normal calculation and serving publication
completed October 29 at 07:51 UTC; verified at 12:27 UTC after operator memory
recovery. Atomic documents, model hash, generation 6, all 51 states, NAV,
simulated holdings, targets, benchmarks and served decision flow agree.
The unchanged resource gate passed. Catalog shows Monitored/Catching up because
USO limits the full pool to October 27 versus expected October 28; activation
is complete despite this data lag. SOTA/allocation revision 7 is byte-for-byte
unchanged. No app/broker guard was weakened and no funded blend was installed.

Matched70/30 test:47.94%return,15.72%CAGR,1.640Sharpe,7.66%DD versusFR25
62.89%/19.95%/1.649/8.64%. Monthly and explicit dynamic10%L1 each pass0/6
friction guards. All24cases reconcile;70unique focused/regression tests,
102chart/book interactions and2native accounting fixtures pass. TLT/LQD
inspectors plus all51ETFs. Next: normal app catch-up when USO's audited observation
arrives, then collect prospective evidence from October 30.
[Specification](broadtrend-strategy-v1.md) ·
[Comparison](broadtrend-fr25-comparison-2026-10-29.md).

## IB historical data and calculation admission — 2026-10-29

**Storage recovered; IB historical data remains blocked.** Account reconciliation,
server time and contract lookup work, while USD/CNH, EUR/USD and SPY daily history
all time out. Gateway shows cashhmds/ushmds disconnected and apachmds connected.
Guarded retirement removed 138 eligible old calculations (24.897 GiB), reducing
generated storage to 13.907 GiB; admission now passes. All retirement receipts are
registered in native PostgreSQL. Sixteen existing protected directories and the
current/prior publications remain intact; one historical pin already had an
October 17 retirement receipt. Membership and allocation controls are unchanged.
Restarted operator/dispatcher and backup/sync workers; fresh matched reconciliation
allowed restoring the same paper account/allocation/cap as policy revision 25.
Requested app-owned refresh; current verified prices/NAV remain October 19.
Interactive reconnect could not proceed because Computer Use retained its stopped
session despite renewed operator authorization. Next refresh Gateway market-data
connections, verify historical responses, then verify audited calculation catch-up
and a normal policy successor. No new broker submission is established.
Evidence: var/live/ib-diagnostics-2026-10-29.json and
var/maintenance/incident-20261029/; retirement manifest
var/maintenance/incident-20261029-tracked.json.

## Rebalance recovery runtime activation — 2026-10-28

**Activated; end-to-end recovery remains blocked.** The service still ran October
20 code: its API lacked the committed repair. After 190 focused passing checks
(including native PostgreSQL), restarted the dashboard/management service at
2026-10-28 16:04:53 UTC. Temporarily paused paper policy revision 21 and restored
the same account/allocation/CNH 1,000,000 cap as revision 23 after fresh matched
reconciliation. Runtime now exposes the repair and persisted its first recovery
attempt for the October 21 objective at 16:05:43 UTC. It correctly blocks on an
outdated FR25 calculation (October 19 prices / batch 9ce26f663281 versus required
a58f943cb77f). Alignment also lacks October 27 USD/CNH and HKD/CNH; latest rates
remain October 21. A separate 45-second read-only FX probe timed out with IB
cashhmds/ushmds disconnected. No successor or broker order was created. App-owned
calculation catch-up is running; next restore Gateway historical data, let audited
inputs/calculations catch up and verify a normal policy successor. Unrelated
research edits were preserved. Evidence: var/live/recovery-activation-2026-10-28/.

## N=15/20/30 rolling strategy-sleeve portfolios — 2026-10-29

**Complete — breadth helps; no selection advantage established.** Fixed N15,
then operator-requested N20/N30 on unchanged policy/ranks/full pool. N30 equal
later16.72%return/.917Sharpe/6.47%DD vsN15 18.15%/.776/7.67%; earlier still
−4.03%/−.251. Full-pool sleeves have better primary Sharpe in both eras. N30
passes8/12guarded settings vsN15,0/12vsfull pool.226cases,612exact shadow
matches,20tests,five native accounting fixtures; 100ETF-era charts across widths
and actual fill/rank/attribution views. Worst N30equal CPER/PPLT ready; weakest
shadows TLT/MCHI. Next isolate rank source versus daily trade/cash layer, keeping
N30 fixed if operator continues. No retuning, monitoring or live changes.
[Results](trend-sleeve-width-2026-10-29.md).

## Single-ETF research synthesis and portfolio specification — 2026-10-29

**Complete — single-ETF branch closed; portfolio experiment specified.** Retain
operator-preferred entry-value B as `symmetric-trend-sleeve-v1`, not a proven
universal winner. Full math, fitting lineage, flows, 102 parameter sets and all
charts retained. Chosen-policy weakest CORN later −23.25%, MCHI earlier −34.29%.
Verified 612 matches to stop-review baseline. Historical 63/252d strategy rank
table exposes N=6/10/15/20/30 and EW/ERC weights; N15 is illustrative. Monthly
membership, daily signals, all virtual histories continuously maintained; cash
not redistributed. Next implement actual portfolio ledger, causal post-fit
ranking warmup, chronological N selection and fixed/dynamic timing controls.
No portfolio performance or execution authority claimed.
[Synthesis](trend-sleeve-synthesis-2026-10-29.md).

## Coherent decision review — 2026-10-28

**Complete — consistency improved; no full-pool replacement.** Shared per-ETF
next-session forecast, purged rolling calibration, abstention and evidence-change
gates tested in 1,836 main/816 diagnostic cases on 52/50 ETFs. Both challengers
fail all 12 era/friction settings. Most abstain; all five enabled fits worsen
evaluation MSE versus constants. XLU B returns improve 24.27%→48.55% later and
23.01%→35.41% earlier, but cost/delay margins and earlier risk results qualify
the gain. ITA C cuts a longer winner, return 38.48%→19.72%. WEAT/GLD preservation
comes from abstention. Weakest CORN later −22.73%, MCHI earlier −34.96%; charts
ready. 42 tests, 306 chart combinations, 612 exact controls and four native
accounting fixtures pass. Next investigate trade-thesis horizon versus daily
noise. No overlay/live change. [Findings](coherent-review-results-2026-10-28.md).

## Trained trade-decision reviewer — 2026-10-28

**Complete — reject both trained replacements.** Per-ETF price and price/volume
review on 52/50 ETFs, 1,836 main/612 diagnostic cases. Both fail all 12 acceptance
settings: later median Sharpe .402 → .241/.251; earlier .312 → .202/.182.
Recovery is now active but separate holding/recovery values contradict each other.
WEAT later −45.79%, 315 one-session trades; GLD +52.22% → +6.65% as a constant
negative holding forecast cuts every position. Weakest earlier MCHI −34.96%,
review disabled, inherited gap/false-entry losses. IWM nominated window improves
but full-era results worsen. DBA/SLV gains do not establish full-pool benefit.
Shadow updating worsens median prediction error. 41 tests, 306 offline chart
combinations, 612 exact controls and four native accounting fixtures pass.
Next unify action-value/continuation definitions and test unchanged-state decision
consistency, abstention and rolling nested calibration. No overlay or live changes.
[Findings](trained-review-results-2026-10-28.md).

## Independent decision review and adaptive evidence — 2026-10-28

**Complete — reject both review replacements.** Three single-ETF arms on52/50
ETFs;1,836 main/612 diagnostic cases. Independent fixed review leaves median
Sharpe unchanged; adaptive review worsens earlier .312→.268. Both fail all12
era/friction gates. CPER/IWM nominated intervals unchanged at+10.00%/−9.64%.
Recovery still overrestricted: later C has482 evidence crossings,22 pass price
band and1 signal, cancelled at open. Forecast calibration fails constant-prior
comparison. Weakest C TLT later−24.49%, IWM earlier−32.05%; PPLT fixed review
cuts a35.48% winner to12.09% then re-enters for−11.44%.41 tests,306 offline
charts,612 exact parent controls,612 disabled-review matches and4 native
accounting fixtures pass. Next train decision-specific reclaim/adverse-excursion
labels, simplify redundant gates and test independent loss budgets; adapt only
after shadow predictive evidence improves. No overlay, broker or live changes.
[Findings](decision-review-results-2026-10-28.md).

## Faster protection, exit reversal and adaptive review — 2026-10-27

**Complete — retain B0; neither replacement passes.** Full52/50 ETF pool,
1,836 main and1,632 diagnostic cases. CPER requested interval-15.45%→+10.00%
standing stop/+11.81% with review/learning; IWM-14.04%→-9.64%/-11.60%.
Same-HMM recovery gate misses nearby rebounds; wider adaptive policy can erase
early-stop protection. Both challengers fail all12 acceptance cases. Weakest
TLT later-23.36%,PPLT earlier-41.52%, all charts/formulas/incident traces ready.
612 original controls and612 close-engine paths exact; delayed-exit rearm
correctness amendment retains unchanged training fits. Independent ledger,
native event-accounting, focused tests and offline controls checked. OHLC fills
are modeled; same-close execution remains conditional. Next separate independent
risk budget, HMM-independent exit invalidation and tempered parameter review.
No forecast gate, overlay, broker or live changes.
[Findings](stop-review-results-2026-10-27.md).

## Directional HMM and online entry-value forecasts — 2026-10-27

**Complete — reject both replacements.** Directional tail semantics fixed and
tested;1,836 cases on pinned audited histories. B median Sharpe .392/.322 versus
fixed A .419/.276; C online entry forecasts -.007/.000, with only10.3%/8.5%
median exposure. Both fail all12 acceptance cases. Training selects mostly
intercept forecasts; trend/volume predictive advantage not demonstrated.
Risk penalty .25 fixed before evaluation; memory/features selected chronologically.
Weakest C CPER later-31.51% (July2025 trade-24.96%), IWM earlier-17.53%
(six losing trades). TLT/WEAT rebounds missed by lagging mean forecast.
40 focused tests,612 exact controls,306 chart combinations,3 native accounting
checks; all formulas/charts and incident traces ready. Next: setup-conditioned
continuation/invalidation labels and separate risk-sizing/boundary component.
Development evidence only. No overlay or broker changes.
[Findings](entry-value-results-2026-10-27.md).

## Trend detection, market dependence and cautious entry — 2026-10-27

**Complete — reject both replacements.** Current adaptive incumbent daily median
correlation/beta .601/.360 later; pooled dependence does not establish timing
skill. Three fixed-policy component arms,1,836 cases: original detector; refitted
HMM with bounded range variance; plus training-selected cautious entry/re-entry.
Later median Sharpe .419/.367/.247, earlier .276/.255/.309. Neither challenger
passes any12 era/friction cases; preservation and return guards fail. New HMM
helps WEAT versus fixed A, but broadly overtrades. Unequal Gaussian tails defeat
directional mean constraints: opposite-sign high-confidence states occur in11/51
later and17/49 earlier risky ETFs. ITA assigns near100% down to some positive
2020 rebound slopes. Weakest C TLT later-21.14% (guard disabled), ITA earlier
-34.12% (confirmation misses winners).306 charts,8 figures and formulas ready;
31 tests,612 matched controls, independent ledger and3 native checks pass.
Next enforce directional state semantics before return search; evaluate causal
future-return/downside forecasts and entry value, then reconnect policy learning.
No overlay/live changes. [Results](regime-entry-results-2026-10-27.md).

## Full-pool thesis invalidation and shallow declines — 2026-10-27

**Complete — INDA repaired, broad preservation still fails.** Three algorithms,
1,836 cases, training-only per-ETF selection over six exit tuples plus disabling.
Actual and shadow learning use the new exits. INDA's December 3 trade exits
December 19 at -1.12% versus February 27 at -10.82%; later INDA cumulative
A/B/C -18.99%/-0.57%/-7.82%. Later median Sharpe 0.370/0.415/0.403, but B/C
preservation 86.3%/84.3% fails 90%. Earlier GLD +14.70% becomes -12.74%/-0.38%:
early exits permit new losing entries and alter learning. B passes only 1/12
era/friction cases, C 0/12. Weakest C: TLT later -17.66% (training rejected
additions; unchanged) and MCHI earlier -41.37%. All charts, INDA/GLD shortcuts,
seven static figures and formulas ready. 44 tests, 612 exact controls, independent
ledger error <5.8e-15, 306 chart combinations, three native accounting checks.
Next: separate exit from learning effects; test re-entry evidence after thesis
failure and independent risk. No overlay or live changes.
[Results](thesis-exit-results-2026-10-27.md).

## INDA reversal-trade incident — 2026-10-27

**Complete — descriptive replay, no strategy change.** December 2 fast up 68.91%
triggered next-open entry while slow down was 81.64%; selected policy disables
context. Up probability falls to 15.16% on December 16 and 3.83% on December 17,
but neutral dominates and down probability never reaches the 70% exit threshold
(maximum 66.30%). Initial protection is 11.25%; February 14 evidence reset does
not liquidate. February 27 exit loses 10.82%. An illustrative two-close up<20%
rule sells December 18 for -0.59%; two negative fast slopes sell December 19 for
-1.12%. These are inspected single-trade counterfactuals, not validation. Exact
trade replay and NAV within 1.12e-16; dated three-state/slope/volume chart ready.
Next hypotheses: context-aware thesis invalidation, sequential predictive evidence,
independent price-risk boundary and coordinated re-entry. No full-pool rerun or
overlay. [Incident report](../research/inda-trade-20261027-v1/index.html).

## Hard posterior resets after losses or state changes — 2026-10-26

**Complete — modest median improvement, preservation still fails.** Training
policy evidence was already capped4 and discounted; prior warning updates left
median0.59effective trades. Three arms isolate continuous learning, loss/drawdown
hard resets and added confirmed HMM transitions; only fresh post-reset shadow
trades count.1,836cases. MedianSharpe .284→.370 later/.195→.217 earlier, but
72.5%/69.4% preservation misses90%; neither reset arm passes any12era/friction
cases. GLD+88.30%→+90.66%, WEAT-10.69%→-13.88%, TLT-12.59%→-17.66%.
Extra HMM reset occurs in4later/14earlier risky ETFs; no added event for those3.
WEAT waits261sessions for fresh qualifying outcomes versus2undercontinuous
learning, despite continuing trading. Weakest C INDA-18.99% later/PPLT-40.98%
earlier have prepared charts. Model fits remain frozen; state switch is not
structural drift, belief reset is not a risk cap. Next: daily predictive/marked
feedback and incumbent/fresh challenger with plausible change boundary.
15tests,612exact controls,306offline chart combinations and3native single-ETF
accounting checks pass; fractional/whole-unit differences disclosed. No overlays,
runtime or promotion changes. [Results](reset-policy-results-2026-10-26.md).

## Continuous single-ETF policy learning — 2026-10-26

**Complete — evolving parameters implemented, general preservation fails.**
Operator explicitly defers all portfolio overlays/rebalancing. Three single-ETF
arms: frozen policy, discounted Bayesian policy learning, and warning-accelerated
learning; nine nearby entry/exit/protection tuples, no health pause. Underlying
market filters remain fixed.1,836 full-pool/cost/delay cases. Ordinary learning
improves later GLD+56.69% ->+88.30% and WEAT-32.51% ->-10.69%; acceleration gives
+85.34%/-18.17%. Neither learning arm passes either-era/all-friction guards;
median Sharpe declines in both eras. TLT is weakest later C(-24.08%): September
loss streak tightens protection, November rebound exits+1.23% versus ordinary
learning+11.43%; old rearming prevents participation until the wider shadow
winner closes. PPLT weakest earlier C(-32.56%). WEAT's first two losses persist.

16 focused tests,612 exact frozen controls, independent cash ledger,306 offline
chart controls and3 native single-ETF accounting checks pass. Native whole-unit
execution matches the app reference, with disclosed differences from fractional
study NAV. All ETF charts and four inspected figures/nine equations ready.
Next hypotheses: separate hard risk from learning, daily/unfinished reward
feedback, exit/re-entry credit and context-conditioned evidence. No overlay,
runtime or promotion work. [Results](online-policy-results-2026-10-26.md).

## Large-loss and protective-stop feedback experiment — 2026-10-26

**Complete — WEAT damage reduced, broad preservation fails.** Three frozen arms:
existing policy, streak feedback, and added single-large-loss/losing-stop warnings.
Training-only winner dispersion calibrated before1,836 actual ETF/friction and138
portfolio replays. WEAT C exits January5,2023 at-5.36% and pauses925 sessions,
versus A-32.51%; GLD falls from+56.69% to+10.66%. Neither adaptive arm passes
the full-pool guards in either era/any friction. Monthly C selection improves
risk-adjusted outcomes versus monthly A in both eras/all6frictions within1ppCAGR;
retain as a limited allocation result, not a general replacement. Dynamic C overlay
1.470Sharpe/10.93%CAGR gives up too much return versus A13.18%.

29 focused tests;612 exact baseline controls, independent cash ledger error<5e-15,
three zero-difference native Windows checks;306 chart controls, four static figures
and seven equations verified. Weakest C cases EWH(-20.57%) and EWY(-19.36%) ready,
plus WEAT/GLD. Recovery/response needs redesign before the accepted multiscale study;
refit-review events are recorded, no online market-model refitting or activation.
[Results and report](loss-feedback-results-2026-10-26.md).

## Learning from losses: strategy health and controlled adaptation — 2026-10-26

**Complete — controller design/prototype and full-pool warning audit.** Incorporated
the accepted three-timescale/spectral direction with separate strategy health:
three net losses -> defensive risk; four -> pause/refit-review event; fresh shadow
evidence -> probation, with hysteresis and version/timing guards. Actual refitting
and changed trade execution remain the next experiment, not implemented returns.
Seventeen focused tests pass. Audited all51 later/49 earlier risky ETF cases:
WEAT's first alarms follow -17.21%/-20.28% cumulative losses; June/July2023 trades
give back +8.75%/+7.09% held-close gains into losses. In the later pool27/41
profitable cases also have three-loss runs, so recovery and preservation controls
are essential. WEAT/MCHI warning figures inspected; inputs/fits/results unchanged.
[Framework and next comparison](strategy-health-framework-2026-10-26.md).

## Regime hierarchy, spectral research direction and weakest-case inspection — 2026-10-26

**Complete — research proposal and weakest-case inspection ready.** TLT's range
hypothesis is plausible especially after late 2023; flat average drift alone does
not establish mean reversion. Proposed three distinct latent roles with duration
and change uncertainty, preceded by causal time-frequency diagnostics. Only three
main comparisons are proposed; no new trading experiment was fitted. FR25 remains
an empirical incumbent, with its own regime/asset dependence to be tested.

The existing report now opens on WEAT/B: -32.51% net return, -.619 Sharpe,
35.11% maximum drawdown and 10 losses in 14 completed trades. Raw audited volume,
full-context and 2023 close-up figures are ready; the weakest-case button selects
MCHI/A in the earlier evaluation. Standing instructions require each round's
weakest training-selected risky ETF and exact-date inspection. Two new report
tests, all 312 selector combinations/306 charts and Ruff pass; three new static
figures inspected. Existing fits, signals, performance and operational controls
remain fixed. No browser-layout certification.
[Research direction and sources](regime-hierarchy-direction-2026-10-26.md).

## Continuous latent slope and a compact mathematical report — 2026-10-25

**Complete October 26 — useful rebound capture, no general replacement.** Operator approves the continuous slow price-slope hypothesis
with a faster switching rebound process. Fit every supported ETF, compare both
chronologies and cost/delay settings, and retain dynamic/monthly portfolio controls.
The report must show graphs for every tested ETF and only two or three main model
choices. Explain the observation/state equations, fitting, probabilities, entry,
exit and protection mathematically, with each ETF's actual parameter values;
decode prior independent/coupled, uniform/context and price/volume names explicitly.
Predeclare candidates and selection before evaluation; preserve completed studies
and operational state. No promotion or runtime changes.

Three model families, 24 policies per ETF/cutoff, all 52 fits sealed before 3,060
asset/friction and 102 portfolio cases. Report contains 306 charts, exact dates,
vector equations and actual fitted parameters; only A/B/C appear as choices.
TLT C improves to -12.48% (B -11.45%) versus prior -18.53%, capturing highlighted
trades for +11.59% and +5.51%. EWA/MCHI improve; CORN and GLD preservation remain
weak. WEAT is worst at -32.51%. All slow fits reach their noise-ratio upper bound,
so unconstrained timescale learning remains unproven. No asset-family guard passes;
four earlier dynamic-selector gates pass, none later. Dynamic overlay
13.46% CAGR/1.372 Sharpe trails FR25 16.51%/1.450. 35 tests, 612 asset and 66
portfolio exact controls, three zero-difference native checks, all 306 chart
controls and static/math figures verified. No browser-layout certification.
[Findings and next discussion](latent-slope-research-2026-10-26.md).

## TLT rebounds and interacting latent trends — 2026-10-25

**Complete — 2023 capture improves; long-trend identification remains weak.** Diagnose the missed late-2023 and mid-2024 TLT rallies, add exact
date selection to the inspection charts, and test coupled slow/fast latent regimes
using daily observations rather than fixed trend lookbacks. Compare independent
and interacting transition models, allow short upswings inside a slow downtrend,
and vary exit tolerance with slow context. Freeze the bounded design before fitting;
use per-ETF training, the full supported pool, both chronologies, costs/delays and
dynamic/monthly portfolio controls. TLT intervals are illustrative, previously
inspected development cases, not dates to optimize against. Preserve completed
experiments and operational state; research only.

Eight paired components, 144 policies per ETF/cutoff, 52 sealed fits and 6,120
asset/friction cases complete. TLT buys November 3, 2023 and exits January 5 for
+9.24%; its June–October 2024 pair loses 0.98%. Full later return is −17.81%,
Sharpe −0.596, DD25.13%, versus −18.53%/−0.656/DD20.36% previously. Slow-up/down
probabilities never reach 55% in 951 evaluation sessions, so the context policy
never activates; independent models make the same highlighted trades. GLD falls
from +85.78% to +18.02%; no family gate or portfolio gate passes. Dynamic overlay
11.35% CAGR/1.401 Sharpe trails FR25 16.51%/1.450. Thirty-two tests, 66 exact
controls and three zero-difference native checks pass. Both reports now support
exact dates, crosshairs and copyable two-click intervals; new charts include 2021
price context without future-trained regime labels. Next: continuous latent slow
price slope plus fast switching component, under a new declared protocol.
[Findings and report](tlt-coupled-trends-2026-10-25.md).

## Independently parameterized trend modes — 2026-10-25

**Follow-up complete: multiscale, adaptive-window and HMM research.** Inspect GLD's
2026 reversal, CORN's broad downtrend and EWA's late exits; add both TLT/MCHI charts.
The operator authorizes combining long/short context, adaptive analysis windows
and tighter protection for countertrend trades or volatility/volume expansion.
Preserve the completed mode study as a control. Predeclare separate multiscale,
adaptive-window and protection comparisons before new fitting, using all supported
ETFs, training-only selection, both chronologies, cost/delay tests and dynamic/
monthly portfolio controls. Explicitly distinguish new protective exits from the
previous down-mode-only rule. Research only; no operational changes.

The operator added HMM regimes before freezing the new design. Seven paired
price/volume components, 448 candidates per ETF/cutoff and independently fitted
fast/slow Gaussian HMMs completed 9,792 asset/friction and 102 portfolio cases.
GLD's selected fixed multiscale model exits March 26, 2026 (+85.78%, DD18.52%);
CORN's protected HMM reduces the loss to 9.86%, MCHI improves to +7.95%, but
EWA/TLT remain poor and later median Sharpe drops from union control 0.615 to
0.319. No later portfolio gate passes; six earlier dynamic selector gates pass.
The dynamic overlay trails FR25, 13.95% CAGR / 1.339 Sharpe versus 16.51% / 1.450.
Twenty-six tests, Ruff, 54 exact controls and three zero-error native checks pass.
The report has 118 charts and daily window/protection/HMM probability inspection;
old TLT/MCHI short/long charts are also added. Next: validate HMM semantics,
probability sharpness and missed recovery costs before another declared model
extension. [Findings](multiscale-hmm-research-2026-10-25.md).

**Complete — better trend capture, insufficient robustness.** Operator requests separate range, rising-corridor and falling-
corridor identification parameters, comparing several price/volume methods and
trading transitions. A flat account buys on confirmed range/down-to-up; a long
account holds through range/uncertain states and sells only on confirmed down.
This includes up-to-range-to-down, avoiding an accidental permanent hold. No
profit trail, time exit or inherited stop will silently override the requested
primary rule. Resolve conflicting/absent detectors explicitly, fit separate
parameter blocks per ETF on training-only history, and seal the bounded search
before evaluation. Use the full52 supported audited/pinned pool, short/long domains,
both chronologies, costs/delays and dynamic/monthly portfolio controls. Preserve
previous experiments and unrelated operational work; research only.

Three methods with paired price/volume variants, each with independent range/up/down
parameter blocks, were fitted separately per ETF/domain using training outcomes.
All 52 fits were sealed before evaluation: 8,568 asset/friction and 102 portfolio
cases. Later selected modes are positive in 92/102 risky cases, versus 59/98 earlier;
median Sharpe falls from 0.562 to 0.190. GLD long earns +94.09%, IAT short +64.48%,
but SLV long gives back 52.96% from its peak because its 126-session down detector
confirms late and conflict arbitration adds eight sessions. CORN short is worst
at -29.19%; EWA short loses 19.47% despite buy-hold gaining 45.80%.
The dynamic FR25 overlay earns 15.51% CAGR / 1.430 Sharpe versus FR25's
16.51% / 1.450. None of 36 matched portfolio gates pass. Eighteen focused tests,
Ruff, offline report controls, 66 exact control reproductions and three native
Windows LEAN checks pass; all native NAV differences are zero. No promotion or
runtime changes. Next hypothesis: faster down detection, state-dependent conflict
handling and a range-shape criterion separate from return optimization; do not
retune this completed run. [Findings](trend-mode-research-2026-10-25.md) ·
[Full table and charts](../research/trend-modes-20261025-v1/index.html).

## Outstanding rebalance recovery — 2026-10-24

**Implemented and verified offline; runtime activation pending.** October 21 has
three synthetic missed records, no automatic attempt or broker submission; its
ordinary drift proposal was excluded from renewal and used stale forward pricing.
Current alignment also lacks October 23 USD/CNH and HKD/CNH observations because
IB history requests time out. Separate durable intent state now survives expiry,
retains approved targets, rebuilds fresh residual attempts and records cancellation,
completion and supersession. Background expiry, queue progress, dated drift/blocker
visibility and account/claim guards are covered by 282 distinct focused checks
across targeted runs, including disposable native PostgreSQL and Node UI checks;
Ruff passes. Existing uncommitted work is preserved. The running app was not
restarted: that would also activate unrelated pre-existing research edits.
Next: coordinated application restart, fresh matched reconciliation and recovery
of the missing observed FX; verify the successor in the normal enabled paper
policy. No policy, allocation, approval or broker state was changed by this session.
[Incident, contract and rollout notes](rebalance-intent-recovery-2026-10-24.md).

## Full-pool trend-exit table and worst-case inspection — 2026-10-23

**Complete.** Operator requests the proposed trend exit across the full ETF
table and a detailed inspection of the worst outcome. Replay the fixed 21-session /
1 ATR exit on all 104 later ETF/domain fits, with each ETF's sealed entry/risk
parameters. Distinguish this actual trend-exit control from the training-selected
fallback (all later fits retained their original exit). Rank absolute net losses,
degradation versus the existing fit and missed buy-and-hold separately; retain
both fit domains, BIL as a labelled cash reference, earlier evidence and friction
sensitivities. Inspect trade paths, independently reconstruct support and account
for returns/fees without retuning on these outcomes. Research only.

All 104 later fits / 208 trend and baseline paths reproduce saved metrics exactly;
15,875 held-session boundaries independently match within 6.5e-12 USD. The full
52-ETF paired table has earlier results, all cost/delay cases and every later
trade ledger. Worst net result is SLV long -20.31% (previous +84.41%); largest
deterioration is SOXX short +187.66% to +24.62%. SLV combines late support formation,
wide initial risk, closing/next-open gaps and disabled continuation; fees explain
only 0.48 pp. One added session lowers SLV to -30.85%. No new fitting or strategy
changes. Eighteen focused tests, Ruff, offline table/chart controls and static
figure inspection pass. [Full table and inspection](../research/trend-exit-failure-review-20261023-v1/index.html).

## Per-ETF fitted breakout tables and failure attribution — 2026-10-23

**Complete — tables and first component study.** The operator requests full-pool short/long tables with each
ETF's own fitted hyperparameters, weak-case diagnosis and improvements that
preserve the stronger cases. Verify the existing independently sealed per-ETF
refits and their published inputs, keep original GLD fits distinct, and report
net cumulative return, Sharpe, standard Calmar, drawdown, alpha and IC on common
dates. Attribute weak outcomes to actual exposure, trade paths, missed trends,
costs and delays; distinguish measured accounting from causal hypotheses.
Retain existing parameters while diagnosing. Any proposed improvement must use
training-only selection, protected controls and chronological validation before
it can be accepted. No promotion, deployment or broker actions.

**Operator extension:** test earlier/tighter profit protection, trend direction
and redesigned consolidation definitions as separate components and in combination.
Freeze a bounded full-pool grid before evaluation, select separately on each
ETF/domain's training history, retain the original fitted control, and test both
chronologies, costs/delays and dynamic versus monthly portfolio adoption. These
are further development tests on previously inspected history, not fresh holdouts.

The tables cover 104 later/100 earlier independent fits. The component extension
completed 7,344 asset/friction and 102 portfolio cases; all 1,224 baseline cases
match exactly, three native checks have zero NAV error, 40 tests and offline
report controls pass. First-lower exits help IAT/XLY but materially damage
GLD/SLV/PPLT; combined training-selected changes do not qualify. All 24 later
portfolio gates fail; 6/12 earlier gates pass without later transfer.
[Findings](breakout-components-review-2026-10-23.md).

## Post-breakout upward-trend failure exit — 2026-10-23

**Complete — bounded test does not qualify.** Operator clarifies the desired long-only exit: track the new
upward trend after entry and sell on its structural failure, allowing normal
pullbacks within it. Test causal post-entry rising support with a volatility
allowance, retain the initial protective stop, and preserve original entry rules
to isolate the exit. Fit each ETF/domain on training only, keep full-pool and
both-chronology comparisons, costs/delays and dynamic/monthly portfolio controls.
GLD/IAT are inspection examples, not an evaluation-selected training subset.

Thirteen candidates per available ETF/domain/era, 3,672 asset/friction and 102
portfolio cases. Fixed 21/1 control: IAT short -29.93% to -5.07%, GLD long +51.45%
to +10.40%; exposure/re-entry loss remains. No later fitted replacement passes
training requirements; all 24 later portfolio gates fail, 4/12 earlier pass.
All 1,224 baseline cases match exactly; ledger/prefix and 45 focused tests pass.
GLD/IAT stop/fill plots and all-ETF results are in the
[trend-exit report](../research/post-breakout-trend-20261023-v1/index.html).
Three native selected-portfolio checks match exactly; they confirm accounting,
not predictive signal value.
Next design: distinguish deceleration/consolidation from structural trend failure,
coordinate continuation re-entry, and retain separate initial risk protection.

## GLD range / breakout / exit inspection — 2026-10-21

**Complete.** Original GLD fits, corrected execution, no refitting. The
[interactive inspection](../research/gld-breakout-inspection-20261021-v1/index.html)
shows all 39 short / 13 long historical trades, frozen prior-window boxes,
206 raw crossings, confirmation and actual next-open fills, initial risk floors,
trailing activation, heat conditions and daily ratcheted exit levels. All 2,930
held-session stops match exactly. Prior quantiles and fill dates/prices checked;
17 focused tests pass, all trade/crossing selectors, overlays, zoom, daily
inspection and CSV controls pass local Node checks. Static plot visually checked.
Browser UI preview was blocked by the local-file URL policy; no browser layout
certification is claimed. Data remains pinned through October 16; this is a
visual drilldown, not a new strategy test or deployment.

## Revisit breakout signals and dynamic exits — 2026-10-21

**Complete — individually fitted signal audit; no deployment/promotion.**
Original GLD long reproduces as historical risk shaping, with weak alpha/IC and
failed earlier procedure validation. Corrected short/long fits evaluated across
all 52 ETFs in two chronologies: 3,096 return/alpha cases, 516 IC records and 102
matched portfolio cases. Later positive alpha is only 1/51 short and 3/51 long,
none reliable after multiple-test adjustment; median IC is negative. All 24
selection/overlay SOTA gates fail; constant and shuffled-state controls beat the
real overlay's Sharpe. Three native cases match exactly; 41 focused tests and
Ruff pass, standard report renderer/holdings checks pass. The 136-replay unfitted
construction study and its three native checks are supplementary, not the
answer to fitted-alpha quality. Preserve frozen legacy behavior and use the
separate corrected research engine for any newly declared study.
[Full findings](fitted-breakout-signal-audit-2026-10-21.md).

Operator requests a fresh audit of breakout and dynamic TP/SL
semantics and a bounded full-pool dynamic-selection study. Separate implementation
corrections from strategy changes; retain frozen legacy replay behavior, test
causal decisions/next-open fills, and predeclare shared-parameter candidates,
fixed-interval controls, component ablations, costs and delays before results.
Use pinned published adjusted histories and audited raw activity only. Report
2023 onward as previously inspected development evidence, not a new holdout.
No promotion, allocation, broker or running-service changes are authorized by
this research experiment.

## Review recent fixes and resume research — 2026-10-20

**Review and corrected retest complete; guarded deployment/current-signal extension
remain open.** Reviewed `ffa3996` and the preceding calculation/backup fixes.
Reproduced and fixed automatic renewal falling back to an older independent
intent. Corrected conditional-candidate USD labels, actual fills/holdings/cash,
initial capital, target/entry/parking/cap rules, full-pool definition, hash-pinned
inputs and revision binding. Historical-only readiness replaces the false claim
that missing prices alone caused the frozen October 12 cutoff.

The operator selected this branch for continuation. New predeclared
`fr25-lifecycle-review-20261020-v1`: 72 full-pool replays with matched monthly,
dynamic, unconditional/random-condition and benchmark controls at 5/10/20 bp and
0/1 extra sessions. Primary at 5 bp: CAGR 15.85%, Sharpe 1.459, DD -7.64%;
FR25 16.51%/1.450/-8.65%. Only 2/6 gates pass; every delayed gate fails, 20 bp
Sortino fails, two matched placebo controls beat primary base Sharpe, and
2025/2026 Sharpe differences are negative. **Do not promote or retune this fixed
candidate on the inspected sample.** Four native LEAN checks match exactly.

Verification: initial review 170 passed/2 skipped; changed-path suite 122 passed/
2 skipped; additional lifecycle/report/metrics suite 37 passed (overlapping
suites), exact app-versus-study NAV/positions and report rendering checks.
Final renewal/deferred suite: 48 passed/1 skipped, including newer non-prepared intents.
Ruff and doc links pass. No app restart, broker action, policy/allocation/funding
or monitoring membership change. Existing running publication remains unverified
against these edits. Actual current-signal extension needs app-owned FR25 and
stable breadth on new published inputs; historical TWAP claims need admitted
intraday evidence. [Review and next decision](conditional-lifecycle-review-2026-10-20.md),
[full corrected report](../research/fr25-lifecycle-review-20261020-v1/index.html).

## Allocation theoretical NAV resumed through the latest audited session — 2026-10-20

**Complete — calculation restarted and theoretical curve advanced to 2026-10-19.** The
operator reported the allocation theoretical NAV stopped at 2026-10-16 while the account
NAV continued to 2026-10-19. Cause: tracked-strategy calculation was deferred because
generated artifacts used 38.5 GiB of the 40 GiB admission limit (2 GiB new-work reserve);
the theoretical series is built from the published tracked FR25/M1 NAVs, so it could not
advance past the last published valuation. The last successful revision (2026-10-19
21:02 UTC) had also raced the 2026-10-19 USD/CNH observation captured at 21:01 UTC and
valued only through 2026-10-16. A guarded retention request queued after that publication
never ran because only dashboard-level restarts had happened.

Fix: full platform stop keeping NATS/Postgres (`stop_local_platform.ps1
-KeepInfrastructure`), app-owned guarded `maintain_research_storage.ps1` at the stopped
boundary, then `start_local_platform.ps1 -SkipNats`. Retention verified protection pins and
retired 2 superseded tracked calculation revisions plus 5 unreferenced model fits with
manifests/receipts in `var/maintenance`; unique generated footprint 38.48 → 37.40 GiB, so
admission passed. Recalculation (revision `de9c8cb1…`) completed, strategy-serving
republished (`ae428582…`) with valuation through 2026-10-19, and the dashboard-serving
publication rebuilt after one transient strategy-version race.

Verification: `/api/v1/dashboard/performance` theoretical series now ends 2026-10-19
(matching the account); the 2026-10-15 allocation period is valued through 2026-10-19
(3 observations, theoretical -0.12%, P&L -1,048.64 CNH); missing-FX warning gone; analytics
errors empty. No trading/allocation/funding/promotion/monitoring change: allocation
revision 7 unchanged, no new proposals or orders. Outstanding: pre-existing NAS
`operation.lock` local-only sync state; conditional candidate remains "Catching up" by
design (frozen panel through 2026-10-12); each new tracked revision adds ~2 GiB, so run
guarded retention at the next full stopped start and consider closed-study retirement for
more headroom.

## Performance panel N/A after a proposal expiry — 2026-10-20

**Complete — root cause fixed and deployed.** The operator reported every Performance
section value as N/A. Loading `/operator` expires due pending proposals through
`GET /api/v1/proposals`; on 2026-10-20 at 20:35:50 local `drift-97f2af32c2d7-20261019`
expired `pending` → `missed` with no fills, and `allocation_ledger_revision` counted every
missed proposal. That retired the saved dashboard performance publication, so
`/api/v1/dashboard/performance` returned 503 while the browser only retried on its
60-second cycle, leaving four `n/a` chips and an empty chart until the next publication.

Fix: missed proposals count towards `allocation_ledger_revision` only when execution
evidence (fills) exists; the performance endpoint requests an in-process rebuild and
returns `Retry-After: 2` when its publication is stale; the Performance panel shows a
visible refreshing status, retries a 503 within 1.5/3/5/8 s, and uses `refreshing…`
placeholders only before any publication has rendered.

Verification: new ledger-revision and endpoint tests plus updated operator JavaScript
checks; ruff clean; focused suites pass. Guarded dashboard restart deployed the change
(PID 50528); the live stale path requested the refresh and performance returned 200 after
warm-up; a due proposal expired during verification without invalidating the publication.
No trading, allocation, funding, promotion or monitoring state changed.

Outstanding, pre-existing: tracked-strategy calculation is deferred by the 40 GiB artifact
admission limit (~38.5 GiB used), so strategy-serving is stale ("Catching up") and the
monitored conditional candidate's report page still has a missing-current-allocation-field
rendering defect that can only be regenerated after retention/calculation resumes. The
expired `drift-97f2af32c2d7-20261020` cleanup proposal is now `missed`; no order was routed.

## Automatic renewal of missed paper rebalances — 2026-10-20

**Complete — missed handover recovered and automatic renewal deployed.** The FR25
allocation activated after the 2026-10-15 close produced a prepared
`handover-fe2d3613…` rebalance for the 2026-10-16 TWAP window. The proposal was never
approved or routed, expired as `missed` with only synthetic missed records, and the later
automatic-policy opt-in produced nothing because the controller only scans pending
proposals. Investigation also found the execution market-data refresh and drift/universe
helpers still used the 12-ETF SOTA universe instead of the active 14-ETF allocation
(XLB/XLE had no execution bars), the renewal rebuilt component models at a superseded
target date, and renewal rejected a legitimate whole-share top-up leg. Fix: an enabled
paper policy bound to the allocation renews one expired application-prepared rebalance
into the next complete TWAP window (frozen target weights and original slippage benchmark
preserved; quantities recalculated; policy revision recorded), after which the ordinary
preflight, approval and router checks apply; real/uncertain broker attempts and
session-limited catch-up authorizations are never renewed. Two follow-on defects found
while recovering a partially filled batch were fixed: allocation component targets bind
the requested monthly decision session instead of the later activation close, and a
partially filled rebalance that ends `missed` keeps its frozen targets as the adopted
target instead of falling back to the previous month-end.

Recovery (2026-10-19 UTC): renewal audit at 16:47:59, automatic approval at 16:50:24 under
policy revision 19, seven paper TWAP orders submitted at 16:50:27 (IB IDs 47–53), six legs
fully filled (DBC 185, EWH 813, EWJ 18, SPY 2, VGK 22, XLE 327), unfilled 1-share EWY
remainder cancelled by IB at the 13:20 New York window end, and a fresh matched
reconciliation with zero breaks. Automatic approval was paused at revision 20 only to
block a stale month-end-target drift proposal (rejected with no broker records) while the
adopted-target fix deployed, then restored at revision 21 with the same allocation,
account and CNH 1,000,000 cap; all holding drifts are now below 2pp (largest SPY +0.56pp).
A one-share EWY residual cleanup proposal `drift-97f2af32c2d7-20261019` (1,005.89 CNH)
remains pending operator review and is not auto-eligible. Full test suite: one run exited
zero; two other runs each had transient native-worker mutex-contention failures from the
live analytics worker, and every failed test passed on isolated rerun. Contract and
incident record:
[paper rebalance renewal](paper-rebalance-renewal-2026-10-20.md). No promotion,
monitoring membership, allocation change, funding, live authority or operator policy
cap/account changed beyond the documented temporary pause/restore.

## Cost-charged conditional FR25 overlay and monitoring candidate — 2026-10-19

**Complete — candidate kept for monitoring review only, delay weakness unresolved.** Rebuilt
the conditional 80/20 FR25 + Rule A short-only overlay as a single portfolio in the shared
application accounting engine, so every intra-FR25, intra-sleeve and inter-sleeve trade is
charged and execution delay is explicit. Fixed-monthly overlay (month-end only) is the
control; the dynamic candidate adopts at month-end anchors plus whenever the theoretical
blended target changes by at least 10% L1. Condition: sleeve enabled only in months whose
stable union-signal breadth is at or above the pre-2023 median (36/52; true in 68% of
months).

2023-2026, 5bp, next-open fills: frozen FR25 16.75% CAGR / 1.469 Sharpe / 2.063 Sortino /
−8.65% DD / 1.935 Calmar. Dynamic conditional candidate 16.08% / 1.479 / 2.10 / −7.64% /
2.10 (8.8× turnover, ~44bp cost). It beats FR25 on all four risk-adjusted measures at 5bp,
10bp and 20bp but gives up 0.66pp CAGR at 5bp. It beats the unconditional sleeve control
(15.71%/1.461) and all three random-condition controls on the risk measures, and beats the
fixed-monthly conditional control (16.19%/1.481/−8.39%/1.93) on DD and Calmar. **It fails the
+1-session delay test** (Sharpe 1.39 vs matched FR25 1.41; only DD still better), which is the
main open weakness.

Status: research candidate for monitoring review (`candidate.json`). The dynamic candidate is now
frozen as versioned package `fr25-lifecycle-conditional-v1` v1.0.0 with a full project-standard
strategy page (spec, decision flow, cost/delay stress, latest target 2026-09-30 marked to
2026-10-12, rebalance ledger, sleeve parameter table, risk limits and promotion checklist):
[research/fr25-lifecycle-conditional-v1/index.html](../research/fr25-lifecycle-conditional-v1/index.html).
No monitored strategy, allocation, funding, promotion, broker or live setting changed. Adding to
monitoring requires an app-tracked versioned strategy and calculation pipeline, paper-trading
evidence, resolution of the delay weakness, risk limits, operator approval and a rollback plan.
**Monitored update (2026-10-19):** candidate added to monitored membership and app tracked publication (detail/report HTTP 200), 947 observations through 2026-10-12, CAGR 16.09%, Sharpe 1.479, max DD -7.64%. Status Catching up because 23/52 pool ETFs lack audited app bars for 2026-10-13..16; allocation unavailable (dynamic clock vs monthly multi-asset allocation contract); monitoring only, no execution authority.

**App-tracked implementation update:** registered definition `fr25_lifecycle_conditional_v1`
in the strategy catalog; app-owned module `research/fr25_lifecycle_conditional.py` plus frozen
parameter JSON; application-side calculation through the shared `DailyBacktestEngine` (947
sessions, 55 rebalances, CAGR 16.09% versus 16.08% on the research page); tracked artifact
`var/research/fr25-lifecycle-conditional-v1/tracked/artifact.json` (SHA-256 `58557e78…`) and
promotion record `config/strategy-promotions/fr25-lifecycle-conditional-2026-10-19.json`.
Monitoring membership still NOT changed. Artifact-level validation now passes
(`tracked/validation.json`); runtime publication wiring is blocked because only PostgreSQL is
running (app/analytics/LEAN services off) and the candidate needs a dedicated tracked-runtime
family branch plus a verified refresh before the operator-approved
`config/strategy-monitoring.json` entry. No blind config or core-runtime edit was made.
[Candidate dossier](conditional-fr25-lifecycle-overlay-candidate-2026-10-19.md),
[candidate strategy page](../research/fr25-lifecycle-conditional-v1/index.html),
[cost/delay report](../research/gld-lifecycle-overlay-robustness-20261019-v1/index.html).

## Two-era stable life-cycle signals as an FR25/M1 eligibility filter — 2026-10-19

**Complete — deeper fits work, eligibility filter fails its matched control, conditional
overlay is the only survivor.** Per-ETF refit on pre-2023 only (300 random bounded vectors +
GLD vector + 60 anchor mutations per domain; screened by the worse of 2005-2015 and
2016-2022; top 20 replayed across 5/10/20bp and +1 delay; stability requires positive fitness
and ≥2 trades in both eras, ≥8 total and ≥10% exposure): **25/52 short-range and 9/52
long-range sleeves pass** (2 fallbacks each; long-range is the hard case). The stable
active/inactive state was then used only as a monthly eligibility filter on frozen FR25/M1,
with matched random filters removing the same number of names per rebalance.

FR25 2023-2026 at 5bp: frozen 16.75% CAGR / 1.469 Sharpe / −8.65% DD. Union-filtered
(renormalised) 15.79% / 1.302 / −8.82%, turnover 9.9x, 49bp cost; cash variant 12.94% /
1.275 / −7.78%. Matched random filters span 15.00–18.60% CAGR and 1.31–1.44 Sharpe, so the
life-cycle filter has **no demonstrated edge** over random removal and is worse than frozen
FR25; at 20bp it drops to 14.15%/1.179 and with +1 delay to 14.26%/1.192 (not delay-robust).
M1 conditioning is immaterial (2.67% vs 2.91% frozen). The eligibility-filter route is
retired.

The one survivor is the **pre-2023-calibrated conditional 20% Rule A short-only overlay**:
sleeve on only in months whose stable union-signal breadth (36/52, pre-2023 median) is at
or above threshold (true in 69% of months). Conditional overlay 16.01% CAGR / 1.478 Sharpe /
−7.67% DD / Calmar 2.09 versus frozen FR25 16.75% / 1.469 / −8.65% and the unconditional
overlay 15.54% / 1.454 / −7.67%. It improves Sharpe slightly and drawdown by ~1pp while
giving up 0.74pp CAGR: a marginal risk-shaping sleeve, not a SOTA replacement. An
FR25-breadth-weak version could not be calibrated (only one pre-2023 FR25 rebalance).

Next: charge explicit inter-sleeve rebalancing cost and +1 delay to the conditional overlay
and require multi-measure risk-adjusted improvement; do not pursue the eligibility filter
further. No promotion, monitoring, allocation, funding or broker action changed.
[Findings](gld-lifecycle-conditioning-findings-2026-10-19.md),
[report](../research/gld-lifecycle-conditioning-20261019-v1/index.html).

## Daily life-cycle opportunity scanner / CTA portfolios — 2026-10-19

**Complete — the rules work, but the opportunity stream is not selective enough:** the
operator asked for two daily, event-driven constructions built from the sealed two-horizon
signals. Rule A keeps holdings until their signal exits and re-splits the book equally
whenever a new entry fires (cap 6); Rule B gives each accepted entry one 1/6 slot and leaves
unused slots in a government/cash proxy (BIL base, SHY/IEF sensitivity). Both start flat at
2023-01-03, fill on daily 0→1 signal transitions and exit on 1→0 transitions, next-open
fills, 5/10/20bp and +1 delay stressed.

2023-01-03 to 2026-10-12: Rule A union 8.51% CAGR / 0.94 Sharpe / -11.04% DD; Rule B 7.20%
/ 0.85 / -10.09%; best variant (short-only equal-split) 10.57% / 1.04 / -10.27%; 8-slot
variation 9.06% / 0.89. References: FR25 SOTA 16.75% / 1.47 / -8.65%, equal-weight 14.74% /
1.38, URTH 20.45% / 1.40, BIL 4.46%. Correlations 0.73 with FR25 and 0.66 with URTH. The
daily books are positive and cost-robust but do not beat the benchmarks.

**Binding finding:** the cash/government leg is effectively unused. The fitted per-ETF
signals are active ~73% of OOS asset-days, so the 52-ETF universe almost always offers six
simultaneous signals: 0.0% of sessions had zero holdings, 83% had the full six, average
holdings 5.7 (29 accepted entries / 23 exits). The rules are concentrated rotating six-name
portfolios, and BIL/SHY/IEF cash proxies give identical results. This is a signal-selectivity
problem, not a portfolio-rule problem; the permissive per-ETF fits were selected for breadth
in the pool study (median short sleeve long 59% of IS sessions).

No OOS tuning; no promotion, monitoring, allocation, funding or broker action. Next
experiments in order: pre-2023-calibrated entry-strength threshold to create real cash
periods; replace-when-full ranking; stricter event-style per-ETF fits (5-50% exposure,
two-era stability); a smaller sector/asset-class universe. 17 focused tests still pass and
Ruff is clean.
[Findings](gld-lifecycle-daily-scanner-findings-2026-10-19.md),
[report](../research/gld-lifecycle-daily-scanner-20261019-v1/index.html).

## Two-horizon lifecycle on the 52-ETF pool and versus FR25 — 2026-10-19

**Complete — signals generalise, selection rule does not beat SOTA:** the sealed short-range
and long-range lifecycle algorithms were fitted independently per ETF on the pinned 52-asset
audited pool, pre-2023 only (200 random bounded vectors + the sealed GLD vector + 40 anchor
mutations screened at 5bp; top 15 per domain replayed at 5/10/20bp and +1 session delay;
evidence requires ≥5 closed IS episodes and ≥5% exposure; one vector sealed per ETF/domain;
no transfer fallbacks needed). Short-range evidence passed for 52/52 ETFs, long-range for
47/52. Signals and extension scores were mapped onto the portfolio panel, and predeclared
selection rules were replayed on 2023-01-03 to 2026-10-12 through the same shared accounting
engine that reproduces the frozen FR25 SOTA path (max relative NAV deviation 0.03%).

Results at 5bp, next-open fills, 45% cap, 98% budget: FR25 SOTA CAGR 16.75%, Sharpe 1.47,
DD -8.65%, Calmar 1.93; equal weight 14.74%/1.38; URTH 20.45%/1.40. Primary lifecycle rule
R1 (active sleeves with positive 126-session momentum, extension-ranked top six) monthly
7.35%/1.00/-8.62%, event 4.46%/0.63 (the 10% L1 event threshold over-trades: 299 rebalances,
29x turnover). R3 lifecycle allocation monthly 8.05%/1.20/-6.66%. Best lifecycle-only rule
R4 (active sleeves ranked by 126-session momentum) 14.53%/1.00/-11.62% event and
14.09%/0.93/-13.50% monthly. **No standalone lifecycle selection rule beats FR25 on both
net CAGR and Sharpe.** The predeclared 80/20 FR25+R1 monthly tilt is 14.86% CAGR,
Sharpe 1.475, DD -7.53% versus FR25 16.75%/1.47/-8.65% — a risk-shaping (lower drawdown)
control that gives up return, not a return improvement. Daily R1/FR25 return correlation 0.60.

Diagnostics: the shallow per-ETF fit finds signals but not necessarily each asset's best
rule; extension-score ranking selected defensive names (SHY 34/47 monthly slots, XLV, IBB,
XLP, EWU) and no commodities, so the sleeve missed the 2023-2026 gold/commodity trends that
the GLD deep dive captured; the lifecycle is more useful as a filter than as a ranker.

17 focused lifecycle/pool tests pass; Ruff clean. No promotion, monitoring, allocation,
funding or broker action. Next: use the lifecycle as a conditioning filter on FR25/M1 with a
deeper per-ETF fit and an explicit pre-2023 cross-period stability requirement, then retest
net Sharpe/return/drawdown, turnover and delay sensitivity against matched controls.
[Findings](gld-lifecycle-pool-findings-2026-10-19.md),
[report](../research/gld-lifecycle-pool-20261019-v1/index.html).

## GLD long-range lifecycle and short/long combination — 2026-10-19

**Complete — the two-horizon pair diversifies by time-in-market, not by asset:** the
operator asked for a second version of the GLD lifecycle that looks for longer range
periods and correspondingly longer rallies, with much larger stops. The shared checked
state machine was extended with a predeclared long-range structural domain (lookbacks
126/189/252/378/504/756 sessions; ATR 20/40/60/120; initial stops 4-20 ATR; failed-range
floors -1 to 8 ATR; trailing 3-20 ATR or 8-50%; time limits 0/126/252/504; cooldown
0-126) and fitted with the same differential-evolution objective, friction set,
evidence/guard rules, neighbourhood stability and sealing protocol as the short-range
study. Search: 326,160 pre-2023 evaluations at 5bp; 400 finalists across 5/10/20bp and
+1 session delay; sealed before any 2023+ read. The short domain is preserved exactly
(sealed IS metrics reproduce to 0.0).

The long-range rule trades 126-756-session range breaks with about 11 ATR initial risk
and a 3.8 ATR trail armed after a ~10 ATR advance. IS 2005-2022: CAGR 8.02%, Sharpe
1.05, DD -12.52%, 21.2% exposure. 2023-2026 development retest: CAGR 11.65%, Sharpe
1.29, DD -11.35%, 40.1% exposure, versus short-range 7.87%/0.86/-12.20% and buy-hold
23.75%/1.16/-26.40%. It entered the 2023-03-30 756-session range break and held 251
sessions into 2024-04-10 for +15.63%, then took +14.55% and +14.69% in the 2024 and
2025 legs. The 2005-2015 refit procedure validation again failed on 2016-2022
(0.69%/0.12/-22.30%), so the long domain is evidence-thin like the short one.

**Correlation and combination.** Daily-return correlation between the two sleeves is
0.338 out-of-sample (0.368 IS, 0.361 full); when both are long it is 0.998 because both
trade GLD. The low unconditional correlation comes from complementary time in market
(overlap OOS: 17.1% short-only / 23.3% long-only / 16.8% both / 42.9% neither). A
predeclared 50/50 independent half-account combination gives OOS CAGR 9.62%, Sharpe
1.28, max DD -6.64% versus parents 7.87%/0.86/-12.20% and 11.65%/1.29/-11.35%;
daily- and monthly-rebalanced controls are similar (OOS Sharpe 1.31/1.30). The result
is robust at 20bp per side (OOS Sharpe 1.23) and one extra session (1.23), and the
interior 25/75 and 75/25 capital splits also improve; 50/50 was predeclared, not chosen
from the OOS grid. It buys a roughly halved drawdown for some long-range CAGR; a
persistent single gold trend would reduce the time-in-market benefit.

11 focused lifecycle tests pass (shared causality, short-domain preservation and the
two structural domains). No promotion, monitoring, allocation, funding or broker
action. Next: apply both horizons to the supported ETF pool with cross-period stability
guards and shared fallbacks, then test the pair as an asset-selection rule and as a
trading/tilting sleeve against matched controls.
[Findings](gld-longrange-combination-findings-2026-10-19.md),
[report](../research/gld-lifecycle-combination-20261019-v1/index.html).

## GLD fitted lifecycle rework — 2026-10-19

**Complete — GLD mechanics fixed; pool extension is the next step:** the operator
rejected the prior GLD daily diagnostic on two fitted mechanics (8-close confirmation
and a 5-session progress exit) and on un-fitted thresholds (the arbitrary `log(1.25)`
range limit, tight `E-2ATR`/`0.5ATR` stops). This session replaced the lifecycle with
a 24-parameter state machine whose width cap, tail, lookback, drift cap, volatility
ratio, ATR period, breakout buffer, confirmation count, volume shortcut, initial stop,
failed-breakout floor, trailing basis/distance/activation, overheat thresholds, time
stop and cooldown are all fitted. Search: differential evolution, 213,120 pre-2023
evaluations, 400 finalists replayed across 5/10/20bp and one-session delay, sealed
before any 2023+ read.

The 2023 test is fixed: crossing 2023-03-13, confirmation same close, entry
2023-03-14 at $177.35, dynamic take-profit exit 2023-04-14 at $185.89 (+4.82% gross
over 23 sessions), versus the prior entry at $181.15 and five-session loss. The rule
then re-arms and holds the October 2023 breakout into March 2024 (+9.08%). IS
2005-2022: CAGR 9.21%, Sharpe 1.06, DD -13.28%, 29.8% exposure, versus buy-hold
7.60%/0.49/-45.56%. 2023-2026 development retest: CAGR 7.87%, Sharpe 0.86, DD
-12.20%, versus buy-hold 23.75%/1.16/-26.40%; the rule is stable across both
pre-2023 eras but its fast take-profit trails the exceptional persistent 2024-2026
bull leg. A fitted 2005-2015 refit failed 2016-2022 pseudo-OOS (1.00% CAGR, 0.16
Sharpe, -23.02% DD), so the procedure is data-hungry: per-ETF pool fitting must add
explicit cross-period stability and a shared-parameter fallback. Continuation
re-entry and wide trend trails were tested and rejected on pre-2023 evidence; they
are reported as ablations/sensitivity, not used for selection. The fitted range
detector is also short-horizon: 30 of 35 breakouts use a 21-63 session lookback and
no entry uses 252/504 sessions, because the fitted drift cap rejects longer windows.
That weakens the "stable for a while" premise and is the first candidate for the next
refinement, alongside the pool extension.

8 focused lifecycle tests (causality, prefix stability, stop/fill ordering,
determinism, accounting identities) pass. Report includes the full daily ledger with
range bands, triggers, effective stops, trailing levels, peak/drawdown, volume ratio,
entry/exit markers and the 2023/2024/2025 drill-downs. No promotion, monitoring,
allocation, funding or broker action. Next: apply the same algorithm to the supported
ETF pool with per-asset fits (or a shared fallback) and test it as an asset-selection
rule and as a trading/tilting sleeve against matched controls.
[Findings](gld-range-lifecycle-findings-2026-10-19.md),
[report](../research/gld-lifecycle-20261019-v1/index.html).

## Tracked-calculation/backup lock collision — 2026-10-18

**Complete — false "Strategy calculation error" removed and artifact locks
decoupled:** the hourly recovery backup shared
`var/run/research-retention.lock` with every tracked-strategy refresh, so while
a backup uploaded/verified, the calculation's non-blocking Windows lock acquire
failed and surfaced as a bare `[Errno 13] Permission denied`; a wedged NAS
upload kept that state for the whole long command timeout. The backup now holds
only `var/system-backup/capture.lock` (already probed by research-retention
maintenance), while calculations keep the artifact lock, and overlapping
contention is reported as a transient waiting warning with an explicit heading
instead of an error/alert. Restic commands now fail after
`stall_timeout_seconds` (900 s) without output, `unlock` is bounded to 120 s,
and System → Backups flags a transfer stage with no progress for 30 minutes.
224 focused tests (one optional skip) and Ruff pass; live restart/publication
and backup behavior are recorded in `log.md`. No allocation, order, approval,
funding or broker change.

## GLD daily behavior drill-down — 2026-10-18

**In progress — confirmation / patience experiment:** Operator requests repair
of the February–March 2024 late entry and early time exit. GLD daily only;
jointly enumerate confirmation count and progress deadline, keep range/ATR/
price stops/required progress/all other parameters fixed. Numeric fitting
pre2023, 2023 regularization/model selection, then a sealed 2024+ development
retest with entry-only and holding-only ablations. Preserve the v1 diagnostic
and provide the same daily range/entry/exit calculation detail for the revision.

**Diagnostic complete; numerical repairs remain open:** Operator restricts work
to GLD first and explicitly replaces calendar execution with daily trading for
this study. Future fitting and 2023 variant selection must compare daily rules
only. Daily completed-close decisions execute at the next session open; no
calendar rebalancing. Keep inherited v3 numerical parameters fixed for this
first diagnostic, without claiming they are a newly selected daily optimum.

Interactive dated ranges, rejected window criteria, crossings/confirmations,
actual fills, daily initial/range/trailing/time levels and retained fitting
records now cover 5,512 sessions. Seven 2024+ entries, six time-rule exits;
latest trailing activation $431.98 was never reached (peak $428.07), effective
stop $357.45. Daily baseline CAGR −1.84%, Sharpe −0.229, DD −11.99%.
23 focused tests and report source/control checks pass. Independent native
daily replay matches all 13 fills and 701 NAV observations with zero error.
Browser policy blocked local-file visual QA; no browser-rendering pass claimed.
No new fit, other-ETF study, promotion, monitoring or broker action.
Next: inspect the five-session progress test and change one GLD rule at a time.
[Daily drill-down](../research/gld-breakout-drilldown-20261018-v1/index.html).

## Joint lifecycle optimization v3 — 2026-10-18

**Complete — joint search does not validate a general breakout strategy:**
33 mixed parameters, 1,100,502 unique pre-2023 evaluations across 50 qualified
ETFs; two short histories use shared parameters. Scaled net-return/Sharpe/Calmar
45/40/15 objective, soft near-buy-hold and wide-stop penalties, two seeds,
chronological/local stability, shared/shrunk variants. Calendar 2023 selects
frozen variants/clocks; all 52 choices sealed before 2024+ replay.

Selected OOS CAGR GLD −0.19%, USO −4.11%, SOXX 42.72%, versus buy-hold
27.75%/36.67%/40.83%. Gold's fitted five-session time exit misses the rally;
all three cases failed 2023 return/drawdown guards. Only 5/52 beat buy-hold
CAGR; no positive family-adjusted bound versus buy-hold. Equal-budget sleeves
7.24% event /8.39% monthly trail matched momentum 10.11%/11.94%.
7,320 individual OOS scenarios, 204 pool scenarios, 63 focused tests and five
exact Windows-native checks pass. Report includes all variants, parameters,
seed/local diagnostics, costs/delays, attribution and failed selections.
No strategy promotion, tracking, funding or execution change.
[Report](../research/range-breakout-20261018-v3/index.html),
[recipe and interpretation](range-breakout-calibration-v2.md#joint-lifecycle-v3-follow-up).

## Range-breakout individual-asset calibration v2 — 2026-10-18

**Complete — no general validation or promotion:** 52 supported /54 reviewed ETFs,
full individual histories, 1,080 range/exit/volume choices per ETF fitted strictly
before 2023. 47 individual fits,46 passing IS guards; five shared-rule fallbacks.
2023–October16 OOS CAGR: GLD20.10%,USO−3.21%,SOXX32.11%, versus v1
3.27%/3.38%/−0.46% and buy-hold23.48%/24.71%/46.95%. Wider holding captures
gold/semiconductor rallies but raises drawdowns; oil fails OOS. Only2/52 beat
buy-hold CAGR and15/52 beat the shared rule. One positive family bound is BIL,
not a risky breakout. BIL/cash dominates standalone portfolio construction.
56,160 fractional screens,1,536 exact IS replays,1,872 individual OOS and156 pool
replays;47 tests, scoped lint and five exact native LEAN checks pass. Compact
study footprint94.65MiB. [Definition/results](range-breakout-calibration-v2.md),
[report](../research/range-breakout-20261018-v2/index.html).

## Range-breakout lifecycle factor research — 2026-10-18

**Complete — research prototype, no promotion:** Implemented adaptive 42–756-session
compression, frozen-range three-close confirmation, optional raw-volume support,
holding, heat-sensitive trailing exits, false-break stops and reset states.
Fixed 252/504-session controls remain. Reviewed 53 existing-pool candidates and
tested 50; after explicit operator steering, added a separately pinned audited USO
history for 51 supported / 54 reviewed without changing the original 50 inputs or
FR25 control. Tested selection, standalone trading and a 20% FR25 sleeve under
monthly/event timing and six cost/delay cases: 972 fixed and 36 continuous
walk-forward replays across the two pools. Four native LEAN checks match exactly;
37 focused tests and scoped lint pass. About 164 MiB of artifacts, with one source
snapshot per pool and compact scenario paths.

Primary extended-pool trading: 2024+ CAGR 9.23%, Sharpe 1.413, drawdown −4.63%,
46.45% exposure; full-period CAGR 4.76%, Sharpe 0.764. The 20% tilt earns 17.00%
versus matched FR25's 19.37%; its construction-matched blend earns 15.99% with
higher Sharpe. Zero family-adjusted positive contrasts; one-session delay and
20 bp costs materially erode trading performance. Includes GLD/USO/SOXX/XLE case
charts and losers/missed trends. No monitoring/allocation/broker policy changed.
[Definition, findings and next work](range-breakout-factor.md);
[full report](../research/range-breakout-20261018-v1/index.html).

## Disk retention and Windows native migration implementation — 2026-10-18

**Complete — native cutover, research retirement, host compaction and broker follow-up.**
Final follow-up acceptance passed at 16:40 local time on October 18. Administrator
compaction reclaimed 246.15 GiB in its measured receipt; the Docker VHDX is now
2.72 GiB. Gateway is healthy and fresh reconciliation matched all six positions,
with no warnings or unmatched orders/fills. The operator already enabled paper
policy revision 19; its prior account, binding, strategy and 1,000,000 CNH cap are
unchanged. No additional policy revision was written. Live routing stays disabled.
Retired 815 selected roots: 95 superseded calculations, 128 completed-study leaves,
264 unreferenced model revisions and 328 governance projections. Verified exclusive
file contents removed total 97.73 GiB. Findings, recipes and retirement receipts
remain; protected active studies, canonical audited histories and broker evidence
passed checks. The final inventory measured about 133 GiB logical contents in `var/`,
down from 477.32 GiB; hard links make this distinct from physical reclaimed space.

Native PostgreSQL/Parquet migration verified 50,206 publications, 10,065 governed
pairs and 34,772 unique fragment hashes. Native NATS restore/reliability checks,
independent native LEAN parity, restricted-worker tests, isolated database/queue
restore and Docker-free cold startup passed. The final app revision is
`b528d1061f7757f1bcc434529662beb20251fcd69748878e7870d91b43eeddc4`:
12 native runs and artifact hashes passed; all seven monitored strategy reports
are served through October 16. Allocation control is unchanged. Worker runs are
serialized, limited to two CPUs and 4 GiB, with no network capability.

The exact first native NAS snapshot is
`8e0658e40f3d0b0451ee9770eb8d4d8c9364c26bfbb3ce43048f1277c10e0de5`.
A fresh post-calculation incremental backup completed and passed exact identity,
manifest and dependency readback, including the newly published calculation:
`2d08c381db7938ac4c0c7a1dc2efdd34e67428239a832f8f11507ef96aebc289`.
It reused 1,287,668 files and added 124,934,927 packed bytes; normal hourly supervision
has resumed. Snapshot selection now
resolves the tagged original candidate and explicitly selects its incremental parent.
The final 1,903-case broad run had one Docker-dependent test fixture failure; its
repair and backup regressions pass (21 cases). Four real isolation tests, 17 final
report/resource tests and 15 final backup tests pass; documentation links and lint
pass. Earlier retired-replay skips and repaired failures are recorded in the log.

Removed the exact project ClickHouse container, both legacy Docker data volumes
and all three images, with ownership checks and a retirement receipt. Docker and
its only WSL distribution are stopped, Docker auto-start is absent and the VHDX
is detached. Operator-run compaction and a subsequent exclusive-access check passed;
the receipt records 267,222,253,568 bytes before and 2,918,187,008 after. D: had
790.33 GiB free at the final host check. Automatic approval review blocked
removal of both disposable restore-test roots; they remain with compact evidence:
`var/system-backup/postgres-restore-drill/data` and
`D:/systematic_trading_data/native-restore-drill-20261018`.
`operator-followup-acceptance.json` verifies unchanged allocation control, paper
policy, reconciliation, seven served reports and healthy core native services.
The first resumed hourly backup also completed (snapshot
`40cbff997b972b940ec7b3f8dd440ca379cca2e06c14ca27621c6fcfd730d656`).
Existing daily coverage/acquisition and execution-benchmark gaps remain visible;
neither migration nor reconciliation waives their data-quality checks.

## Disk retention and Windows native migration plan — 2026-10-17

**Done — plan and durable policy; implementation queued:** The operator prioritizes
memory/storage over recomputation and explicitly permits retiring bulky archived
research artifacts without exact replay copies. Selected replacement: native Windows
PostgreSQL metadata/operations, compressed Parquet/native DuckDB, native NATS and a
Docker-free calculation/independent-validation path. The live catalog has 22 archived
entries (21 IDs) and seven monitored strategies; FR25 is SOTA and 100% paper allocation
at control revision 7. Latest two complete calculation directories total about
0.89 GiB versus 58.20 GiB for 239 revisions. Savings remain subject to active and
paper-evidence pins and hard-link accounting. Compact summaries and retirement
records replace an unconditional keep-every-experiment rule; no full backup of
deliberately disposable output is required. [Implementation plan](storage-retention-and-windows-native-plan.md)
covers seven ordered stages, exact code boundaries, native engine isolation/parity,
atomic publication, cutover/delta rollback, backup/restore and cleanup acceptance.
Next: stage 1 retention records/summary serving and guarded deletion manifest, then
diagnostic cleanup. No data deletion, service migration or runtime change in this
planning session; the earlier automatic-review deletion rejection remains recorded.

## Storage and service resource review — 2026-10-17

**Done — assessment; cleanup/resource policy remains follow-up:** `var/` contains
4.83M files / 477.32 GiB logical lengths. The apparent 353.17 GiB governance tree
has only 18.43 GiB of unique file contents because of existing hard links; blanket
deletion would overstate savings and break pinned research evidence. Current study
batch hashes/publications verified. Tracked bundles (58.20 GiB), study artifacts
(53.53 GiB) and models (6.77 GiB) require dependency-aware retention/deduplication.
Outside `var/`, ClickHouse holds 82.53 GiB of diagnostic logs. NATS process memory
is about 43 MiB despite a much larger Docker-accounted figure; ClickHouse's cgroup
is dominated by file cache. Neither service has a container cap; the scheduler
allows three 4 GiB LEAN workers with only 2 GiB reserved for services. Native NATS
is possible, while ClickHouse still needs WSL on Windows and LEAN still uses Docker.
Removal of a verified stopped 3.586 GiB restore-test cluster was rejected by
automatic approval review (“blocked by policy”). **No files were deleted and no
runtime settings changed.** Next: diagnostic retention, measured service/worker
budgets (P6.15), verified backup completion and dependency-aware artifact retention.
See [the storage review](repository-maintenance.md#storage-and-memory-review--october-17-2026).

## Codex desktop crash investigation and workspace-view fix — 2026-10-17

**Done — containment applied; app-side crash handed to OpenAI:** Operator reported
repeated ChatGPT/Codex desktop crashes while working in this repository. Ten Crashpad
reports are retained (nine on 2026-10-17), with the latest Electron main-process crash an
access violation `0xC0000005` in `chrome.dll`, `ERR_WORKER_OUT_OF_MEMORY` worker events,
and 4.8M-file/476 GB `var/` data trees feeding the app's file search and turn-diff
snapshots. `.gitignore` now excludes the four bulk local data trees (`var/governance/`,
`var/research/`, `var/tracked_strategies/`, `var/tracked_models/`): the repository view
fell from 4,610,923 to 2,808 files for file search and from 4,610,057 to 1,948 untracked
files for git snapshots, with enumeration from 4.0 s/19.0 s to 0.1 s. Tracked `var/`
evidence is unchanged (160 files). The crash itself is in the OpenAI client (dumps were
uploaded via Crashpad); environment follow-ups (memory/pagefile headroom, sandbox reset,
network reconnects, app version) are recorded in [log.md](../log.md). No app calculation
source, monitoring, capital, broker or live setting changed.

## Remove the annual research cost ceiling — 2026-10-17

**Done — policy/audit and October 31 net retest:** The operator removed the 44 bp annual-cost rejection rule.
Evaluate incremental returns after incremental trading costs, with net Sharpe,
return/drawdown guards, cost/delay sensitivity and chronological validation.
The executable diagnostic and historical-reproduction entry points are separated;
162 focused tests and Ruff pass. Seven cost-only withheld cases are identified
([audit](research-cost-policy-review-2026-10-17.md)). Guarded restart and fresh matched
reconciliation passed; the prior paper policy/cap was restored. Existing raw-input
coverage issues remain independent of this change. The fixed 16-arm net replay is
now [complete](../research/cash-relative-net-20261031-v1/results.md), with Sharpe/Calmar,
FR25 controls and current monitored context. The operator retained that evidence;
the six Alpha101 follow-ups are now complete above. Stop for their discussion.
Frozen evidence and promotion controls remain separate.

## Historical cash-relative screen — superseded interpretation, 2026-10-17

**Done — 16/16 rejected; class-first candidate misses the cost ceiling:** the
registered cash-relative score is compared with merely removing BIL, under pooled
and class-first construction and monthly/0.10/0.40/0.80 adoption. Class-first monthly
clears the heuristic information margin (3.59x versus 3x), but costs 45.66 bp
against the unchanged 44 bp ceiling. All dynamic mappings cost at least 108.46 bp.
Later static payoff improvements are before costs, exposure-sensitive and already
inspected; no replay admission or promotion follows. Comparable-class evidence is
sparse. [Full findings](cash-relative-momentum-findings.md).
All 52 candidates/50 published histories are accounted for; BIL is a measured
reference with zero target. 72 tests, Ruff and independent checks of 5,800 targets,
16 policies, 5,698 adoptions and 554 paired payoffs pass; 2,900 parent targets
reproduce exactly. Inputs, code and results are hash-verified. The reserved
October 19-April 20 prospective design remains inactive after rejection.
Next: review the cost constraint and whether a separately frozen turnover mechanism
is justified with the signal fixed; no threshold/holding-period tuning or ceiling
relaxation. No app source, monitoring, capital, broker or live setting changed.

## Historical class and volatility screen — 2026-10-16

**Done — 16/16 mappings rejected; ready for review:** the frozen 50-fund
construction screen compares pooled/class-first selection, raw/volatility-normalized
126-session momentum and monthly/0.10/0.40/0.80 target adoption. Fourteen mappings
exceed the 44 bp cost ceiling. The two normalized monthly mappings cost 24.84/38.15
bp but have information margins of only 1.91x/0.55x versus the required 3x.
Their later-period mapping ICs turn negative; the pooled version averages 45% BIL
plus 41.64% cash. No mapping qualifies for portfolio replay.
[Findings, chart and full attribution](class-volatility-screen-findings.md).
57 focused tests and Ruff pass; independent checks reproduce 5,800 daily targets,
16 policies, 4,485 adoptions, 128 turnover windows and 2,144 IC observations.
The protocol, published inputs and source/result hashes are frozen. Stop this
item for review before another hypothesis; no retuning or FR25 rescue. Historical
membership/mandate limitations and P6.15 remain open. App calculation source,
monitoring, allocation and trading settings were not changed.

## Market-data freshness incident — 2026-10-15

**Repair deployed; broad catch-up running:** AAPL is audited/published through
October 14. The intraday selector now returns its five recorded symbols in 0.11s
(previously a 4.07 GB manifest scan exceeded a 45s timeout), and charts load.
The application owns automatic daily refresh for supported current-listing
candidates, with per-symbol quarantine/retry and retained historical conflicts.
Independent freshness checks now make missing/stale daily data and intraday gaps
degrade System health and create durable alerts, including when child processes
exit successfully with warnings. Market Data displays these warnings directly.
132 regression tests, Ruff and live API/browser checks passed. The original paper
approval policy/cap was restored after matched reconciliation; live remains disabled.
**Open:** catch up the broad daily backlog, investigate quarantines and unsupported
identities, and configure an external alert channel if required (SMTP is currently
unconfigured). Do not call broad coverage recovered until actual endpoints pass.
[Incident and recovery details](market-data-freshness-2026-10-15.md).

## Rebalance mechanism review — 2026-10-15

**Standing rule and publication checks complete:** Future research must evaluate
dynamic rebalancing alongside fixed-interval controls; this is recorded in
`AGENTS.md`, the continuous-research playbook and research-state rules. The operator
authorized commit/push of P4.22/P4.23 source, tests, findings and compact acceptance
receipts. Research source matches the accepted frozen versions; Ruff, document
links and receipt hashes pass. Concurrent market-data work is a separate change.

**P4.22 and P4.23 completed; top-six monthly retained:** The 132-scenario
fixed-top-six study retained monthly in all three annual selection windows and
the final trailing-three-year window. Both parents reproduce 70 monthly decisions;
six native LEAN/Python checks pass, including the 0.10 intramonth policies.
[Results](../research/target-change-rebalance-20261015-v1/results.md).
The joint (X, n) study completed 588 full-size scenarios: X is maximum selected
ETF count and n is the target-change threshold. All three annual selections and
the final trailing-three-year selection retain 6/monthly. Wider selection lowers
traded notional but reduces net return and Sharpe in this current FR25 pool.
Top four/monthly passes performance guards in two early windows, but fails the
registered neighbor-stability requirement; no pair passes in the later windows.
The 6-by-8 grid, Sharpe/return/drawdown guards and cost/delay scenarios were frozen
before joint results. [Joint findings](../research/selection-width-timing-20261015-v1/results.md). Trading settings
and live-disabled posture stay unchanged. The operator distinguishes strategy
change (`latest theoretical - last adopted target`) from trading alignment
(`latest adopted target - actual held`). Only strategy change is optimized;
housekeeping remains in Trading. This supersedes the initial review's proposal
to use held weights in the strategy trigger and include paper drift in the grid.

[Registered protocol](target-change-rebalance-plan.md): current FR25/14 primary,
F3/12 transfer check, full-pool validation later by explicit operator choice.
Monthly plus eight target-distance thresholds competes with monthly and daily
controls. Net Sharpe selection has fixed return/drawdown guardrails, chronological
three-year selection windows, neighbor stability, six cost/delay scenarios and
an explicit monthly fallback. Pin published inputs and verify all used hashes
before running; retain existing model cadence and full account-level accounting.
Existing historical periods are inspected evidence, not untouched holdouts.
The operator explicitly authorized last-monthly macro fallback when an exact
daily snapshot is absent; retain source timestamps and carry-age diagnostics.
F3 preserves its current legacy adjusted-price/source-volume activity proxy and
is a sensitivity comparison, not raw-activity transfer confirmation.
The [joint X/n protocol](../research/selection-width-timing-20261015-v1/protocol.json)
now has membership-turnover attribution, independent checks of 98 adoption
policies and six native LEAN/Python parity checks. All 1,453 top-six daily targets
per parent and 60 common parent economic replays match exactly. Expanded-pool
validation remains later, conditional on a separately qualified parent.
The downloaded Gârleanu-Pedersen journal paper
has verified identity, 32 pages and a provenance/hash record in references.

The initial review verified daily indicative targets, monthly backtests and the
existing paper individual-ETF 0.02 alignment policy. Its 109 passed / one skipped
focused checks remain dated review evidence. P4.22 implementation checks passed
114 tests with one optional skip before the joint-study extension. The joint
extension passed 119 tests with one optional skip; Ruff, report rendering and
artifact/input hashes pass.
[Snapshot](../var/reviews/rebalance-20261015.json) and [log](../log.md).
No strategy, funding, threshold or routing setting changed.

## Repository restructuring and maintenance — 2026-10-12

**Done — source and local maintenance:** Separated presentation assets, API
contracts and pure preview construction; repaired invalid preview inputs, cap
rounding and the relocated Alpha101 reference. Static page rendering and streaming
hash verification have measured improvements. Consolidated current docs and
preserved complete originals; compressed seven verified logs from 92.8 MB to 6.3 MB.
**Validation:** 1,691 passed / 55 optional skips; Ruff, local links, whitespace,
isolated wheel rendering, frozen bundle resources and archive hashes pass.
[Scope, measurements and recovery](repository-maintenance.md); receipts in
`var/maintenance/`. Existing uncommitted execution work and all trading/data gates
are preserved. **Deployed October 13:** guarded restart, matched reconciliation,
existing paper policy restored and application catch-up verified. Historical
partially filled orders remain in the ledger. Later source changes require their
own guarded restart; the source-identity check remains enforced.

## Execution readiness and ETF expansion — 2026-10-13

**Delivered — execution and first-wave study; research rejection ready for review:** scalable paper execution
contracts and FR25 readiness (P8.1-P8.5), then the accepted P4.16d first admission
wave, then reproducible full-admitted-pool backtests. Stage 1 inventory/rules were
reviewed and the operator instructed continuation. Preserve existing allocation
approval, reconciliation and live-disabled controls. Deliver a concrete conditional
5% FR25 / 95% F3 preview after readiness; tradability itself does not fund a strategy.
Baseline blockers: unbound FR25 financial/raw-activity inputs, first-component-only
instrument resolution and no execution contract registry. Record fresh operational
and parity evidence before calling FR25 paper-ready.

Source implementation and focused parity checks now pass; the immutable 14-ETF
execution registry contains fresh issuer/IB identities and successful account-bound
paper previews. All 38 proposed additions also have verified broker identities.
Deployment, app catch-up and the conditional allocation preview passed on October
13; allocation remains F3 100%. Recorder publication now covers 39 of 41 entries.
The October 14 retrospective study pins the completed catalog, reviews all 52
candidates and supports 50 common-window histories (BWX held, CPER zero-volume limitation).
Expanded FR25 failed the registered pre-test (67.73 bp implied cost versus 44 bp; IC −0.01463), so its portfolio replay was withheld. Original-pool 5/10 bp controls and URTH passed native parity. [Full findings](etf-expansion-findings-2026-10-14.md). Final acceptance: 1,713 full-suite tests passed / 55 optional skips, five additional preview/frozen-runner checks and 14 dispatcher regression checks (one new). App catch-up and refreshed FR25 preview passed, reconciliation matched, and the same F3 policy was restored. Final platform health is OK. Funding remains F3 100%; there is no pending allocation.
See [session evidence and acceptance](execution-readiness-2026-10-13.md).

## Current priorities

**November 22 checkpoint:** the withheld ETF net-retest queue and P4.20 governance
are complete. P4.21's Alpha33 pilot is complete and set aside; the FR25 stop study
is closed and the historical conditional sleeve is archived. P4.24's strategy
remains deferred while data prerequisites are qualified. The retained-source
inventory is complete; next inspect original/amended filings and dated identity,
then extend holdings and long stock return/action coverage. See the
[current plan](signal-decay-and-alpha-plan.md) and
[readiness inventory](../research/p424-readiness-20261122-v1/report.md).
Platform profiling/shared-feature deployment is complete; the separately recorded
intermittent HTTP timeout remains open. The following October 17 paragraph and
allocation receipt are historical context, not current queue or cost gates.

**2026-10-17 research session — Review:** P4.16d stage 1 accepted: 299
symbol/regime records (298 provisional fund references), proposed taxonomy and
complete gap matrix, 38-addition first wave alongside the original 14, frozen
proposed screening rules and file-density/capacity estimates. All 16 input
snapshots and the pinned catalog hashes verify; 11 inventory tests pass.
[Inventory report](etf-universe-inventory-2026-10-13.md). Research ingestion is
enabled; expanded FR25, class/volatility and the cash-relative follow-up all failed
their pre-tests. The cash-relative class-first rule clears the heuristic IC margin
but misses cost admission. [Latest findings](cash-relative-momentum-findings.md).
No allocation change. The HYXU closure claim is corrected
from primary sources; its legacy history and new EUHY regime remain quarantined.

- P4.19 retrospective execution references complete; retain current execution policy.
  [Findings](execution-reference-findings.md). Missing fills/contracts and raw-unit
  limitations remain; this does not qualify continuous intraday research inputs.
- P4.16d: substantial ETF candidate inventory, dated taxonomy and comparable groups,
  followed by audited admission, app readiness and full-pool research.
- P6.15: measure worker memory and scheduling before expanding concurrency.
- P8.1–P8.5: minimum 14-ETF paper execution acceptance passed; broader registry
  migration and market support remain separate work.
- Last recorded paper allocation: F3 100%, revision 5, no pending change (2026-10-12
  acceptance receipt). This is historical context; consult app state before acting.

## Operating Rule

Before starting work:

1. Read `docs/industrial-platform-plan.md`, `docs/execution-kanban.md`, and `log.md`.
2. Pick the highest-priority `Pending` or `Review` item that is not blocked.
3. Move it to `In Progress`.
4. Record assumptions or blockers in the item notes.

After finishing work:

1. Move completed items to `Done` only after tests or equivalent verification pass.
2. Add evidence paths, commands, or reports.
3. Update dependent items if their status changed.
4. Add a concise entry to `log.md`.

## P0: Project Memory And Governance

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P0.7 | Pending | Decision log discipline | Every architecture or production-control decision gets a dated `log.md` entry. | Ongoing habit, not a one-time task. |

## P3: Market Data Recording And Data Quality

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P3.4a | In Progress | Pilot raw-data proving and audit loop | Record a small ETF pilot, audit raw/catalog coverage, inspect gaps/duplicates/freshness/disk use, and only then scale. | Pilot capture and historical recovery are implemented. Delayed quote samples remain inspection-only; paid real-time entitlement and admitted continuous intraday coverage remain unresolved. See [intraday recovery](intraday-recovery.md). Historical receipts remain in the archive. |
| P3.4 | In Progress | Normalized bar/quote pipeline | Convert raw records and external daily loaders into columnar golden daily/intraday tables with quality flags. | Daily serving and governed research publications exist. Remaining: normalized intraday serving, explicit source precedence/disagreement and comprehensive gap/freshness panels. Old row counts and repair receipts are historical; see [data governance](price-governance-2026-09-26.md). |
| P3.4c | In Progress | Migrate strategy, rebalance, PnL, and backtest market-data reads to ClickHouse | Signal generation, portfolio rebalance proposal generation, dashboard valuation/PnL, and stored backtests read daily bars from ClickHouse `market_data.daily_bars` instead of SQLite `price_bars`; SQLite price endpoints are either deprecated or explicitly marked legacy. | PostgreSQL/ClickHouse are the active store defaults; SQLite is explicit offline test/recovery only. App strategy decisions consume pinned governed publications. Remaining: intraday serving and full migration/soak acceptance. See [analytics migration](analytics-migration.md). |
| P3.5 | Pending | Data freshness checks | Detect stale bars, missing FX, source gaps, duplicates, and clock drift. | Alerts must be generated. |
| P3.6 | Pending | Replay a trading day | Reconstruct a paper-trading day from recorded data and compare to stored decisions. | Phase 2 exit criterion. |
| P3.7 | Blocked | Paid/primary market-data vendor | Source-of-record vendor choice and credentials are not settled. | Use IB/Yahoo/Tushare only as current interim sources. |
| P3.8 | Pending | Promote `review` series to `audited_with_limitations` | Investigate the `review` population, fix the fixable gaps, and stop conflating "fixable data gap" with "never certified". Acceptance: every reviewed series is either promoted with evidence or reclassified under an explicit permanent limitation; the decision gate in `portfolio/decision_inputs.py` then reflects a meaningful distinction. | **Deferred by the user 2026-10-10:** leave the gate as it is for now and spend effort later on promotion. Triage of batch `b02d9372…` (5,341 series; 1,056 `audited_with_limitations`, 3,482 `review`, 803 `unavailable`): all 3,482 `review` series carry the same four certification gaps (`identity_not_certified`, `raw_tape_not_certified`, `listing_boundary_not_certified`, `listing_history_not_certified`), and 3,471 also carry at least one data gap. By research role the population is `underlying-sector-hhi-20260926-v1` (3,460) and `ivv-constituents-2012-2026-v1` (680, partly overlapping), i.e. research-only constituent stocks. **Only 4 `review` series are ETFs, and none is in the trading universe: IVV (1,014 cross-source conflicts), XLF (890), XLRE (2 volume conflicts), HYXU (stale 2020 tail, 1,304 conflicts; **2026-10-13 correction:** name/symbol and mandate changed to EUHY in 2025, not a proven 2020 closure; [evidence](etf-universe-inventory-2026-10-13.md#corrected-hyxu-identity)).** Suggested tiers: (1) the four ETFs, including separately auditing HYXU/EUHY dated identity and mandate regimes; retain `review` until evidence qualifies; (2) the two data-gap classes across the constituent population — `volume_conflicts` 2,818 and `cross_source_conflicts` 2,401 — which likely share a few systemic root causes (provider volume conventions, source precedence) and so may flip in bulk from one rule fix; (3) identity and tape certification, which needs a security master and is blocked on the same access gap as P3.7/CRSP. |

## P4: Research, Backtest, And Promotion Registry

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P4.1 | Pending | Strategy spec schema | Versioned strategy spec includes universe, data, features, schedule, risk, execution, and artifacts. | Required before registry. |
| P4.2 | Pending | Strategy promotion registry | Persist state transitions from idea to retired with evidence and approval. | Should emit promotion events. |
| P4.3 | Review | LEAN integration design | Document how current strategy definitions map into LEAN or LEAN-equivalent runs. | LEAN design is implemented; reconcile the original milestone with [worker contract](lean-backtesting.md) and remaining promotion requirements. |
| P4.4 | Review | LEAN smoke backtest | One current SOTA or simplified strategy runs through LEAN path with reproducible artifacts. | Native smoke and long-history parity passed in [validation evidence](lean-validation-2026-09-26.md); do not treat historical data as certified for promotion. |
| P4.5 | Review | Backtest artifact hashes | Reports, inputs, configs, and outputs are hashed and linked to strategy versions. | Frozen bundle and output hashes plus registry exist; acceptance now concerns coverage of the broader promotion contract. |
| P4.6 | Pending | Overfit/stability gate | Promotion requires split, benchmark, turnover, fee, stress, and parameter stability checks. | Extend current SOTA workflow. |
| P4.7 | Done for native Windows runtime | LEAN runtime/dependency setup | Pinned native runtime and independently validated accounting path. | October 18 cutover accepted; Docker/WSL retired. Broader promotion and data evidence remain separate; see [native runtime](native-windows-runtime.md). |
| P4.22 | Done; monthly retained | Target-change threshold rebalance study | Latest theoretical versus last adopted target; independent of account holdings; causal selection, guards, cost/delay stress and native parity. | [Results](../research/target-change-rebalance-20261015-v1/results.md). 132 scenarios, six native checks. Explicit monthly macro fallback; F3 legacy-basis sensitivity. |
| P4.23 | Done; 6/monthly retained | Joint selection-width X and target-change threshold n | Frozen 6-by-8 grid; 588 full-size scenarios, six native checks and 98 independent adoption checks. Wider selections reduce turnover but do not qualify under FR25 selection guards/stability. | [Results](../research/selection-width-timing-20261015-v1/results.md). F3 is legacy-basis sensitivity; expanded-pool validation later. No monitoring or trading changes. |
| P4.16d | Partial; cash-relative retained as research evidence | Substantial tradable ETF expansion, granular classes and volatility-aware ranking | Versioned inventory/taxonomy, audited admission, app/execution contracts and controlled full-pool comparisons; historical membership and duplicate exposure checks. | [Inventory](etf-universe-inventory-2026-10-13.md) and first wave delivered. Historical expanded-FR25/class screens withheld net replays under retired proxy rules; no net verdict established for those arms. [Cash-relative net retest](../research/cash-relative-net-20261031-v1/results.md) now complete: useful matched-control improvement, no guarded FR25 replacement. Historical membership/mandates and broader tradability remain open. P4.16c parked. |
| P4.20 | Done; discussion checkpoint | Versioned evidence and decay review | Hash-bound dossier, actual sample reuse, explicit decay/stability states, net controls/frictions/chronology; no universal half-life/IC/cost veto or automatic authority. | [Policy and worked Alpha54 assessment](research-evidence-governance-v1.md). 37 tests pass, one Windows skip. Existing app/operator/broker controls remain separate. |
| P4.21 | First Alpha33 backtest complete; signal set aside by operator. | Look-through constituent alpha | Compute structurally cross-sectional alphas on a dated constituent universe and aggregate with each fund’s available holdings. | [Nov 8 report](../research/p421-alpha33-pilot-20261108-v2/index.html): 14 qualified ETFs, 108 net cases, native parity and weakest inspections. No edge established in the 63-session pilot; retain evidence, no further Alpha33 tuning. |
| P4.24 | Deferred; operator-approved later-stage idea | Direct-stock constituent momentum tilt | Hold the stocks, overweight stronger momentum and underweight weaker momentum relative to each ETF's dated constituent weights. Compare against an untilted clone and the ETF, with fixed/dynamic timing and chronological net robustness. | [Scope and prerequisites](signal-decay-and-alpha-plan.md#p424--direct-stock-constituent-momentum-tilt-deferred-prerequisites-first). Qualify longer stock returns, holdings availability, corporate actions/delistings and direct-basket accounting/costs first. This is not ETF ranking. |

## P5: Portfolio Blotter And Execution Controls

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P5.1 | Pending | Rebalance blotter domain model | Model current, target, proposed orders, expected cash, FX, fees, residuals, and constraints. | Stronger than current proposal preview. |
| P5.2 | Pending | Pre-trade check engine | Checks stale data, missing FX, price bands, buying power, duplicate orders, open orders, turnover, concentration, and live caps. | Must block routing. |
| P5.3 | Pending | Blotter API | Dashboard/API can show proposal, constraints, violations, and operator decision actions. | Current dashboard can be extended. |
| P5.4 | Pending | Resize/defer workflow | Operator can approve, reject, resize, defer, or cancel generated orders. | Must persist audit events. |
| P5.5 | In Progress | IB connection health gate | Confirm server time, account, managed accounts, next valid id, and profile before routing. | Read-only recurring broker health, failure backoff and reconnect wakeups exist. Preserve fresh environment/account readiness before every route; ongoing hardening and external Gateway login remain operational dependencies. |
| P5.6 | In Progress | Broker reconciliation gate | Compare IB positions, cash, open orders, fills, and commissions before routing. | Routing and EOD enforce fresh broker reconciliation; durable individual executions and reviewed recovery exist. Broader open-order/commission reconciliation acceptance remains open. See [trading operations](trading-operations.md). |
| P5.7 | Pending | Live kill switch | A hard config/runtime switch prevents live order routing immediately. | Must be tested in paper. |
| P5.8 | Pending | Live capital caps | Per-account, per-strategy, per-symbol, per-order, turnover, and drawdown caps. | Required before Phase 5. |
| P5.9 | Blocked | Live account enablement | Requires explicit human approval, credentials, account id, and proven paper evidence. | Keep live disabled. |
| P5.11 | Blocked | Intraday signal activation and stop-loss execution | Publish audited intraday bars usable for research, then add intraday routing, broker-side or monitored stops, intraday pre-trade risk checks and intraday reconciliation. Until both exist, any stop-loss research is limited to a daily-resolution approximation (a stop fills when the session low breaches it), and that approximation must be disclosed because it flatters stops in gap-down markets. | Registered 2026-10-10 from the [signal decay and alpha plan](signal-decay-and-alpha-plan.md). This is a **platform** workstream, not research: there are no intraday tables in ClickHouse, the recorder holds only raw five-second sampled quotes for five ETFs from 2026-04-04 flagged `research_approved: false`, and routing is a single monthly TWAP window. Blocked on intraday data publication plus P5.1-P5.4. |

## P6: Observability, Alerts, And Incidents

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P6.15 | Implementation complete; whole-refresh measurement open | Native research worker scheduling and resource measurement | Preserve isolated workers, independent parity and atomic publication; measure end-to-end refresh in addition to components. | October18 native cutover, October30 multicore scheduling and October31 Windows-managed memory implemented. 4.28x fitting-stage and 3.44x isolation-inclusive component speedups measured; not whole-refresh claims. No new Docker/WSL dependencies. [Measurements](calculation-performance.md). |
| P6.1 | Pending | Metrics contract | Define service, data, queue, strategy, portfolio, execution, and reconciliation metrics. | Prometheus/OpenTelemetry compatible. |
| P6.2 | Pending | Local metrics endpoint | API/service exposes metrics for scraping or dashboard display. | Start with FastAPI endpoint if needed. |
| P6.3 | Pending | Grafana dashboard plan | Dashboard panels defined for data freshness, queue lag, broker state, PnL, exposure, and alerts. | Implementation depends on metrics path. |
| P6.5 | Pending | Desktop popup alert channel | Local machine popup for trading-critical warnings/errors. | Windows implementation required. |
| P6.6 | Pending | Incident registry | Alerts can open/update/resolve incidents with durable status. | Links to event ids. |
| P6.7 | Pending | Alert delivery audit | Track which channels received each alert and whether delivery failed. | Required before live. |
| P6.8 | Blocked | SMS/push provider | Requires provider choice and credentials. | Email exists; urgent channel pending. |

## P7: Daily Operating Loops

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P7.1 | Pending | Daily post-trade report | Generate PnL, attribution, slippage, fills, reconciliation, and alert summary. | Uses `.agents/skills/daily-post-trade-analysis.md`. |
| P7.2 | Pending | Continuous research report | Daily/weekly challenger report updates research state and candidate status. | Uses `.agents/skills/continuous-research-loop.md`. |
| P7.3 | Pending | Robustness review report | Weekly service/data/queue/broker/alert health review. | Uses `.agents/skills/system-robustness-review.md`. |
| P7.4 | Pending | Promotion review report | Formal approve/reject/defer/retire artifact for strategy transitions. | Uses `.agents/skills/strategy-promotion-control.md`. |
| P7.6 | Pending | Disaster recovery drill | Backup and restore check for trading-critical local state. | Required before live. |

## P8: Execution Generality

| ID | Status | Work item | Acceptance criteria | Notes / dependencies |
| --- | --- | --- | --- | --- |
| P8.1 | Done for the reviewed US-listed USD ETF boundary | Contract identity registry | IB `reqContractDetails` captured raw, audited and published as an immutable hash-versioned registry carrying `conId`, `secType`, `localSymbol`, exchanges, currency, multiplier, `minTick` and trading class. Ambiguity fails closed. Re-derivable from retained raw evidence. | Foundation for everything else. Uses the existing raw-first, audit, publish discipline rather than a new pattern. |
| P8.2 | Done for the reviewed US-listed USD ETF boundary | Symbol to contract resolution | Resolution requires explicit disambiguation keys (ISIN, or exchange plus currency hint) and rejects ambiguity instead of guessing. Deterministic and recorded per decision. | The hard correctness problem: `BHP` is an ADR on NYSE and a listing on LSE and ASX. A ticker-only lookup is the failure being retired and must not return as the new default. |
| P8.3 | Partial: frozen membership and component unions implemented | Registry-backed universe selectors | Universes become declared selectors over the registry plus explicit membership, replacing the literal `Instrument` dicts in `research/etf_universe.py`, `all_weather_universe.py` and `stock_universe.py`. Existing universes resolve identically to today. | A new instrument then costs a registry entry, not a code edit. Research definitions keep their frozen membership. |
| P8.4 | Done for the reviewed US-listed USD ETF boundary | Instrument admission gate | A contract is tradable only when identity is verified, an audited price history exists, a CNH FX path exists, IB reports it tradable for this account, and its market rules are registered. Admission is an immutable event and every instrument can answer "why not tradable". | Admission stays narrow and reviewed; capability is what generalises. |
| P8.5 | Done for the reviewed US-listed USD ETF boundary | Capability check replacing the hard-coded allocation gate | The shared conservative execution-contract check is extended to verified instrument capabilities: a strategy is allocation-supported when every instrument in its resolved universe is admitted for execution and its execution contract is registered. FR25 and M1/14 become allocatable by admitting XLE and XLB, with no code change. | 2026-10-13: UI/backend share the registry-backed check; FR25/M1 admission and the conditional FR25 preview passed. First customer is deliberately XLE/XLB, which are US-listed USD ETFs, so P8.1-P8.5 need no FX, calendar or data widening. |
| P8.6 | Blocked | Per-currency CNH FX path | Non-USD instruments valued and reconciled in CNH with point-in-time discipline and a declared authoritative source per pair. | **Blocked on data, not engineering:** FX is a documented unresolved input class. Until it is resolved, "any IB tradable" silently means "any USD tradable". |
| P8.7 | Pending | Per-venue calendars and execution windows | Each listing venue has its own session calendar and an execution window in its own timezone, with a defined convention for asynchronous sessions and an explicit valuation date. | `exchange-calendars` is already a dependency. Today routing assumes US sessions only (`live/sota.py:113,281`). |
| P8.8 | Pending | Lot size, tick and minimum-size enforcement | HKEX board lots and TSE hundred-share lots cannot produce an invalid quantity; venue tick regimes enforced at sizing. | The US ETF registry validates whole-share support and cent ticks. Board-lot multiples, non-US tick regimes and broader multipliers remain unsupported. |
| P8.9 | Blocked | Multi-currency governed price lane | Non-USD and non-ETF series admitted through the existing audit and publication process, with per-venue sources, retention rights, basis and corporate-action coverage. | **Blocked on source and licence decisions.** `research/governed_refresh.py:144` currently requires `currency == "USD"` and `instrumentType == "ETF"`. |
| P8.10 | Pending | Generalised exposure, staleness and reporting | Country and currency aggregation, staleness checks and reports correct across venues and calendars. | Reconciliation itself matches on `order_ref` and is already symbol-agnostic, so this is mostly free. |

## Next Recommended Work Order

Revised after the 2026-10-11 second review. The research queue is now governed by the
[signal decay and alpha plan](signal-decay-and-alpha-plan.md); the items below
are the cross-cutting platform work that runs alongside it.

**Research, updated November 22.** All withheld net replays are complete;
Alpha33 is set aside and the FR25 stop round is closed. Continue P4.24 data
prerequisites from the [completed retained-source inventory](../research/p424-readiness-20261122-v1/report.md):
original/amended holdings and dated identity, wider historical holdings, then
long stock total returns/actions and independently validated basket accounting.
The direct-stock strategy remains deferred. Freeze and discuss its concrete
ETF / untilted clone / tilted clone protocol before any performance test.
Continue bounded data checks autonomously under the November 7 cadence; discuss
new investment choices/findings. Do not restart closed studies from older notes.

**Platform, in parallel:** the new **P8** execution-generality phase
([plan](execution-generality-plan.md)) removes the 12-ETF assumption. Its critical
path P8.1–P8.5 is deliberately narrow — XLE and XLB are US-listed USD ETFs, so
opening the 14-ETF allocation gate needs no FX, calendar or data widening — and
it replaces the hard-coded strategy gate so the next strategy needs no code edit.

Platform and data work, in parallel:

1. Qualify original-release sector and energy history — the standing prerequisite for any new feature block. Historical EIA/CFTC/issuer observations are captured prospectively and are not admissible for earlier decisions; this remains unresolved and blocks new feature blocks that depend on it.
2. Resolve the IB market-data entitlement blocker (IB 10089/420 for `reqRealTimeBars`) so live capture can move off the delayed sampled channel, which is inspection evidence and not complete interval OHLCV. This is a precondition for P5.11.
3. P3.8: promote `review` series where the gaps are fixable, starting with the four ETFs (IVV, XLF, XLRE, and resolving the HYXU/EUHY mandate transition without splicing the stale series), then the two data-gap classes that likely share systemic root causes.
4. P3.4: add ClickHouse source-observation tables, source precedence, cross-source disagreement checks and the daily gap/source-disagreement panels.
5. P4.1: define the versioned strategy spec schema, then P6.1 metrics and P5.1 the stronger rebalance blotter domain model.
6. Register the remaining governed-data cleanups as small items: the two private-name couplings between `research_etfs` and `governed_refresh`, and the absence of a published-batch list route in `web/governed_data.py`.

**Deferred:** P4.24 direct-stock strategy design/backtest until its research
inputs and accounting qualify; additional P4.21 signal families need a separately
declared design (the Alpha33 pilot is complete and set aside). P5.11 intraday
activation/stops still requires audited intraday data and an intraday execution
stack. The preceding dated platform suggestions do not override the current
native Windows runtime or the completed work recorded above.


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

## 2026-11-24 — QIS fiscal source archive (started)

User-authorized additive source archival under the independent source id
qis-fiscal-source-archive/china-fiscal-v1. QIS-owned adapter stages fiscal budget
raw pages and separately labelled curated budget/government-bond/fiscal-deposit
records, reusing pinned existing PBOC raw archives where hashes agree. No
strategy features/results, canonical prices, tracking, broker or live settings
are changed. Raw availability stays null; curated archived publication times
are not certified first-release vintages. An asset-pool search for fiscal
returned no existing governed asset. Full record/hash readback is required.
Plan and receipt: D:/projects/qis_research/output/data_audit/ci_fiscal_native_archive/.

## 2026-11-24 — QIS fiscal source archive (completed)

Published the additive source qis-fiscal-source-archive/china-fiscal-v1, immutable
version b1bf03c41c9846520b5a76daf8f5450dc3ade5f2af53368d6ea21a6525f7bdec.
Native PostgreSQL publication metadata and Parquet observations contain 499 rows:
12 budget snapshots, 5 event addenda, 60 field evidence rows, 107 fiscal-deposit
reported intervals, 83 government-bond stock observations, 58 file index rows,
and 174 pinned references to already archived PBOC raw sources. Copied 58 new
files (1,417,209 bytes); reused 174 existing sources (5,607,510 bytes). Every new
and reused file hash passed, and full 499-row logical readback exactly matched
the staged SHA-256 f742bbeb9dbbad528fc2c4a500f0edeff3cebc5eaed464ba8d8519f74ca40b01.
The version-pinned read-only budget query returned all 12 expected snapshots.
Raw availability remains null; curated source publication clocks retain
historical_first_vintage_verified=false. Financing-envelope classifications do
not certify realized new-demand spending. Fiscal deposit intervals are preserved
as reported. No canonical prices, strategies, tracking, broker or live settings
were changed. Receipt, immutable plan and query example:
D:/projects/qis_research/output/data_audit/ci_fiscal_native_archive/.
