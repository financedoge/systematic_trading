# Current SOTA: regular budgets and daily exit/restoration

Operator authorization began December 1, 2026; the protocol freeze is recorded
with its actual UTC timestamp after midnight December 2 Asia/Shanghai. The
operator subsequently prioritized QIS paper section 5.2. This finite study comes
before the separately authorized full-pool macro all-weather research. It does
not change the allocated or monitored recipe.

## Question and scope

On the current transactional SOTA, FR25 original14, does regular budget
reconstruction or daily momentum exit/restoration improve net outcomes? Existing
monthly reconstruction is the baseline. A virtual ledger alone must produce no
economic difference; the incremental hypothesis is retaining its budget through
an actual exit and restoring that asset before the next rebuild.

Pin the complete app publication through November 30, 2026 and its exact current
14 instruments. Reuse its historical model schedule and all selection signals.
This is the operator-requested current-SOTA experiment, not full-pool evidence.
The follow-on macro study must use the full supported candidate pool.

## Frozen components and comparisons

Final allocation methods: (a) exact parent final target strings; (b) covariance
equal risk contribution on precisely that parent's positive membership, with
the same aggregate risky budget and 45% single-name cap. ERC uses 63 completed
close-to-close returns, sample covariance annualized by 252, 10% diagonal
shrinkage and 1e-10 identity stabilization. Solve unconstrained ERC, then
proportionally redistribute any cap excess. Report risk-contribution residuals:
binding caps do not imply exact equal risk. Replacing the parent's final weights
also replaces its downstream sizing tilts; do not call it merely a base-volatility
change. Clean allocation attribution uses the matched monthly dates.

Holding policies: scheduled only; daily exits latched in cash until the next
budget rebuild; identical daily exits plus virtual-budget restoration. Gate:
strictly positive adjusted-close return over 20 completed sessions. Primary
paper mapping exempts IEF and TLT (Treasuries); uniform gating is a declared
sensitivity. Credit ETFs do not inherit the Chinese government-bond exemption.
Missing windows fail, never count as a positive signal. Both exit policies use
the same gate. No daily top-six membership test or new macro filter is added.

Budget vector includes residual zero-yield cash. Between rebuilds drift the
entire vector using prior returns, without actual account fees or exit masks.
Actual exits do not delete shadow budgets or redistribute their capital. On a
rebuild replace the budget and apply the gate. Otherwise sell gated-off assets;
the restoring policy buys a newly positive asset only if its retained budget is
positive. Names with no budget wait for a rebuild. Preserve survivor share counts.
Restore toward the current shadow weight capped at 45%, subject to actual cash
affordability; no leverage or sale of survivors to fund restoration. The latch
policy cannot restore until a rebuild. Daily volatility scaling, a 4% volatility
target and the paper's 2x leverage are outside this experiment.

Timing candidates: original first-US-session monthly; every 21 US sessions
starting January 4, 2016 (no phase search); monthly plus strict full-vector L1
target change greater than 0.10 or 0.20, including cash. The anchor is the last
adopted unmasked theoretical target, never drifted virtual weights or actual
holdings. Dynamic timing may differ between allocators and is a whole-policy
comparison, not pure sizing attribution.

Forty distinct cells: two allocation methods times four timings times five
holding/gate combinations (scheduled; latch and restore, each with Treasury
exemption or uniform gate). No 20-session lookback tuning. Costs 5/10/20 bp
one-way traded notional; ordinary next-session open and one additional session
delay. All orders use the existing whole-adjusted-unit USD cash/fill accounting.
Keep delayed signal snapshots frozen; retain unexecuted tail events explicitly.

## Chronology and selection

Replay begins January 4, 2016 to reproduce the exact app oracle. Calibration is
January 2, 2018 through December 31, 2020; evaluation January 4, 2021 through
November 30, 2026. All periods were previously inspected in other research.
This is retrospective development, never untouched or prospective evidence.
The parent rolling/financial label completion and embargo contracts stay pinned.
The new allocation, drift and momentum gate use only completed prior observations
and have no fitted forward-return labels.

Before reading evaluation results seal calibration-only selections. Three main
report choices: unchanged SOTA; selected scheduled reconstruction; selected
exit/restoration policy. The third choice considers restoring cells only; matched
latch cells are indispensable mechanism controls, not a separately optimized
headline winner. A candidate qualifies against unchanged monthly SOTA only if
primary net Sharpe improves by at least 0.05, net CAGR falls by no more than
0.5 percentage points and maximum drawdown worsens by no more than 2 points.
At 10 bp/next-open and 5 bp/extra-session it must retain positive Sharpe advantage
and the same return/drawdown guards. Rank qualifiers by primary Sharpe, then
lower turnover, then stable cell name. If none qualifies retain original SOTA;
show fixed parent/monthly/Treasury-exempt restoration as an explicitly unselected
diagnostic so the operator's section-5.2 question is still answered.

Report all preregistered cells and six cost/delay scenarios. Separately quantify
restore minus matched latch, gated minus scheduled and ERC minus parent on
monthly dates. Include annual and 2021-22/2023-24/2025-26 results, actual exposure,
turnover, fees, cash, BIL, URTH, all asset buy-and-hold and simple matched momentum.
Compute paired block-bootstrap uncertainty with 21/63/126-session blocks and
2,000 seeded draws, conditional on the fixed choice (not lifetime-search adjusted).
Test concentration by moving training leaders and retrospective top one/three
risky contributors to cash while keeping adopted dates and other allocations.

Each chronological evaluation must identify the weakest risky ETF by lowest
net cumulative standalone invested-sleeve return under the selected policy;
exclude cash/BIL, declare the denominator and display net NAV contribution too.
Prepare exact dated adjusted price, audited raw volume, gate, shadow/adopted/held
states, fills and FIFO realized/open trade outcomes. No stop protection is active;
the protection rule is the daily momentum gate, executed at the next open.

## Validation and governance

Require exact parent monthly targets, fills, cash and NAV against the app's
saved oracle. Unit and integration tests cover cutoff perturbations, shadow
drift including cash, gate ties/exemptions, no unbudgeted reentry, surviving units,
affordability, delays and initial/final state. Independently validate selected
order/fill accounting using native Windows LEAN; do not claim that replaying
encoded orders independently validates signal generation.

Reuse reviews and exact inherited asset versions are in the input receipt.
Version new momentum20 and covariance components separately in the research
contract, including availability, cadence, missingness and monitoring requirements.
No runtime package or global active registry is edited during finite research:
the running application's code-identity guard must remain intact. Monitoring a
future candidate requires app-owned calculation and automatic asset monitoring.

Prices are hash-verified audited reconstructed adjusted histories, not certified
historical publication vintages. Activity context uses audited raw volume.
Historical daily FR25 targets explicitly use previous completed monthly macro
forecasts when exact daily ones are absent; source timestamps remain intact.
No data repair, FX conversion, synthetic prices, funding or routing is authorized.
Keep compact protocol/results/recipe/inspection evidence; classify generated grid
paths for routine retirement after the report is complete and dependencies checked.
