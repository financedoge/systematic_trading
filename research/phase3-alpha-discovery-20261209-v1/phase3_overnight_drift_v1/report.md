# Experiment Report: Phase 3 Sleeve 3: Structural Overnight-vs-Intraday Drift (`phase3_overnight_drift_v1`)

- **Run ID**: `phase3_overnight_drift_v1-20261212T143119Z-d35c918f`
- **Spec SHA-256**: `56dd32aecdfff3d01c098701496f02faa1aa2e13ff5908a20c02e21956fce131`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.316 | 0.536 | 3.33% | 1.44% | 1.89% | 21.27% | 5.08x |
| Matched Fixed-Interval (monthly_fixed) | 0.316 | 0.536 | 3.33% | 1.44% | 1.89% | 21.27% | 5.08x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.259 | 0.479 | 2.95% | 1.44% | 1.51% | 21.83% | 4.18x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.31588916777429615, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.018894512287806142, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.21268750971542694, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.03148925679979597, "actual_excess_sharpe": 0.287393550442986}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.21350547646432455}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `USO` | Net contrib: `-5.12 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `USO` | Net contrib: `-3.17 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `EMB` | Net contrib: `-1.66 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLV` | Net contrib: `-0.88 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `USO` | Net contrib: `-2.15 pp` | Chart: `weakest_2023_2026_high_rates.png`
