# Experiment Report: Phase 3 Round 3C: 58-ETF 6-Pillar Risk-Balanced All-Weather + Always-On Managed Futures (`phase3_r3_all_weather_mf_v1`)

- **Run ID**: `phase3_r3_all_weather_mf_v1-20261212T152626Z-e04f9121`
- **Spec SHA-256**: `c9db6fd5acd22b806e407f044fedeb708b3e023f9347e0008d7692b00c4ea1cd`
- **Governed Batch**: `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.502 | 0.645 | 6.12% | 1.44% | 4.68% | 18.51% | 4.71x |
| Matched Fixed-Interval (monthly_fixed) | 0.571 | 0.713 | 6.91% | 1.44% | 5.47% | 18.51% | 3.61x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.493 | 0.637 | 6.04% | 1.44% | 4.59% | 18.52% | 4.02x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.454 | 0.574 | 6.34% | 1.44% | 4.90% | 28.00% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.501712429297041, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.04682136862364428, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.18508239923922987, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.05947663039152484, "actual_excess_sharpe": 0.48474072400245755}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.46932651280420856}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `SLV` | Net contrib: `-4.94 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `SLV` | Net contrib: `-3.78 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `PPLT` | Net contrib: `-1.38 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `SOXX` | Net contrib: `-2.29 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `XLE` | Net contrib: `-1.46 pp` | Chart: `weakest_2023_2026_high_rates.png`
