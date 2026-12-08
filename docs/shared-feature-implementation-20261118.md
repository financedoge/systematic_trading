# Bounded shared-feature workspace — 2026-11-18

Production implementation of the reuse measured in the
[duplication profile](shared-feature-profile-20261118.md). This is a calculation
optimization of existing providers, with unchanged strategy arithmetic and pins.
The Rust experiment remains outside the application path.

## Contract

`signals/workspace.py` owns one decision date and one verified worker input
generation. `usd_monitored.targets_worker` creates it, shares it across that day's
strategy variants, and clears every reference on normal or exceptional exit.
Native USD and M1 workers receive the same implementation in frozen source bundles.
There is no process-global cache, disk feature store or reuse between dates/jobs.

The four reused outputs are technical features, trend volatility ratios, base
realized volatility and audited raw-activity features. Their original provider
arithmetic remains the source of the result. Ranking, portfolio state, predictions,
model selection and validation still run under their existing contracts. Latest
indicative calculations retain their existing uncached path.

Keys bind provider, exact ordered frozen `PriceBar` identities, parameters and
Decimal context, including starting flags and traps. Strong references prevent
identity recycling during a scope. Cached outputs replay Decimal flags and use
copies to protect other consumers from mutation. Context construction still
excludes execution-day/future observations; raw and adjusted windows remain
distinct. Unsupported inputs or exhausted budgets run the original calculation;
provider exceptions are not cached. Cross-date/thread/process use is rejected.

Limits per scope are 128 results, 20,000 referenced bars, 30,000 interned window
items, 50,000 immutable sequence items and 512 KiB of conservatively counted
result/key storage; individual results/keys are limited to 64 KiB. Windows are
also limited to 2,048 bars each. These are cache admission limits, never strategy
calculation admission limits. Existing `PriceBar` objects are referenced, not
duplicated.

`calculation.feature_reuse_enabled` in `config/strategy-monitoring.json` defaults
to true and requires a boolean. Setting it to false uses the original path.
The flag is frozen in worker inputs and preparation receipts and changes the
calculation identity. The workspace source participates in normal code hashing;
loaded-source drift checks and immutable-revision checks remain active. Rollback
therefore creates a new verified calculation instead of altering old evidence.

## Matched measurements

Reference: retained publication
`5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086`,
its verified M1/14 inputs, 131 monthly dates from 2016-01-04 to 2026-11-02,
five variants and 655 decisions. Input manifest SHA-256:
`640d7a6f1b56440f3b4a38497f9c3153cc82c6baf0d5a6d18fbab538d98eda34`.

Fresh-interpreter serial A/B/B/A runs, with imports warmed equally:

| Mode | Wall seconds, individual legs | Mean |
| --- | --- | --- |
| Disabled | 30.7245, 28.2421 | 29.4833 s |
| Enabled | 13.9535, 13.1738 | 13.5636 s |

The target workload is **54.0% shorter (2.17× throughput)**. All legs match all
655 saved decisions exactly, output SHA-256
`a54fd85597aa0ae719addbb05c53134f00cc609489fcfe54ff97cba3bfee9153`.
Each enabled leg recorded 29,737 hits, 5,633 misses and zero capacity bypasses.
Peak per-decision retention was 43 results, 14,000 bar references and 141,582
counted result/key bytes. Every workspace closed with zero retained entries,
windows, sequences and bars. Process peak working sets were approximately
414–415 MiB disabled and 416–417 MiB enabled; this is whole-process peak memory,
not an exact measurement of the workspace alone.

Real native Windows file-worker preparation, four workers in both modes:

| Stage | Disabled | Enabled | Elapsed reduction |
| --- | ---: | ---: | ---: |
| Targets, including worker setup | 13.304 s | 8.692 s | 34.7% |
| Preparation including portfolio replay | 19.317 s | 14.300 s | 26.0% |

This is one matched sequential pair, not a repeated production benchmark. Both
runs matched all 655 frozen decisions and all five complete reference economic
outputs, excluding only elapsed-time metadata: fills, fees, cash, holdings,
daily NAV and aggregate results were identical.

Five latest indicative target sets for 2026-11-17 also matched between separately
imported pre-change frozen source and current source on the same verified inputs:
SHA-256 `08490acf55c7a99db7e8ee0b215a4d199964dc5f0875d0d30a16cbe0e2861487`.

## Validation and deployment

All **143 focused tests passed**, covering the workspace/probe contracts,
signals, activity, selection timing, native file workers, tracked runtime,
dependencies, governed assets and lifecycle. Ruff and whitespace checks passed;
all **15 pinned executable contracts** validated without fingerprint changes.
The native fixture also compares disabled serial preparation with enabled
parallel preparation, including complete economics and immutable manifests.
Two existing FastAPI/Starlette deprecation warnings remain unrelated.

The application and dispatcher were restarted through the native operator
scripts. The isolated-console helper refused a shared console without signalling
it; the normal stop script verified service identities and performed the restart.
PostgreSQL, NATS and the broker were not restarted. Paper policy, approvals,
reconciliation and native engine guards are unchanged.

