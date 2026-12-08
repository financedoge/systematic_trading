# Platform performance profile — November 17–18, 2026

The subsequent [shared-feature profile](shared-feature-profile-20261118.md)
identified repeated technical, volatility and activity work. Bounded per-decision
reuse reduced its matched serial target workload by 53.5% with exact parity;
the prototype is isolated and a full parallel-refresh gain remains unmeasured.

Follow-up: a Rust/PyO3 activity-kernel experiment compiled with exact parity,
but its isolated 11.8× speedup did not establish a meaningful full
target-workload gain and was discarded on 2026-12-07.
The observations and recommendations below retain their original session context.

The strongest measured opportunity is avoiding repeated work and separating
interactive reads from historical computation. A small compiled feature kernel
is worth benchmarking later; a platform or accounting-engine rewrite is not
supported by these measurements.

This was a diagnostic session. No further production implementation, runtime
settings, strategy definitions, publication state or broker authority was changed.
The app continued its own refreshes. One optimization was tested only inside a
separate diagnostic Python process.

## Evidence and scope

- Sampled the running Windows app for 60 seconds at 25 Hz, including waiting
  threads, and separately for 45 seconds at 30 Hz with GIL ownership filtering.
- Collected approximately 130 seconds of host/process telemetry and six rounds
  of six concurrent read-only HTTP requests. One holdings request was bounded
  at 30 seconds. These are small-sample median/max observations, not p95/SLA tests.
- Profiled request handlers separately, including database connection overhead.
- Verified the retained application input manifest
  `10554bdbe1c0cf7a2dea865b732f895bd66e720316970679eb65e9239eded906`, from
  calculation `3c84c1d903f33e4712332ac750220cb8b2fdbbb53594ac304387d2c15c4fb721`.
  Replayed 120 monthly decisions, December 1, 2016–November 2, 2026, across five
  M1/FR25 strategies/controls. All 600 targets exactly matched committed results.
- Replayed FR25 accounting over 2,734 sessions with identical complete economic
  output, excluding the timing field. BroadTrend used the pinned audited catalog
  `56d0c10227137d43ff16703eb8b265adc92aa6f2c5e8e1fe12d4da12070d6a80`:
  all 51 ETFs, identical 701-session NAV, and identical repeated signal arrays.
- Inspected actual native preparation/validation receipts from the refresh that
  completed during profiling, revision `0aca1edd9d0b5cd1966a8f55d0ee29467395c45aec14c0b12b7a8fdce0ee96b8`.

Evidence and replay scripts: `var/maintenance/platform-profile-20261117/`.
Scripts are also in `tmp/platform_profile_*.py`; `recipe.json` records hashes.
Raw sampling/profile artifacts total about 4 MB. No source histories were copied.

Profiler overhead matters: the instrumented target loop took 70 seconds; ordinary
runs took 34–43 seconds. Use instrumented results to locate work, not to predict
production elapsed time. Tests ran on an active workstation with changing load.
The sampler could not inspect several short-lived/restricted child processes;
native worker receipts and isolated Python measurements supplement that gap.
Browser rendering and a fresh, uncached XGBoost training cycle were not benchmarked.

## Interactive responsiveness

| HTTP read | Samples | Median | Maximum | Approximate response |
| --- | ---: | ---: | ---: | ---: |
| Strategy control/status | 6 | 3.17 s | 4.84 s | 962 KB |
| Strategy catalog | 6 | 1.85 s | 3.78 s | 1.48 MB |
| Signals | 6 | 1.99 s | 3.66 s | 83 KB |
| Account performance | 6 | 1.24 s | 3.55 s | 174 KB |
| Live broker PnL | 6 | 0.012 s | 2.28 s | 3.8 KB |
| Analytics status | 6 | 0.019 s | 2.36 s | 4.4 KB |
| Holdings | 1 | — | timed out at 30 s | — |

