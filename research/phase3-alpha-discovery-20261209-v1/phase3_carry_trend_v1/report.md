# Experiment Report: Phase 3 Sleeve 2: Causal Cross-Asset Carry + Trend Confirmation (`phase3_carry_trend_v1`)

- **Run ID**: `phase3_carry_trend_v1-20261212T143106Z-53fcf2ae`
- **Spec SHA-256**: `0b0997f831251d70e943cc4ab20db644e4032ae336ed4c28600c0827553e08d3`
- **Governed Batch**: `ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.272 | 0.493 | 3.03% | 1.44% | 1.58% | 16.08% | 5.73x |
| Matched Fixed-Interval (monthly_fixed) | 0.367 | 0.585 | 3.69% | 1.44% | 2.25% | 16.07% | 4.11x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.231 | 0.453 | 2.75% | 1.44% | 1.31% | 16.08% | 4.95x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.444 | 0.563 | 6.21% | 1.44% | 4.77% | 27.79% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "ce5409741db87e968b92668f8c96318179d0cf1e7efdb25673e9f59618c3caa4"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.27203693878697854, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.015842705521483813, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.16083841457764547, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.028579014383970813, "actual_excess_sharpe": 0.2463780429277554}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.1865173787684501}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `EWU` | Net contrib: `-2.57 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `EWH` | Net contrib: `-2.04 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `EMB` | Net contrib: `-4.24 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `INDA` | Net contrib: `-1.59 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `XLE` | Net contrib: `-0.95 pp` | Chart: `weakest_2023_2026_high_rates.png`
