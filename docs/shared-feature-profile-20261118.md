# Shared-feature duplication profile — November 18, 2026

**Measured result: bounded shared-feature reuse reduced the sampled serial target
workload from 62.19 to 28.93 seconds (53.5%), with exact output parity.** Technical
feature reuse alone reduced it to 45.04 seconds (27.6%). These are isolated trials;
no production deployment or full-refresh speedup is claimed.

The target calculator repeats substantial identical work across consumers.
Technical features are requested six times per symbol/decision, trend volatility
ratios eight times, audited activity four times, and base portfolio volatility
five times. The asset catalog already describes shared providers; the current
evaluation path still invokes those providers independently for each consumer.

This session profiles and tests an isolated Python reuse experiment. It changes
no production calculation code, strategy definition, data publication, model fit
or broker authority. All arithmetic and existing provider implementations remain
the reference. The Rust experiment is not loaded.

## Verified workload and duplicate counts

Publication:
`5ea96d8aad342a04b98607865ac5ef57aed58730854654401cca408924a7f086`.
M1/14 input manifest:
`640d7a6f1b56440f3b4a38497f9c3153cc82c6baf0d5a6d18fbab538d98eda34`.
The worker verifies every input/source entry and every expected-decision bundle.
The sample covers 120 monthly dates from December 1, 2016 to November 2, 2026,
14 ETFs and five recipes/controls, giving 600 complete strategy-date decisions.

"Unique" below means equal complete ordered windows of the same frozen PriceBar
objects, provider/parameters, decision/as-of date, optional valuation/macro scores
and Decimal context. References are retained within the decision so object IDs
cannot be recycled. Different-but-equal input objects conservatively miss reuse.
Symbol/date alone is not a sufficient key. The trace executes and compares every
repeat, including Decimal flags, rather than assuming equal keys imply parity.

| Provider | Requests | Unique inputs | Repeated work |
| --- | ---: | ---: | ---: |
| Technical feature vector | 10,080 | 1,680 | 8,400 / 83.3% |
| Trend volatility ratio | 13,440 | 1,680 | 11,760 / 87.5% |
| Audited activity features | 480 | 120 | 360 / 75.0% |
| Base portfolio volatility | 8,400 | 1,680 | 6,720 / 80.0% |
| Trend momentum helper (traced, not cached) | 80,640 | 10,080 | 70,560 / 87.5% |

The technical provider contains a further 20,160 volatility-helper calls, with
3,360 unique windows. The trend ratio contains 26,880 volatility-helper calls,
also 3,360 unique windows. These are nested work, not additional independent
savings. The broader trial reuses outer technical/ratio results, so it does not
need a second cache for either inner volatility implementation.

Technical requests come from:

| Consumer | Requests | Where repeated |
| --- | ---: | --- |
| FR25 | 3,360 | Financial selector and rolling-model sizing |
| FR25 Alpha tilt | 3,360 | Same selector and sizing stages |
| M1/14 | 1,680 | Rolling-model sizing |
| M1/14 final-cap control | 1,680 | Rolling-model sizing |

Across consumers there are only 14 distinct technical inputs for each decision.
`FinancialRankSelection.apply` and `DecisionTreeSignalOverlay._forecasts` are the
two callers. The former still calculates XGBoost features even with zero XGBoost
selection weight; its rank table and validation use those predictions, and the
model remains active in downstream sizing. Removing that calculation outright
would alter the diagnostic/validation contract. Reuse preserves it.

`RegimeGatedRelativeMomentumOverlay._regime` and `AdaptiveTrendOverlay._scale`
request the same volatility ratio for all 14 candidates in four strategy chains.
`AuditedActivity.apply` requests the same full raw/adjusted cross-section in all
four. `_target_schedule` computes the same base risk inputs for all five controls.

## Matched timing experiment