The prior reserved-document-slot fix holds up, but small cached endpoints can
still stall briefly under load. The host averaged 56.5% CPU and briefly reached
100%; available RAM fell to 6.06 GiB. The app peaked at 2.34 GiB resident memory
and averaged 1.27 CPU cores. Up to 51 descendant processes were visible, including
launchers and non-Python helpers; that is not a count of calculation workers.

Holdings calls `_latest_account_snapshot`, which obtains and parses the full
account history. The earlier inventory contained 33,661 individual publications.
The performance builder also repeatedly traverses that history. Publish a small,
verified latest-account document and an incremental daily account projection.
Keep canonical captures, reset boundaries, capture-time semantics and missing-day
indicators; a fast projection must not invent missing observations.

Status sends seven historical allocation events occupying about 914 KB when
JSON-encoded. Fetch full immutable evidence on demand and poll a small current
status response. Split the strategy catalog summary from NAV/report detail too.
An offline gzip level-1 experiment reduced the actual status body to 208 KB and
catalog to 525 KB. Those requests did not negotiate compression, so this does not
establish whether browser responses are compressed. Smaller payloads avoid more
work than compression alone; browser parse/render gains remain unmeasured.

Separate handler profiling found connection establishment dominant after warmup:
account performance used eight PostgreSQL connections, spending 0.85 of 0.93
seconds opening/waiting for connections. Catalog/signals each used four, costing
about 0.35 seconds. The native analytics catalog already has a pool; the operational
store opens fresh connections. A bounded operational pool and consolidated
request reads are high-value candidates. Preserve transaction cleanup, rollback,
reconnect behavior and commit-time compare-and-set/reconciliation checks.

The UI starts the full dashboard refresh every 60 seconds without awaiting the
previous interval or checking tab visibility there. Make expensive read refreshes
single-flight and visibility-aware, with per-panel completion, bounded retries
and explicit stale timestamps. Cancellation of a browser request alone does not
stop a running synchronous server query. Publication-change notifications through
the existing NATS infrastructure can replace unnecessary full refreshes.

## Recalculations triggered by unchanged consumed inputs

Four successive completed publications inspected during the session had the same
November 16 price endpoint. Adjacent input-provenance comparisons differed only at
`/batch`, `/m1_14/batch` and `/broadtrend/batch`. Every recorded consumed-file hash
matched: 14 base references, 18 M1 references and 103 BroadTrend references. These
sets overlap and must not be added as unique files. Configuration matched too.

Two adjacent comparisons before the earlier repair, and the latest completed
comparison, also had identical frozen source-file hashes. The comparison spanning
the earlier repair contains its expected implementation changes. Thus the evidence
supports repeated catalog-wide invalidation even when the consumed numerical
inputs are unchanged; this is not inferred merely from equal end dates.

The latest calculation spent 482.29 seconds in its recorded compute interval.
From the observed tracked-job start through completion it took 542.34 seconds:
the existing compute clock excludes approximately 60 seconds of upfront work.
Another full replay is an expensive way to acknowledge a new catalog identity.

Introduce dependency-scoped computation keys binding the actual consumed data,
model, executable and point-in-time contracts. A new audited batch still needs
its own validated lineage/publication receipt. Reuse a previous numerical result
only after proving all required dependencies are equivalent and checking current
membership, approvals and freshness. Do not suppress batch verification or simply
remove the batch from a hash. Code-only UI changes should also not invalidate
unrelated numerical assets after the code boundary is explicitly defined.

This is the first calculation optimization to pursue: it could avoid an entire
unnecessary replay. The replacement path has not been implemented or timed.

## Where a compiled kernel could help

