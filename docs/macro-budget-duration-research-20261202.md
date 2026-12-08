# Seven economic budgets, quarterly timing and bond sensitivity

Study: `macro-budget-duration-20261202-v1`. Operator authorized autonomous
research on December 2, 2026. This document fixes the research choices before
new portfolio outcomes. A separately timestamped protocol will pin the final
qualified inputs and implementation before target generation or replay.

## Questions and scope

Does the operator's seven-group allocation improve the earlier strategic
all-weather control? Does an explicit bond rate-sensitivity budget help after
isolating missing-data effects? Does quarterly execution, with or without a
target-change trigger between quarters, improve matched net outcomes?

This round isolates portfolio construction and execution cadence. It does not
refit the earlier macro predictor, convert its horizon to three months, add
momentum selection, or retrospectively define a war/oil-shock trading rule.
Quarterly adoption still monitors a daily theoretical target. The earlier
macro experiment remains negative evidence for its particular recipe.

The earlier period has already been inspected. Training is January 2, 2020
through December 31, 2022; subsequent evaluation is January 3, 2023 through
November 30, 2026, with 2023-24/2025-26 and individual-year inspection. Report
2020/2021/2022 training subdivisions without changing aggregate selection. These
are chronological development comparisons on reused history, not fresh
out-of-sample discovery or permission to promote a strategy.

## Inputs and grouping

Reuse the published audited continuous price/volume batch and dated candidate
admission from `macro-weather-20261202-v1`, with verified input hashes and all
52 supported candidates. BIL remains a cash benchmark, not a risky selection.
URTH remains a benchmark. Adjusted prices measure returns; audited raw volume
and prices support liquidity and inspection. Preserve missing observations,
identity exclusions and the original 253-session/63-session liquidity gates.

Seven groups have equal ex-ante requested risk quotas:

1. Rates: Treasury/government rate exposure and government-guaranteed agency
   securitized exposure. MBB remains rate exposure with option, prepayment and
   spread risks explicitly retained as residual risks.
2. Credit: corporate, nonagency securitized and other credit exposure.
3. Equity: all equity ETFs, including energy/materials equities.
4. Precious metals and inflation-linked bonds: GLD, SLV, PPLT and TIP.
5. Industrial commodities: metals and industrial fiber such as cotton.
6. Energy commodities.
7. Food/feed/livestock commodities.

The separately qualified mapping specifies every ticker. AGG is split using
dated underlying holdings: explicit UST/USGA/USGSE categories are rates;
corporate, nonagency ABS, municipal and other non-US sovereign categories are
credit under a conservative allocation convention. This convention does not
claim identical credit risk among those categories. Resolve conditional issuer
categories; preserve unknowns instead of assigning them by issuer-name guesses.
Explicit REIT-issued debt and corporate structured notes with reported fixed-
rate debt terms are credit mandates; retain structured-payoff/option residuals.
This does not classify all structured notes or infer an unreported underlying.
Exclude cash and securities-lending collateral from the normalized economic
budget fractions while retaining their amounts in the audit.

DBC and DBA use dated underlying futures notionals, not mark-to-market values
or current benchmark weights. Preserve signed amounts, raw NAV-relative
exposure, identified coverage, cash collateral and leverage diagnostics. Their
positive classified notional fractions form a declared budget-attribution
matrix. They are not raw capital holdings or independent factor betas.
Material unclassified/unsupported exposure leaves that snapshot unavailable.
No current holdings or duration factsheets are backfilled into history.

Acquire needed SEC observations into source archives, verify identity,
arithmetic, unit semantics and public filing evidence, then publish immutable
qualified observation batches. Research reads only those published batches.
The record distinguishes report date, verified public date, capture date and
qualified availability. Use the latest eligible report and its latest eligible
revision; the newest eligible unready record blocks fallback to an older ready
record. Dated observations expire after 180 calendar days since report date or
120 days since public date. Date-only publication becomes eligible no earlier
than the next US trading session; no assumed publication lag or same-close
lookahead. Eligibility is evaluated before constructing each completed-close
target. Source captures do not independently establish historical availability.

## Construction and duration contract

Reuse the earlier 63 completed daily return covariance, 252 annualization,
10% diagonal shrinkage and numerical ridge. Each qualified ETF has a seven-
element nonnegative exposure row summing to one. Project equal available-group
risk quotas onto the convex hull of these rows using squared Euclidean error.
Then maximize asset-budget entropy subject to that projected group vector.
Identical exposure rows share budget equally. Use the resulting asset risk
budgets in full-covariance weighted equal-risk-contribution optimization.
This is a joint taxonomy/construction change from the earlier hierarchical
group-ERC control, not an isolated causal estimate of relabeling assets.

Missing groups reserve 1/7 nominal capital in cash per missing group. Normalize
risky quotas over represented groups and apply 98% maximum gross investment.
Cap each ETF at45% of NAV and retain excess cash. Report desired, projected and
actual post-cap group risk contributions, projection errors and all cash.
Group risk attribution is exposure-matrix-weighted asset Euler contribution;
these mandate groups are not statistically independent economic factors.

For qualified bond filings, define `stress100bp_norm` as
`100 * sum(abs(USD key-rate DV01)) / fund NAV` over reported tenors. This is a
conservative first-order sensitivity magnitude for adverse tenor moves, not
an issuer's published effective duration, a signed parallel-shock prediction,
or a guarantee of maximum loss. Retain original signed DV01, DV100, tenors and
currency information. Do not sum foreign-currency amounts with ambiguous
units. Such bond observations remain missing. Convexity, option/prepayment,
credit-spread, basis, currency and stale-holdings risks remain outside this
rate-only cap; TIP additionally has real-rate and inflation-linkage exposure.

