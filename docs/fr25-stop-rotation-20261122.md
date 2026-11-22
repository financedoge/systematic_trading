# FR25 trailing-stop rotation — frozen research protocol

Registered November 22, 2026, before examining stop-policy returns. User confirmed
daily-close trailing stops, next-open replacement, and exclusion until the next
monthly selection. This is a timing/protection experiment on the allocated
`research_fr25_14_v1` and its complete 14-member pool; it does not expand FR25 to
the broader supported ETF universe or claim transfer to it. Existing expanded
FR25 findings remain unchanged.

## Rules

- Keep the app's monthly FR25 target, positive 126-session gate, defensive branch,
  frozen monthly model fits and 45% target cap. Refresh price-based ranks daily
  through the existing evaluator. Between scheduled model observations use its
  explicit monthly macro fallback, preserving original availability timestamps;
  do not pretend these are daily-refitted financial forecasts.
- A holding's high-water mark is its entry open and subsequent completed closes.
  The stop price never decreases during a continuous holding. After close t,
  compare close t with the level established before t (equality triggers). Execute
  at open t+1, or t+2 in the delay stress. Gaps are borne in full. The entry open
  initializes protection from the preceding close's threshold. Monthly resizing
  does not reset protection on a continuing holding.
- Sell every stopped holding. Allocate each vacated slot's decision-close dollar
  value to the highest freshly ranked eligible ETF not already held or excluded,
  capped at 45% of decision NAV. Preserve unaffected share counts. No qualifying
  replacement means cash. When fewer than four eligible names remain, only
  qualifying IEF/TLT/GLD may replace. Process simultaneous exits by symbol.
  Cash-exit ablation uses identical stops and no replacement.
- Clear old exclusions at the next monthly decision. A new stop on that same
  close takes precedence and remains excluded for the new month. Monthly target
  weights of newly excluded assets go to cash; no redistribution at that boundary.
  A pending execution suppresses new decisions until it executes; monthly events
  occurring during a pending delay are merged with the pending stop exclusions.
- Primary accounting: USD 1m, whole adjusted units, zero-interest cash; shared app
  proposal builder, sell-first fill/affordability and cent-rounding primitives.
  5/10/20 bp on actual buys and sells; next-open and one extra session delay.
  No cost ceiling. Not historical raw broker shares or actual account P&L.

## Three main policies and fitting

1. Monthly FR25, no stop.
2. Fixed trailing distance: 3%, 5%, 7.5%, 10%, 15%, 20% (six candidates).
3. Adaptive distance: for each ETF, compute daily drawdowns below its rolling
   21-session closing high. Take the 90th percentile over its last 21, 63, 252 or
   1260 completed sessions (1m/3m/12m/5y), multiply by 0.75, 1 or 1.5, and clip
   to [3%, 25%] (twelve candidates). This directly uses trailing adverse price
   performance, not a label predicting future losses. Update the proposed distance
   daily, while ratcheting the actual stop price upward only.

Use 2018–2020 for initial calibration; annually select using the preceding three
calendar years for 2021–2026. Carry one account and its holdings/protection through
fold boundaries. At a year change the selected formula changes; existing stop
prices do not loosen. A wider new formula affects future ratcheting/new entries.
No incomplete future labels enter features. Preserve the parent models' own fit,
label-completion/embargo and frozen lineage. These previously studied histories
are chronological development validation, not untouched holdouts.

Select fixed and adaptive families separately. Candidate must improve primary net
Sharpe by at least 0.05, sacrifice no more than 0.5 percentage point annual return,
and worsen drawdown by no more than 2 points versus matched monthly. At 10 bp and
at 5 bp with one-session extra delay it must improve Sharpe and meet those same
return/drawdown limits. Require a neighboring distance/multiplier to pass too.
Within 0.02 Sharpe of the best passing candidate prefer lower actual turnover,
then the deterministic policy name. If none qualifies, use monthly. Seal each
choice before replaying its following year. Show all 18 candidates and failed
guardrails; never call a whole-period maximum the fitted optimum.

## Evidence and limitations

Pin the app's November 20 publication, verify adjusted OHLC and raw activity
against its governed histories, and pin the current worker/model and code hashes.
Reuse reviewed asset versions: prices-adjusted-v1, activity-raw-v1,
activity-audited-lag20-v1, m1-selection-v1, fr25-selection-v1,
technical-features-v1, rolling-xgboost-14-v1, usd-ridge-14-v1 and their dependencies.
BroadTrend's stop asset was inspected; its HMM-dependent policy is incompatible,
so this finite research introduces a separate pure trailing-distance calculation.
No new registered/tracked composite or monitoring job is created by the study.
Any later tracked version must register the signal/model/composite contracts and
their demand-driven monitoring. Retain pinned FR25; dependency preflight prohibits
editing it in place because five protected consumers require its contract.

Report each evaluation year, pre-2023 / 2023 onward, recent correction and aggregate
net results, exposure, costs and turnover. Compare cash, URTH and every member's
buy-and-hold plus a simple monthly 126-session momentum control. Attribute all
holdings; withhold training leaders and retrospective top one/three contributors
into cash without redistributing remaining weights or changing decision dates.
Treat these as sensitivity tests, not causation about an AI theme. Prepare dated
weakest-risky-ETF charts for each evaluation year, using net contribution/opening
NAV, with adjusted prices, audited raw volume, protection, holdings, fills and
FIFO outcomes. Do not silently tune after chart inspection.

Published adjusted prices are reconstructed, not certified historical publication
vintages. Parent macro archive assumptions and actual-capture rules remain. Daily
close protection is not an intraday or broker-native stop and cannot cap gap risk.
Use synthetic causality/accounting regressions and independent native LEAN
accounting checks. Conditional uncertainty is descriptive, not search-adjusted
proof. Preserve compact protocol, code, findings, hashes and inspection evidence;
generated exploratory paths are disposable on closure, active publication inputs
and model evidence remain protected. No allocation or broker authority changes.