| Component | Measured work | Implication |
| --- | --- | --- |
| 120 monthly target dates, five recipes/controls | 34.33–43.38 s serial without profiler; CPU close to wall time | Genuine CPU work; feature preparation is a candidate |
| Alpha101 history preparation | 25.59 s cumulative in the 70 s instrumented loop; 26.25 million field accesses | Remove duplicated preparation before porting arithmetic |
| Common technical features | 16.88 s cumulative; EMA/MACD and rolling volatility prominent | Consider shared feature arrays, then one batched native kernel |
| FR25 accounting, 2,734 sessions | 0.45 s unprofiled; exact committed output | Low priority for a rewrite |
| BroadTrend 51-ETF signals | 2.60 s unprofiled; 3.17 s instrumented | HMM/Kalman loops are plausible kernels, but small absolute savings here |
| BroadTrend portfolio construction | 0.035 s instrumented | Negligible in the current workload |
| BroadTrend input preparation | 16.35 s instrumented; 7.68 s calendar validation | Calendar/data preparation should precede native inference work |

Cumulative profile rows can overlap and must not be summed. BroadTrend called
holiday calculation about 303,000 times and checked 424,124 calendar dates.
Versioned per-year calendar reuse and reuse of validated date grids are simple
algorithmic candidates. JSON decoding and converting approximately 292,000 bars
also cost time; retain compact arrays within a bounded calculation scope.

The Alpha101 implementation builds the same per-symbol history inside each of
16 alpha iterations. A process-local prototype built that history once per
symbol per decision and retained it only for the call. Baseline/reuse/reuse/
baseline runs on the same 120 dates took:

| Variant | Run 1 | Run 2 | Mean |
| --- | ---: | ---: | ---: |
| Existing Python | 46.28 s | 46.74 s | 46.51 s |
| Reuse within the Python call | 32.38 s | 34.37 s | 33.37 s |

That is 28.2% less target-calculation time, or 1.39× throughput, with all 600
targets identical in every run. It is a serial diagnostic prototype, not a
deployed change or a measured whole-refresh improvement. The live refresh already
parallelizes targets: its USD/M1 target stages together took 18.67 seconds. Even
eliminating those measured target stages would save only about 3.9% of the
482-second compute interval in that run, assuming other work is unchanged.

