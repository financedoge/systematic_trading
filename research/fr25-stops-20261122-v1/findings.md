# FR25 trailing-stop rotation findings — November 22, 2026

Daily-close stops helped the October–November correction, but this search did not
establish a robust improvement that preserved FR25's longer-run net return.
The allocated strategy, its pinned dependencies and broker authority are unchanged.

The experiment covers every member of the allocated 14-ETF pool. It refreshes
price-based FR25 ranking daily, carries the existing monthly financial forecasts,
excludes stopped assets until the next monthly decision and replaces only the
vacated slot. Existing positive-momentum and defensive eligibility remain binding;
no replacement means cash. This is not expanded-universe validation.

## Net results

Evaluation: January 4, 2021–November 20, 2026. USD, 5 bp per buy/sell, next-open
execution, whole adjusted units at the app's cent-rounded prices. Three prior
calendar years select each annual policy. These previously inspected histories
are chronological development validation, not untouched OOS.

| Policy | Net CAGR | Net Sharpe | Maximum drawdown | Oct 1–Nov 20 return |
| --- | ---: | ---: | ---: | ---: |
| Monthly FR25 | 11.17% | 1.023 | 11.00% | -8.86% |
| Fixed 3%, diagnostic | 5.59% | 0.670 | 11.45% | -0.17% |
| Fixed 5%, diagnostic | 6.97% | 0.759 | 13.32% | -3.57% |
| Fixed 7.5%, diagnostic | 9.10% | 0.927 | 8.96% | -5.37% |
| Training-selected adaptive rotation | 10.54% | 1.006 | 11.00% | -8.86% |
| Same selected adaptive rule, exit to cash | 10.54% | 1.020 | 11.00% | -8.86% |

The fixed percentages are whole-period diagnostics, not selected optima. Six fixed
distances and twelve adaptive rules were declared. Adaptive distance is the 90th
percentile of rolling 21-session drawdowns over the ETF's last 21/63/252/1260
sessions, multiplied by 0.75/1/1.5 and clipped to 3–25%. The stop price ratchets
upward and never loosens while a holding continues.

No fixed stop passed the original return/drawdown, stress and neighbor-support
gates in any annual fold. The adaptive selector chose the one-month, 1x rule for
2021 and monthly for 2022–2026. It lost 0.63 percentage point of annualized return
over evaluation and increased annual traded notional from 7.91x to 10.13x NAV.
At 20 bp, next-open Sharpe is 0.862 versus monthly's 0.916. The conditional paired
21-session-block 95% interval for adaptive-minus-monthly Sharpe is [-0.137, 0.104];
it is not corrected for the 18-candidate search. The current trailing-three-year
selector also returns monthly in both families.

The tight stop's recent benefit came from exiting to cash. Every recent 3% stop
event had no eligible, unheld replacement after the frozen exclusion/defensive
rules. The book was fully in cash after November 9. This does not demonstrate
that rotating to another risky ETF protected the portfolio. The 7.5% rule shows a
different trade-off: lower historical drawdown, with about 2.07 points less annual
return. A decision to accept that sacrifice is a risk-budget question; this study
did not authorize it or select the threshold after viewing the correction.

## Concentration and the overfit hypothesis

FR25 depends materially on particular winners. Replacing EWY with cash, retaining
the other effective targets and dates, reduces evaluation CAGR from 11.17% to
9.07%. Withholding retrospective leaders EWY, GLD and XLE reduces it to 5.84%,
with mean exposure falling from 86.85% to 67.45%. The loss of exposure is part of
this sensitivity, not an equal-risk causal comparison.

Leaders vary by era: DBC and XLE dominate 2021–2022; EWY, GLD and SPY lead from
2023 onward. This supports scrutiny of winner and regime dependence. It does not
establish that FR25 is specifically an AI-bubble overfit, and it does not certify
FR25's robustness. Keep FR25 as an incumbent empirical comparison.

## Inspection and validation

Open [the full report](index.html), [recent correction chart](recent-correction.png)
and [exact recent events/fills](recent-stop-inspection.json). Each annual weakest
ETF has adjusted price, raw volume, active protection, held units, net P&L, dated
fills and FIFO trade outcomes. Weakest means lowest net contribution/opening NAV:
2021 GLD, 2022 SPY, 2023 DBC, 2024 LQD, 2025 DBC, 2026 XLB.

Daily target generation exactly reproduces 107 app monthly decisions. Regression
tests cover causal thresholds, full five-year warmup, actual gap fills, simultaneous
exits, quarantine, monthly precedence, pending delayed exits, no changes to
unaffected shares, cash fallback and selector stress/neighbor requirements.
Independent native LEAN validates monthly, selected adaptive and 20 bp/delayed
adaptive orders/fills/fees/cash/NAV. Retain explicit failed precision-attempt
receipts and source amendments; corrected runs are the final evidence.

Limitations: reconstructed adjusted price vintages, retrospective cohort/model
development, monthly macro fallback, daily-close resolution, zero cash yield,
assumed trading frictions and no larger-pool portability claim. Stops cannot cap
overnight gaps. No new tracked asset/composite, promotion, allocation or order was
created. Next step is operator inspection and a separately declared risk-budget
study if lower drawdown is worth reduced expected return; no automatic retuning.