Three modes are compared in fresh processes: original Python (A), technical
feature reuse only (B), and technical/ratio/activity/base-volatility reuse (C).
Order is A/B/C/C/B/A after a separate verification pass. Each process verifies
inputs and warms one representative decision before timing. Timed work includes
key construction, bounded lookup, result copying and lightweight instrumentation;
input loading, warmup, final comparisons and retained-size walks are excluded.

| Order | Mode | Wall time | CPU time | Peak process working set |
| --- | --- | ---: | ---: | ---: |
| A1 | Original Python | 60.613 s | 59.719 s | 412.99 MiB |
| B1 | Technical reuse | 44.456 s | 43.750 s | 414.34 MiB |
| C1 | Four-provider reuse | 29.213 s | 28.578 s | 416.14 MiB |
| C2 | Four-provider reuse | 28.641 s | 28.047 s | 415.46 MiB |
| B2 | Technical reuse | 45.624 s | 44.688 s | 414.05 MiB |
| A2 | Original Python | 63.766 s | 62.516 s | 412.87 MiB |

Means: **62.189 / 45.040 / 28.927 seconds**. Technical reuse saves 17.15 seconds
(27.6%); broader reuse saves 33.26 seconds (53.5%), about **2.15× throughput**.
The broad trial executes only 1,680 technical vectors, 1,680 trend ratios,
1,680 base volatilities and 120 activity cross-sections. The original consumers
still request every result and perform their original portfolio/model logic.

All six timed legs and the separate verification pass match all 600 expected
strategy-date results. Full output SHA-256 is identical in every run:
`9d4190320b4b50c6a0a55df929455165ffc2851aeefde6be646c1dccd3b38f76`.
This includes weights, rationales and known-through fields. The same result hash
also matches the preceding Rust experiment.

Absolute baselines are slower than the preceding Rust session. Workstation load
and frequency were not controlled, so only within-session matched comparisons
are used; do not combine these times with the earlier 28-second baseline. Both
reuse runs improved well beyond the within-mode spread. This remains a small
sample, not a latency SLA or a proof of deployed performance.

A follow-up six-date control investigated the different absolute baselines.
Timing drift occurred even before installing any diagnostic wrapper: two plain
profiled passes took 3.90 and 5.43 seconds. The wrapped pass took 5.51 seconds;
restored plain passes took 5.39/5.45 seconds, with unchanged provider call counts,
restored function identity and no lingering Python trace/profile hook. A separate
unprofiled control also reproduced identical output hashes. The check found no
extra-calculation or retained-wrapper explanation; it does not identify the
workstation's power/load cause. Receipts: `baseline-wrapper-check.json` and
`control-profiles.json`. The conclusion relies on the full matched A/B/C/C/B/A
runs and verified call elimination, not on the unusually fast short first pass.

Instrumented trace/verification durations are not baseline calculation
measurements. The trace took 95.69 seconds, while exhaustive four-provider
verification took 72.90 seconds. Both reproduced all 600 expected results.
The trace records inclusive and exclusive provider timing; nested totals must
not be added. Tracing/key bookkeeping and comparison overhead prevent treating
duplicate trace seconds as an estimate of production time saved.

## Memory and correctness contract

The broader prototype retains at most **43 results per decision**: 14 technical
vectors, 14 trend ratios, 14 base volatilities and one activity cross-section.
The verification pass measured about **2.30 MiB** of retained Python structures,
excluding existing PriceBar data. It holds references to at most 14,000 existing
raw/adjusted observations; it does not copy their contents. Results, window tokens
and references are cleared on normal scope exit and exceptions.

The diagnostic bounds are 512 result/window entries and 20,000 bar references.
The recorded workload stays below them with no capacity bypass. Cache saturation
bypasses reuse; exceeding the diagnostic retained-bar bound rejects the scope.
Mutable lists are never interned. Results are copied so one consumer cannot
mutate another consumer's value. Exceptions do not create a reusable entry.