The application published calculation
`655b3fd4b823fc02b8f0d52920cd040e50ca2846a3662d21d8cc8bf0f2526916`
and serving version
`d3743a52cb55a0b2eb205edd9ed6b90261c94b294f498bd1084acf8c2a4cfb6e`.
Both frozen family inputs contain the enabled flag and the exact deployed
workspace source. All **nine native LEAN runs passed**; their artifact manifests
and parity receipts were independently rechecked after publication.

The recorded compute interval was **391.805 seconds**, 15:32:20.460457 to
15:38:52.265796 UTC. The research job began at 15:31:01.965550 UTC, so its input
preflight adds approximately 78.5 seconds outside that interval. Serving was
published at 15:39:04.445859 UTC. Compared with the earlier 397.608-second compute
run, the observed reduction is only **1.46%**. These are different live runs and
audited batches on an uncontrolled workstation, not a matched full-refresh A/B.
No large end-to-end speedup is demonstrated.

Production preparation receipts use **16 target workers**:

| Family | Target stage | Preparation/replay total |
| --- | ---: | ---: |
| USD / 12 ETFs | 5.394 s | 9.664 s |
| M1 / 14 ETFs | 8.723 s | 14.459 s |

Together, these target stages account for only **3.6%** of this compute interval.
Serial work is substantially reduced, but parallel target calculation is already
a small part of elapsed time. Model work, independent replay, report assembly and
publication remain separate costs. The nine native runs record 161.96 seconds of
cumulative elapsed time; this sum is not claimed as a non-overlapping critical
path measurement.

The served catalog contains six current strategies through **2026-11-17** and
the existing historical-only conditional strategy through **2026-10-12**. All
seven reports remain available; historical-only status is not relabelled current.
Final analytics errors were empty, strategy freshness was current and the
dispatcher/recovery services were running. Existing wider-universe acquisition
and identity-review warnings remain separate from strategy calculation health.

## Responsiveness incident and remaining work

Forty-five concurrent five-endpoint rounds were sampled during refresh:

| Endpoint | HTTP 200 / requests | Median successful latency | Maximum successful latency |
| --- | ---: | ---: | ---: |
| Strategy control, summary | 44 / 45 | 0.904 s | 5.999 s |
| Strategy catalog, summary | 44 / 45 | 0.648 s | 6.079 s |
| Signals | 44 / 45 | 0.762 s | 5.772 s |
| Performance | 45 / 45 | 0.124 s | 7.983 s |
| Analytics status | 45 / 45 | 0.030 s | 1.903 s |

**Three of 225 requests timed out after 20 seconds.** They started together at
15:37:27.952 UTC during M1 report assembly: strategy control, catalog and signals.
The same round's performance request took 7.98 seconds and analytics status
1.90 seconds. The next round recovered. Therefore this implementation does not
resolve the original intermittent status timeout, despite healthy median latency.
Earlier progress updates preceded review of the completed request log.

All three affected paths read published documents. `ParquetLake` has a single
document-query slot, separate from its two bulk slots, and report construction
shares the application process with HTTP handling. These are investigation
candidates, **not an established cause**: this run did not capture stacks or
query-slot/connection-pool wait times at the incident. Do not increase concurrency
or serve unverifiable stale status based solely on this correlation.

Five post-publication rounds succeeded **25/25**, maximum 1.613 seconds across
all five endpoints. Next priority is instrumenting the shared document-read wait,
SQL pool wait and report serialization/CPU phases during a complete refresh,
then choosing a bounded published status view or stronger process isolation if
the measurements support it. Full-refresh profiling should include preflight and
report/publication work, not only numerical target kernels.

## Reproduction and retention

```powershell
.venv/Scripts/python.exe scripts/verify_feature_workspace.py
.venv/Scripts/python.exe scripts/verify_feature_workspace.py --mode native --output var/maintenance/feature-native-new
.venv/Scripts/python.exe scripts/verify_feature_workspace.py --mode latest
```

The native mode requires new output subdirectories and freezes new diagnostic
source/input manifests; it never modifies the reference publication. Diagnostics
do not fetch prices or invoke broker operations. Raw receipts live under
`var/maintenance/shared-feature-implementation-20261118/`. Generated native
diagnostic bundles are disposable after these compact findings and scripts are
retained; they are not additional durable recovery assets.

Automatic approval review rejected the cleanup command with only "blocked by
policy". The two generated `native-disabled`/`native-enabled` copies and their
worker receipt directories remain (301,198,042 bytes combined), classified disposable in
`artifact-retirement-pending.json`. No reference publication or canonical input
was deleted. Their eventual retirement needs no historical-reproduction backup.

Fresh dependency impact and asset-pool reviews reused `technical-features-v1`,
`activity-audited-lag20-v1`, `prices-adjusted-v1` and `activity-raw-v1`, at the
versions recorded in the preflight receipts and preceding profile. No new
input/signal/composite is introduced. Strategy definitions, dependency pins,
promotion, broker-environment and reconciliation rules remain unchanged.