For a new compiled component, prefer a small Rust library with a Python binding
for batched rolling features/EMA/volatility or HMM filtering. Pass contiguous
arrays and return arrays once per batch; avoid crossing the language boundary
per bar. Rust code must detach from the interpreter while doing independent
work to allow Python threads to proceed. [PyO3 performance guidance](https://pyo3.rs/main/performance.html).
Many NumPy operations already release the GIL, so wrapping the same operations in
Rust alone does not establish a speedup. [NumPy thread-safety documentation](https://numpy.org/doc/stable/reference/thread_safety.html).
C++ is reasonable if it reuses an existing appropriate library; neither language
has an established performance advantage for this workload until benchmarked.

Keep Python as the reference and orchestration layer. A prototype must preserve
missing-data handling, chronological boundaries, tie-breaking, raw versus adjusted
bases, rounding and frozen lineage. Decimal-to-float substitution is not an
implementation-only optimization. Maintain independent LEAN validation and version
any intentional numerical change; do not port broker/approval code for speed.

## Worker and validation costs

The current completed run's nine native validation jobs recorded 183.12 seconds
in total: 139.63 seconds in the LEAN leg and 35.48 seconds in the reference leg,
plus overhead. These timers exclude runtime verification performed before the
run timer starts. Native reference and LEAN legs are sequential; the old Docker
concurrency figures in the historical performance document do not describe this
Windows implementation.

One warm verification scanned 16,665 runtime files, 1.21 GB, in 2.20 seconds. In
the live 60-second orchestration sample, the native coordinator spent about 18.5
seconds in file-hash helpers, 10.7 seconds in profile/isolation preparation and
27.4 seconds awaiting isolated workers. These are sampled wall-time locations,
not exclusive CPU costs or an entire-run decomposition.

Batch validated work where the isolation contract permits, reuse a sealed runtime
identity within a safely bounded batch, and examine sequential validation overhead.
Any design must still detect changed runtime files, preserve separate engine
outputs, read-only grants, network denial and descendant cleanup. Do not turn off
integrity checks. Persistent workers or concurrent validation need an explicit
isolation/ACL design; the current mutex protects shared permissions.

The live M1 preparation used 16 workers and 6.85 GiB peak Job commit; USD used
4.02 GiB. More workers is not a free improvement. Compare 4/8/16 workers on the
same frozen workload while measuring interactive tail latency and memory before
changing fan-out. Sharing compact, immutable input arrays is preferable to
duplicating large Python object graphs.

## Recommended order for discussion

1. Fix dependency-scoped reuse and latest-account/daily projections. These remove
   whole unnecessary computations and the remaining observed >30-second read.
2. Add bounded operational connection pooling, small status/catalog responses,
   and single-flight, visibility-aware panel refreshes. Aim for subsecond ordinary
   reads; this is an acceptance target, not a measured promise.
3. Apply the parity-proven Alpha101 reuse, calendar reuse and shared feature
   preparation. Measure the real parallel refresh and memory afterward.
4. Isolate expensive analytics from the API process and separate acquisition from
   dependent calculation scheduling, using native Windows workers and existing
   NATS/publication contracts. Coalesce obsolete pending refreshes; never publish
   partial or superseded results. Provider failures retain visible data age.
5. Benchmark one Rust feature kernel against the improved Python implementation.
   Proceed only if whole-refresh or research throughput and memory justify the
   build/distribution/maintenance cost. Reassess validation-worker amortization
   independently rather than attributing all native-worker wall time to math.

Add persistent timings for input verification, model-cache lookup/refitting,
features, replay, native setup, independent validation, reports, publication and
queue delay. Current coarse timers leave a substantial part of the refresh
unattributed. This session establishes concrete priorities, not a fully sampled
cold-fit/full-pipeline performance model or a native-language speedup claim.

## Implemented optimizations — November 18

The operator authorized implementation after reviewing this profile. The app now:

- Computes a separate numerical identity from all consumed provenance, pinned
  definitions, configuration, selected SOTA, FX version and loaded calculation
  source hashes. Only the three catalog identity fields identified above are
  excluded. A matching complete publication can be reused after the existing
  end-of-calculation checks, with a new immutable `calculation-revalidation`
  receipt. Original reports, calculation timestamps, artifact paths, native
  receipts and observation availability remain unchanged. New publication
  provenance identifies the freshly verified batch. Missing artifacts, changed
  inputs/code/availability/membership, or absent reuse metadata require a replay.
  The first run on this implementation therefore still performs a full replay.
- Publishes compact latest/daily account views. A hash-bound capture index is
  updated in the background; HTTP holdings requests read one small document.
  Daily selection retains the latest funded capture as well as the daily close,
  plus the exact reset capture when needed. Invalid/backdated observations and
  missing sessions remain disclosed. The original capture archive is retained.
  Native startup builds these views before attempting the dashboard migration.
- Shares a bounded operational PostgreSQL pool (one idle/four maximum connections
  per configuration/process, ten-second checkout limit), with health checks on
  checkout and the existing commit/rollback semantics. Transactions are not
  automatically retried. The analytical pool remains separate.
- Uses optional small status/catalog responses for the browser, preserving the
  existing full API responses and report/evidence endpoints. Rollback allocations
  and history dates remain in the small status response. Dashboard requests are
  coalesced while in flight; periodic dashboard/live-PnL/status polling pauses in
  hidden tabs, with dashboard/PnL refreshed on return.
- Builds each Alpha101 symbol history once per decision, with no cross-decision
  cache. Holiday membership uses a bounded immutable year cache; the public API
  still returns a fresh mutable set. Calendar source is now included explicitly
  in calculation invalidation. All 15 strategy-definition pins are unchanged.

Six concurrent six-endpoint rounds during the calculation job completed without
timeouts (36/36 HTTP 200). These are observed local latencies under background
work, not a controlled whole-system speedup benchmark:

| Read | Earlier median | Optimized median | Optimized maximum |
| --- | ---: | ---: | ---: |
| Strategy control | 3.17 s | 1.50 s | 2.73 s |
| Strategy catalog | 1.85 s | 1.29 s | 2.52 s |
| Signals | 1.99 s | 1.28 s | 2.51 s |
| Holdings | >30 s timeout | 1.71 s | 3.39 s |
| Performance | 1.24 s | 0.12 s | 0.46 s |
| Analytics status | 0.019 s | 0.010 s | 0.28 s |

Status responses were about 83 KB and catalog responses about 49 KB, versus the
earlier 962 KB and 1.48 MB. A separate initial 36-request probe also had no timeout.
Hash verification and a full-capture comparison over **33,733** real captures
produced exactly the same **43** daily NAV points, reset boundary and tracking
start as the compact path. Six fixture combinations additionally exercise normal
and backdated resets, episode boundaries and funding followed by all-cash captures.

The implemented Alpha101 path reproduced all 600 frozen targets. A subsequent
optimized/baseline/baseline/optimized run reproduced all 600 targets each time:
24.02/31.85/33.72/29.85 seconds. Mean optimized elapsed time was 26.93 seconds
versus 32.79 seconds, **17.9% less** in this loaded run. The earlier controlled
prototype measured 28.2%; neither figure is a full parallel-refresh speedup.
The pinned BroadTrend profile after holiday reuse loaded inputs in 8.75 seconds
versus 16.35 seconds previously (both instrumented), with identical provenance,
signal arrays and all 701 portfolio NAV observations. Unprofiled signal inference
remained 2.46 seconds. See `optimized-broadtrend-profile.json`.

Regression coverage includes pooled transaction rollback and dead-backend
recovery against a disposable PostgreSQL cluster, reuse-key invalidation,
publication batch races, evidence/availability preservation, malformed projection
failure, reset accounting, summary rollback data and JavaScript request coalescing.
Ruff and dependency checks passed. Evidence is under
`var/maintenance/platform-profile-20261117/`: `optimized-served*.json`,
`compact-account-parity.json`, `implemented-window-reuse.json`, `optimized-abba.json`,
`optimized-dependencies.json`, and `optimized-pins.json`.

Rust/C++ has not been introduced. The measured target-preparation stages were
only about 3.9% of the previous 482-second compute interval; even eliminating
them would save less than 19 seconds in that run. Native process setup/validation,
cold model fitting, acquisition scheduling and shared feature preparation remain
separate candidates. A native kernel needs a residual end-to-end benefit that
justifies its deployment and parity burden; faster isolated arithmetic alone is
insufficient. Subsecond catalog/status latency under load remains an unmet target.

The first optimized full calculation published successfully as
`5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086`.
Its recorded compute interval was **397.61 seconds**, versus 482.29 seconds in
the earlier run (17.6% less elapsed time). Host load was not controlled, so this
is an observed complete-run result rather than attribution to one optimization.
All seven monitored strategies exactly matched the prior publication's full NAV
and CNH NAV histories, benchmark series, current allocations and headline metrics;
consumed input provenance was equal apart from the three catalog identities.

A read-only reuse rehearsal against that real publication verified 51,228
observations and 25 documents in 0.42 seconds and retained the original native
receipt references and timestamps. It did **not** publish a synthetic catalog
batch. Regression tests exercise the complete reuse/publish branch and reject a
catalog change during final verification. No measured live identity-only refresh
duration is claimed yet. See `full-replay-parity-and-reuse.json`.

Final deployed health check: calculation complete, strategy freshness current,
and no analytics errors. An expected dashboard-publication race during the strategy
swap retained the prior complete view and cleared on the next operations refresh.