Keys include Decimal precision, rounding, exponent limits, clamp, traps and input
status flags. A hit restores the calculation's recorded output flags. Technical
score inputs, full activity specifications, raw versus adjusted windows, history
order and as-of dates remain distinct. Current/future observations remain filtered
by the original `SignalContext`. Missing values and provider errors are unchanged.
The verification mode executes the original on every repeat and checks values
and flags against its saved result; timed modes reuse only validated pure outputs.

**Validation:** 86 targeted tests passed, including 15 new probe tests and the
existing signal, activity, candidate-pool, strategy-dependency and asset suites.
Coverage includes input/order/score/as-of/precision/rounding separation, exact
Decimal status flags, future-bar exclusion, raw/adjusted and specification
separation, mutable-result protection, failure cleanup, bounded capacity and
mutable-window handling. Ruff and whitespace checks passed. All seven benchmark
legs cleared their scopes, no capacity bypass occurred, and all 15 strategy
contracts passed without pin changes.

## Implementation priority

The approved follow-up is now tracked in the
[implementation and validation report](shared-feature-implementation-20261118.md).
The measurements below describe the earlier isolated prototype.

1. Introduce an explicit bounded feature workspace owned by one worker decision
   and its verified input generation. Pass it across strategy/overlay contexts;
   avoid a process-global or persistent cache. Keep portfolio/ranking state and
   model selection outside it.
2. Share the four measured provider results, retaining the current functions as
   the calculation/validation source. Bind provider/configuration identity and
   input/as-of semantics. Reuse exact technical features across both selector and
   sizing; continue each model's existing prediction and validation contract.
3. Prepare immutable history/window views once. Ten helpers in `signals/trend.py`
   currently re-filter histories that `SignalContext` already filtered. The
   momentum helper repeats heavily but is cheap; avoid an expensive general cache
   key for it. This separate optimization has not been benchmarked here.
4. Before deployment, include the normal implementation in frozen source bundles
   and code invalidation, run complete portfolio/native LEAN regression, compare
   latest indicative and scheduled targets, and measure the actual parallel
   refresh plus HTTP responsiveness. Keep Python rollback and all broker guards.

The latest retained publication's M1/14 preparation receipt records **9.90 seconds
for its parallel target stage**, 16 workers and 131 dates, within 16.11 seconds
for preparation/replay. The 12-ETF family records 5.91 seconds for targets and
10.07 seconds total. These are prior production receipts, not this experiment's
speedup measurements. Target-stage clocks also include initialization. The older
full compute interval was 397.61 seconds. A large serial target improvement alone
does not establish a comparable full-refresh improvement; remaining orchestration,
model work, bundle preparation, report generation and independent validation need
their own critical-path measurements.

## Reproduction and governance

From the repository root:

```powershell
.venv/Scripts/python.exe scripts/profile_shared_features.py --mode trace
.venv/Scripts/python.exe scripts/profile_shared_features.py
.venv/Scripts/python.exe -m pytest tests/test_shared_feature_probe.py
```

`--root` may select another retained audited worker bundle; `--days` controls the
sample. The scripts never fetch market data, update application state or invoke
brokers. The diagnostic monkeypatches are process-local and restored on exit;
they are not a production integration mechanism. Source hashes, input/bundle
hashes, counts, outputs, CPU/wall times and working-set peaks are recorded in
`var/maintenance/shared-feature-profile-20261118/`.

Dependency impact was inspected with `check_strategy_dependencies.py --action
modify`. The asset pool review reused the existing `technical-features-v1` and
`activity-audited-lag20-v1` providers with their pinned adjusted/raw price inputs;
no new signal/composite/input was introduced. Asset hashes are recorded in the
receipts and [preceding Rust experiment](rust-calculation-experiment-20261118.md).
All 15 executable pins remain valid. No strategy or dependency fingerprints were
regenerated. Recipes/findings live in Git; the compact diagnostic receipts are
disposable and no audited histories were duplicated.