For every positive bond target, including credit, TIP and MBB, first park the
weight in cash if qualified sensitivity is missing. Then sum target weight
times `stress100bp_norm`. If this exceeds2% of portfolio NAV, scale only the
remaining bond weights proportionally to reach2%; retain the released capital
in cash. Non-bond targets are unchanged. This avoids mechanically multiplying
inverse volatility by inverse duration. Also report equivalent per-basis-point
portfolio sensitivity and explicitly distinguish it from covariance risk.

The2% level is an ex-ante engineering hypothesis, not optimized from returns.
1.5% and3% levels are neighboring diagnostics only. An availability-only arm
parks the same missing-duration bonds without applying any cap, isolating
data exclusion/cash effects from the cap. The cap constrains theoretical
targets; actual held sensitivity can drift or change between executions.
Report those breaches and unavailable held exposure. No untested emergency
trade or additional risk-breach override is implied.

## Finite surface and selection

Six model tapes: exact saved old strategic control, new seven-group allocator,
new allocator with duration availability only, and new allocator with1.5%,
2% and3% sensitivity caps. Three main model choices are old strategic,
seven-group, and2% cap. Availability and neighboring caps are diagnostics.

Each tape has four execution policies: monthly; quarterly at the first
eligible January/April/July/October session; quarterly plus strict full-target
L1 change greater than0.10; quarterly plus strict L1 change greater than0.20.
Distance includes residual cash and compares the latest theoretical target
with the last adopted target. The same daily tape is reused across policies.
Always adopt the initial target. Preserve original signals through delayed
execution; size whole adjusted units at the immediately preceding execution
close. Theoretical-versus-adopted distance differs from adopted-versus-held
housekeeping. There is no stop-loss or intraday intervention overlay.

24 cells; calibration at5bp/next-open,10bp/next-open and5bp/one-extra-session
(72 cases). Evaluate all24cells at5/10/20bp per side and zero/one extra session
(144 cases). Training timing selection within each model compares with its
monthly control: primary Sharpe improvement at least0.05, CAGR loss no more
than0.5 percentage points and maximum drawdown increase no more than2points.
Both calibration stress cases must strictly improve Sharpe and respect the
same return/drawdown guards. Select highest eligible primary Sharpe, then
lower turnover, then stable lexical identifier; otherwise retain monthly.
Diagnostic model selections do not choose a preferred duration threshold.
No annual cost ceiling or evaluation-period reselection is permitted.

For descriptive cross-model verdicts, apply the same primary and two stress-
case guards to seven-group versus old strategic and2% cap versus matched
availability at the same cadence. Report both monthly and the primary model's
training-selected cadence, with all six friction cases and chronological
counterexamples. Passing these development guards is not promotion evidence;
duration control can still be useful for exposure limits without improving
net portfolio performance. Do not choose a different cap from evaluation.

## Evidence and completion

Reconcile old-strategic monthly with its exact saved result before interpreting
the comparison. Report all cells/costs/delays, net CAGR/Sharpe/drawdown,
turnover/fees, eras, annual exposure and group-risk/sensitivity/cash histories.
Compare BIL, uninvested cash, individual buy-and-hold, URTH, the matched simple
equal-weight control, old strategic and current SOTA. Frozen benchmark
histories may be reused by hash when their replay contract matches.

Preserve each model's selected policy. For the three main choices, report
full-pool attribution and separately withhold training-leading and evaluation-
leading top1/top3 contributors without reranking/refitting/rescaling or
changing adoption dates. Evaluation-leading withholding is retrospective
fragility evidence. Also withhold AGG/DBC/DBA as a mixed-fund dependence
diagnostic. Use fixed-seed20-session moving-block bootstrap comparisons of
daily return differences, with repeated-history and dependent-sample caveats.

For the training-selected2% policy, identify the weakest exposed risky ETF in
training, full evaluation, both evaluation eras and every calendar year.
Criterion: lowest compounded invested-sleeve net-return proxy, excluding BIL,
URTH, cash and never-exposed assets; alphabetical ties. Reuse the previously
declared denominator: previous-close held value plus executed buy notional;
zero contribution while idle. It is a partial-exposure diagnostic, not exact
time-weighted sleeve performance. Provide price/raw-volume, exact dates,
theoretical/adopted/held states, data readiness/age, cap state, fills and FIFO
trade outcomes; state explicitly that no stop/protection overlay was used.

Validate causal availability, mapping coverage, caps, covariance math, cadence,
source/target hashes, full-pool admission and cash-inclusive distance with
focused tests and artifact checks. Independently validate four bounded native
accounting cases: selected policies for the three main models at5bp/next-open
and selected2% model at20bp/one extra session. Native validation checks exact
fills, fees, cash, NAV and positions; it does not independently prove signals.

Register no strategy and change no active recipe, calculation service, broker
guard or execution authority. New research components carry pinned inputs,
reuse reviews and explicit future monitoring contracts. Keep the present
paper-first, live-disabled stance. At completion retain compact findings,
runner/protocol/input provenance, inspection charts and validation receipts;
classify generated exploratory outputs for ordinary governed retirement after
dependency preflight. Do not delete protected canonical histories or sole
licensed source archives. Record limitations and next actions in research
state, kanban and log.
