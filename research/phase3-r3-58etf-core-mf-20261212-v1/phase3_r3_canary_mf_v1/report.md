# Experiment Report: Phase 3 Round 3B: 58-ETF Canary Dual Momentum + Managed Futures Havens + Hysteresis (`phase3_r3_canary_mf_v1`)

- **Run ID**: `phase3_r3_canary_mf_v1-20261212T152610Z-d531593e`
- **Spec SHA-256**: `247671d5d34fa18f8818c80aaa189789a21ea01c3d216a6f3a1ca93d62ae3b64`
- **Governed Batch**: `945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255`
- **OOS Window**: `2013-02-14` to `2025-05-30` (3092 sessions)
- **Walk-Forward Gate**: `PASS` | Stage: `wf_pass`

## Primary OOS vs Controls (Net of Tiered Costs, Excess over RF)

| Policy | Excess Sharpe | Raw Sharpe | CAGR | RF CAGR | Excess CAGR | Max DD | Turnover/yr |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Stitched OOS Primary | 0.455 | 0.579 | 6.19% | 1.44% | 4.75% | 21.11% | 6.43x |
| Matched Fixed-Interval (monthly_fixed) | 0.455 | 0.579 | 6.19% | 1.44% | 4.75% | 21.11% | 6.43x |
| Zero-Cash-Sweep Ablation (0% idle cash) | 0.441 | 0.565 | 6.02% | 1.44% | 4.58% | 21.84% | 5.50x |
| Control: `bil_cash` | -0.933 | 5.306 | 1.42% | 1.44% | -0.02% | 0.39% | 0.04x |
| Control: `spy_buy_hold` | 0.744 | 0.829 | 13.50% | 1.44% | 12.06% | 33.41% | 0.04x |
| Control: `sixty_forty_spy_ief` | 0.746 | 0.889 | 8.73% | 1.44% | 7.29% | 20.98% | 0.14x |
| Control: `equal_weight_pool` | 0.454 | 0.574 | 6.34% | 1.44% | 4.90% | 28.00% | 0.31x |

## Walk-Forward Gate Checks

- `governed_batch_verified`: **PASS** (`{"passed": true, "actual": "945d3fab0c1d6576be52912e97e894c95dd4f328209aa5c63b097cc8ba4e4255"}`)
- `weakest_etf_inspected`: **PASS** (`{"passed": true, "actual": 5}`)
- `dynamic_vs_fixed_evaluated`: **PASS** (`{"passed": true, "actual": "monthly_fixed"}`)
- `oos_excess_sharpe`: **PASS** (`{"passed": true, "actual": 0.4547492780258286, "threshold": "> 0.0"}`)
- `oos_excess_cagr_positive`: **PASS** (`{"passed": true, "actual": 0.047480670534911784, "threshold": "> 0.0 (beats BIL net)"}`)
- `oos_max_drawdown`: **PASS** (`{"passed": true, "actual": 0.2111280711284521, "threshold": "<= 0.25"}`)
- `cost_1_5x_delay2_robust`: **PASS** (`{"passed": true, "actual_cagr": 0.05887500297502224, "actual_excess_sharpe": 0.42831734584595416}`)
- `winner_withholding_top1`: **PASS** (`{"passed": true, "actual_excess_sharpe": 0.3865507176492198}`)

## Weakest Risky ETFs (Mandatory Inspection)

- `oos` -> `PPLT` | Net contrib: `-5.94 pp` | Chart: `weakest_oos.png`
- `2012_2019_pre_covid` -> `USO` | Net contrib: `-2.29 pp` | Chart: `weakest_2012_2019_pre_covid.png`
- `2020_2021_covid` -> `PPLT` | Net contrib: `-3.50 pp` | Chart: `weakest_2020_2021_covid.png`
- `2022_rate_shock` -> `XLU` | Net contrib: `-4.43 pp` | Chart: `weakest_2022_rate_shock.png`
- `2023_2026_high_rates` -> `XLE` | Net contrib: `-3.49 pp` | Chart: `weakest_2023_2026_high_rates.png`
