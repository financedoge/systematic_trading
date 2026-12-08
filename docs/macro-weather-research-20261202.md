# Macro-conditioned diversified ETF research, v1

This follows the operator-authorized current-SOTA budget experiment. That study's
training-only selection retained unchanged monthly SOTA. This new study therefore
uses scheduled holdings without the section-5.2 daily exit overlay. All histories
have been inspected previously; results are retrospective development evidence.
Do not import any later-period winner from the SOTA experiment.

## Inputs and economic states

Use the separately pinned audited full-pool preparation: 52 supported ETF histories
including BIL; BWX/XOP remain excluded for recorded identity discrepancies. All
dated admission/liquidity/duplicate rules apply. Adjusted prices determine returns;
audited raw dollar activity determines admission and raw volume supplies inspection.
Prices run August 24, 2018 through November 30, 2026. Begin portfolio replay
January 2, 2020 after the 253-observation admission warmup. Calibration is 2020-22,
evaluation 2023-November 2026, with annual and 2023-24/2025-26 subdivision reports.

Pin the 132 original-vintage monthly feature records beginning January 2016.
Growth strength is the mean of signed standardized ICSA (negative sign), PERMIT,
AWHMAN and NEWORDER. Each date uses the previous 36 calendar months, at least
12 complete four-feature rows, to estimate population means/standard deviations.
Missing required features or zero variance abstain. Positive strength denotes
above-recent-history activity, not an official expansion or recession.

Inflation pressure is the mean of headline/core CPI acceleration: latest
three-month annualized rate minus the preceding three-month annualized rate.
Require seven contiguous monthly values per series and identical vintage/endpoint.
The missing October 2025 observation remains missing, making this asset unavailable
January-June 2026. Do not alter the original thirteen-observation context asset.
Positive pressure means accelerating inflation, not necessarily high inflation;
report the actual latest three-month rate separately. Four zones combine positive/
nonpositive growth strength and inflation acceleration.

Forecast next month's two signs separately using logistic regression C=1,
max_iter=1000, no class weighting. Predictors are growth strength, inflation
acceleration, exact one-calendar-month changes in each and NFCICREDIT_change.
Train on expanding original observations with at least 36 complete next-month
labels and at least five observations of each class. Standardization is fitted
only on those training rows. A macro label is eligible only when the next state's
known-through timestamp is no later than the current cutoff. Never bridge a
missing month. Historical state definitions are calculated causally once.
Joint zone probabilities multiply the two marginal probabilities, an explicitly
untested conditional-independence assumption. Missing/inadequate fits abstain to
strategic budgets. Compare Brier scores and accuracy with persistence and training
frequencies; do not call probabilities calibrated without evidence.
For transition diagnostics only, flag an alarm when probability of a different
next zone is at least 0.5. Score only exact next-calendar-month matured labels;
show false positives, false-positive rate, precision and recall on matched cases.
This diagnostic threshold never changes portfolio construction.

Historical availability uses declared ALFRED daily archives. Decisions from
October 10, 2026 use actual first-seen cutoffs. Dynamic price decisions retain
the last scheduled monthly macro forecast, including an unready forecast; they
do not reach backward for a more convenient ready vintage or claim daily macro
release responsiveness. Keep source date and carry age visible.

## Asset response model

On each monthly decision fit descriptive per-ETF sensitivities and conditional
next-period returns using only completed monthly open-to-open returns whose end
open precedes the current decision close. A training example's conditioning zone
is the next monthly state, matching the forecast horizon. Subtract observed BIL
open-to-open return; no fabricated cash yield. Require the ETF to be admitted at
the example's entry and at least 24 complete matched examples. Each zone's mean
return shrinks toward that ETF's unconditional mean with 12 pseudo-observations.
Report counts and absence of whole episodes; these are associations, not causal
responses. Conditional forecasts are the probability-weighted shrunk means.
Insufficient ETF evidence contributes no active tilt rather than excluding the
ETF from the strategic or momentum universe.

Also fit ridge alpha=1 sensitivities to the change in growth strength and change
in inflation acceleration over the same monthly interval, with training-only
standardization. Report coefficients per one training standard deviation and
descriptive explanatory fit, not tradable future knowledge or causal shocks.
These beta diagnostics do not independently choose weights.

## Three portfolio constructions

