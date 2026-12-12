# Experiment Report: Phase 3 Round 2B: Permanent Macro Cluster-Budgeted GTAA Trend + BIL Sweep (`phase3_all_weather_trend_v1`)

- **Run ID**: `phase3_all_weather_trend_v1-20261212T143159Z-3544bbde`
- **Spec SHA-256**: `6f9b567955b571b2b7a7dae7800d8eb92efb3cbdfc4f1c278b6ff32f6af5a9f1`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `FAIL` | Stage: `candidate`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.412 | 0.528 | 5.93% | 1.44% | 4.49% | 25.97% | 5.64x |
| Matched Fixed-Interval (monthly_fixed) | 0.516 | 0.630 | 7.39% | 1.44% | 5.95% | 25.81% | 3.98x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.404 | 0.520 | 5.83% | 1.44% | 4.39% | 26.41% | 4.92x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.412175235029718, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.04487095915141248, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **FAIL** (`{"passed": false, "actual": 0.25968732824546936, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.06067034769153312, "actual_excess_sharpe": 0.4223190270206721}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.30613621941072783}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `SLV` | Net contrib: `-8.02 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `SLV` | Net contrib: `-4.39 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `VGK` | Net contrib: `-2.63 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `SOXX` | Net contrib: `-2.86 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `XLY` | Net contrib: `-4.26 pp` | Chart: `weakest_2023_2026_high_rates.png`