Freeze seven economic groups using retained taxonomy: equities; nominal sovereign
bonds (IEF/TLT/SHY/IGOV); credit (HYG/LQD/IBND/EMB/LEMB); mixed/securitized bonds
(AGG/MBB); inflation-linked (TIP); precious metals (GLD/SLV/PPLT); other commodities
(CORN/CPER/DBA/DBB/DBC/USO/WEAT). BIL is the cash benchmark, not a risky momentum
competitor. Foreign bonds retain currency risk; group names do not establish
protection in every regime. No country or sector subset replaces the full pool.

1. Strategic: all admitted members, equal risk contribution within each group
   and equal group risk budgets across the seven groups.
2. Momentum: within each group choose at most two positive 126-session adjusted
   returns, descending return then ticker ties, then covariance risk allocation.
3. Macro momentum: identical within-group momentum; modest changes to group risk
   budgets from the forecasted conditional-return evidence.

Use 63 completed returns and the same 10%-diagonal-shrink covariance definition
as phase 1. Build current group-basket return histories from the current eligible
members and chosen within-group ERC weights; this estimates current exposures,
not a reconstructed historical strategy NAV. When momentum selects no member,
retain the unfiltered group basket for covariance estimation and park its final
allocation in cash. Never reallocate an empty group's budget to winning groups.
If a group has no admitted member, reserve its 1/7 nominal share in cash and scale
the available-group allocator by available_count/7.

For macro group tilts, average each admitted member's probability-weighted return
minus unconditional mean (zero for insufficient evidence). Rank the seven group
scores, average tied ranks, and map the centered ranks linearly to multipliers
0.75 through 1.25. Equal scores yield 1. Normalize these as group risk quotas and
solve the positive weighted risk-budget objective. No macro-ready forecast means
all multipliers 1. Do not optimize the tilt size or membership width.
Monthly forecasts and per-ETF conditional active expectations remain frozen
between scheduled updates. Daily group averages can change with dated admission;
momentum membership and covariance estimates can also update at the daily close.
Multiply group capital weights by within-group weights and a 0.98 gross ceiling;
clip any final ETF weight above 0.45 and retain the excess in cash. Report actual
portfolio risk contributions because caps and parked groups can break risk equality.

## Timing, selection and evaluation

Three arms times monthly and monthly-plus-full-target-L1 0.10/0.20 rebuilding:
nine cells. Anchors include residual cash and are last adopted targets, not held
weights. No daily exits, leverage or volatility target. Six execution cases:
5/10/20bp single-side notional and next open/one additional session. Under delay,
the target remains the original decision target; size using the last completed
close before execution, as in the reused research replay, with actual cash and
whole adjusted units. Include pending end-of-sample signals in diagnostics.

Keep the three monthly arms as headline controlled comparisons. Select timing
within each arm on 2020-22 only: require at least +0.05 net Sharpe over that arm's
monthly control, no more than 0.5pp CAGR sacrifice or 2pp worse drawdown, plus
positive Sharpe advantage and the same guards at10bp/next-open and5bp/extra-day.
Choose best primary Sharpe, lower turnover then threshold; otherwise monthly.
Seal selections before evaluation. Report all54 cases rather than silently
switching to a later winner. Assess macro-minus-momentum and momentum-minus-
strategic separately with the same net guards and paired block uncertainty.

Benchmarks: matched current SOTA on the common dates, URTH, BIL, zero-yield cash,
full-pool equal weight and individual asset buy-and-hold. Examine model Brier
scores, transitions/false alarms, macro availability and beta stability separately
from portfolio returns. Report actual exposure, cash, turnover/fees, annual and
era results, per-ETF attribution and winner-withholding (top1/top3, training and
retrospective leaders, retain adoption dates and other weights).

For each evaluation year identify the lowest net cumulative invested-sleeve return
among exposed risky ETFs using phase1's predeclared capital-weighted daily proxy;
compound daily exact net contribution divided by previous-close held market
value plus executed buy notional, using zero return on idle days. This is an
invested-sleeve proxy, not an exact time-weighted return; exclude never-exposed
names, BIL and URTH from weakest-risky ranking.
Show exact net contribution alongside it. Include dated price/raw-volume, macro
state/probabilities, group/selected/adopted/held weights, fills and FIFO trade
outcomes; protection is explicitly absent. Render and inspect charts.
Use independent native Windows LEAN accounting validation for the three monthly
arms and macro stressed execution. No new app registration, SOTA designation,
allocation or broker authority. Retain compact findings/recipe and classify
generated grid/bundle outputs for routine retirement with dependency preflight.
